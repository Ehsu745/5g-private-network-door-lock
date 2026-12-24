"""雙鏡頭實驗：每個鏡頭各看到幾張臉、側面鏡頭的臉轉了多少（鼻子偏移量）。
用法：python -m tools.yaw_probe <錄影資料夾>...   （每個資料夾是 tools/record.py 雙鏡頭錄的，底下有 0=正面、1=側面）

鼻子偏移量 =（鼻尖 x − 兩眼中點 x）÷ 兩眼距離。正臉約 0；真的頭轉 45° 時鼻子凸出來，明顯偏一邊。
照片／螢幕是平的：從哪個角度斜看都只是被壓扁，鼻子仍在兩眼正中間，偏移量接近 0。"""
from __future__ import annotations

import sys
from pathlib import Path

MODEL = Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"


def nose_offset(face) -> float:
    """YuNet 一列：x,y,w,h, 右眼 x,y, 左眼 x,y, 鼻 x,y, 右嘴角, 左嘴角, 分數。"""
    rx, lx, nx = face[4], face[6], face[8]
    return (nx - (rx + lx) / 2) / max(abs(lx - rx), 1e-6)


def main() -> None:
    import cv2
    import numpy as np

    det = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320), 0.6)

    def faces(path):
        img = cv2.imread(str(path))
        det.setInputSize((img.shape[1], img.shape[0]))
        f = det.detect(img)[1]
        return [] if f is None else list(f)

    pct = lambda xs: " / ".join(f"{x:+.2f}" for x in np.percentile(xs, [0, 10, 50, 90, 100])) if xs else "—"
    for d in map(Path, sys.argv[1:]):
        files = sorted((d / "0").glob("*.jpg"))
        one = [0, 0]
        offs = [[], []]
        for f0 in files:
            for cam, path in enumerate((f0, d / "1" / f0.name)):
                fs = faces(path)
                if len(fs) == 1:
                    one[cam] += 1
                    offs[cam].append(nose_offset(fs[0]))
        n = len(files)
        side = [abs(x) for x in offs[1]]
        print(f"{d.name}: {n} 組  正面一張臉 {one[0]}/{n}、側面一張臉 {one[1]}/{n}")
        print(f"   正面 鼻子偏移 最低/P10/中位/P90/最高 {pct(offs[0])}")
        print(f"   側面 |鼻子偏移|              {pct(side)}")


if __name__ == "__main__":
    main()
