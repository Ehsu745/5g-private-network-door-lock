"""doorlink.enroll：只收剛好一張夠大的臉；新的人給下一個編號，舊的人特徵往後接，別人不動。"""
import itertools
import unittest

import cv2
import numpy as np

from doorlink.enroll import add_resident, capture

JPEG = cv2.imencode(".jpg", np.zeros((48, 64, 3), np.uint8))[1].tobytes()


class FakeEngine:
    """依序回傳每張畫面裡的臉（寬度），特徵是這是第幾次呼叫 feature。"""

    def __init__(self, widths_per_frame):
        self.frames = iter(widths_per_frame)
        self.n = 0

    def detect(self, bgr):
        return np.array([[0, 0, w, w] + [0] * 11 for w in next(self.frames)], np.float32)

    def feature(self, bgr, row):
        self.n += 1
        return np.full(128, self.n, np.float32)


class Coll:
    def __init__(self, docs):
        self.docs = {d["_id"]: d for d in docs}

    def find_one(self, q=None, sort=None):
        if sort:
            return self.docs[max(self.docs)] if self.docs else None
        return next((d for d in self.docs.values() if all(d.get(k) == v for k, v in q.items())), None)

    def insert_one(self, d):
        self.docs[d["_id"]] = d

    def update_one(self, q, u):
        self.docs[q["_id"]].update(u["$set"])


class DB:
    def __init__(self, docs):
        self.residents = Coll(docs)


class EnrollTest(unittest.TestCase):
    def test_capture_keeps_only_single_big_face(self):
        frames = ((JPEG, 0.0, 0.0) for _ in itertools.count())
        # 沒臉、兩張臉、臉太小 都略過；剩下兩張剛好一張大臉
        engine = FakeEngine([[], [80, 80], [20], [80], [90]])
        feats = capture(frames, engine, min_w=40, count=2, gap=0)
        self.assertEqual([f[0] for f in feats], [1.0, 2.0])

    def test_capture_times_out(self):
        frames = ((JPEG, 0.0, 0.0) for _ in itertools.count())
        with self.assertRaises(RuntimeError):
            capture(frames, FakeEngine(itertools.repeat([])), min_w=40, count=1, gap=0, timeout=0.2)

    def test_new_person_gets_next_id_and_others_untouched(self):
        db = DB([{"_id": 0, "name": "me", "role": "master", "feats": [[1.0]]}])
        self.assertEqual(add_resident(db, "alice", "guest", [[2.0]]), (1, True))
        self.assertEqual(db.residents.docs[0]["feats"], [[1.0]])
        self.assertEqual(db.residents.docs[1], {"_id": 1, "name": "alice", "role": "guest", "feats": [[2.0]]})

    def test_existing_person_appends(self):
        db = DB([{"_id": 0, "name": "me", "role": "master", "feats": [[1.0]]}])
        self.assertEqual(add_resident(db, "me", "master", [[3.0]]), (0, False))
        self.assertEqual(db.residents.docs[0]["feats"], [[1.0], [3.0]])

    def test_first_resident_is_zero(self):
        self.assertEqual(add_resident(DB([]), "me", "master", [[1.0]]), (0, True))


if __name__ == "__main__":
    unittest.main()
