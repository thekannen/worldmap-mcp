"""Error types for the Wonderdraft MCP bridge. Ported from battlemap-mcp (MIT).

The split matters for diagnosis: a validation failure never touched the socket,
an unavailable bridge means Wonderdraft is closed or the bridge is not loaded, and a
command error means the bridge ran and refused.

Every one of them is a `ToolError`, and that is not decoration. The MCP SDK
treats a `ToolError` as an anticipated failure and sends its message to the
model; anything else is treated as a crash, logged server-side, and reported to
the model as the bare string "Error executing tool <name>". These classes
subclassed plain Exception, so every refusal this package writes — "no level
with id 4242; known ids: [0]", "no such category", "'points' needs >= 2 [x,y]
pairs", the whole save-in-flight explanation — was discarded at the boundary
and the model was told nothing.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver.exceptions import ToolError


class WorldmapMCPError(ToolError):
    """Base for every error this package raises.

    A ToolError so the message reaches the model. See the module docstring.
    """


# Request fields that must never reach a model-visible string. The payload of
# the last command is genuinely useful for diagnosing a bridge crash, but it also
# carries the bridge's auth token, and a ToolError message reaches the MCP
# client and is kept in transcripts and logs.
SECRET_FIELDS = frozenset({"token", "auth", "authorization", "password", "secret"})


def redact_secrets(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """A copy of `payload` with any credential field masked."""
    if not isinstance(payload, dict):
        return payload
    return {
        key: ("<redacted>" if str(key).lower() in SECRET_FIELDS else value)
        for key, value in payload.items()
    }


# Name-value pairs, as the bridge's describe reports properties, are masked by
# the pair's name too.
_NAMED_SECRET = frozenset({"_token", *SECRET_FIELDS})


def redact_secrets_deep(value: Any) -> Any:
    """`value` with every credential-named key, or name/value pair, masked.

    A second layer behind the bridge's own refusal to probe itself: whatever a
    probe returns reaches the model and its transcript.
    """
    if isinstance(value, list):
        return [redact_secrets_deep(item) for item in value]
    if not isinstance(value, dict):
        return value
    named = str(value.get("name", "")).lower() in _NAMED_SECRET
    out = {}
    for key, item in value.items():
        if str(key).lower().lstrip("_") in SECRET_FIELDS or (named and key == "value"):
            out[key] = "<redacted>"
        else:
            out[key] = redact_secrets_deep(item)
    return out


class ValidationError(WorldmapMCPError):
    """Rejected before sending. Never reached the socket."""


class BridgeUnavailableError(WorldmapMCPError):
    """Could not reach the bridge.

    `last_command` is the payload sent immediately before the socket went dead.
    When the bridge dies mid-session that payload is the prime suspect, so it is
    surfaced in the message rather than left for the reader to reconstruct.
    """

    def __init__(self, message: str, last_command: dict[str, Any] | None = None):
        self.last_command = redact_secrets(last_command)
        if self.last_command is not None:
            name = self.last_command.get("cmd") if isinstance(self.last_command, dict) else None
            message = f"{message} (the connection dropped after sending {name or 'a command'})"
        super().__init__(message)


class BridgePeerUntrustedError(WorldmapMCPError):
    """Something answered on the bridge port but could not prove it knows the token.

    This can be raised while verifying either the pre-command handshake or a
    post-command response envelope. Callers must not retry the latter because
    the command may already have executed.
    """


class BridgeHandshakeUntrustedError(BridgePeerUntrustedError):
    """The peer failed the pre-command proof, so no command was sent."""


class BridgeProtocolError(WorldmapMCPError):
    """Connected, but the response was empty or unparseable."""


class BridgeCommandError(WorldmapMCPError):
    """The bridge ran the command and returned ok:false."""

    def __init__(self, message: str, cmd: str = "", params: dict[str, Any] | None = None):
        self.cmd = cmd
        self.params = params or {}
        super().__init__(message)


# Retained so existing `except BridgeError` sites keep working.
BridgeError = WorldmapMCPError
BridgeUntrustedError = BridgePeerUntrustedError
