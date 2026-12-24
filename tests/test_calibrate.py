import unittest

from tools.calibrate import judge


class JudgeTest(unittest.TestCase):
    """Demo 校準：燈號與報警門檻。開門門檻永遠不動。"""

    def test_good_room_is_green_and_keeps_default_alarm(self):
        rows, light, spoof_at = judge(100, 100, 95, [0.33] * 100, [120] * 100, [110] * 100, [5.0] * 93)
        self.assertEqual((light, spoof_at), ("green", -2.0))
        self.assertTrue(all(ok for _, ok, _ in rows))

    def test_low_scores_relax_alarm_but_not_past_floor(self):
        _, light, spoof_at = judge(100, 100, 90, [0.33] * 100, [120] * 100, [110] * 100, [-1.0] * 50 + [-3.0] * 43)
        self.assertEqual((light, spoof_at), ("red", -3.5))
        _, _, spoof_at = judge(100, 100, 90, [0.33] * 100, [120] * 100, [110] * 100, [-6.0] * 93)
        self.assertEqual(spoof_at, -4.0)

    def test_backlight_and_small_face_flagged(self):
        rows, light, _ = judge(100, 100, 90, [0.1] * 100, [80] * 100, [180] * 100, [3.0] * 93)
        bad = {name for name, ok, _ in rows if not ok}
        self.assertEqual(bad, {"臉的大小", "逆光"})
        self.assertEqual(light, "yellow")

    def test_no_face_at_all_is_red(self):
        _, light, spoof_at = judge(100, 0, 0, [], [], [], [])
        self.assertEqual((light, spoof_at), ("red", -2.0))


if __name__ == "__main__":
    unittest.main()
