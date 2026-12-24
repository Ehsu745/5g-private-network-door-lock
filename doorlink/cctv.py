"""影像切片（切片 B，DNN cctv）的監視串流：門鎖持續送低畫質畫面，有警報時提高畫質，屋主在區網看即時畫面。

門鎖端 door_client --cctv-host 10.46.0.1 --cctv-source-ip <10.46.x>：每送一張，伺服器回下一張要的寬度與每秒張數。
平時 LOW（320 寬、每秒 2 張）；邊緣服務發出警報時，該門提高到 HIGH（640 寬、每秒 10 張）BOOST_S 秒。

門鎖身分和門禁切片一樣由核網保證：來源 IP 向 SMF 的 /pdu-info 查是哪個 SUPI 的 cctv session，查不到就斷線。
屋主看畫面：快照伺服器（區網 IP）上的 /live/<token>/<SUPI>，MJPEG，iPhone Safari 直接開；token 每次啟動隨機產生。
"""
from __future__ import annotations

import json
import logging
import os
import socketserver
import threading
import time
import urllib.request

from .protocol import ProtocolError, recv_frame, send_frame

log = logging.getLogger("cctv")

LOW = {"width": 320, "fps": 2}
HIGH = {"width": 640, "fps": 10}
BOOST_S = 60
SMF_PDU_INFO = os.environ.get("SMF_PDU_INFO", "http://127.0.0.4:9090/pdu-info")


def smf_supi(ip: str, dnn: str = "cctv", url: str = SMF_PDU_INFO, timeout: float = 2.0) -> str | None:
    """向 SMF 查這個 IP 是哪個 SUPI 的 PDU session。SMF 會留著閒置的舊 session，同一個 IP 時以 active 的為準。"""
    # shortcut: 只讀第一頁（SMF 預設每頁 100 個 UE），門鎖超過 100 個要加 ?page=
    with urllib.request.urlopen(url, timeout=timeout) as r:
        items = json.load(r).get("items", [])
    hits = [(p.get("pdu_state") == "active", u["supi"]) for u in items for p in u.get("pdu", [])
            if p.get("dnn") == dnn and p.get("ipv4") == ip]
    return max(hits)[1] if hits else None


class Cctv:
    """各門最新的一張畫面與畫質模式。門禁服務（警報）、串流接收、屋主檢視三邊共用。"""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.cond = threading.Condition()
        self.frames: dict[str, tuple[int, bytes]] = {}   # supi → (序號, jpeg)
        self.boost_until: dict[str, float] = {}

    def boost(self, supi: str, seconds: float = BOOST_S) -> None:
        with self.cond:
            self.boost_until[supi] = self.clock() + seconds

    def mode(self, supi: str) -> dict:
        return HIGH if self.boost_until.get(supi, 0) > self.clock() else LOW

    def put(self, supi: str, jpeg: bytes) -> None:
        with self.cond:
            n = self.frames.get(supi, (0, b""))[0] + 1
            self.frames[supi] = (n, jpeg)
            self.cond.notify_all()

    def wait(self, supi: str, after: int, timeout: float = 5.0) -> tuple[int, bytes] | None:
        """等序號比 after 新的畫面；timeout 內沒有就回傳 None（門鎖沒在送）。"""
        with self.cond:
            ok = self.cond.wait_for(lambda: self.frames.get(supi, (0, b""))[0] > after, timeout)
            return self.frames[supi] if ok else None


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        ip, port = self.client_address[:2]
        try:
            supi = self.server.lookup(ip)
        except Exception as e:   # 查不到 SMF 就當未登記：寧可不收
            log.warning("查詢 SMF 失敗：%s", e)
            supi = None
        if supi is None:
            log.warning("拒絕影像 %s:%d：核網裡沒有這個 cctv session", ip, port)
            return
        log.info("影像連線 %s:%d（%s）", ip, port, supi)
        cctv = self.server.cctv
        try:
            while True:
                meta, jpeg = recv_frame(self.request)
                if jpeg:
                    cctv.put(supi, jpeg)
                send_frame(self.request, {"seq": meta.get("seq"), **cctv.mode(supi)})
        except ConnectionError:
            log.info("影像斷線 %s:%d", ip, port)
        except ProtocolError as e:
            log.warning("影像協定錯誤 %s:%d：%s", ip, port, e)


class CctvServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr: tuple[str, int], cctv: Cctv, lookup=smf_supi):
        super().__init__(addr, _Handler)
        self.cctv = cctv
        self.lookup = lookup   # 測試時換成假的


def stream_mjpeg(cctv: Cctv, supi: str, wfile, idle_s: float = 10.0) -> None:
    """把這扇門的畫面以 multipart/x-mixed-replace 寫給瀏覽器（呼叫端先送好 HTTP 標頭）。門鎖 idle_s 秒沒送就結束。"""
    seq = 0
    while True:
        got = cctv.wait(supi, seq, idle_s)
        if got is None:
            return
        seq, jpeg = got
        wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg) + jpeg + b"\r\n")
        wfile.flush()


class Feeder(threading.Thread):
    """門鎖端：把主迴圈最新的一張畫面依伺服器要求的畫質送到影像切片；斷線就每 2 秒重連。"""

    def __init__(self, host: str, port: int, source_ip: str | None, connect):
        super().__init__(daemon=True)
        self.addr = (host, port, source_ip)
        self.connect = connect
        self.latest: bytes | None = None
        self.sent = 0

    def run(self) -> None:
        mode = LOW
        while True:
            try:
                sock = self.connect(*self.addr, None)
                try:
                    while True:
                        jpeg = self.latest
                        if jpeg is not None:
                            send_frame(sock, {"seq": self.sent}, shrink(jpeg, mode["width"]))
                            meta, _ = recv_frame(sock)
                            mode = {"width": int(meta.get("width", LOW["width"])), "fps": float(meta.get("fps", LOW["fps"]))}
                            self.sent += 1
                        time.sleep(1 / max(mode["fps"], 0.5))
                finally:
                    sock.close()
            except (OSError, ConnectionError, ProtocolError) as e:
                log.warning("影像切片斷線（%s），2 秒後重連", e)
                time.sleep(2)


def shrink(jpeg: bytes, width: int, quality: int = 70) -> bytes:
    """縮到 width 寬再編碼；本來就夠小、或不是合法 JPEG（synthetic 來源）就原樣送。"""
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None or img.shape[1] <= width:
        return jpeg
    img = cv2.resize(img, (width, round(img.shape[0] * width / img.shape[1])), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()
