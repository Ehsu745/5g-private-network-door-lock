"""門鎖端與邊緣端共用的訊框格式。

一個訊框 = 12 bytes 標頭 + JSON meta + 二進位 payload：

    | magic "DLK1" | meta_len (u32 BE) | payload_len (u32 BE) | meta | payload |

請求：payload 是一張 JPEG，meta 帶序號。
回應：payload 為空，meta 帶判定結果與邊緣端耗時。
走 TCP 而不是 UDP：GTP 封裝會吃掉 MTU，一張 JPEG 一定要分段，交給 TCP 處理。
"""
from __future__ import annotations

import json
import socket
import struct

MAGIC = b"DLK1"
HEADER = struct.Struct("!4sII")
MAX_META = 64 * 1024
MAX_PAYLOAD = 8 * 1024 * 1024


class ProtocolError(Exception):
    pass


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("對端關閉連線")
        buf += chunk
    return bytes(buf)


def send_frame(sock: socket.socket, meta: dict, payload: bytes = b"") -> None:
    body = json.dumps(meta, separators=(",", ":")).encode()
    if len(body) > MAX_META or len(payload) > MAX_PAYLOAD:
        raise ProtocolError("訊框超過大小上限")
    sock.sendall(HEADER.pack(MAGIC, len(body), len(payload)) + body + payload)


def recv_frame(sock: socket.socket) -> tuple[dict, bytes]:
    magic, meta_len, payload_len = HEADER.unpack(recv_exact(sock, HEADER.size))
    if magic != MAGIC:
        raise ProtocolError(f"magic 不符：{magic!r}")
    if meta_len > MAX_META or payload_len > MAX_PAYLOAD:
        raise ProtocolError("訊框超過大小上限")
    meta = json.loads(recv_exact(sock, meta_len))
    payload = recv_exact(sock, payload_len) if payload_len else b""
    return meta, payload
