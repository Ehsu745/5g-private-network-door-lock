"""--source url:（-Local 模式從 Windows 的 cam_server 拿畫面）：每次都拿到伺服器當下的那一張。"""
import itertools
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from doorlink.sources import open_source


class UrlSourceTest(unittest.TestCase):
    def test_fetches_latest_frame_each_time(self):
        counter = itertools.count()

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = f"jpeg{next(counter)}".encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        frames = open_source(f"url:http://127.0.0.1:{srv.server_port}/")
        self.assertEqual([next(frames)[0] for _ in range(3)], [b"jpeg0", b"jpeg1", b"jpeg2"])


if __name__ == "__main__":
    unittest.main()
