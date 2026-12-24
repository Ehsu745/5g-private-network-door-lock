"""連續失敗鎖定的計數規則（不需要 cv2 / MongoDB）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from doorlink.guard import Attempts, Heartbeat, Lockout, classify  # noqa: E402
from doorlink.recognizer import Verdict  # noqa: E402

# 距離 = (1 − cos) × 100，門檻 50、near_margin 10：< 60 算「長相相似」
STRANGER = Verdict(False, detail={"faces": 1, "role": "Stranger", "distance": 55.0, "threshold": 50.0})  # 相似
FAR = Verdict(False, detail={"faces": 1, "role": "Stranger", "distance": 75.0, "threshold": 50.0})       # 一般路人
SPOOF = Verdict(False, face="me", detail={"faces": 1, "role": "master", "live": "SPOOF"})
RETRY = Verdict(False, face="me", detail={"faces": 1, "role": "master", "live": "RETRY"})
GUEST = Verdict(False, face="amy", detail={"faces": 1, "role": "guest"})
MASTER = Verdict(True, face="me", detail={"faces": 1, "role": "master"})
NOBODY = Verdict(False, detail={"faces": 0})


def feed_all(frames, fps=10, flush=True, **kw):
    """依序餵畫面，假時鐘每張前進 1/fps 秒，回傳所有事件。flush：最後補一段「離開 2.5 秒」，讓最後一段結算。"""
    now = [0.0]
    a = Attempts(clock=lambda: now[0], **kw)
    out = []
    for v in list(frames) + ([NOBODY] * int(2.5 * fps) if flush else []):
        out += a.feed(v)
        now[0] += 1 / fps
    return out


def run(frames, fps=10, **kw):
    """記了幾次失敗。"""
    return feed_all(frames, fps, **kw).count("fail")


def attempts(v, n=5):
    """同一張臉來 n 次：每次 8 張，中間離開 2.5 秒。"""
    return ([v] * 8 + [NOBODY] * 25) * n


class AttemptsTest(unittest.TestCase):
    def test_one_failure_per_attempt(self):
        self.assertEqual(run([STRANGER] * 7), 0)                 # 還沒湊滿一個窗
        self.assertEqual(run([STRANGER] * 30), 1)                # 一直站著也只算一次
        self.assertEqual(run([STRANGER] * 8 + [NOBODY] * 25 + [STRANGER] * 8), 2)  # 走開 2.5 秒再回來：兩次

    def test_brief_detection_gap_does_not_split_attempt(self):
        self.assertEqual(run([STRANGER] * 8 + [NOBODY] * 2 + [STRANGER] * 8), 1)

    def test_leave_is_seconds_not_frames(self):
        gap = lambda n, fps: run([SPOOF] * 8 + [NOBODY] * n + [SPOOF] * 8, fps=fps)
        self.assertEqual(gap(15, 10), 1)   # 1.5 秒 < 2 秒：低頭轉頭還是同一段
        self.assertEqual(gap(21, 10), 2)   # 2.1 秒：新的一段
        self.assertEqual(gap(30, 20), 1)   # 幀率變快：30 張只有 1.5 秒，仍是同一段（以前 5 張就切）
        self.assertEqual(gap(5, 2), 2)     # 幀率變慢：5 張已 2.5 秒，是新的一段

    def test_guest_and_resident_never_fail(self):
        self.assertEqual(run([GUEST] * 30), 0)
        self.assertEqual(run([STRANGER] * 3 + [MASTER] + [STRANGER] * 20), 0)   # 這段已經開門

    def test_spoof_counts(self):
        self.assertEqual(run([SPOOF] * 8), 1)

    def test_far_stranger_five_times_only_notifies(self):
        self.assertEqual(feed_all(attempts(FAR)), ["stranger"] * 5)   # 每次都回報，不算失敗

    def test_near_stranger_five_times_fails(self):
        self.assertEqual(run(attempts(STRANGER)), 5)
        self.assertEqual(run(attempts(STRANGER), near_margin=4), 0)   # margin 調小：55 ≥ 50 + 4，不算

    def test_resident_spoof_five_times_fails(self):
        self.assertEqual(run(attempts(SPOOF)), 5)

    def test_resident_retry_never_fails(self):
        self.assertEqual(feed_all(attempts(RETRY)), [])

    def test_mostly_recognized_resident_is_exempt(self):
        # 逆光的住戶：73% 認得（活體 RETRY，沒開門）+ 27% 沒認出（距離在門檻附近）→ 不算失敗、不通知
        backlit = ([RETRY] * 8 + [STRANGER] * 3) * 6 + [NOBODY] * 25   # 8/11 = 73%
        self.assertEqual(feed_all(backlit * 5), [])

    def test_lookalike_flashing_resident_still_fails(self):
        # 長相相似的人在門檻附近跳動：90% 相似陌生臉，偶爾閃出 10% 住戶畫面 → 照樣算失敗
        lookalike = ([RETRY] + [STRANGER] * 9) * 3 + [NOBODY] * 25      # 1/10 = 10%
        self.assertEqual(run(lookalike * 5), 5)

    def test_resident_ratio_is_configurable(self):
        backlit = ([RETRY] * 8 + [STRANGER] * 3) * 6                    # 73%
        self.assertEqual(run(backlit, resident_ratio=0.8), 1)            # 要求 80% 才豁免：算失敗

    def test_backlit_resident_walking_in_is_not_failure(self):
        # 從遠處逆光走近：前 8 張沒認出（相似陌生臉），之後 30 張都認得 → 整段住戶比例 79%，不算失敗
        self.assertEqual(feed_all([STRANGER] * 8 + [RETRY] * 30), [])

    def test_lookalike_standing_still_is_counted_every_attempt(self):
        # 相似陌生人站著不走 60 秒：每 10 秒切一段、每段都算失敗 → ≥ 5 次，鎖定
        now = [0.0]
        a = Attempts(clock=lambda: now[0])
        lo = Lockout(clock=lambda: now[0])
        fails = 0
        for _ in range(600):                      # 10 fps × 60 秒
            if "fail" in a.feed(STRANGER):
                fails += 1
                lo.fail("imsi-1", fail_count=5, fail_window_s=60, lock_s=300)
            now[0] += 0.1
        self.assertGreaterEqual(fails, 5)
        self.assertGreater(lo.check("imsi-1")[0], 0)

    def test_photo_held_still_keeps_failing(self):
        self.assertEqual(run([SPOOF] * 300), 3)   # 照片拿著不動 30 秒：每 10 秒一段，各記一次

    def test_spoof_is_immediate_not_at_end(self):
        self.assertEqual(feed_all([SPOOF] * 8, flush=False), ["fail"])   # 不等這段結束

    def test_resident_spoof_counts_even_when_mostly_resident(self):
        self.assertEqual(run([SPOOF] * 8), 1)
        self.assertEqual(run(([SPOOF] + [STRANGER]) * 8), 1)              # 住戶臉＋假臉不受比例豁免

    def test_new_attempt_after_leaving_starts_fresh(self):
        self.assertEqual(run([RETRY] * 30 + [NOBODY] * 25 + [STRANGER] * 8), 1)   # 住戶走了，真的陌生人來

    def test_stranger_without_distance_is_not_failure(self):
        bare = Verdict(False, detail={"faces": 1, "role": "Stranger"})   # stub 辨識器沒給距離
        self.assertEqual(feed_all([bare] * 8), ["stranger"])


class LockoutTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.lo = Lockout(clock=lambda: self.now)

    def fail(self):
        return self.lo.fail("imsi-1", fail_count=3, fail_window_s=60, lock_s=300)

    def test_locks_after_n_in_window_and_expires_once(self):
        self.assertEqual([self.fail(), self.fail()], [0, 0])
        self.now = 59
        self.assertEqual(self.fail(), 3)
        self.assertEqual(self.lo.check("imsi-1"), (300.0, False))
        self.assertEqual(self.lo.check("imsi-2"), (0.0, False))   # 別扇門不受影響
        self.now = 359
        self.assertEqual(self.lo.check("imsi-1"), (0.0, True))   # 剛解除只回報一次
        self.assertEqual(self.lo.check("imsi-1"), (0.0, False))

    def test_old_failures_slide_out(self):
        self.fail()
        self.now = 61
        self.fail()
        self.now = 62
        self.assertEqual(self.fail(), 0)                           # 第一次已超過 60 秒


class HeartbeatTest(unittest.TestCase):
    def test_stale_reported_once_and_recovery_returns_kind(self):
        now = [0.0]
        hb = Heartbeat(clock=lambda: now[0])
        hb.seen("imsi-1")
        hb.seen("imsi-2")
        now[0] = 5
        hb.seen("imsi-2")
        now[0] = 11
        self.assertEqual(hb.stale(10), [("imsi-1", 11)])
        hb.mark("imsi-1", "lock_offline")
        self.assertEqual(hb.stale(10), [])                     # 同一段斷線只報一次
        self.assertEqual(hb.seen("imsi-1"), "lock_offline")     # 恢復
        self.assertIsNone(hb.seen("imsi-1"))

    def test_classify_by_amf_state(self):
        self.assertEqual(classify({"cm_state": "connected", "mm_state": "registered"}), "lock_app_down")
        self.assertEqual(classify({"cm_state": "idle", "mm_state": "registered"}), "lock_offline")  # 斷電
        self.assertEqual(classify(None), "lock_offline")       # AMF 沒有這個 UE


if __name__ == "__main__":
    unittest.main()
