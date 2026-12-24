"""不需要核網也能跑的測試：協定、邊緣服務、門鎖端兩種模式、統計。"""
import csv
import io
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from doorlink import door_client, protocol  # noqa: E402
from doorlink.edge_server import EdgeServer  # noqa: E402
from doorlink.recognizer import StubRecognizer, Verdict, load_recognizer  # noqa: E402


def client_args(**kw):
    base = dict(mode="edge", host="127.0.0.1", port=0, source_ip=None, iface=None, recognizer="stub",
                source="synthetic:50000", width=0, quality=80, count=20, interval=0.0, label="t",
                csv=None, quiet=True, sim=False, unlock_seconds=8.0, serial=None, relay=None, baud=9600, unlock_bytes="O\\n",
                cctv_host=None, cctv_port=5700, cctv_source_ip=None)
    base.update(kw)
    return SimpleNamespace(**base)


class ProtocolTest(unittest.TestCase):
    def test_roundtrip_large_payload(self):
        a, b = socket.socketpair()
        payload = bytes(range(256)) * 4000  # ~1 MB，一定會被拆成多次 recv
        t = threading.Thread(target=protocol.send_frame, args=(a, {"seq": 7, "名稱": "門"}, payload))
        t.start()
        meta, got = protocol.recv_frame(b)
        t.join()
        self.assertEqual(meta, {"seq": 7, "名稱": "門"})
        self.assertEqual(got, payload)

    def test_bad_magic_rejected(self):
        a, b = socket.socketpair()
        a.sendall(b"XXXX" + bytes(8))
        with self.assertRaises(protocol.ProtocolError):
            protocol.recv_frame(b)

    def test_oversize_rejected(self):
        a, b = socket.socketpair()
        a.sendall(protocol.HEADER.pack(protocol.MAGIC, 2, protocol.MAX_PAYLOAD + 1))
        with self.assertRaises(protocol.ProtocolError):
            protocol.recv_frame(b)

    def test_peer_close_mid_frame(self):
        a, b = socket.socketpair()
        a.sendall(protocol.HEADER.pack(protocol.MAGIC, 2, 100) + b"{}")
        a.close()
        with self.assertRaises(ConnectionError):
            protocol.recv_frame(b)


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.srv = EdgeServer(("127.0.0.1", 0), StubRecognizer(delay_ms=20))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _run(self, **kw):
        path = str(Path(self.tmp.name) / f"{kw.get('label', 't')}.csv")
        with redirect_stderr(io.StringIO()):
            door_client.run(client_args(port=self.port, csv=path, **kw))
        with open(path, newline="") as f:
            return path, list(csv.DictReader(f))

    def test_edge_mode_timing_is_consistent(self):
        _, rows = self._run(mode="edge", label="edge")
        self.assertEqual(len(rows), 20)
        for r in rows:
            self.assertEqual(r["unlock"], "1")
            self.assertEqual(r["bytes"], "50000")
            self.assertGreaterEqual(float(r["infer_ms"]), 20.0)  # stub 至少睡 20 ms
            self.assertGreaterEqual(float(r["net_ms"]), 0.0)
            total = sum(float(r[k]) for k in ("capture_ms", "encode_ms", "net_ms", "infer_ms"))
            self.assertAlmostEqual(float(r["e2e_ms"]), total, places=2)

    def test_source_ip_binding(self):
        # 與綁 uesimtun0 位址同一條程式路徑，這裡用 loopback 位址驗證 bind 有生效
        s = door_client.connect("127.0.0.1", self.port, "127.0.0.1", None)
        self.assertEqual(s.getsockname()[0], "127.0.0.1")
        protocol.send_frame(s, {"seq": 1}, b"x")
        meta, _ = protocol.recv_frame(s)
        self.assertTrue(Verdict.from_dict(meta["verdict"]).unlock)
        s.close()

    def test_local_mode_and_analyze(self):
        p_edge, _ = self._run(mode="edge", label="edge")
        p_local, rows = self._run(mode="local", label="local", recognizer="stub:20")
        self.assertTrue(all(float(r["net_ms"]) == 0.0 for r in rows))
        out = subprocess.run([sys.executable, str(ROOT / "bench" / "analyze.py"), p_edge, p_local, "--warmup", "2"],
                             capture_output=True, text=True, check=True).stdout
        self.assertIn("edge (edge) | 18 |", out)
        self.assertIn("local (local) | 18 |", out)

    def test_two_doors_share_one_edge(self):
        errs = []

        def one():
            try:
                with redirect_stderr(io.StringIO()):
                    door_client.run(client_args(port=self.port, count=10))
            except Exception as e:  # noqa: BLE001
                errs.append(e)

        ts = [threading.Thread(target=one) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])


