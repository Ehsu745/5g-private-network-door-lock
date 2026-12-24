"""保全：連續失敗就鎖定該門、門鎖斷線警示。不需要 cv2 / MongoDB，邊緣服務在每條連線、每扇門上用。

「一次嘗試」= 畫面裡有臉的一段連續幀，最長 max_attempt_s 秒。門鎖每秒送 10～20 幀，逐幀算失敗的話半秒就滿 5 次，所以：
- 一段嘗試裡湊滿 window 幀「壞幀」而且都沒開門，才記一次失敗，之後這段不再計；
- 壞幀只有兩種：認出是住戶、活體卻判定為假臉（拿住戶照片或螢幕試），以及「差一點被認成住戶」的陌生臉
  （最近距離 < 該住戶門檻 + near_margin，長相相似的人反覆試可能試到被誤認）。
  一般陌生人不算失敗，否則任何人在門口進出幾次就能把住戶鎖在外面；他們只觸發通知（回傳 "stranger"）；
- 同一段裡認出是住戶的畫面 ≥ 有臉畫面的 resident_ratio（預設一半），這段的陌生臉就不算失敗、也不通知：
  那是住戶本人沒被認出的畫面（逆光時常見，距離剛好落在門檻附近），不能讓住戶把自己鎖住。
  不用「只要有一張」：長相相似的人在門檻附近跳動，偶爾閃出一張住戶畫面，就能無限重試。住戶臉＋假臉照算；
- 臉離開畫面 leave_s 秒以上才算下一段：用秒數不用幀數，幀率隨網路變動時才不會跟著變；
  低頭、轉頭、YuNet 漏幾幀都還是同一段，不會一個人被拆成好幾次；
- 訪客（認得但沒有開門權限）和活體 RETRY 不算失敗，免得有人站在門口就被鎖。

門鎖斷線（Heartbeat）分兩層：門鎖一直送影像，收到任何一幀就算心跳；超過 heartbeat_s 秒沒有心跳，
再問 AMF 這個 SUPI 的連線狀態（Open5GS AMF 的 /ue-info）：
- CM-IDLE 或 AMF 沒有這個 UE → lock_offline：被拆、斷電或網路斷了（實測斷電後約 2.8 秒 gNB 就釋放 UE，
  AMF 轉成 idle；UE 不會主動 deregister，mm_state 仍是 registered）
- CM-CONNECTED → lock_app_down：網路還在，是門鎖上的程式停了
- 問不到 AMF → lock_silent：只知道沒心跳
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from collections import deque

# near_margin：陌生臉的最近距離 < 門檻 + near_margin 才算失敗（距離是 (1 − cos) × 100，門檻預設 50）
# resident_ratio：一段嘗試裡住戶畫面 ≥ 有臉畫面的這個比例，陌生臉就當成住戶沒被認出，不算失敗
DEFAULTS = {"fail_count": 5, "fail_window_s": 60, "lock_s": 300, "heartbeat_s": 10, "near_margin": 10.0,
            "resident_ratio": 0.5}
AMF_UE_INFO = os.environ.get("AMF_UE_INFO", "http://127.0.0.5:9090/ue-info")


def is_stranger(verdict) -> bool:
    return verdict.detail.get("role") == "Stranger"


def is_bad(verdict, near_margin: float = DEFAULTS["near_margin"]) -> bool:
    """住戶臉＋假臉，或差一點被認成住戶的陌生臉。沒有距離、門檻（stub 辨識器）的陌生臉不算。"""
    d = verdict.detail
    if d.get("role") not in (None, "Stranger"):
        return d.get("live") == "SPOOF"
    dist, thr = d.get("distance"), d.get("threshold")
    return is_stranger(verdict) and dist is not None and thr is not None and dist < thr + near_margin


def has_face(verdict) -> bool:
    return verdict.detail.get("faces", 1) > 0   # 沒有這個欄位的辨識器（stub）當作有臉


class Attempts:
    """一條連線上的嘗試計數。feed() 回傳這張畫面結算出的事件：[]、["fail"]、["stranger"] 或兩個都有。
    - 住戶臉＋假臉：當下判定，這段湊滿 window 張就回 "fail"（拿照片的攻擊要即時擋）。
    - 相似陌生臉的失敗、陌生人通知：等這段結束（臉離開 leave_s 秒，或持續滿 max_attempt_s 秒）才依整段的
      住戶比例判定。在第 window 張就判的話比例還沒穩定，住戶從遠處逆光走近、前幾張沒認出就會被記失敗。
    - 持續滿 max_attempt_s 秒就切成新的一段：站著不走的人也會一段一段被計數，不能無限次被辨識。"""

    def __init__(self, window: int = 8, leave_s: float = 2.0, clock=time.monotonic,
                 near_margin: float = DEFAULTS["near_margin"], resident_ratio: float = DEFAULTS["resident_ratio"],
                 max_attempt_s: float = 10.0):
        self.window, self.leave_s, self.max_attempt_s, self.clock = window, leave_s, max_attempt_s, clock
        self.near_margin, self.resident_ratio = near_margin, resident_ratio
        self.gone_since: float | None = None   # 臉從什麼時候開始不在畫面裡
        self._reset()

    def _reset(self) -> None:
        self.started: float | None = None           # 這段第一張有臉畫面的時間
        self.spoof = self.near = self.strange = 0   # 住戶臉＋假臉、相似陌生臉、所有陌生臉的張數
        self.faces = self.residents = 0             # 有臉的張數、認出是住戶的張數
        self.spent = False   # 這段已經有結果（開門或住戶臉＋假臉已記失敗），結束時不再判定

    def _finish(self) -> list[str]:
        """這段結束：依整段的住戶比例判定相似陌生臉與陌生人通知，然後歸零。"""
        events = []
        if not self.spent and self.residents < self.resident_ratio * self.faces:
            if self.near >= self.window:
                events.append("fail")
            if self.strange >= self.window:
                events.append("stranger")
        self._reset()
        return events

    def feed(self, verdict) -> list[str]:
        now = self.clock()
        if not has_face(verdict):
            if self.gone_since is None:
                self.gone_since = now
            if self.started is not None and now - self.gone_since >= self.leave_s:
                return self._finish()
            return []
        self.gone_since = None
        events = []
        if self.started is not None and now - self.started >= self.max_attempt_s:
            events = self._finish()   # 站著不走：這張算新的一段
        if self.started is None:
            self.started = now
        if verdict.unlock:
            self.spent = True
        if self.spent:
            return events
        self.faces += 1
        if verdict.detail.get("role") not in (None, "Stranger"):
            self.residents += 1
        if is_stranger(verdict):
            self.strange += 1
            if is_bad(verdict, self.near_margin):
                self.near += 1
        elif is_bad(verdict, self.near_margin):
            self.spoof += 1
            if self.spoof >= self.window:
                self.spent = True
                events.append("fail")
        return events


class Lockout:
    """各門（key = SUPI 或 IP）的失敗時間與鎖定期限；多條連線共用，所以加鎖。"""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._fails: dict[str, deque[float]] = {}
        self._until: dict[str, float] = {}
        self._mu = threading.Lock()

    def check(self, key: str) -> tuple[float, bool]:
        """→ (剩餘鎖定秒數, 是否剛解除)。剛解除只回報一次，讓呼叫端把資料庫狀態改回來。"""
        with self._mu:
            until = self._until.get(key)
            if until is None:
                return 0.0, False
            left = until - self.clock()
            if left > 0:
                return left, False
            del self._until[key]
            return 0.0, True

    def fail(self, key: str, fail_count: int, fail_window_s: float, lock_s: float) -> int:
        """記一次失敗；觸發鎖定時回傳窗內失敗次數，否則回傳 0。"""
        with self._mu:
            now = self.clock()
            q = self._fails.setdefault(key, deque())
            q.append(now)
            while q and now - q[0] > fail_window_s:
                q.popleft()
            if len(q) < fail_count:
                return 0
            n = len(q)
            q.clear()
            self._until[key] = now + lock_s
            return n


def amf_ue(supi: str, url: str = AMF_UE_INFO, timeout: float = 2.0) -> dict | None:
    """向 AMF 查這個 SUPI 的 UE context；沒有就回傳 None。"""
    # shortcut: 只讀第一頁（AMF 預設每頁 100 個 UE），門鎖超過 100 個要加 ?page=
    with urllib.request.urlopen(url, timeout=timeout) as r:
        items = json.load(r).get("items", [])
    return next((u for u in items if u.get("supi") == supi), None)


def classify(ue: dict | None) -> str:
    return "lock_app_down" if ue is not None and ue.get("cm_state") == "connected" else "lock_offline"


class Heartbeat:
    """各門最後一次心跳；同一段斷線只回報一次，恢復時回報斷線的種類。"""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._last: dict[str, float] = {}
        self._down: dict[str, str] = {}
        self._mu = threading.Lock()

    def seen(self, key: str) -> str | None:
        """記一次心跳；之前判定為斷線的話回傳那時的種類（表示剛恢復）。"""
        with self._mu:
            self._last[key] = self.clock()
            return self._down.pop(key, None)

    def stale(self, after_s: float) -> list[tuple[str, float]]:
        """超過 after_s 秒沒心跳、而且還沒回報過的門 → [(key, 沒心跳的秒數)]。"""
        with self._mu:
            now = self.clock()
            return [(k, now - t) for k, t in self._last.items() if k not in self._down and now - t > after_s]

    def mark(self, key: str, kind: str) -> None:
        with self._mu:
            self._down[key] = kind
