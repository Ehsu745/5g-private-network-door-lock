"""Demo 現場校準（在核網主機跑）：用住戶本人站在鏡頭前的一段畫面，做環境體檢、給燈號，並建議報警門檻。

只調「判假臉報警」的門檻，開門門檻固定 +2：現場量不到照片的分數，放寬開門等於自己開漏洞（12/16 實測過）。
用法：SMARTLOCK_HOME=~/smartlock_home python -m tools.calibrate <畫面資料夾>
最後一行印 LIVE_SPOOF=<值>，給 mac/demo.sh 讀。
"""
from __future__ import annotations

import sys
from pathlib import Path

REAL_AT = 2.0      # 開門門檻，校準不動它
SPOOF_FLOOR = -4.0  # 報警門檻最多放寬到這裡：12/16 真照片大多在 -5 以下


def judge(n: int, faces: int, known: int, widths: list[float], face_y: list[float], bg_y: list[float],
          avgs: list[float]) -> tuple[list[tuple[str, bool, str]], str, float]:
    """回傳 (體檢列[(項目, 合格, 說明)], 燈號 green/yellow/red, 建議報警門檻)。"""
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else 0.0
    w, fy, by = med(widths), med(face_y), med(bg_y)
    passed = sum(a >= REAL_AT for a in avgs) / len(avgs) if avgs else 0.0
    rows = [
        ("找得到臉", faces >= 0.9 * n, f"{faces}/{n} 張" + ("" if faces >= 0.9 * n else "：鏡頭沒對準臉")),
        ("臉的大小", 0.2 <= w <= 0.5, f"臉寬 {w:.2f} 個畫面寬" + ("：太小，請靠近" if w < 0.2 else "：太近，請退後" if w > 0.5 else "")),
        ("亮度", 70 <= fy <= 200, f"臉 {fy:.0f}/255" + ("：太暗，開燈" if fy < 70 else "：過曝，避開強光" if fy > 200 else "")),
        ("逆光", by - fy <= 40, f"背景比臉亮 {by - fy:+.0f}" + ("：燈或窗在背後，換角度" if by - fy > 40 else "")),
        ("認得出住戶", known >= 0.8 * faces > 0, f"{known}/{faces} 張"),
        ("活體能過（≥ +2）", passed >= 0.5, f"{passed:.0%} 的時間" + ("" if passed >= 0.5 else "：調位置，或重開 Pi 讓鏡頭重設")),
    ]
    light = "green" if all(ok for _, ok, _ in rows) else "yellow" if passed >= 0.15 and known else "red"
    spoof_at = max(SPOOF_FLOOR, min(-2.0, round(min(avgs) - 0.5, 1))) if avgs else -2.0
    return rows, light, spoof_at


def main() -> None:
    import cv2
    import numpy as np

    from doorlink.liveness import Liveness
    from doorlink.recognizer import load_recognizer

    files = sorted(Path(sys.argv[1]).glob("*.jpg"))
    if not files:
        sys.exit("\n  ⚠️  沒錄到畫面（鏡頭打不開？），不做校準")
    live, rec = Liveness(), load_recognizer("doorlink.app_adapter:create_from_db")
    faces = known = 0
    widths, face_y, bg_y, scores = [], [], [], []
    for f in files:
        jpeg = f.read_bytes()
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        r = live.check(img)
        if r is None:
            continue
        faces += 1
        score, (x, y, w, h) = r
        scores.append(score)
        widths.append(w / img.shape[1])
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        face = gray[max(y, 0):y + h, max(x, 0):x + w]
        face_y.append(float(face.mean()))
        mask = np.ones(gray.shape, bool)
        mask[max(y, 0):y + h, max(x, 0):x + w] = False
        bg_y.append(float(gray[mask].mean()))
        known += rec.recognize(jpeg).face is not None
    avgs = list(np.convolve(scores, np.ones(8) / 8, "valid")) if len(scores) >= 8 else []
    rows, light, spoof_at = judge(len(files), faces, known, widths, face_y, bg_y, avgs)

    print()
    for name, ok, msg in rows:
        print(f"  {'✅' if ok else '⚠️ '} {name:　<8} {msg}")
    print({"green": "\n  🟢 環境良好，可以開始",
           "yellow": "\n  🟡 勉強可以：開門可能比較慢，必要時往前靠、正對鏡頭",
           "red": "\n  🔴 環境不理想：照上面的建議調整；不調也會繼續，但開門可能失敗"}[light])
    if avgs:
        print(f"  活體 8 張平均：最低 {min(avgs):+.2f}、中位 {sorted(avgs)[len(avgs) // 2]:+.2f}、最高 {max(avgs):+.2f}")
    print(f"  開門門檻固定 +{REAL_AT:.1f}；報警門檻設為 {spoof_at:+.1f}（住戶本人不會被誤報為假臉）")
    print(f"LIVE_SPOOF={spoof_at}")


if __name__ == "__main__":
    main()