class _Coll:
    def __init__(self, docs=()):
        self.docs = list(docs)

    def find_one(self, q):
        return next((d for d in self.docs if all(d.get(k) == v for k, v in q.items())), None)

    def insert_one(self, d):
        self.docs.append(d)

    def update_one(self, q, u, upsert=False):
        d = self.find_one(q)
        if d is not None:
            d.update(u["$set"])


class SupiBindingTest(unittest.TestCase):
    """--db 時只有 locks 裡登記過的 IP（= 核網配給門鎖 SUPI 的固定 IP）才做辨識。"""

    def _send(self, locks, conns=(0,)):
        """conns：每次連線時假時鐘的秒數，依序各連一次、各送 3 張。"""
        db = SimpleNamespace(locks=_Coll(locks), alerts=_Coll(), access_log=_Coll())
        srv = EdgeServer(("127.0.0.1", 0), StubRecognizer(), db)
        now = [0.0]
        srv.clock = lambda: now[0]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            verdicts = []
            for t in conns:
                now[0] = t
                s = door_client.connect("127.0.0.1", srv.server_address[1], None, None)
                for seq in range(3):
                    protocol.send_frame(s, {"seq": seq}, b"x")
                    verdicts.append(Verdict.from_dict(protocol.recv_frame(s)[0]["verdict"]))
                s.close()
        finally:
            srv.shutdown()
            srv.server_close()
        return verdicts, db

    def test_registered_lock_is_recognized(self):
        verdicts, db = self._send([{"_id": "imsi-999700000000001", "ip": "127.0.0.1"}])
        self.assertTrue(all(v.unlock for v in verdicts))
        self.assertEqual(db.alerts.docs, [])
        self.assertEqual(db.access_log.docs[0]["lock"], "imsi-999700000000001")

    def test_unknown_device_rejected_and_alerted_once(self):
        verdicts, db = self._send([{"_id": "imsi-999700000000001", "ip": "10.45.0.200"}])
        self.assertFalse(any(v.unlock for v in verdicts))
        self.assertEqual(verdicts[0].detail["error"], "未登記的門鎖")
        self.assertEqual([a["type"] for a in db.alerts.docs], ["unknown_device"])
        self.assertEqual(db.access_log.docs, [])

    def test_unknown_device_alert_cooldown(self):
        # 同一個未登記 IP：0 秒、30 秒重連只通知一次；過了 60 秒再通知一次
        verdicts, db = self._send([], conns=(0, 30, 61))
        self.assertFalse(any(v.unlock for v in verdicts))
        self.assertEqual([a["type"] for a in db.alerts.docs], ["unknown_device"] * 2)


class _FakeLive:
    """依序回傳預先排好的活體分數（None = 畫面裡沒有臉）。"""

    def __init__(self, scores):
        self.scores = list(scores)

    def check_jpeg(self, jpeg):
        s = self.scores.pop(0)
        return None if s is None else (s, (0, 0, 10, 10))


