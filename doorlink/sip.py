"""SIP 警示：用 SIP MESSAGE 把保全警示送到主人手機（Kamailio + Linphone，課程 Lab 5-3 附錄的作法）。

只用標準函式庫，走 UDP；Kamailio 要密碼（digest），第一次送會收到 401/407，帶上帳密再送一次。

    # 讀 ~/door_sip.env（core/07_sip.sh 產生）送一則測試訊息
    python -m doorlink.sip "測試：門禁警示"
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import socket
from pathlib import Path


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def digest(method: str, uri: str, user: str, password: str, challenge: str, nc: int = 1,
           cnonce: str | None = None) -> str:
    """WWW-/Proxy-Authenticate 的值 → Authorization 的值（RFC 2617，MD5，qop=auth 或沒有 qop）。"""
    p = dict(re.findall(r'(\w+)="?([^",]*)"?', challenge.split(" ", 1)[1]))
    realm, nonce = p["realm"], p["nonce"]
    ha1, ha2 = _md5(f"{user}:{realm}:{password}"), _md5(f"{method}:{uri}")
    out = f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", algorithm=MD5'
    if "auth" in p.get("qop", "").split(","):
        cnonce = cnonce or secrets.token_hex(8)
        resp = _md5(f"{ha1}:{nonce}:{nc:08x}:{cnonce}:auth:{ha2}")
        out += f', qop=auth, nc={nc:08x}, cnonce="{cnonce}"'
    else:
        resp = _md5(f"{ha1}:{nonce}:{ha2}")
    if "opaque" in p:
        out += f', opaque="{p["opaque"]}"'
    return out + f', response="{resp}"'


def _parse(data: bytes) -> tuple[int, dict]:
    head = data.decode("utf-8", "replace").split("\r\n\r\n", 1)[0].split("\r\n")
    code = int(head[0].split(" ")[1])
    headers = {}
    for line in head[1:]:
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip()
    return code, headers


def _transact(server: tuple[str, int], method: str, uri: str, user: str, password: str,
              to_uri: str, extra: str = "", body: bytes = b"", timeout: float = 3.0) -> int:
    """送一個請求，碰到 401/407 就帶密碼重送；回傳最後的狀態碼。"""
    host = server[0]
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.connect(server)
        lip, lport = s.getsockname()
        call_id, tag = secrets.token_hex(8), secrets.token_hex(4)
        auth = ""
        for cseq in (1, 2):
            req = (f"{method} {uri} SIP/2.0\r\n"
                   f"Via: SIP/2.0/UDP {lip}:{lport};rport;branch=z9hG4bK{secrets.token_hex(8)}\r\n"
                   f"Max-Forwards: 70\r\n"
                   f"From: <sip:{user}@{host}>;tag={tag}\r\n"
                   f"To: <{to_uri}>\r\n"
                   f"Call-ID: {call_id}\r\n"
                   f"CSeq: {cseq} {method}\r\n"
                   + ("" if "Contact:" in extra else f"Contact: <sip:{user}@{lip}:{lport}>\r\n") +
                   f"{extra}{auth}"
                   f"Content-Length: {len(body)}\r\n\r\n").encode() + body
            s.send(req)
            while True:
                code, h = _parse(s.recv(65535))
                if code >= 200:
                    break
            if code not in (401, 407) or auth:
                return code
            name = "authorization" if code == 401 else "proxy-authorization"
            ch = h["www-authenticate" if code == 401 else "proxy-authenticate"]
            auth = f"{name.title()}: {digest(method, uri, user, password, ch)}\r\n"
        return code
    finally:
        s.close()


def send_message(server: tuple[str, int], user: str, password: str, to: str, text: str) -> int:
    """送一則文字訊息給 to（帳號名稱）。200/202 = 送達；404/480 = 對方沒註冊（手機沒開或沒連上）。"""
    uri = f"sip:{to}@{server[0]}"
    return _transact(server, "MESSAGE", uri, user, password, uri,
                     extra="Content-Type: text/plain;charset=UTF-8\r\n", body=text.encode())


def register(server: tuple[str, int], user: str, password: str, expires: int = 300,
             sock: socket.socket | None = None) -> int:
    """註冊（測試時當替身手機用）。sock 給定時，Contact 用它的位址，訊息會送到那個 socket。"""
    uri = f"sip:{server[0]}"
    contact = ""
    if sock is not None:
        lip, lport = sock.getsockname()
        contact = f"Contact: <sip:{user}@{lip}:{lport}>;expires={expires}\r\n"
    return _transact(server, "REGISTER", uri, user, password, f"sip:{user}@{server[0]}",
                     extra=contact + f"Expires: {expires}\r\n")


def load_env(path: str | os.PathLike = "~/door_sip.env") -> dict:
    """讀 core/07_sip.sh 產生的設定；環境變數優先。"""
    env = {}
    p = Path(path).expanduser()
    if p.exists():
        for line in p.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and not k.startswith("#"):
                env[k.strip()] = v.strip()
    env.update({k: v for k, v in os.environ.items() if k.startswith("DOOR_SIP_")})
    return env


class Notifier:
    """邊緣服務用：送給主人（DOOR_SIP_TO）。沒有設定就是 None。"""

    def __init__(self, env: dict):
        host, _, port = env.get("DOOR_SIP_SERVER", "127.0.0.1:5060").partition(":")
        self.server = (host, int(port or 5060))
        self.user, self.password = env["DOOR_SIP_USER"], env["DOOR_SIP_PASS"]
        self.to = env.get("DOOR_SIP_TO", "owner")

    @classmethod
    def from_env(cls, path="~/door_sip.env") -> "Notifier | None":
        env = load_env(path)
        return cls(env) if env.get("DOOR_SIP_USER") and env.get("DOOR_SIP_PASS") else None

    def send(self, text: str) -> int:
        return send_message(self.server, self.user, self.password, self.to, text)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text")
    ap.add_argument("--env", default="~/door_sip.env")
    args = ap.parse_args()
    n = Notifier.from_env(args.env)
    if n is None:
        raise SystemExit(f"{args.env} 裡沒有 DOOR_SIP_USER / DOOR_SIP_PASS，先跑 core/07_sip.sh")
    code = n.send(args.text)
    print(f"SIP {code}" + ("（送達）" if code in (200, 202) else "（主人手機沒有註冊？）" if code in (404, 480) else ""))


if __name__ == "__main__":
    main()
