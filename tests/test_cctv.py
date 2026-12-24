"""影像切片串流：SMF 查 SUPI、警報時提高畫質、門鎖端送畫面、屋主即時畫面的權杖。不需要核網與攝影機。"""
import http.server
import json
import socket
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from doorlink import cctv  # noqa: E402
from doorlink.door_client import connect  # noqa: E402
from doorlink.edge_server import EdgeServer, _SnapHandler, alert_text  # noqa: E402
from doorlink.recognizer import StubRecognizer  # noqa: E402

SUPI = "imsi-999700000000001"


def _serve(handler_cls, **attrs):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    srv.daemon_threads = True
    for k, v in attrs.items():
        setattr(srv, k, v)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


class SmfLookupTest(unittest.TestCase):
    def test_active_session_wins_over_stale(self):
        body = json.dumps({"items": [
            {"supi": "imsi-old", "pdu": [{"dnn": "cctv", "ipv4": "10.46.0.9", "pdu_state": "inactive"}]},
            {"supi": SUPI, "pdu": [{"dnn": "door", "ipv4": "10.45.0.200", "pdu_state": "active"},
                                   {"dnn": "cctv", "ipv4": "10.46.0.9", "pdu_state": "active"}]},
        ]}).encode()

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv, url = _serve(H)
        try:
            self.assertEqual(cctv.smf_supi("10.46.0.9", url=url), SUPI)
            self.assertIsNone(cctv.smf_supi("10.45.0.200", url=url))   # 門禁切片的 IP 不算影像
            self.assertIsNone(cctv.smf_supi("10.46.0.77", url=url))
        finally:
            srv.shutdown()


class ModeTest(unittest.TestCase):
    def test_boost_then_back_to_low(self):
        now = [100.0]
        c = cctv.Cctv(clock=lambda: now[0])
        self.assertEqual(c.mode(SUPI), cctv.LOW)
        c.boost(SUPI, 60)
        self.assertEqual(c.mode(SUPI), cctv.HIGH)
        self.assertEqual(c.mode("imsi-other"), cctv.LOW)
        now[0] += 61
        self.assertEqual(c.mode(SUPI), cctv.LOW)

    def test_edge_alert_boosts_only_while_lock_is_sending(self):
        srv = EdgeServer(("127.0.0.1", 0), StubRecognizer())
        srv.cctv = cctv.Cctv()
        try:
            srv.alert("lock_online", SUPI, {})
            self.assertEqual(srv.cctv.mode(SUPI), cctv.LOW)
            srv.alert("spoof", SUPI, {})
            self.assertEqual(srv.cctv.mode(SUPI), cctv.HIGH)
        finally:
            srv.server_close()

    def test_alert_text_has_live_link(self):
        text = alert_text("spoof", "前門", {"face": "me"}, "http://h/s.jpg", "http://h/live/t/" + SUPI)
        self.assertIn("\n即時影像\nhttp://h/live/t/" + SUPI, text)
        self.assertIn("\n快照\nhttp://h/s.jpg\n", text)


class StreamTest(unittest.TestCase):
    def _server(self, lookup):
        c = cctv.Cctv()
        srv = cctv.CctvServer(("127.0.0.1", 0), c, lookup=lookup)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return c, srv.server_address

    def test_feeder_frames_reach_server_and_follow_boost(self):
        c, (host, port) = self._server(lambda ip: SUPI)
        f = cctv.Feeder(host, port, None, connect)
        f.latest = b"not-a-jpeg"          # shrink 原樣送
        f.start()
        got = c.wait(SUPI, 0, timeout=3)
        self.assertEqual(got[1], b"not-a-jpeg")
        n0 = f.sent
        time.sleep(1.0)
        low_rate = f.sent - n0             # LOW：每秒 2 張
        c.boost(SUPI)
        time.sleep(0.6)                    # 讓門鎖收到新模式
        n1 = f.sent
        time.sleep(1.0)
        self.assertLessEqual(low_rate, 3)
        self.assertGreaterEqual(f.sent - n1, 6)   # HIGH：每秒 10 張

    def test_unknown_ip_is_dropped(self):
        c, addr = self._server(lambda ip: None)
        with socket.create_connection(addr, timeout=2) as s:
            self.assertEqual(s.recv(1), b"")   # 伺服器直接關掉
        self.assertEqual(c.frames, {})


class LiveViewTest(unittest.TestCase):
    def test_token_required_and_frames_streamed(self):
        c = cctv.Cctv()
        srv, base = _serve(_SnapHandler, cctv=c, live_token="tok123")
        self.addCleanup(srv.shutdown)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(f"{base}/live/wrong/{SUPI}", timeout=2)
        c.put(SUPI, b"\xff\xd8jpeg1")
        threading.Timer(0.3, c.put, (SUPI, b"\xff\xd8jpeg2")).start()
        with urllib.request.urlopen(f"{base}/live/tok123/{SUPI}", timeout=3) as r:
            self.assertIn("multipart/x-mixed-replace", r.headers["Content-Type"])
            data = b""
            while b"jpeg2" not in data:
                data += r.read1(4096)
        self.assertIn(b"--frame", data)
        self.assertIn(b"jpeg1", data)


if __name__ == "__main__":
    unittest.main()
