"""影像來源。每次回傳 (jpeg, capture_ms, encode_ms)。"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Iterator

Frame = tuple[bytes, float, float]


def _encode_loop(read, width: int, quality: int) -> Iterator[Frame]:
    import cv2

    while True:
        t0 = time.perf_counter()
        frame = read()
        t1 = time.perf_counter()
        if frame is None:
            raise RuntimeError("攝影機讀取失敗")
        if width and frame.shape[1] > width:
            h = round(frame.shape[0] * width / frame.shape[1])
            frame = cv2.resize(frame, (width, h))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        t2 = time.perf_counter()
        yield buf.tobytes(), (t1 - t0) * 1000, (t2 - t1) * 1000


def _camera(index: int, width: int, quality: int) -> Iterator[Frame]:
    import cv2

    cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        raise RuntimeError(f"打不開攝影機 {index}")
    if width:
        # 向相機要求這個寬度（4:3）；相機不支援時會給最接近的，之後 _encode_loop 只縮不放。
        # USB 鏡頭在高解析度下要用 MJPG 才有正常幀率。
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, width * 3 // 4)

    def read():
        ok, frame = cap.read()
        return frame if ok else None

    try:
        yield from _encode_loop(read, width, quality)
    finally:
        cap.release()


def _rpicam(width: int, quality: int) -> Iterator[Frame]:
    """Pi 相機排線（Pi 4 / Pi 5，Bookworm 之後 cv2.VideoCapture 讀不到）。
    沿用 smart-door-lock 的 RpicamCamera，需要 SMARTLOCK_HOME。直接用目標寬度擷取，不另外縮圖。"""
    from .app_adapter import import_smartlock

    import_smartlock()
    from smartlock.camera import RpicamCamera

    w = width or 640
    cam = RpicamCamera((w, w * 3 // 4))
    try:
        yield from _encode_loop(cam.read, 0, quality)
    finally:
        cam.close()


def _url(url: str) -> Iterator[Frame]:
    """別台電腦的鏡頭（win/cam_server.py）：每次 GET 一張最新的 JPEG。
    不用 MJPEG 串流：OpenCV 會把串流排隊，讀得比送得慢時畫面越來越舊。"""
    import urllib.request

    while True:
        t0 = time.perf_counter()
        with urllib.request.urlopen(url, timeout=5) as r:
            blob = r.read()
        yield blob, (time.perf_counter() - t0) * 1000, 0.0


def _directory(path: str) -> Iterator[Frame]:
    files = sorted(p for p in Path(path).iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
    if not files:
        raise RuntimeError(f"{path} 裡沒有 JPEG")
    blobs = [p.read_bytes() for p in files]  # 先讀進記憶體，磁碟 I/O 不算進量測
    while True:
        for b in blobs:
            yield b, 0.0, 0.0


def _synthetic(size: int) -> Iterator[Frame]:
    blob = os.urandom(size)  # 不是合法 JPEG，只能搭配 stub recognizer
    while True:
        yield blob, 0.0, 0.0


def open_source(spec: str, width: int = 0, quality: int = 80) -> Iterator[Frame]:
    """spec："camera[:編號]"、"url:<快照網址>"、"rpicam"、"dir:<資料夾>"、"synthetic[:位元組數]"。"""
    kind, _, arg = spec.partition(":")
    if kind == "rpicam":
        return _rpicam(width, quality)
    if kind == "camera":
        return _camera(int(arg or 0), width, quality)
    if kind == "url":
        return _url(arg)
    if kind == "dir":
        return _directory(arg)
    if kind == "synthetic":
        return _synthetic(int(arg or 60_000))
    raise ValueError(f"不認得的影像來源 {spec!r}")
