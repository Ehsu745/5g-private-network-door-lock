"""門鎖端：擷取影像、取得判定、記錄每一段耗時。

邊緣模式（經 PDU session，--source-ip 填門禁切片 10.45.x 的位址）：
    python -m doorlink.door_client --mode edge --host 10.45.0.1 --source-ip 10.45.0.2 \\
        --source camera --count 200 --label edge-640 --csv runs/edge-640.csv

本機模式（同一份辨識程式直接在門鎖端跑）：
    python -m doorlink.door_client --mode local --recognizer doorlink.app_adapter:create \\
        --source camera --count 200 --label local-640 --csv runs/local-640.csv

同時送監視畫面到影像切片（10.46.x，畫質由邊緣端決定，見 cctv.py）：加上
    --cctv-host 10.46.0.1 --cctv-source-ip <影像切片 10.46.x 的位址>

所有時間都用門鎖端自己的單調時鐘量；邊緣端只回報它自己的處理耗時，
網路耗時 = 往返時間 - 邊緣端耗時，兩台機器的時鐘不需要同步。
"""
from __future__ import annotations

import argparse
import csv
import itertools
import socket
import sys
import threading
import time
from pathlib import Path

from .protocol import recv_frame, send_frame
from .recognizer import Verdict, load_recognizer
from .sources import open_source

FIELDS = ["label", "mode", "seq", "bytes", "capture_ms", "encode_ms", "net_ms",
          "infer_ms", "e2e_ms", "unlock", "face", "gesture"]


def connect(host: str, port: int, source_ip: str | None, iface: str | None,
            timeout: float = 5.0) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    if iface:  # 需要 root；一般用 --source-ip 即可
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode() + b"\0")
    if source_ip:  # UERANSIM 會為 UE 位址加 policy route，綁來源位址就會走該切片的 uesimtun
        sock.bind((source_ip, 0))
    sock.connect((host, port))
    return sock


class SimLock:
    """--sim：門鎖還沒接時代替序列埠，用文字顯示開鎖 / 自動上鎖（同 smartlock 的 run --sim 與 door_lock.ino）。"""

    def __init__(self, unlock_seconds: float = 8.0):
        self.unlock_seconds = unlock_seconds
        self.timer = None
        print(f"[{self.name}] 已就緒 → 上鎖", flush=True)

    def write(self, data: bytes) -> None:
        if self.timer:  # 開著時再收到開鎖指令只延長時間，不重複顯示
            self.timer.cancel()
        else:
            self._set(True)
            print(f"[{self.name}] 收到 {data!r} → 開鎖 [UNLOCKED]（{self.unlock_seconds:.0f} 秒後自動上鎖）", flush=True)
        self.timer = threading.Timer(self.unlock_seconds, self._auto_lock)
        self.timer.daemon = True
        self.timer.start()

    name = "模擬門鎖"

    def _set(self, unlocked: bool) -> None:
        pass

    def _auto_lock(self) -> None:
        self.timer = None
        self._set(False)
        print(f"[{self.name}] 時間到 → 上鎖 [LOCKED]", flush=True)

    def close(self) -> None:
        if self.timer:
            self.timer.cancel()
            print(f"[{self.name}] 程式結束 → 上鎖 [LOCKED]", flush=True)
        self._set(False)


class RelayLock(SimLock):
    """--relay：USB 繼電器（CH340 序列埠型，例 LCUS-1）直接開關電子鎖，不用 Arduino。
    指令固定 4 個位元組：A0 01 01 A2 吸合（開鎖）、A0 01 00 A1 放開（上鎖），9600 baud。"""

    name = "電子鎖"
    ON, OFF = bytes([0xA0, 0x01, 0x01, 0xA2]), bytes([0xA0, 0x01, 0x00, 0xA1])

    def __init__(self, port: str, unlock_seconds: float, opener=None):
        if opener is None:
            import serial  # pyserial

            opener = lambda p: serial.Serial(p, 9600, timeout=1)
        self.dev = opener(port)
        self._set(False)   # 一開始先確定是上鎖，再印就緒
        super().__init__(unlock_seconds)

    def _set(self, unlocked: bool) -> None:
        self.dev.write(self.ON if unlocked else self.OFF)
        self.dev.flush()

    def close(self) -> None:
        super().close()
        self.dev.close()