class LivenessGateTest(unittest.TestCase):
    """--liveness：8 幀平均是 REAL 才開門；SPOOF 不開門、存快照、一段假臉只記一次警報。"""

    def _send(self, scores, live_at=None):
        from doorlink import doordb

        db = SimpleNamespace(locks=_Coll([{"_id": "imsi-1", "ip": "127.0.0.1"}]), alerts=_Coll(), access_log=_Coll())
        srv = EdgeServer(("127.0.0.1", 0), StubRecognizer(), db, _FakeLive(scores))
        if live_at:
            srv.live_at = live_at
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            old, doordb.SNAPS = doordb.SNAPS, Path(tmp)
            try:
                s = door_client.connect("127.0.0.1", srv.server_address[1], None, None)
                verdicts = []
                for seq in range(len(scores)):
                    protocol.send_frame(s, {"seq": seq}, b"jpeg")
                    verdicts.append(Verdict.from_dict(protocol.recv_frame(s)[0]["verdict"]))
                s.close()
                srv.shutdown()
                srv.server_close()
                snaps = sorted(p.read_bytes() for p in Path(tmp).iterdir())
            finally:
                doordb.SNAPS = old
        return verdicts, db, snaps

    def test_real_face_unlocks_after_window(self):
        verdicts, db, snaps = self._send([5.0] * 10)
        self.assertEqual([v.unlock for v in verdicts], [False] * 7 + [True] * 3)
        self.assertEqual(verdicts[-1].detail["live"], "REAL")
        self.assertEqual((db.alerts.docs, snaps), ([], []))

    def test_spoof_alerts_once_per_episode(self):
        # 照片 10 幀 → 拿開（沒有臉）→ 再拿照片 8 幀：兩段假臉各記一次
        verdicts, db, snaps = self._send([-9.0] * 10 + [None] + [-9.0] * 8)
        self.assertFalse(any(v.unlock for v in verdicts))
        self.assertEqual([a["type"] for a in db.alerts.docs], ["spoof", "spoof"])
        self.assertEqual(db.alerts.docs[0]["lock"], "imsi-1")
        self.assertEqual(db.alerts.docs[0]["detail"]["face"], "stub")   # 被冒用的住戶
        self.assertEqual(snaps, [b"jpeg", b"jpeg"])

    def test_pi_camera_thresholds(self):
        # Pi USB 鏡頭校正值：-0.5 以上開門；-1 只要求重試，不開門也不警報
        verdicts, db, _ = self._send([0.0] * 8, live_at=(-0.5, -4.0))
        self.assertTrue(verdicts[-1].unlock)
        verdicts, db, _ = self._send([-1.0] * 10, live_at=(-0.5, -4.0))
        self.assertFalse(any(v.unlock for v in verdicts))
        self.assertEqual((verdicts[-1].detail["live"], db.alerts.docs), ("RETRY", []))


class _Scripted:
    """依序回傳排好的判定。"""

    def __init__(self, verdicts):
        self.verdicts = list(verdicts)

    def recognize(self, jpeg):
        return self.verdicts.pop(0)


