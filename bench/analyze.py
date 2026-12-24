#!/usr/bin/env python3
"""彙整 door_client 產生的 CSV，輸出各組量測的中位數與 p95（Markdown 表格）。

    python bench/analyze.py runs/*.csv --warmup 10
"""
from __future__ import annotations

import argparse
import csv
import statistics
from collections import defaultdict

STAGES = ["e2e_ms", "capture_ms", "encode_ms", "net_ms", "infer_ms"]


def pct(values: list[float], p: float) -> float:
    s = sorted(values)
    k = (len(s) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--warmup", type=int, default=5, help="每個檔案捨棄前 N 筆（模型暖機、TCP slow start）")
    args = ap.parse_args()

    groups: dict[str, list[dict]] = defaultdict(list)
    for path in args.csv:
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))[args.warmup:]
        for r in rows:
            groups[f"{r['label']} ({r['mode']})"].append(r)

    print("| 量測組 | 筆數 | 影像大小 KB | " + " | ".join(f"{s[:-3]} 中位數 / p95 (ms)" for s in STAGES) + " |")
    print("| --- | ---: | ---: | " + " | ".join("---:" for _ in STAGES) + " |")
    for name, rows in groups.items():
        if not rows:
            continue
        cells = []
        for s in STAGES:
            v = [float(r[s]) for r in rows]
            cells.append(f"{statistics.median(v):.1f} / {pct(v, 0.95):.1f}")
        kb = statistics.mean(float(r["bytes"]) for r in rows) / 1024
        print(f"| {name} | {len(rows)} | {kb:.0f} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()
