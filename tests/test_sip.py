"""SIP 警示：digest 計算（RFC 2617 範例）與「407 → 帶密碼重送」的流程（假的 SIP 伺服器，不需要 Kamailio）。"""
import re
import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from doorlink import sip  # noqa: E402


class DigestTest(unittest.TestCase):
    def test_rfc2617_example(self):
        ch = ('Digest realm="testrealm@host.com", qop="auth,auth-int", '
              'nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", opaque="5ccc069c403ebaf9f0171e9517f40e41"')
        out = sip.digest("GET", "/dir/index.html", "Mufasa", "Circle Of Life", ch, cnonce="0a4f113b")
        self.assertIn('response="6629fae49393a05397450978507c4ef1"', out)
        self.assertIn('opaque="5ccc069c403ebaf9f0171e9517f40e41"', out)


class FakeKamailio(threading.Thread):
    """第一次回 407，第二次檢查 Proxy-Authorization 對不對：對回 202，錯回 403。"""

    def __init__(self, password):
        super().__init__(daemon=True)
        self.password = password
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.addr = self.sock.getsockname()
        self.bodies = []

    def run(self):
        for _ in range(2):
            data, peer = self.sock.recvfrom(65535)
            head, _, body = data.decode().partition("\r\n\r\n")
            lines = head.split("\r\n")
            keep = "\r\n".join(l for l in lines[1:] if l.split(":")[0] in ("Via", "From", "To", "Call-ID", "CSeq"))
            m = re.search(r"Proxy-Authorization: (.*)", head)
            if not m:
                code = '407 Proxy Authentication Required\r\nProxy-Authenticate: Digest realm="127.0.0.1", nonce="abc123", qop="auth"'
            else:
                got = dict(re.findall(r'(\w+)="?([^",]*)"?', m.group(1)))
                want = sip.digest("MESSAGE", lines[0].split(" ")[1], got["username"], self.password,
                                  'Digest realm="127.0.0.1", nonce="abc123", qop="auth"', cnonce=got["cnonce"])
                code = "202 Accepted" if f'response="{got["response"]}"' in want else "403 Forbidden"
                self.bodies.append(body)
            self.sock.sendto(f"SIP/2.0 {code}\r\n{keep}\r\nContent-Length: 0\r\n\r\n".encode(), peer)


class FlowTest(unittest.TestCase):
    def test_challenge_then_accepted(self):
        srv = FakeKamailio("s3cret")
        srv.start()
        self.assertEqual(sip.send_message(srv.addr, "doorbot", "s3cret", "owner", "前門：偵測到假臉"), 202)
        srv.join(2)
        srv.sock.close()
        self.assertEqual(srv.bodies, ["前門：偵測到假臉"])

    def test_wrong_password_rejected(self):
        srv = FakeKamailio("s3cret")
        srv.start()
        self.assertEqual(sip.send_message(srv.addr, "doorbot", "wrong", "owner", "x"), 403)
        srv.join(2)
        srv.sock.close()


if __name__ == "__main__":
    unittest.main()
