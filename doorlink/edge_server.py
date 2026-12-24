"""邊緣端辨識服務。跑在 MEC 伺服器（縮減版裡與 UPF 同一台主機）。

    python -m doorlink.edge_server --port 5600 --recognizer stub:80
    python -m doorlink.edge_server --recognizer doorlink.app_adapter:create_from_db --db --liveness

門鎖端經 PDU session 連進來時，目的位址是 UPF 的 ogstun 位址（Open5GS 預設 10.45.0.1）。

--db 時以來源 IP 查門禁資料庫的 locks：核網替每個門鎖的 SUPI 配固定 IP，所以 IP 對得回 SUPI。
查不到（未登記的 UE）就不做辨識、每幀都回拒絕，並記一筆 unknown_device 警報；資料庫查不到時同樣拒絕。

--liveness 時每條連線（每扇門）各有一個 8 幀判定窗：平均分數是 REAL 才開門；SPOOF（照片、螢幕）
不開門，存快照並記一筆 spoof 警報（附被冒用的住戶），同一段假臉只記一次，人離開畫面後重新計算。

連續失敗鎖定（guard.py）：同一扇門在 fail_window_s 秒內失敗 fail_count 次，鎖定 lock_s 秒，期間每幀都回拒絕
（住戶也一樣），存快照、記 lockout 警報、locks.state 改成 locked。算失敗的只有「認出是住戶、但活體判定為假臉」
和「差一點被認成住戶的陌生臉」（距離 < 門檻 + near_margin）；一般陌生人不鎖門，只記 stranger 警報
（每扇門每 STRANGER_COOLDOWN_S 秒最多一次，附快照、提高影像畫質），免得路人進出幾次就把住戶鎖在外面。
門檻存在門禁資料庫的 settings（python -m doorlink.doordb set …），沒有 --db 時用預設 5 次 / 60 秒 / 300 秒。

門鎖斷線（--db 時啟用）：每幀都算心跳；每 2 秒檢查一次，超過 heartbeat_s 秒沒心跳就向 AMF 查 UE 狀態，
記 lock_offline（被拆、斷電、斷網）或 lock_app_down（網路在、程式停了）警報；恢復時記 lock_online。

影像切片（--cctv-port，見 cctv.py）：同一個行程在 10.46.0.1 收門鎖的監視畫面；假臉、鎖定警報時該門提高畫質，
SIP 訊息附即時畫面連結（快照伺服器的 /live/<token>/<SUPI>）。
"""
from __future__ import annotations

import argparse
import http.server
import logging
import os
import re
import secrets
import socket
import socketserver
import threading
import time

from . import cctv as cctv_mod, doordb, guard, sip
from .protocol import ProtocolError, recv_frame, send_frame
from .recognizer import Recognizer, Verdict, load_recognizer

log = logging.getLogger("edge")
UNKNOWN_COOLDOWN_S = 60
STRANGER_COOLDOWN_S = 60
BOOST_KINDS = ("spoof", "lockout", "stranger")   # 這些警報時影像切片提高畫質、訊息附即時畫面（門鎖還在送畫面）


def alert_text(kind: str, where: str, detail: dict, link: str | None = None, live: str | None = None) -> str:
    """警報 → 傳到主人手機的一行文字。"""
    core = detail.get("core", {})
    text = {
        "unknown_device": f"未登記的裝置 {detail.get('ip')} 嘗試使用門禁",
        "stranger": f"{where}：有不認得的人在門口",
        "spoof": f"{where}：偵測到照片或螢幕假冒（冒用 {detail.get('face') or '不認得的臉'}）",
        "lockout": f"{where}：{detail.get('window_s')} 秒內失敗 {detail.get('fails')} 次，已鎖定 {detail.get('lock_s')} 秒",
        "lock_offline": f"{where}：門鎖離線（被拆、斷電或斷網；核網 UE {core.get('cm_state', '不在')}）",
        "lock_app_down": f"{where}：門鎖程式沒有回應（網路仍在線）",
        "lock_silent": f"{where}：門鎖沒有心跳（查不到核網狀態）",
        "lock_online": f"{where}：門鎖恢復連線",
    }.get(kind, f"{where}：{kind}")
    # 網址自己一行：iOS 版 Linphone 不會把接在「：」後面的網址變成連結
    return f"【門禁】{text}" + (f"\n快照\n{link}" if link else "") + (f"\n即時影像\n{live}" if live else "")


