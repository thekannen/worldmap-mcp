from mcp.server.mcpserver.exceptions import ToolError

from worldmap_mcp import errors


def test_every_error_reaches_the_model():
    for name in (
        "ValidationError",
        "BridgeUnavailableError",
        "BridgePeerUntrustedError",
        "BridgeHandshakeUntrustedError",
        "BridgeProtocolError",
        "BridgeCommandError",
    ):
        cls = getattr(errors, name)
        assert issubclass(cls, errors.WorldmapMCPError)
        assert issubclass(cls, ToolError)
    assert issubclass(errors.BridgeHandshakeUntrustedError, errors.BridgePeerUntrustedError)


def test_redact_secrets_removes_token():
    assert errors.redact_secrets({"cmd": "ping", "token": "ab", "Auth": "cd"}) == {
        "cmd": "ping",
        "token": "<redacted>",
        "Auth": "<redacted>",
    }


def test_unavailable_names_last_command_without_secrets():
    err = errors.BridgeUnavailableError("gone", last_command={"cmd": "tree", "auth": "x"})
    assert "tree" in str(err) and "x'" not in str(err)


def test_redact_secrets_deep_masks_nested_token_keys():
    result = {
        "properties": [
            {"name": "_token", "value": "ab" * 32},
            {"name": "size", "value": 3},
        ],
        "preview": {"auth": "x", "nested": [{"token": "y"}]},
    }
    cleaned = errors.redact_secrets_deep(result)
    assert cleaned["properties"][0]["value"] == "<redacted>"
    assert cleaned["properties"][1]["value"] == 3
    assert cleaned["preview"]["auth"] == "<redacted>"
    assert cleaned["preview"]["nested"][0]["token"] == "<redacted>"
