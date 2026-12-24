"""把 smartlock 套件（repo 內附）的人臉辨識包成 Recognizer。純認臉，不做手勢。

需要 smart-door-lock 的程式與資料（face_feats.npz 或 faces/、id_map.txt、models/ 裡的 YuNet 與 SFace），
用 SMARTLOCK_HOME 指到那個資料夾：

    SMARTLOCK_HOME=~/door_pi_gesture ~/door_pi_gesture/.venv/bin/python \\
        -m doorlink.edge_server --recognizer doorlink.app_adapter:create

單幀判定（量測用）：原系統「人臉連續 8 幀」的狀態機不在這裡，量到的是單次推論延遲。
開鎖條件：畫面裡剛好一張臉，而且是認得的 master；guest 與陌生人不開。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from .recognizer import Verdict

class DoorLockRecognizer:
    """face：有 identify(gray) → [FaceResult]（smartlock.face.FaceRecognizer）。"""

    def __init__(self, face):
        import cv2
        import numpy as np

        self._cv2, self._np = cv2, np
        self.face = face

    def recognize(self, jpeg: bytes) -> Verdict:
        if not jpeg:
            return Verdict(False, detail={"error": "空的影像"})
        cv2 = self._cv2
        frame = cv2.imdecode(self._np.frombuffer(jpeg, self._np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return Verdict(False, detail={"error": "JPEG 解碼失敗"})

        t0 = time.perf_counter()
        faces = self.face.identify(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        detail = {"faces": len(faces), "face_ms": round((time.perf_counter() - t0) * 1000, 3)}

        name, master = None, False
        if len(faces) == 1:
            f = faces[0]
            detail.update(role=f.kind if f.known else "Stranger", distance=round(float(f.distance), 1))
            thr = getattr(self.face, "threshold_for", None)   # 陌生臉離門檻多近（guard 判斷長相相似者要用）
            if thr is not None:
                detail["threshold"] = round(float(thr(f.person)), 1)
            if f.known:
                name, master = f.person, f.is_master
        return Verdict(unlock=master, face=name, detail=detail)


def _smartlock_home() -> Path:
    home = os.environ.get("SMARTLOCK_HOME")
    if not home:
        raise RuntimeError("請設定 SMARTLOCK_HOME 指到人臉資料夾（face_feats.npz、id_map.txt、models/）")
    return Path(home).expanduser().resolve()


def import_smartlock() -> Path:
    """讓 smartlock 可以 import，回傳 SMARTLOCK_HOME（人臉資料所在）。
    資料夾裡有自己的 smartlock 套件就用它（既有部署），沒有就用 repo 內附的那份。"""
    home = _smartlock_home()
    code = home if (home / "smartlock" / "__init__.py").exists() else Path(__file__).resolve().parent.parent
    if str(code) not in sys.path:
        sys.path.insert(0, str(code))
    return home


def create() -> DoorLockRecognizer:
    home = import_smartlock()
    from smartlock.config import Config
    from smartlock.face import FaceRecognizer
    from smartlock.security import ENV_FILE, load_env_file

    load_env_file(home / ENV_FILE)                  # FACE_THRESHOLD 等與門鎖系統一致
    return DoorLockRecognizer(FaceRecognizer.load(Config.from_env(base=home)))


def create_from_db() -> DoorLockRecognizer:
    """同 create()，但住戶人臉改從門禁資料庫讀（DOOR_DB 指定位址）；模型與門檻仍用 SMARTLOCK_HOME。"""
    from . import doordb

    rec = create()
    gallery, mapping = doordb.load_gallery(doordb.connect())
    rec.face.swap(gallery, mapping)
    return rec
