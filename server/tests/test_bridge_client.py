"""BridgeClient against a fake bridge that follows the GDScript bridge's logic.

These prove the Python half and the protocol design. They do not prove the
GDScript runs: that needs a Godot 3.0 engine.
"""

from __future__ import annotations

import json
import secrets
import socket
import threading
import time

import pytest

from worldmap_mcp import __version__
from worldmap_mcp.bridge_client import (
    PROTOCOL_VERSION,
    BridgeClient,
    BridgeCommandError,
    BridgeProtocolError,
    BridgeUnavailableError,
    BridgeUntrustedError,
    hello_proof,
    message_proof,
)

TOKEN = "ab" * 32


class FakeBridge:
    def __init__(self, token: str = TOKEN, tamper: bool = False):
        self.token = token
        self.tamper = tamper
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.received: list[dict] = []
        self.client_versions: list[str | None] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            with conn, conn.makefile("rwb") as f:
                try:
                    self._exchange(f)
                except (OSError, ValueError):
                    pass  # client walked away, as the impostor test expects

    def _exchange(self, f) -> None:
        hello = json.loads(f.readline())
        cnonce, snonce = hello["nonce"], secrets.token_hex(16)
        proof = hello_proof(self.token, cnonce, snonce)
        self._write(
            f,
            {"ok": True, "result": {"protocol": PROTOCOL_VERSION, "nonce": snonce, "proof": proof}},
        )
        env = json.loads(f.readline())
        if env["auth"] != message_proof(self.token, "request", cnonce, snonce, env["payload"]):
            self._write(f, {"ok": False, "error": "bad or missing token"})
            return
        req = json.loads(env["payload"])
        # Every request carries it; kept apart so `received` is the command alone.
        self.client_versions.append(req.pop("client_version", None))
        self.received.append(req)
        if req["cmd"] == "ping":
            resp = {
                "ok": True,
                "result": {
                    "pong": True,
                    "protocol": PROTOCOL_VERSION,
                    "engine": {"string": "3.0.6.stable"},
                },
            }
        else:
            resp = {"ok": False, "error": f"unknown cmd: {req['cmd']}"}
        body = json.dumps(resp)
        auth = message_proof(self.token, "response", cnonce, snonce, body)
        if self.tamper:
            body = body.replace("true", "false", 1)
        self._write(f, {"seq": 1, "payload": body, "auth": auth})

    @staticmethod
    def _write(f, value: dict) -> None:
        f.write((json.dumps(value) + "\n").encode())
        f.flush()

    def close(self) -> None:
        self.listener.close()


@pytest.fixture
def bridge():
    b = FakeBridge()
    yield b
    b.close()


def test_ping_round_trip(bridge):
    result = BridgeClient(port=bridge.port, token=TOKEN).request("ping")
    assert result["pong"] is True
    assert result["protocol"] == PROTOCOL_VERSION
    assert bridge.received == [{"cmd": "ping"}]
    assert bridge.client_versions == [__version__]


def test_unknown_command_is_a_command_error(bridge):
    with pytest.raises(BridgeCommandError, match="unknown cmd"):
        BridgeClient(port=bridge.port, token=TOKEN).request("place_symbol")


def test_impostor_without_token_is_rejected_before_sending():
    impostor = FakeBridge(token="cd" * 32)
    try:
        with pytest.raises(BridgeUntrustedError):
            BridgeClient(port=impostor.port, token=TOKEN).request("ping")
        assert impostor.received == []
    finally:
        impostor.close()


def test_tampered_response_is_rejected():
    b = FakeBridge(tamper=True)
    try:
        with pytest.raises(BridgeUntrustedError):
            BridgeClient(port=b.port, token=TOKEN).request("ping")
    finally:
        b.close()


def test_nothing_listening():
    s = socket.create_server(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(BridgeUnavailableError, match="switched on in Cartouche") as error:
        BridgeClient(port=port, token=TOKEN).request("ping")
    assert "restart Wonderdraft" in str(error.value)


def test_missing_token_file(tmp_path, monkeypatch):
    monkeypatch.setenv("WORLDMAP_MCP_TOKEN_FILE", str(tmp_path / "none"))
    with pytest.raises(BridgeUnavailableError, match="worldmap-mcp token"):
        BridgeClient(port=1).request("ping")


def test_oversized_request_is_refused_before_sending():
    from worldmap_mcp import errors

    bridge = FakeBridge()
    try:
        client = BridgeClient(port=bridge.port, token=TOKEN)
        with pytest.raises(errors.ValidationError, match="too large"):
            client.request("place_symbols", symbols=[[0, 1.5, 2.5, 0, 1, False, 0]] * 1000)
        assert bridge.received == []
    finally:
        bridge.close()


def test_a_connection_dropped_while_sending_is_a_bridge_error():
    class Dropped:
        def sendall(self, data):
            raise BrokenPipeError(32, "Broken pipe")

    with pytest.raises(BridgeProtocolError, match="closed the connection"):
        BridgeClient._send(Dropped(), {"cmd": "hello"})


def test_a_connection_reset_while_reading_is_a_bridge_error():
    class Reset:
        def settimeout(self, seconds):
            pass

        def recv(self, size):
            raise ConnectionResetError(54, "Connection reset by peer")

    with pytest.raises(BridgeProtocolError, match="closed the connection"):
        BridgeClient._read(Reset(), time.monotonic() + 5)