def run(args: argparse.Namespace) -> int:
    frames = open_source(args.source, args.width, args.quality)
    sock = recognizer = None
    if args.mode == "edge":
        sock = connect(args.host, args.port, args.source_ip, args.iface)
        if not args.quiet:
            print(f"已連上邊緣端 {args.host}:{args.port}，本端位址 {sock.getsockname()[0]}", file=sys.stderr)
    else:
        recognizer = load_recognizer(args.recognizer)

    feeder = None
    if args.cctv_host:   # 和辨識共用同一顆鏡頭：主迴圈每拍一張就交給影像切片的執行緒
        from .cctv import Feeder

        feeder = Feeder(args.cctv_host, args.cctv_port, args.cctv_source_ip, connect)
        feeder.start()

    serial_port = None
    if args.sim:
        serial_port = SimLock(args.unlock_seconds)
    elif args.relay is not None:
        serial_port = RelayLock(args.relay, args.unlock_seconds)
    elif args.serial:
        import serial  # pyserial

        serial_port = serial.Serial(args.serial, args.baud, timeout=1)

    out = None
    writer = None
    if args.csv:
        Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
        out = open(args.csv, "w", newline="", encoding="utf-8")  # Windows 預設 cp950，人名可能寫不進去
        writer = csv.DictWriter(out, FIELDS)
        writer.writeheader()

    unlocked = 0
    try:
        # --count 0：像真的門鎖一樣一直送（邊緣端靠這個當心跳），Ctrl+C 結束
        for seq in itertools.count() if args.count == 0 else range(args.count):
            jpeg, capture_ms, encode_ms = next(frames)
            if feeder is not None:
                feeder.latest = jpeg
            t0 = time.perf_counter()
            if sock is not None:
                send_frame(sock, {"seq": seq}, jpeg)
                meta, _ = recv_frame(sock)
                rtt_ms = (time.perf_counter() - t0) * 1000
                if meta.get("seq") != seq:
                    raise RuntimeError(f"回應序號不符：送 {seq} 收 {meta.get('seq')}")
                verdict = Verdict.from_dict(meta["verdict"])
                infer_ms = float(meta["server_ms"])
                net_ms = max(rtt_ms - infer_ms, 0.0)
            else:
                verdict = recognizer.recognize(jpeg)
                infer_ms = (time.perf_counter() - t0) * 1000
                net_ms = 0.0
            if verdict.unlock:
                unlocked += 1
                if serial_port is not None:
                    serial_port.write(args.unlock_bytes.encode().decode("unicode_escape").encode())
            row = {
                "label": args.label, "mode": args.mode, "seq": seq, "bytes": len(jpeg),
                "capture_ms": round(capture_ms, 3), "encode_ms": round(encode_ms, 3),
                "net_ms": round(net_ms, 3), "infer_ms": round(infer_ms, 3),
                "e2e_ms": round(capture_ms + encode_ms + net_ms + infer_ms, 3),
                "unlock": int(verdict.unlock), "face": verdict.face or "", "gesture": verdict.gesture or "",
            }
            if writer:
                writer.writerow(row)
            if not args.quiet:
                print(f"#{seq:<4} e2e {row['e2e_ms']:8.1f} ms  net {row['net_ms']:7.1f}  "
                      f"infer {row['infer_ms']:7.1f}  unlock={row['unlock']} {row['face']}", file=sys.stderr)
            if args.interval:
                time.sleep(args.interval)
    finally:
        if out:
            out.close()
        if sock:
            sock.close()
        if serial_port:
            serial_port.close()
    if not args.quiet:
        print(f"完成 {args.count} 筆，其中 {unlocked} 筆判定開鎖" + (f"，已寫入 {args.csv}" if args.csv else ""),
              file=sys.stderr)
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["edge", "local"], required=True)
    ap.add_argument("--host", default="10.45.0.1", help="邊緣端位址（預設為 Open5GS 的 ogstun 位址）")
    ap.add_argument("--port", type=int, default=5600)
    ap.add_argument("--source-ip", help="本端來源位址，填門禁切片（10.45.x）的 IP 讓流量走 PDU session")
    ap.add_argument("--iface", help="改用 SO_BINDTODEVICE 綁介面（需要 root）")
    ap.add_argument("--cctv-host", help="影像切片的串流服務（10.46.0.1）；不給就不送監視畫面")
    ap.add_argument("--cctv-port", type=int, default=5700)
    ap.add_argument("--cctv-source-ip", help="影像切片（10.46.x）的位址，讓監視畫面走切片 B")
    ap.add_argument("--recognizer", default="stub", help="local 模式使用的辨識器")
    ap.add_argument("--source", default="synthetic", help='"camera[:n]"、"url:<快照網址>"、"rpicam"（Pi 相機排線）、"dir:<資料夾>"、"synthetic[:bytes]"')
    ap.add_argument("--width", type=int, default=0, help="攝影機影像縮到這個寬度（0 表示不縮）")
    ap.add_argument("--quality", type=int, default=80, help="JPEG 品質")
    ap.add_argument("--count", type=int, default=100, help="送幾筆；0 = 一直送到 Ctrl+C")
    ap.add_argument("--interval", type=float, default=0.0, help="每筆之間的間隔秒數")
    ap.add_argument("--label", default="run", help="這組量測的名稱，analyze.py 依此分組")
    ap.add_argument("--csv")
    ap.add_argument("--quiet", action="store_true")
    serial_group = ap.add_mutually_exclusive_group()
    serial_group.add_argument("--sim", action="store_true", help="不接 Arduino，用文字模擬開鎖與自動上鎖")
    serial_group.add_argument("--serial", help="Arduino 的序列埠，判定開鎖時送出 --unlock-bytes")
    serial_group.add_argument("--relay", metavar="序列埠", help="USB 繼電器（CH340，例 /dev/ttyUSB0）直接開關電子鎖，不用 Arduino")
    ap.add_argument("--unlock-seconds", type=float, default=8.0, help="開鎖後幾秒自動上鎖（--sim、--relay；電磁鎖不能長時間通電，建議 3）")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--unlock-bytes", default="unlock\\n", help="開鎖指令（smart-door-lock 的 Arduino sketch 認 unlock + 換行）")
    sys.exit(run(ap.parse_args()))


if __name__ == "__main__":
    main()
