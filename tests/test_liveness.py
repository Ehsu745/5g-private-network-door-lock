"""活體偵測的裁切（不需要模型）與模型載入（有 models/ 才跑）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import cv2
    import numpy as np
except ImportError:  # 沒裝 opencv 的環境跳過
    cv2 = None


@unittest.skipIf(cv2 is None, "需要 opencv-python")
class LivenessTest(unittest.TestCase):
    def test_crop_at_edges_is_square_rgb(self):
        from doorlink.liveness import SIZE, crop

        img = np.zeros((480, 640, 3), np.uint8)
        img[:, :, 0] = 255  # BGR 的藍
        for box in [(0, 0, 100, 120), (600, 440, 80, 80), (200, 150, 200, 200)]:
            out = crop(img, *box)
            self.assertEqual(out.shape, (SIZE, SIZE, 3))
            self.assertEqual(int(out[SIZE // 2, SIZE // 2, 2]), 255)  # 轉成 RGB 後藍色在第 3 通道

    def test_judge_has_retry_zone(self):
        from doorlink.liveness import judge

        self.assertEqual(judge(3.0, 2.0, -2.0), "REAL")
        self.assertEqual(judge(1.0, 2.0, -2.0), "RETRY")   # 螢幕影片偶爾跳到的區間：不放行也不警報
        self.assertEqual(judge(-8.0, 2.0, -2.0), "SPOOF")

    def test_gate_waits_for_full_window_and_resets_without_face(self):
        from doorlink.liveness import Gate

        g = Gate(window=3)
        self.assertEqual([g.feed(5.0) for _ in range(3)], ["WAIT", "WAIT", "REAL"])
        self.assertEqual(g.feed(None), "WAIT")             # 人走開：重來
        self.assertEqual([g.feed(-9.0) for _ in range(3)], ["WAIT", "WAIT", "SPOOF"])
        g.feed(5.0)
        self.assertEqual(g.feed(5.0), "RETRY")             # 平均 (-9+5+5)/3 = 0.33：不開也不警報

    def test_model_outputs_score(self):
        from doorlink.liveness import MODELS, Liveness

        if not (MODELS / "antispoof_minifas.onnx").exists():
            self.skipTest("models/ 裡沒有活體模型")
        live = Liveness()
        self.assertIsInstance(live.score(np.zeros((128, 128, 3), np.uint8)), float)
        self.assertIsNone(live.check(np.zeros((480, 640, 3), np.uint8)))  # 沒有臉


if __name__ == "__main__":
    unittest.main()
