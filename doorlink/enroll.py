"""登錄住戶（核網主機上跑）：從鏡頭拍 N 張，算人臉特徵，直接寫進門禁資料庫 residents。

不走 smartlock 的 capture + train：那條路要 faces/ 原始照片，Windows 包裡沒有，train 會把現有住戶洗掉。
這裡只新增或補充一個人，其他住戶不動；名字已存在就把新特徵加上去（例如用筆電鏡頭再補拍本人）。
特徵的算法和辨識時（smartlock FaceRecognizer.identify）一樣：灰階 → YuNet 找臉 → SFace 128 維。

    SMARTLOCK_HOME=~/smartlock_home python -m doorlink.enroll alice --source url:http://<Windows>:8554/
邊緣伺服器啟動時才讀住戶，登錄完要重啟它（win/start.ps1、win/demo.ps1 會做）。
"""
from __future__ import annotations

import argparse
import re
import time

NAME_RE = re.compile(r"[A-Za-z0-9-]+")  # 和 smartlock capture 的規則一樣


def capture(frames, engine, min_w: int, count: int, gap: float = 0.2, timeout: float = 60) -> list[list[float]]:
    """frames：open_source 的產生器；engine：smartlock FaceEngine（detect / feature）。
    畫面裡剛好一張夠大的臉才收，兩張之間至少隔 gap 秒（讓人有時間轉角度）。"""
    import cv2
    import numpy as np

    feats, last, end = [], 0.0, time.monotonic() + timeout
    while len(feats) < count:
        if time.monotonic() > end:
            raise RuntimeError(f"{timeout:.0f} 秒內只拍到 {len(feats)}/{count} 張：要剛好一個人、正對鏡頭、靠近一點")
        jpeg = next(frames)[0]
        if time.monotonic() - last < gap:
            continue
        gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        faces = [f for f in engine.detect(bgr) if f[2] >= min_w]
        if len(faces) != 1:
            continue
        feats.append([float(v) for v in engine.feature(bgr, faces[0])])
        last = time.monotonic()
        print(f"\r已拍 {len(feats)}/{count}（慢慢轉頭）", end="", flush=True)
    print()
    return feats


def add_resident(db, name: str, role: str, feats: list[list[float]]) -> tuple[int, bool]:
    """新的人給下一個編號；已存在就把特徵接在後面（身分改成這次給的）。回傳 (編號, 是否新的人)。"""
    old = db.residents.find_one({"name": name})
    if old:
        db.residents.update_one({"_id": old["_id"]}, {"$set": {"role": role, "feats": old["feats"] + feats}})
        return int(old["_id"]), False
    top = db.residents.find_one(sort=[("_id", -1)])
    num = int(top["_id"]) + 1 if top else 0
    db.residents.insert_one({"_id": num, "name": name, "role": role, "feats": feats})
    return num, True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", help="英文、數字、減號")
    ap.add_argument("--role", choices=["master", "guest"], default="master", help="master 能開門，guest 認得但不開")
    ap.add_argument("--source", required=True, help='例如 "url:http://<Windows>:8554/"')
    ap.add_argument("--count", type=int, default=30)
    args = ap.parse_args()
    if not NAME_RE.fullmatch(args.name):
        raise SystemExit("名字只能用英文、數字、減號")

    from . import doordb
    from .app_adapter import import_smartlock
    from .sources import open_source

    home = import_smartlock()
    from smartlock.config import Config
    from smartlock.face import make_engine
    from smartlock.security import ENV_FILE, load_env_file

    load_env_file(home / ENV_FILE)
    cfg = Config.from_env(base=home)
    db = doordb.connect()
    print(f"登錄 {args.name}（{args.role}）：一個人站到鏡頭前，正對鏡頭再慢慢左右轉頭")
    feats = capture(open_source(args.source), make_engine(cfg), cfg.min_face[0], args.count)
    num, new = add_resident(db, args.name, args.role, feats)
    print(f"{'新增' if new else '補充'}住戶 {args.name}（編號 {num}，這次 {len(feats)} 張）。重啟邊緣伺服器後生效")


if __name__ == "__main__":
    main()
