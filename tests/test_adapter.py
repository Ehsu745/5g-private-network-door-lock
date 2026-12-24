"""app_adapter 的開鎖規則（用假的人臉辨識器，不需要 smart-door-lock 與模型）。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import cv2
    import numpy as np
except ImportError:  # 沒裝 opencv 的環境跳過
    cv2 = None

from doorlink.recognizer import Verdict  # noqa: E402


def face(person="jenny", kind="master", known=True, distance=30.0):
    return SimpleNamespace(person=person, kind=kind, known=known, distance=distance,
                           is_master=known and kind == "master")


class FakeFace:
    def __init__(self, results):
        self.results = results

    def identify(self, gray):
        assert gray.ndim == 2, "smartlock 的 identify 吃灰階圖"
        return self.results


@unittest.skipIf(cv2 is None, "需要 opencv-python")
class AdapterRuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ok, buf = cv2.imencode(".jpg", np.zeros((48, 64, 3), np.uint8))
        cls.jpeg = buf.tobytes()

    def run_case(self, faces) -> Verdict:
        from doorlink.app_adapter import DoorLockRecognizer

        return DoorLockRecognizer(FakeFace(faces)).recognize(self.jpeg)

    def test_master_unlocks(self):
        v = self.run_case([face()])
        self.assertTrue(v.unlock)
        self.assertEqual((v.face, v.gesture), ("jenny", None))
        self.assertIn("face_ms", v.detail)

    def test_guest_never_unlocks(self):
        v = self.run_case([face("eric", "guest")])
        self.assertFalse(v.unlock)
        self.assertEqual(v.face, "eric")

    def test_stranger_multi_face_and_empty(self):
        v = self.run_case([face(known=False)])
        self.assertFalse(v.unlock)
        self.assertIsNone(v.face)
        self.assertFalse(self.run_case([face(), face("yang")]).unlock)
        self.assertFalse(self.run_case([]).unlock)

    def test_stranger_reports_distance_and_threshold(self):
        from doorlink.app_adapter import DoorLockRecognizer

        f = FakeFace([face(person="jenny", known=False, distance=55.04)])
        f.threshold_for = lambda person: {"jenny": 45.0}.get(person, 50.0)   # 個人門檻
        d = DoorLockRecognizer(f).recognize(self.jpeg).detail
        self.assertEqual((d["role"], d["distance"], d["threshold"]), ("Stranger", 55.0, 45.0))

    def test_bad_jpeg(self):
        from doorlink.app_adapter import DoorLockRecognizer

        rec = DoorLockRecognizer(FakeFace([face()]))
        self.assertFalse(rec.recognize(b"not a jpeg").unlock)
        self.assertFalse(rec.recognize(b"").unlock)


if __name__ == "__main__":
    unittest.main()
