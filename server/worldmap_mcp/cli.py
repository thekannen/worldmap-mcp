"""worldmap-mcp: serve, token, ping, install, uninstall, status and register.

install, uninstall and status work through Cartouche, the mod loader."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from . import client_config, installer, updates
from .bridge_client import BridgeClient, BridgeError
from .state_paths import token_path, write_token


def _ensure_token() -> None:
    """Write the bridge token if there is none, and say so.

    When Cartouche installs the mod and this program, nothing else writes it,
    and the bridge stays off without it. An existing token is never replaced:
    a running bridge would stop accepting this program."""
    if token_path().is_file():
        return
    print(f"wrote the bridge token: {write_token()}")
    print("Restart Wonderdraft so the bridge reads it.")


def _confirm_change(assume_yes: bool):
    """Ask `Change <path>? [y/N]`; no terminal, no answer or EOF mean no."""

    def confirm(path: Path) -> bool:
        print(f"This will add {client_config.SERVER_NAME} to {path}")
        if path.exists():
            print("The file is backed up first; no other entry is changed.")
        else:
            print("The file does not exist yet; it will be created.")
        if assume_yes:
            return True
        if not sys.stdin.isatty():
            return False
        try:
            return input(f"Change {path}? [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False

    return confirm


def _by_hand(client: str, executable: Path, stream) -> None:
    """Plain advice for adding the server in the app itself: nothing to paste
    into a terminal, since a .cmd shim would reread it."""
    if client == "vscode":
        print("In VS Code, use the Command Palette: MCP: Add Server.", file=stream)
    else:
        print(
            "Add the server by hand in the app, with its own add command or its settings.",
            file=stream,
        )
    print(f"Name: {client_config.SERVER_NAME}", file=stream)
    print(f"Command: {executable}", file=stream)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="worldmap-mcp")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the stdio MCP server (default)")
    sub.add_parser("token", help="write a fresh bridge token; restart Wonderdraft after")
    sub.add_parser("ping", help="ping the bridge from the command line")
    install_parser = sub.add_parser(
        "install", help="install this version's bridge as a Cartouche mod and switch it on"
    )
    install_parser.add_argument(
        "--dev-probes",
        action="store_true",
        help="also write Wonderdraft's own log, for read_logs (throwaway maps only)",
    )
    uninstall_parser = sub.add_parser("uninstall", help="switch the bridge mod off in Cartouche")
    uninstall_parser.add_argument(
        "--remove",
        action="store_true",
        help="remove the mod with Cartouche instead (to the Recycle Bin; its data is kept)",
    )
    status_parser = sub.add_parser("status", help="report what Cartouche has of the bridge")
    for command in (install_parser, uninstall_parser, status_parser):
        # The Wonderdraft folder, as older versions took it: accepted and not
        # needed (Cartouche knows its install).
        command.add_argument("dir", type=Path, nargs="?", help=argparse.SUPPRESS)
        command.add_argument("--cartouche", type=Path, help="Cartouche's CLI, if not found")
    register_parser = sub.add_parser("register", help="register this server with an MCP client")
    register_parser.add_argument("client", choices=list(client_config.CLIENTS))
    register_parser.add_argument(
        "--yes",
        action="store_true",
        help="change the app's config file without asking (Claude Desktop, Cursor)",
    )
    register_parser.add_argument(
        "--executable",
        type=Path,
        default=None,
        help="the launcher to register (default: the one running this command)",
    )
    args = parser.parse_args(argv)

    if args.command in (None, "serve"):
        from . import server

        server.main()
        return 0
    if args.command == "token":
        print(f"wrote {write_token()}")
        return 0
    if args.command == "register":
        executable = (args.executable or Path(sys.argv[0])).resolve()
        try:
            extra = {}
            if args.client in client_config.FILE_CLIENTS:
                extra["confirm"] = _confirm_change(args.yes)
            if args.client == "claude-desktop":
                for warning in client_config.claude_desktop_warnings():
                    print(f"warning: {warning}", file=sys.stderr)
            result = client_config.register_client(args.client, executable, **extra)
        except ValueError as exc:
            print(f"register failed: {exc}", file=sys.stderr)
            return 1
        if result.registered:
            if result.changed_file:
                print(f"changed {result.changed_file}")
                if result.backup:
                    print(f"backup of the old file: {result.backup}")
                print("Restart the app, then check that the server is listed.")
            print(f"registered worldmap with {args.client}: {executable}")
            _ensure_token()
            return 0
        if result.declined:
            print("Nothing was changed. Run again with --yes to change it without asking.")
            return 1
        if result.refused_reason:
            print(f"register failed: {result.refused_reason}.", file=sys.stderr)
            if args.client == "vscode" or result.manual_command:
                _by_hand(args.client, executable, sys.stderr)
            return 1
        if args.client == "vscode" and not result.client_cli_available:
            print(
                "register failed: the `code` command was not found. In VS Code, run "
                "'Shell Command: Install code command in PATH', or add the server "
                "with 'MCP: Add Server'.",
                file=sys.stderr,
            )
            return 1
        if args.client == "vscode":
            print("Could not register automatically.")
            _by_hand(args.client, executable, sys.stdout)
        elif result.manual_command:
            print("Could not register automatically. Run this yourself:")
            print(subprocess.list2cmdline(result.manual_command))
            _ensure_token()
        return 1
    if args.command == "status":
        try:
            found = installer.status()
            print(json.dumps(found, indent=2))
            if found.get("old_override_cfg"):
                print(f"warning: {found['old_override_cfg']}", file=sys.stderr)
        except installer.InstallError as exc:
            print(f"status failed: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "install" and updates.install_channel() == "cartouche":
        print(
            "Cartouche installed this program with the Worldmap MCP mod, so the bridge "
            "is already installed. Update both from Cartouche."
        )
        _ensure_token()
        if args.dev_probes:
            print(
                "--dev-probes was not applied. Turn dev probes on from a Python "
                "install of worldmap-mcp, not from this program."
            )
        return 0
    if args.command in ("install", "uninstall"):
        try:
            if args.command == "install":
                result = installer.install(dev_probes=args.dev_probes, cartouche=args.cartouche)
                print(json.dumps(result, indent=2))
                if result.get("old_override_cfg"):
                    print(f"warning: {result['old_override_cfg']}", file=sys.stderr)
                print("Restart Wonderdraft, then: worldmap-mcp ping")
            else:
                print(installer.uninstall(cartouche=args.cartouche, remove=args.remove))
        except installer.InstallError as exc:
            print(f"{args.command} failed: {exc}", file=sys.stderr)
            return 1
        return 0
    try:
        print(json.dumps(BridgeClient().request("ping"), indent=2))
    except BridgeError as exc:
        print(f"ping failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
