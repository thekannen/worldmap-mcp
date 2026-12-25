from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import time
from typing import Any

from . import __version__, timing
from .errors import (
    BridgeCommandError,
    BridgeError,
    BridgeHandshakeUntrustedError,
    BridgePeerUntrustedError,
    BridgeProtocolError,
    BridgeUnavailableError,
    BridgeUntrustedError,
    ValidationError,
)
from .state_paths import STATE_DIR_ENV, token_path

MAX_REQUEST_BYTES = 16384  # the bridge's MAX_LINE_BYTES

PROTOCOL_VERSION = 2
DEFAULT_PORT = 8797
MAX_LINE_BYTES = 1024 * 1024


WIRE_ERRORS = "surrogatepass"


def _mac(token: str, message: str) -> str:
    return hmac.new(
        token.encode(), message.encode("utf-8", WIRE_ERRORS), hashlib.sha256
    ).hexdigest()


def _join_surrogates(value: Any) -> Any:
    if isinstance(value, str):
        return value.encode("utf-16", WIRE_ERRORS).decode("utf-16", "replace")
    if isinstance(value, list):
        return [_join_surrogates(item) for item in value]
    if isinstance(value, dict):
        return {_join_surrogates(k): _join_surrogates(v) for k, v in value.items()}
    return value


def hello_proof(token: str, client_nonce: str, server_nonce: str) -> str:
    return _mac(token, f"wd-mcp/{PROTOCOL_VERSION}|server|{client_nonce}|{server_nonce}")


def message_proof(token: str, role: str, client_nonce: str, server_nonce: str, payload: str) -> str:
    return _mac(
        token, f"wd-mcp/{PROTOCOL_VERSION}|{role}|{client_nonce}|{server_nonce}|1|{payload}"
    )


def _is_nonce(value: object) -> bool:
    return (
        isinstance(value, str) and len(value) == 32 and all(c in "0123456789abcdef" for c in value)
    )


