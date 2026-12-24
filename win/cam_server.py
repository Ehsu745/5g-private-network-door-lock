"""-Local 模式：把 Windows 筆電的鏡頭給 VM 裡的模擬門鎖用（Hyper-V 的 VM 讀不到 USB 鏡頭）。
每次 GET 回一張最新的 JPEG（VM 端用 door_client --source url:http://<本機>:8554/）。只回應 --allow 的位址，
因為畫面裡有人臉，不給區網上其他人看。
用法（專案資料夾）：.venv\\Scripts\\python win\\cam_server.py --allow <VM 的 eth1 IP>
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from doorlink.sources import open_source  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow", required=True, help="只回應這個位址（VM 的 eth1 IP）")
    ap.add_argument("--port", type=int, default=8554)
    ap.add_argument("--camera", default="camera:0")
    ap.add_argument("--width", type=int, default=640)
    args = ap.parse_args()

    frames = open_source(args.camera, args.width)
    latest = [next(frames)[0]]  # 先拍一張：鏡頭打不開就在這裡報錯，不要等到 VM 來拿

    def grab():
        try:
            for jpeg, _, _ in frames:
                latest[0] = jpeg
        except Exception as exc:  # 鏡頭斷了就整個結束：不能一直回同一張舊畫面，舊畫面會讓門一直開
            print(f"鏡頭讀取失敗：{exc}", file=sys.stderr, flush=True)
        os._exit(1)

    threading.Thread(target=grab, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.client_address[0] != args.allow:
                self.send_error(403)
                return
            blob = latest[0]
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(blob)))
            self.end_headers()
            self.wfile.write(blob)

        def log_message(self, *a):  # 每秒好幾張，不要洗版
            pass

    print(f"鏡頭快照：http://0.0.0.0:{args.port}/（只給 {args.allow}），Ctrl+C 結束", flush=True)
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
