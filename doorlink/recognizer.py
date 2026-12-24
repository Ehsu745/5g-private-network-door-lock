"""辨識介面：一張 JPEG 進，一個開鎖判定出。

本機推論與邊緣推論用同一個介面、同一份實作，量測時唯一的變因才會是「在哪裡跑」。
把現有 app.py 的人臉加手勢流程包成一個 Recognizer，兩種模式就都能用。
"""
from __future__ import annotations

import importlib
import time
from dataclasses import asdict, dataclass, field
from typing import Protocol


@dataclass
class Verdict:
    unlock: bool
    face: str | None = None      # 辨識到的人；None 表示不認得或沒有人臉
    gesture: str | None = None   # 辨識到的手勢
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Verdict":
        return cls(bool(d["unlock"]), d.get("face"), d.get("gesture"), d.get("detail") or {})


class Recognizer(Protocol):
    def recognize(self, jpeg: bytes) -> Verdict: ...


class StubRecognizer:
    """不做任何辨識，固定等待一段時間後放行。只用來驗證傳輸與量測流程。"""

    def __init__(self, delay_ms: float = 0.0):
        self.delay_ms = delay_ms

    def recognize(self, jpeg: bytes) -> Verdict:
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000)
        return Verdict(True, face="stub", gesture="stub", detail={"bytes": len(jpeg)})


def load_recognizer(spec: str) -> Recognizer:
    """spec 為 "stub"、"stub:<延遲毫秒>"，或 "套件.模組:工廠函式"（無參數，回傳 Recognizer）。"""
    if spec == "stub":
        return StubRecognizer()
    if spec.startswith("stub:"):
        return StubRecognizer(float(spec.split(":", 1)[1]))
    module, _, attr = spec.partition(":")
    if not attr:
        raise ValueError(f"recognizer 格式應為 模組:工廠函式，收到 {spec!r}")
    return getattr(importlib.import_module(module), attr)()