class BridgeClient:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int | None = None,
        timeout: float = 5.0,
        token: str | None = None,
    ):
        self.host = host
        self.port = port or int(os.environ.get("WORLDMAP_MCP_PORT", DEFAULT_PORT))
        self.timeout = timeout
        self._token = token
        # Sent with every command, so the mod's panel can say when this side is
        # older or newer than the mod. None sends nothing, as 0.5.0 and older did.
        self.client_version: str | None = __version__

    def token(self) -> str:
        """Read on every request, so a regenerated token needs no restart."""
        if self._token is not None:
            return self._token
        path = token_path()
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise BridgeUnavailableError(
                f"No bridge token at {path}. Run `worldmap-mcp token`, then restart "
                f"Wonderdraft so the bridge reads it. If Wonderdraft or the installer ran from "
                f"a different kind of terminal, set {STATE_DIR_ENV} to the same absolute "
                f"folder for both. ({exc})"
            ) from exc
        if not value:
            raise BridgeUnavailableError(f"Bridge token file is empty: {path}")
        return value

    def request(self, cmd: str, **params: Any) -> dict:
        message = {"cmd": cmd, **params}
        if self.client_version is not None:
            message["client_version"] = self.client_version
        payload = json.dumps(message)
        size = len(json.dumps({"seq": 1, "payload": payload, "auth": "0" * 64}).encode()) + 1
        if size > MAX_REQUEST_BYTES:
            raise ValidationError(
                f"request too large: {size} bytes, the bridge takes at most {MAX_REQUEST_BYTES}; "
                "send fewer points or symbols per call"
            )
        token = self.token()
        started = time.perf_counter()
        deadline = time.monotonic() + self.timeout
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as exc:
            raise BridgeUnavailableError(
                f"Nothing answered on {self.host}:{self.port}. Ask the user to check that "
                f"the Worldmap MCP bridge mod is switched on in Cartouche (a newly "
                f"installed mod starts switched off), then restart Wonderdraft: an open "
                f"Wonderdraft loads mods only when it starts. ({exc})"
            ) from exc
        with sock:
            client_nonce = secrets.token_hex(16)
            self._send(sock, {"cmd": "hello", "protocol": PROTOCOL_VERSION, "nonce": client_nonce})
            answer = self._read(sock, deadline)
            result = answer.get("result")
            if not answer.get("ok") or not isinstance(result, dict):
                raise BridgeProtocolError(
                    f"The bridge refused the protocol {PROTOCOL_VERSION} handshake: "
                    f"{answer.get('error', answer)}"
                )
            server_nonce = result.get("nonce")
            proof = result.get("proof")
            if (
                result.get("protocol") != PROTOCOL_VERSION
                or not _is_nonce(server_nonce)
                or not isinstance(proof, str)
                or not proof.isascii()
                or not hmac.compare_digest(proof, hello_proof(token, client_nonce, server_nonce))
            ):
                raise BridgeHandshakeUntrustedError(
                    "The peer could not prove it knows the bridge token; nothing was sent. "
                    "Was the token regenerated after Wonderdraft started?"
                )
            self._send(
                sock,
                {
                    "seq": 1,
                    "payload": payload,
                    "auth": message_proof(token, "request", client_nonce, server_nonce, payload),
                },
            )
            envelope = self._read(sock, deadline)
        body = envelope.get("payload")
        auth = envelope.get("auth")
        if isinstance(body, str):
            timing.bridge_request(
                time.perf_counter() - started, len(body.encode("utf-8", WIRE_ERRORS))
            )
        if (
            envelope.get("seq") != 1
            or not isinstance(body, str)
            or not isinstance(auth, str)
            or not auth.isascii()
            or not hmac.compare_digest(
                auth, message_proof(token, "response", client_nonce, server_nonce, body)
            )
        ):
            detail = envelope.get("error") if "error" in envelope else "response not authenticated"
            raise BridgePeerUntrustedError(
                f"Bridge response rejected: {detail}. Do not retry: the command may have run."
            )
        try:
            response = json.loads(body)
        except ValueError as exc:
            raise BridgeProtocolError("Authenticated response is not JSON") from exc
        if not isinstance(response, dict):
            raise BridgeProtocolError("Authenticated response must be an object")
        response = _join_surrogates(response)
        if not response.get("ok"):
            raise BridgeCommandError(
                str(response.get("error", "bridge refused the command")), cmd=cmd, params=params
            )
        return response.get("result", {})

    @staticmethod
    def _send(sock: socket.socket, value: dict) -> None:
        try:
            sock.sendall((json.dumps(value) + "\n").encode())
        except OSError as exc:
            raise BridgeProtocolError(f"Bridge closed the connection ({exc})") from exc

    @staticmethod
    def _read(sock: socket.socket, deadline: float) -> dict:
        buf = bytearray()
        while b"\n" not in buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BridgeProtocolError("Bridge did not answer in time")
            sock.settimeout(remaining)
            try:
                chunk = sock.recv(65536)
            except TimeoutError as exc:
                raise BridgeProtocolError("Bridge did not answer in time") from exc
            except OSError as exc:
                raise BridgeProtocolError(f"Bridge closed the connection ({exc})") from exc
            if not chunk:
                raise BridgeProtocolError("Bridge closed the connection without a full line")
            buf.extend(chunk)
            if len(buf) > MAX_LINE_BYTES:
                raise BridgeProtocolError("Bridge line exceeded the byte limit")
        line = bytes(buf[: buf.index(b"\n")])
        try:
            value = json.loads(line.decode("utf-8", WIRE_ERRORS))
        except (ValueError, UnicodeDecodeError) as exc:
            raise BridgeProtocolError("Unparseable line from bridge") from exc
        if not isinstance(value, dict):
            raise BridgeProtocolError("Bridge line must be a JSON object")
        return value


__all__ = [
    "BridgeClient",
    "BridgeCommandError",
    "BridgeError",
    "BridgeHandshakeUntrustedError",
    "BridgePeerUntrustedError",
    "BridgeProtocolError",
    "BridgeUnavailableError",
    "BridgeUntrustedError",
]
