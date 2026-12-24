"""門禁資料庫：與 Open5GS 共用核網主機上的 MongoDB，另建 door 資料庫（不碰 open5gs 訂戶資料）。

MongoDB 只聽 127.0.0.1，UE 經 UPF 只碰得到門禁服務，碰不到資料庫本身。

集合：
    residents  住戶：_id（= 人臉特徵的編號）、name、role（master / guest）、feats（N×128）、line_user、gesture
    locks      門鎖：_id = SUPI、ip、location、state（normal / locked / offline）
    access_log 存取紀錄：time、peer、face、unlock、detail（同一條連線判定結果有變才記一筆）
    alerts     警報：time、type（unknown_device、spoof、lockout …）、lock、detail（快照路徑等）
    settings   _id = "security"：fail_count、fail_window_s、lock_s（連續失敗鎖定的門檻，展示時可調低）、near_margin、resident_ratio

    python -m doorlink.doordb init --smartlock ~/smartlock_home   # 匯入住戶人臉
    python -m doorlink.doordb add-lock --supi imsi-999700000000001 --ip 10.45.0.200 --location 前門
    （ip 要和核網訂戶資料裡給這個 SUPI 的固定 IP 一致，見 core/04_add_subscriber.sh）
    python -m doorlink.doordb set fail_count=3 lock_s=60       # 改保全門檻（下一次失敗時生效）
    python -m doorlink.doordb set near_margin=5                 # 陌生臉距離 < 門檻 + 5 才算失敗（下次連線生效）
    python -m doorlink.doordb set resident_ratio=0.6            # 一段裡住戶畫面 ≥ 60% 才當成住戶沒被認出
    python -m doorlink.doordb show
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import secrets
from pathlib import Path

URI = os.environ.get("DOOR_DB", "mongodb://127.0.0.1:27017")
DB_NAME = "door"


def connect(uri: str = URI):
    from pymongo import MongoClient

    db = MongoClient(uri, serverSelectionTimeoutMS=3000)[DB_NAME]
    db.access_log.create_index("time")
    db.alerts.create_index("time")
    db.locks.create_index("ip", unique=True, sparse=True)
    return db


# ---- 純資料轉換（不需要 MongoDB，測試用） ----

def residents_from_files(feats, labels, mapping: dict[int, tuple[str, str]]) -> list[dict]:
    """face_feats.npz + id_map.txt → residents 文件。名單裡沒有的編號直接略過。"""
    docs = []
    for num, (name, role) in sorted(mapping.items()):
        rows = feats[labels == num]
        if len(rows):
            docs.append({"_id": int(num), "name": name, "role": role,
                         "feats": rows.astype(float).tolist()})
    return docs


def gallery_from_residents(docs: list[dict]):
    """residents 文件 → (feats N×128 float32, labels int32), {編號: (名字, 身分)}，即 smartlock 的格式。"""
    import numpy as np

    feats, labels, mapping = [], [], {}
    for d in docs:
        mapping[int(d["_id"])] = (d["name"], d["role"])
        feats.extend(d["feats"])
        labels.extend([int(d["_id"])] * len(d["feats"]))
    if not feats:
        raise RuntimeError("門禁資料庫裡沒有住戶，先跑 python -m doorlink.doordb init")
    return (np.asarray(feats, np.float32), np.asarray(labels, np.int32)), mapping


# ---- 讀寫 ----

def import_residents(db, home: Path) -> int:
    """從 smart-door-lock 資料夾匯入；已存在的住戶只更新人臉與身分，保留 LINE 帳號等欄位。"""
    import numpy as np

    with np.load(home / "face_feats.npz") as data:
        feats, labels = data["feats"], data["labels"]
    mapping = {}
    for line in (home / "id_map.txt").read_text(encoding="utf-8").splitlines():
        parts = line.strip().split(":")
        if len(parts) == 3 and parts[0].isdigit():
            mapping[int(parts[0])] = (parts[1], parts[2])
    docs = residents_from_files(feats, labels, mapping)
    for d in docs:
        db.residents.update_one({"_id": d["_id"]}, {"$set": d}, upsert=True)
    return len(docs)


def load_gallery(db):
    return gallery_from_residents(list(db.residents.find()))


def lock_by_ip(db, ip: str) -> dict | None:
    return db.locks.find_one({"ip": ip})


SNAPS = Path(os.environ.get("DOOR_SNAPS", "~/door_snaps")).expanduser()


def save_snapshot(jpeg: bytes, tag: str) -> str:
    """快照存在核網主機本機（資料不出場域），回傳檔案路徑。"""
    SNAPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 檔名帶隨機字串：快照會用連結傳到手機，不能讓人照時間猜到別張
    path = SNAPS / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{tag}-{secrets.token_urlsafe(9)}.jpg"
    path.write_bytes(jpeg)
    return str(path)


def raise_alert(db, kind: str, lock: str | None, detail: dict) -> None:
    db.alerts.insert_one({"time": dt.datetime.now(dt.timezone.utc), "type": kind, "lock": lock, "detail": detail})


def security_settings(db) -> dict:
    from .guard import DEFAULTS

    doc = db.settings.find_one({"_id": "security"}) or {}
    return {k: type(v)(doc.get(k, v)) for k, v in DEFAULTS.items()}


def set_lock_state(db, supi: str, state: str, until=None) -> None:
    db.locks.update_one({"_id": supi}, {"$set": {"state": state, "locked_until": until}})


def log_access(db, peer: str, verdict) -> None:
    lock = lock_by_ip(db, peer)
    db.access_log.insert_one({"time": dt.datetime.now(dt.timezone.utc), "peer": peer,
                              "lock": lock["_id"] if lock else None, "face": verdict.face,
                              "unlock": verdict.unlock, "detail": verdict.detail})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uri", default=URI)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="建立索引並匯入住戶人臉")
    p.add_argument("--smartlock", type=Path, default=os.environ.get("SMARTLOCK_HOME"))
    p = sub.add_parser("add-lock", help="登記門鎖（SUPI 與它在門禁切片的 IP）")
    p.add_argument("--supi", required=True)
    p.add_argument("--ip", required=True)
    p.add_argument("--location", default="")
    p = sub.add_parser("set", help="改保全門檻，例如 fail_count=3 lock_s=60")
    p.add_argument("pairs", nargs="+", metavar="key=value")
    sub.add_parser("show", help="列出各集合筆數與最近 5 筆存取紀錄")
    args = ap.parse_args()

    db = connect(args.uri)
    if args.cmd == "init":
        if not args.smartlock:
            raise SystemExit("請用 --smartlock 或 SMARTLOCK_HOME 指定 smart-door-lock 資料夾")
        print(f"匯入 {import_residents(db, Path(args.smartlock).expanduser())} 位住戶")
    elif args.cmd == "add-lock":
        db.locks.update_one({"_id": args.supi}, {"$set": {"ip": args.ip, "location": args.location,
                                                          "state": "normal"}}, upsert=True)
        print(f"已登記門鎖 {args.supi} @ {args.ip}")
    elif args.cmd == "set":
        from .guard import DEFAULTS

        new = {}
        for pair in args.pairs:
            k, _, v = pair.partition("=")
            if k not in DEFAULTS or not v:
                raise SystemExit(f"不認得 {pair!r}；可設定：{', '.join(DEFAULTS)}")
            new[k] = type(DEFAULTS[k])(v)
            if new[k] <= 0:
                raise SystemExit(f"{k} 要大於 0")
        db.settings.update_one({"_id": "security"}, {"$set": new}, upsert=True)
        print("保全門檻：", security_settings(db))
    else:
        print("保全門檻：", security_settings(db))
        for name in ("residents", "locks", "access_log", "alerts"):
            print(f"{name:11s} {db[name].count_documents({})} 筆")
        for r in db.residents.find({}, {"feats": 0}):
            print("  住戶", r)
        for r in db.locks.find():
            print("  門鎖", r)
        for r in db.access_log.find({}, {"detail": 0}).sort("time", -1).limit(5):
            print("  紀錄", r)
        for r in db.alerts.find().sort("time", -1).limit(5):
            print("  警報", r)


if __name__ == "__main__":
    main()
