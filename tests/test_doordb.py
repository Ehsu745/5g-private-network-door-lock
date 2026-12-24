"""門禁資料庫的資料轉換（不需要 MongoDB）：npz + id_map → residents → smartlock 的 gallery 要能還原。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, "需要 numpy")
class DoorDbTest(unittest.TestCase):
    def test_roundtrip_keeps_labels_and_feats(self):
        from doorlink.doordb import gallery_from_residents, residents_from_files

        feats = np.random.default_rng(0).random((5, 128)).astype(np.float32)
        labels = np.array([0, 0, 2, 2, 7], np.int32)   # 7 不在名單裡：略過
        mapping = {0: ("me", "master"), 2: ("amy", "guest"), 3: ("nobody", "guest")}
        docs = residents_from_files(feats, labels, mapping)
        self.assertEqual([d["name"] for d in docs], ["me", "amy"])  # 沒有特徵的 nobody 不建

        (g_feats, g_labels), g_map = gallery_from_residents(docs)
        self.assertEqual(g_labels.tolist(), [0, 0, 2, 2])
        np.testing.assert_allclose(g_feats, feats[:4], rtol=1e-6)
        self.assertEqual(g_map, {0: ("me", "master"), 2: ("amy", "guest")})

    def test_empty_db_is_an_error(self):
        from doorlink.doordb import gallery_from_residents

        with self.assertRaises(RuntimeError):
            gallery_from_residents([])


if __name__ == "__main__":
    unittest.main()