class LockoutServerTest(unittest.TestCase):
    """門檻從資料庫讀：2 次失敗就鎖；鎖定期間住戶也進不去，並記 lockout 警報。
    算失敗的是相似的陌生臉（距離 < 門檻 + near_margin）；一般陌生人只通知（有冷卻），不鎖門。"""

    def _run(self, face):
        from doorlink import doordb

        nobody = lambda: Verdict(False, detail={"faces": 0})  # noqa: E731
        # 每段後面都要離開 2 秒以上（5 張 × 0.5 秒）：相似陌生臉在這段結束時才結算
        frames = ([face() for _ in range(8)] + [nobody() for _ in range(5)]) * 2
        script = frames + [Verdict(True, face="me", detail={"faces": 1, "role": "master"})]
        db = SimpleNamespace(locks=_Coll([{"_id": "imsi-1", "ip": "127.0.0.1", "state": "normal"}]),
                             alerts=_Coll(), access_log=_Coll(),
                             settings=_Coll([{"_id": "security", "fail_count": 2, "fail_window_s": 60, "lock_s": 60}]))
        srv = EdgeServer(("127.0.0.1", 0), _Scripted(script), db)
        now = [0.0]
        srv.clock = lambda: now[0]   # 每張畫面 0.5 秒：中間 5 張沒臉 = 離開 2 秒以上，算下一段
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as tmp:
            old, doordb.SNAPS = doordb.SNAPS, Path(tmp)
            try:
                s = door_client.connect("127.0.0.1", srv.server_address[1], None, None)
                verdicts = []
                for seq in range(len(script)):
                    now[0] = seq * 0.5
                    protocol.send_frame(s, {"seq": seq}, b"jpeg")
                    verdicts.append(Verdict.from_dict(protocol.recv_frame(s)[0]["verdict"]))
                s.close()
                srv.shutdown()
                srv.server_close()
                time.sleep(0.1)   # 警報在回覆之後才寫
            finally:
                doordb.SNAPS = old
        return verdicts, db

    def test_lookalike_strangers_lock_the_door(self):
        near = lambda: Verdict(False, detail={"faces": 1, "role": "Stranger", "distance": 55.0, "threshold": 50.0})  # noqa: E731
        verdicts, db = self._run(near)
        self.assertEqual(verdicts[-1].detail["error"], "門鎖已鎖定")   # 住戶也被擋
        self.assertFalse(verdicts[-1].unlock)
        self.assertEqual([a["type"] for a in db.alerts.docs], ["stranger", "lockout"])   # 陌生人通知只發一次（冷卻）
        self.assertEqual(db.alerts.docs[-1]["detail"]["fails"], 2)
        self.assertEqual(db.locks.docs[0]["state"], "locked")

    def test_ordinary_strangers_only_notify(self):
        far = lambda: Verdict(False, detail={"faces": 1, "role": "Stranger", "distance": 75.0, "threshold": 50.0})  # noqa: E731
        verdicts, db = self._run(far)
        self.assertTrue(verdicts[-1].unlock)                           # 住戶照樣進得去
        self.assertEqual([a["type"] for a in db.alerts.docs], ["stranger"])
        self.assertIn("snapshot", db.alerts.docs[0]["detail"])
        self.assertEqual(db.locks.docs[0]["state"], "normal")


class HeartbeatServerTest(unittest.TestCase):
    """沒心跳 → 問 AMF → 依 CM 狀態記 lock_offline / lock_app_down；AMF 問不到記 lock_silent；恢復記 lock_online。"""

    def setUp(self):
        from doorlink.guard import Heartbeat

        self.now = 0.0
        self.db = SimpleNamespace(locks=_Coll([{"_id": "imsi-1", "state": "normal"}]), alerts=_Coll(),
                                  settings=_Coll())
        self.srv = EdgeServer(("127.0.0.1", 0), StubRecognizer(), self.db)
        self.srv.heartbeat = Heartbeat(clock=lambda: self.now)

    def tearDown(self):
        self.srv.server_close()

    def _outage(self, amf):
        self.srv.amf_lookup = amf
        self.srv.heartbeat.seen("imsi-1")
        self.now += 5
        self.srv.check_heartbeats()                    # 5 秒：還沒到 10 秒
        self.now += 6
        self.srv.check_heartbeats()
        self.srv.check_heartbeats()                    # 同一段斷線不重複記
        return self.db.alerts.docs[-1]

    def test_power_loss_is_offline(self):
        a = self._outage(lambda supi: {"supi": supi, "cm_state": "idle", "mm_state": "registered"})
        self.assertEqual([x["type"] for x in self.db.alerts.docs], ["lock_offline"])
        self.assertEqual(a["detail"]["core"], {"cm_state": "idle", "mm_state": "registered"})
        self.assertEqual(self.db.locks.docs[0]["state"], "offline")
        self.srv.lock_back("imsi-1", self.srv.heartbeat.seen("imsi-1"))
        self.assertEqual(self.db.alerts.docs[-1]["type"], "lock_online")
        self.assertEqual(self.db.locks.docs[0]["state"], "normal")

    def test_app_crash_with_ue_connected(self):
        self.assertEqual(self._outage(lambda supi: {"cm_state": "connected"})["type"], "lock_app_down")
        self.assertEqual(self.db.locks.docs[0]["state"], "app_down")

    def test_amf_unreachable(self):
        def down(supi):
            raise OSError("connection refused")
        self.assertEqual(self._outage(down)["type"], "lock_silent")


