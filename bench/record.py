"""從攝影機錄一批 JPEG，之後本機與邊緣兩種模式用 --source dir:<資料夾> 吃同一批畫面，結果才能逐張比對。

    python bench/record.py ~/door_pi_gesture/rec640 --width 640 --count 60
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from doorlink.sources import open_source  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", help="輸出資料夾（會覆蓋同名檔案）")
    ap.add_argument("--source", default="camera")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--quality", type=int, default=80)
    ap.add_argument("--count", type=int, default=60)
    ap.add_argument("--skip", type=int, default=10, help="先丟掉幾張，等曝光穩定")
    args = ap.parse_args()

    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)  # 畫面裡有人臉
    frames = open_source(args.source, args.width, args.quality)
    for _ in range(args.skip):
        next(frames)
    for i in range(args.count):
        path = out / f"{i:03d}.jpg"
        path.write_bytes(next(frames)[0])
        os.chmod(path, 0o600)
    print(f"錄好 {args.count} 張：{out}")


if __name__ == "__main__":
    main()
