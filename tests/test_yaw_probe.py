import unittest

from tools.yaw_probe import nose_offset


def face(rx, lx, nx):
    return [0, 0, 100, 100, rx, 40, lx, 40, nx, 60, 0, 0, 0, 0, 0.9]


class NoseOffsetTest(unittest.TestCase):
    def test_frontal_is_zero(self):
        self.assertAlmostEqual(nose_offset(face(30, 70, 50)), 0.0)

    def test_flat_photo_squashed_stays_zero(self):
        # 平面斜看 = 水平壓扁：三點等比縮，偏移量不變
        self.assertAlmostEqual(nose_offset(face(30 * 0.6, 70 * 0.6, 50 * 0.6)), 0.0)

    def test_turned_head_offsets_nose(self):
        self.assertGreater(abs(nose_offset(face(40, 65, 35))), 0.5)


if __name__ == "__main__":
    unittest.main()
