"""在門鎖端（Pi）錄一段校準畫面：先讓自動曝光穩定 wait 秒，再錄 secs 秒、約 8 張/秒，存成 jpg。
用法：SMARTLOCK_HOME=~/door_pi_gesture python tools/record.py <輸出資料夾> [secs=15] [wait=3] [來源=rpicam]
來源和 door_client 的 --source 一樣（rpicam 排線相機、camera:N USB 鏡頭），640 寬，畫面跟門鎖實際送的一致。
雙鏡頭：來源用逗號分開（例 rpicam,camera:1），各存到 <輸出>/0、<輸出>/1，同一個編號是同一刻拍的。"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from doorlink.sources import open_source  # noqa: E402

out = sys.argv[1]
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 15
wait = float(sys.argv[3]) if len(sys.argv) > 3 else 3
srcs = (sys.argv[4] if len(sys.argv) > 4 else "rpicam").split(",")
dirs = [out] if len(srcs) == 1 else [f"{out}/{i}" for i in range(len(srcs))]
latest = [None] * len(srcs)
dead = []


def grab(i, spec):
    try:
        for jpeg, _, _ in open_source(spec, 640):
            latest[i] = jpeg
    except Exception as exc:  # 鏡頭斷了：停止錄影，不要一直存同一張舊畫面
        dead.append(f"{spec}: {exc}")


for i, spec in enumerate(srcs):
    os.makedirs(dirs[i], exist_ok=True)
    threading.Thread(target=grab, args=(i, spec), daemon=True).start()
end = time.time() + 20
while None in latest and not dead and time.time() < end:
    time.sleep(0.05)
if dead or None in latest:
    sys.exit(f"鏡頭打不開：{dead or srcs}")
time.sleep(wait)
n, end = 0, time.time() + secs
while time.time() < end and not dead:
    for i, d in enumerate(dirs):
        with open(f"{d}/{n:04d}.jpg", "wb") as f:
            f.write(latest[i])
    n += 1
    time.sleep(1 / 8)
if dead:
    sys.exit(f"錄到一半鏡頭斷了：{dead}")
print(f"錄了 {n} 張" + (f" × {len(srcs)} 個鏡頭" if len(srcs) > 1 else ""))