class NotifyTest(unittest.TestCase):
    """警報 → 背景送 SIP：訊息帶門的位置與快照連結；快照伺服器不列目錄、不給路徑穿越。"""

    def test_alert_reaches_notifier_with_location_and_link(self):
        got = threading.Event()

        class FakeNotifier:
            def send(self, text):
                self.text = text
                got.set()
                return 200

        db = SimpleNamespace(locks=_Coll([{"_id": "imsi-1", "location": "前門"}]), alerts=_Coll())
        srv = EdgeServer(("127.0.0.1", 0), StubRecognizer(), db)
        srv.notifier, srv.snap_base = FakeNotifier(), "http://10.0.0.1:8080"
        srv.alert("spoof", "imsi-1", {"face": "me", "snapshot": "/x/door_snaps/20261209-spoof-abc.jpg"})
        self.assertTrue(got.wait(2))
        srv.server_close()
        self.assertEqual(db.alerts.docs[0]["type"], "spoof")
        self.assertIn("前門：偵測到照片或螢幕假冒（冒用 me）", srv.notifier.text)
        self.assertIn("http://10.0.0.1:8080/20261209-spoof-abc.jpg", srv.notifier.text)

    def test_snapshot_server_only_serves_named_jpgs(self):
        import http.server
        import urllib.error
        import urllib.request

        from doorlink import doordb
        from doorlink.edge_server import _SnapHandler

        with tempfile.TemporaryDirectory() as tmp:
            old, doordb.SNAPS = doordb.SNAPS, Path(tmp)
            (Path(tmp) / "a-spoof-xyz.jpg").write_bytes(b"jpeg")
            httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SnapHandler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            try:
                self.assertEqual(urllib.request.urlopen(base + "/a-spoof-xyz.jpg").read(), b"jpeg")
                for bad in ("/", "/..%2Fetc%2Fpasswd", "/nope.jpg"):
                    with self.assertRaises(urllib.error.HTTPError) as cm:
                        urllib.request.urlopen(base + bad)
                    self.assertEqual(cm.exception.code, 404)
            finally:
                httpd.shutdown()
                httpd.server_close()
                doordb.SNAPS = old


class SimLockTest(unittest.TestCase):
    def test_unlock_once_then_auto_lock(self):
        out = io.StringIO()
        from contextlib import redirect_stdout
        with redirect_stdout(out):
            lock = door_client.SimLock(0.2)
            lock.write(b"unlock\n")
            lock.write(b"unlock\n")  # 開著時再開只延長
            lock.timer.join()
            lock.write(b"unlock\n")  # 上鎖後再開要再顯示一次
            lock.close()
        text = out.getvalue()
        self.assertEqual(text.count("[UNLOCKED]"), 2)
        self.assertEqual(text.count("[LOCKED]"), 2)  # 自動上鎖 + 結束時上鎖

    def test_client_sim_flag(self):
        out = io.StringIO()
        from contextlib import redirect_stdout
        with redirect_stdout(out):
            door_client.run(client_args(mode="local", recognizer="stub:100", sim=True, count=5))
        self.assertEqual(out.getvalue().count("[UNLOCKED]"), 1)


class LoaderTest(unittest.TestCase):
    def test_specs(self):
        self.assertEqual(load_recognizer("stub:35").delay_ms, 35.0)
        with self.assertRaises(ValueError):
            load_recognizer("no_colon")


if __name__ == "__main__":
    unittest.main()