class _SnapHandler(http.server.BaseHTTPRequestHandler):
    """只給檔名取快照，不列目錄；檔名帶隨機字串，猜不到。"""

    def do_GET(self):
        m = re.fullmatch(r"/live/([\w-]+)/(imsi-\d+)", self.path)
        if m:
            return self._live(*m.groups())
        name = self.path.lstrip("/")
        path = doordb.SNAPS / name
        if not re.fullmatch(r"[\w.-]+\.jpg", name) or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _live(self, token: str, supi: str) -> None:
        cctv, want = getattr(self.server, "cctv", None), getattr(self.server, "live_token", None)
        if cctv is None or not want or not secrets.compare_digest(token, want):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            cctv_mod.stream_mjpeg(cctv, supi, self.wfile)
        except (BrokenPipeError, ConnectionResetError):
            pass   # 屋主關掉畫面

    def log_message(self, fmt, *args):
        log.info("快照 %s %s", self.client_address[0], fmt % args)


def lan_ip() -> str:
    """預設路由那張網卡的 IP（UDP connect 不會真的送封包）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        sock = self.request
        sock.setsockopt(6, 1, 1)  # TCP_NODELAY：回應很小，不要等 Nagle
        peer = "%s:%d" % self.client_address[:2]
        ip = self.client_address[0]
        db = self.server.db
        supi = None
        if db is not None:
            try:
                lock = doordb.lock_by_ip(db, ip)
                supi = lock["_id"] if lock else None
            except Exception as e:  # 查不到就當未登記：寧可不開門
                log.warning("查詢門鎖失敗：%s", e)
            if supi is None:
                log.warning("拒絕 %s：不是登記的門鎖", peer)
                # 同一個 IP 一直重連會灌爆屋主手機：每個 IP 每 UNKNOWN_COOLDOWN_S 秒只通知一次
                if self.server.first_in(("unknown_device", ip), UNKNOWN_COOLDOWN_S):
                    self.server.alert("unknown_device", None, {"ip": ip})
        log.info("連線 %s%s", peer, f"（{supi}）" if supi else "")
        rejected = db is not None and supi is None
        live = self.server.live
        gate = None
        if live is not None:
            from .liveness import Gate  # liveness 需要 cv2，沒開 --liveness 就不載入
            gate = Gate(real_at=self.server.live_at[0], spoof_at=self.server.live_at[1])
        spoof_alerted = False
        key = supi or ip   # 鎖定以門為單位：同一個 SUPI 重連也共用失敗次數
        cfg = self._settings(db)   # 改設定後下次連線生效
        attempts = guard.Attempts(clock=self.server.clock, near_margin=cfg["near_margin"],
                                  resident_ratio=cfg["resident_ratio"])
        last_face = None   # 最後一張有臉的 (判定, 畫面)：嘗試在臉離開後才結算，快照要用有臉的那張
        last = None
        try:
            while True:
                meta, jpeg = recv_frame(sock)
                if rejected:
                    send_frame(sock, {"seq": meta.get("seq"), "server_ms": 0,
                                      "verdict": Verdict(False, detail={"error": "未登記的門鎖"}).to_dict()})
                    continue
                if supi is not None:
                    was = self.server.heartbeat.seen(supi)
                    if was:
                        self.server.lock_back(supi, was)
                left, freed = self.server.lockout.check(key)
                if freed:
                    log.info("解除鎖定 %s", key)
                    self._set_state(db, supi, "normal")
                if left > 0:
                    send_frame(sock, {"seq": meta.get("seq"), "server_ms": 0, "verdict": Verdict(
                        False, detail={"error": "門鎖已鎖定", "locked_s": round(left)}).to_dict()})
                    continue
                t0 = time.perf_counter()
                state = None
                # 辨識器若非 thread-safe，多個門鎖同時連線時要序列化
                with self.server.lock:
                    verdict = self.server.recognizer.recognize(jpeg)
                    # shortcut: 活體偵測自己再解碼、再找一次臉（約多幾 ms）；要省就改用辨識器的人臉框
                    res = live.check_jpeg(jpeg) if live is not None else None
                if gate is not None:
                    state = gate.feed(res[0] if res else None)
                    verdict.detail.update(live=state, live_avg=round(gate.avg, 2))
                    if state != "REAL":
                        verdict.unlock = False
                    if res is None:
                        spoof_alerted = False
                server_ms = (time.perf_counter() - t0) * 1000
                send_frame(sock, {"seq": meta.get("seq"), "server_ms": round(server_ms, 3),
                                  "verdict": verdict.to_dict()})
                # 回覆之後才寫資料庫與快照，不算進判定延遲
                if guard.has_face(verdict):
                    last_face = (verdict, jpeg)
                events = attempts.feed(verdict)
                if "fail" in events:
                    self._failed(db, supi, peer, key, *last_face)
                if "stranger" in events and self.server.first_in(("stranger", key), STRANGER_COOLDOWN_S):
                    self._stranger(supi, peer, *last_face)
                if state == "SPOOF" and not spoof_alerted:
                    spoof_alerted = True
                    self._spoof(supi, peer, verdict, gate.avg, jpeg)
                # 每幀都記會灌爆，只在結果改變時記
                if db is not None and (verdict.face, verdict.unlock) != last:
                    last = (verdict.face, verdict.unlock)
                    try:
                        doordb.log_access(db, ip, verdict)
                    except Exception as e:  # 資料庫掛掉不能讓門鎖斷線
                        log.warning("寫入存取紀錄失敗：%s", e)
        except ConnectionError:
            log.info("斷線 %s", peer)
        except ProtocolError as e:
            log.warning("協定錯誤 %s：%s", peer, e)

    @staticmethod
    def _settings(db) -> dict:
        if db is not None:
            try:
                return doordb.security_settings(db)
            except Exception as e:  # 讀不到就用預設門檻，鎖定照樣運作
                log.warning("讀取保全門檻失敗：%s", e)
        return dict(guard.DEFAULTS)

    def _stranger(self, supi, peer, verdict, jpeg) -> None:
        d = verdict.detail
        log.info("陌生人 %s（最近距離 %s，門檻 %s）", peer, d.get("distance"), d.get("threshold"))
        detail = {"distance": d.get("distance"), "ip": peer}
        try:
            detail["snapshot"] = doordb.save_snapshot(jpeg, "stranger")
        except Exception as e:
            log.warning("存快照失敗：%s", e)
        self.server.alert("stranger", supi, detail)

    def _failed(self, db, supi, peer, key, verdict, jpeg) -> None:
        cfg = self._settings(db)
        n = self.server.lockout.fail(key, cfg["fail_count"], cfg["fail_window_s"], cfg["lock_s"])
        log.info("失敗一次 %s：%s", peer, "相似的陌生臉" if guard.is_stranger(verdict) else "住戶的照片或螢幕")
        if not n:
            return
        log.warning("鎖定 %s：%d 秒內失敗 %d 次，鎖 %d 秒", key, cfg["fail_window_s"], n, cfg["lock_s"])
        self._set_state(db, supi, "locked", lock_s=cfg["lock_s"])
        detail = {"fails": n, "window_s": cfg["fail_window_s"], "lock_s": cfg["lock_s"], "ip": peer}
        try:
            detail["snapshot"] = doordb.save_snapshot(jpeg, "lockout")
        except Exception as e:  # 快照存不了，警報照發
            log.warning("存快照失敗：%s", e)
        self.server.alert("lockout", supi, detail)

    @staticmethod
    def _set_state(db, supi, state, lock_s=None) -> None:
        if db is None or supi is None:
            return
        import datetime as dt

        until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=lock_s) if lock_s else None
        try:
            doordb.set_lock_state(db, supi, state, until)
        except Exception as e:
            log.warning("更新門鎖狀態失敗：%s", e)

    def _spoof(self, supi, peer, verdict, avg, jpeg) -> None:
        log.warning("偵測到假臉 %s：%s（活體平均 %+.2f）", peer, verdict.face or "不認得的臉", avg)
        detail = {"face": verdict.face, "live_avg": round(avg, 2), "ip": peer}
        try:
            detail["snapshot"] = doordb.save_snapshot(jpeg, "spoof")
        except Exception as e:
            log.warning("存快照失敗：%s", e)
        self.server.alert("spoof", supi, detail)


class EdgeServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr: tuple[str, int], recognizer: Recognizer, db=None, live=None):
        super().__init__(addr, _Handler)
        self.recognizer = recognizer
        self.db = db
        self.live = live  # liveness.Liveness 或 None
        self.live_at = (2.0, -2.0)   # 8 幀平均：≥ 前者開門、≤ 後者判假臉（--live-real / --live-spoof）
        self.lockout = guard.Lockout()
        self.heartbeat = guard.Heartbeat()
        self.amf_lookup = guard.amf_ue   # 測試時換成假的
        self.notifier = None             # sip.Notifier；None = 不送手機
        self.snap_base = None            # 例如 http://172.20.10.5:8080，警示訊息附快照連結用
        self.cctv = None                 # cctv.Cctv；None = 沒開影像切片服務
        self.live_token = None           # 即時畫面網址裡的隨機字串
        self.lock = threading.Lock()
        self.clock = time.monotonic      # 測試時換成假時鐘
        self._last_alert: dict = {}
        self._alert_mu = threading.Lock()

    def first_in(self, key, secs: float) -> bool:
        """同一個 key 在 secs 秒內只回傳一次 True（警報冷卻）。"""
        with self._alert_mu:
            now = self.clock()
            last = self._last_alert.get(key)
            if last is not None and now - last < secs:
                return False
            self._last_alert[key] = now
            return True

    def check_heartbeats(self) -> None:
        """沒心跳的門 → 問 AMF → 記警報。監看執行緒每 2 秒呼叫一次。"""
        try:
            after = doordb.security_settings(self.db)["heartbeat_s"]
        except Exception as e:
            log.warning("讀取保全門檻失敗：%s", e)
            after = guard.DEFAULTS["heartbeat_s"]
        for supi, silent in self.heartbeat.stale(after):
            try:
                ue = self.amf_lookup(supi)
                kind = guard.classify(ue)
                core = {"cm_state": ue.get("cm_state"), "mm_state": ue.get("mm_state")} if ue else {"ue": None}
            except Exception as e:  # AMF 問不到：只知道沒心跳
                kind, core = "lock_silent", {"error": str(e)}
            self.heartbeat.mark(supi, kind)
            log.warning("%s：%s 已 %.0f 秒沒有心跳，核網狀態 %s", kind, supi, silent, core)
            _Handler._set_state(self.db, supi, "offline" if kind == "lock_offline" else "app_down")
            self.alert(kind, supi, {"silent_s": round(silent, 1), "core": core})

    def lock_back(self, supi: str, was: str) -> None:
        log.info("門鎖恢復 %s（之前：%s）", supi, was)
        locked = self.lockout.check(supi)[0] > 0
        _Handler._set_state(self.db, supi, "locked" if locked else "normal")
        self.alert("lock_online", supi, {"was": was})

    def alert(self, kind: str, supi: str | None, detail: dict) -> None:
        """記進 alerts，並在背景用 SIP 通知主人（手機沒開或 Kamailio 掛了都不能拖住門鎖）。"""
        if self.cctv is not None and supi and kind in BOOST_KINDS:
            self.cctv.boost(supi)
        if self.db is not None:
            try:
                doordb.raise_alert(self.db, kind, supi, detail)
            except Exception as e:
                log.warning("寫入警報失敗：%s", e)
        if self.notifier is not None:
            threading.Thread(target=self._notify, args=(kind, supi, detail), daemon=True).start()

    def _notify(self, kind: str, supi: str | None, detail: dict) -> None:
        where = supi or detail.get("ip", "?")
        try:
            lock = self.db.locks.find_one({"_id": supi}) if self.db is not None and supi else None
            where = (lock or {}).get("location") or where
        except Exception:
            pass
        snap = detail.get("snapshot")
        link = f"{self.snap_base}/{os.path.basename(snap)}" if snap and self.snap_base else None
        live = (f"{self.snap_base}/live/{self.live_token}/{supi}"
                if self.cctv is not None and self.snap_base and supi and kind in BOOST_KINDS else None)
        text = alert_text(kind, where, detail, link, live)
        try:
            code = self.notifier.send(text)
            (log.info if code in (200, 202) else log.warning)("SIP 通知 %s → %s：%s", kind, code, text)
        except Exception as e:
            log.warning("SIP 通知失敗（%s）：%s", e, text)


def _watch(srv: EdgeServer, every_s: float = 2.0) -> None:
    while True:
        time.sleep(every_s)
        try:
            srv.check_heartbeats()
        except Exception as e:  # 監看執行緒不能死
            log.warning("心跳檢查失敗：%s", e)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5600)
    ap.add_argument("--recognizer", default="stub", help='"stub"、"stub:<ms>" 或 "模組:工廠函式"')
    ap.add_argument("--db", action="store_true", help="把存取紀錄寫進門禁資料庫（DOOR_DB 指定位址）")
    ap.add_argument("--liveness", action="store_true", help="活體偵測：照片、螢幕不開門並記警報（需要 models/）")
    ap.add_argument("--live-real", type=float, default=2.0, help="活體 8 幀平均 ≥ 此值才開門。固定 2.0（12/16 決定）；換鏡頭型號時重新校準，展示現場不調")
    ap.add_argument("--live-spoof", type=float, default=-2.0, help="活體 8 幀平均 ≤ 此值判假臉並警報；demo 前校準（tools/calibrate.py）在 -2～-4 之間調")
    ap.add_argument("--sip-env", default="~/door_sip.env", help="SIP 警示設定（core/07_sip.sh 產生）；檔案不在就不送")
    ap.add_argument("--snap-port", type=int, default=0, help="在區網 IP 上提供快照（例如 8080），警示訊息附連結；0 = 不提供")
    ap.add_argument("--cctv-port", type=int, default=0, help="影像切片的監視串流（例如 5700）；0 = 不提供")
    ap.add_argument("--cctv-bind", default="10.46.0.1", help="影像串流只聽影像切片的閘道位址")
    ap.add_argument("--snap-host", help="手機連得到的核網主機 IP（Multipass VM 要填 eth1 的橋接 IP；預設取預設路由那張卡）")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    live = None
    if args.liveness:
        from .liveness import Liveness
        live = Liveness()
    with EdgeServer((args.bind, args.port), load_recognizer(args.recognizer),
                    doordb.connect() if args.db else None, live) as srv:
        log.info("邊緣辨識服務啟動於 %s:%d，recognizer=%s%s", args.bind, args.port, args.recognizer,
                 f"，活體偵測（開門 ≥ {args.live_real:+.1f}、假臉 ≤ {args.live_spoof:+.1f}）" if live else "")
        if srv.db is not None:   # 斷線判定要 SUPI，只有 --db 時才有
            threading.Thread(target=_watch, args=(srv,), daemon=True).start()
        srv.live_at = (args.live_real, args.live_spoof)
        srv.notifier = sip.Notifier.from_env(args.sip_env)
        log.info("SIP 警示：%s", f"送給 {srv.notifier.to}@{srv.notifier.server[0]}" if srv.notifier else "未設定")
        if args.cctv_port:
            srv.cctv = cctv_mod.Cctv()
            cs = cctv_mod.CctvServer((args.cctv_bind, args.cctv_port), srv.cctv)
            threading.Thread(target=cs.serve_forever, daemon=True).start()
            log.info("影像切片串流：%s:%d", args.cctv_bind, args.cctv_port)
        if args.snap_port:
            host = args.snap_host or lan_ip()   # 只聽區網那張網卡：UE 那側（ogstun）拿不到快照
            snaps = http.server.ThreadingHTTPServer((host, args.snap_port), _SnapHandler)
            snaps.daemon_threads = True          # 即時畫面是長連線，不能卡住結束
            snaps.cctv = srv.cctv
            snaps.live_token = srv.live_token = secrets.token_urlsafe(9)
            threading.Thread(target=snaps.serve_forever, daemon=True).start()
            srv.snap_base = f"http://{host}:{args.snap_port}"
            log.info("快照連結：%s/<檔名>", srv.snap_base)
            if srv.cctv is not None:
                log.info("即時影像：%s/live/%s/<SUPI>", srv.snap_base, srv.live_token)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
