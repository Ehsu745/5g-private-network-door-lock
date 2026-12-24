"""活體偵測原型：分辨鏡頭前是真人，還是照片、螢幕。

模型：facenox/face-antispoof-onnx v1.0.0 的 best_model.onnx（MiniFASNet 架構，Apache-2.0），
輸入 128×128 RGB、除以 255、NCHW；輸出 2 個 logit，[0]=真人、[1]=假臉，score = real − spoof。
人臉框用 YuNet（與門鎖系統同一個模型）。兩個檔都放在 models/。

筆電鏡頭測試（q、Esc、關閉視窗或 Ctrl+C 離開）：
    python -m doorlink.liveness --camera 0
"""
from __future__ import annotations

import argparse
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np

MODELS = Path(__file__).resolve().parent.parent / "models"
SIZE = 128
EXPAND = 1.5   # 與模型訓練時的裁切一致：以人臉框中心取正方形，邊長 = 長邊 × 1.5


def crop(bgr: np.ndarray, x: float, y: float, w: float, h: float) -> np.ndarray:
    """回傳 128×128 RGB 的人臉方塊；超出畫面的部分用鏡射補邊。"""
    side = int(max(w, h) * EXPAND)
    cx, cy = int(x + w / 2), int(y + h / 2)
    x0, y0 = cx - side // 2, cy - side // 2
    H, W = bgr.shape[:2]
    pad = max(0, -x0, -y0, x0 + side - W, y0 + side - H)
    if pad:
        bgr = cv2.copyMakeBorder(bgr, pad, pad, pad, pad, cv2.BORDER_REFLECT_101)
        x0, y0 = x0 + pad, y0 + pad
    face = bgr[y0:y0 + side, x0:x0 + side]
    interp = cv2.INTER_AREA if side > SIZE else cv2.INTER_LANCZOS4
    return cv2.cvtColor(cv2.resize(face, (SIZE, SIZE), interpolation=interp), cv2.COLOR_BGR2RGB)


class Liveness:
    def __init__(self, models: Path = MODELS):
        self.det = cv2.FaceDetectorYN.create(str(models / "face_detection_yunet_2023mar.onnx"), "", (320, 320), 0.8)
        self.net = cv2.dnn.readNetFromONNX(str(models / "antispoof_minifas.onnx"))
        self._size = None

    def score(self, rgb128: np.ndarray) -> float:
        self.net.setInput(rgb128.transpose(2, 0, 1)[None].astype(np.float32) / 255.0)
        real, spoof = self.net.forward()[0]
        return float(real - spoof)

    def check(self, bgr: np.ndarray):
        """畫面裡最大的一張臉 → (score, 人臉框)；沒有臉回傳 None。"""
        h, w = bgr.shape[:2]
        if self._size != (w, h):
            self.det.setInputSize((w, h))
            self._size = (w, h)
        _, faces = self.det.detect(bgr)
        if faces is None:
            return None
        x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])[:4]
        return self.score(crop(bgr, x, y, fw, fh)), (int(x), int(y), int(fw), int(fh))

    def check_jpeg(self, jpeg: bytes):
        bgr = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        return None if bgr is None else self.check(bgr)


class Gate:
    """一扇門（一條連線）的判定窗：最近 window 幀的平均分數 → WAIT / REAL / RETRY / SPOOF。
    沒有臉就清空，湊滿一個窗才下判定，避免剛入鏡的單幀誤判。"""

    def __init__(self, window: int = 8, real_at: float = 2.0, spoof_at: float = -2.0):
        self.recent: deque[float] = deque(maxlen=window)
        self.real_at, self.spoof_at = real_at, spoof_at

    @property
    def avg(self) -> float:
        return sum(self.recent) / len(self.recent) if self.recent else 0.0

    def feed(self, score: float | None) -> str:
        if score is None:
            self.recent.clear()
            return "WAIT"
        self.recent.append(score)
        if len(self.recent) < self.recent.maxlen:
            return "WAIT"
        return judge(self.avg, self.real_at, self.spoof_at)


WIN = "liveness (q / Esc to quit)"


def judge(avg: float, real_at: float, spoof_at: float) -> str:
    """平均分數 → REAL / SPOOF / RETRY。中間地帶只要求重試、不發警報，避免誤報住戶。"""
    if avg >= real_at:
        return "REAL"
    return "SPOOF" if avg <= spoof_at else "RETRY"


def main() -> None:
    ap = argparse.ArgumentParser(description="活體偵測：筆電鏡頭即時測試")
    ap.add_argument("--camera", type=int, default=0)
    # 筆電實測：真人 +3~+8、螢幕照片 -8~-11、螢幕影片偶爾跳到 +1
    ap.add_argument("--real-at", type=float, default=2.0, help="平均分數 ≥ 此值算真人")
    ap.add_argument("--spoof-at", type=float, default=-2.0, help="平均分數 ≤ 此值算假臉（要發警報）")
    ap.add_argument("--window", type=int, default=8, help="取最近幾幀平均再判定（門鎖原本要連續 8 幀）")
    args = ap.parse_args()

    live = Liveness()
    cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        raise SystemExit(f"打不開攝影機 {args.camera}（macOS 要在 系統設定 → 隱私權 → 相機 允許終端機）")
    gate = Gate(args.window, args.real_at, args.spoof_at)
    colors = {"REAL": (0, 200, 0), "SPOOF": (0, 0, 255), "RETRY": (0, 200, 255), "WAIT": (200, 200, 200)}
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t0 = time.perf_counter()
            result = live.check(frame)
            ms = (time.perf_counter() - t0) * 1000
            label = gate.feed(result[0] if result else None)
            if result is None:
                cv2.putText(frame, "no face", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, colors["WAIT"], 2)
            else:
                s, (x, y, w, h) = result
                color = colors[label]
                cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
                cv2.putText(frame, f"{label} avg {gate.avg:+.2f} (now {s:+.2f})",
                            (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
            cv2.putText(frame, f"{ms:.0f} ms", (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colors["WAIT"], 1)
            cv2.imshow(WIN, frame)
            key = cv2.waitKey(1) & 0xFF
            # 中文輸入法會吃掉 q，所以也接受 Esc 與關閉視窗
            if key in (ord("q"), ord("Q"), 27) or cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
                break
    except KeyboardInterrupt:  # 終端機按 Ctrl+C
        pass
    finally:
        cap.release()
        cv2.destroyAllWindows()
        cv2.waitKey(1)  # macOS 要多跑一次事件迴圈，視窗才會真的關掉


if __name__ == "__main__":
    main()
