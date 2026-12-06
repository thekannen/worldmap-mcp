import hashlib
import hmac
import json
import secrets
import socket
import threading

from test_bridge_client import TOKEN

from worldmap_mcp.bridge_client import PROTOCOL_VERSION, BridgeClient

PAIR = chr(0xD83D) + chr(0xDE00)  # what Godot holds for U+1F600


def _mac(message: bytes) -> str:
    return hmac.new(TOKEN.encode(), message, hashlib.sha256).hexdigest()


def _cesu8(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8", "surrogatepass")


def _serve_once(listener: socket.socket) -> None:
    conn, _ = listener.accept()
    with conn, conn.makefile("rwb") as f:
        hello = json.loads(f.readline())
        c, s = hello["nonce"], secrets.token_hex(16)
        proof = _mac(f"wd-mcp/{PROTOCOL_VERSION}|server|{c}|{s}".encode())
        f.write(
            _cesu8(
                {"ok": True, "result": {"protocol": PROTOCOL_VERSION, "nonce": s, "proof": proof}}
            )
        )
        f.flush()
        f.readline()
        body = json.dumps({"ok": True, "result": {"text": "a" + PAIR}}, ensure_ascii=False)
        prefix = f"wd-mcp/{PROTOCOL_VERSION}|response|{c}|{s}|1|".encode()
        auth = _mac(prefix + body.encode("utf-8", "surrogatepass"))
        f.write(_cesu8({"seq": 1, "payload": body, "auth": auth}))
        f.flush()


def test_a_surrogate_pair_from_godot_arrives_as_one_character():
    listener = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=_serve_once, args=(listener,), daemon=True).start()
    try:
        result = BridgeClient(port=listener.getsockname()[1], token=TOKEN).request("describe")
    finally:
        listener.close()
    assert result == {"text": "a\U0001f600"}
