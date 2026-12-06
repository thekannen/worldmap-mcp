"""worldmap-mcp: serve, token, ping, install, uninstall, status and register.

install, uninstall and status work through Cartouche, the mod loader."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from . import client_config, installer
from .bridge_client import BridgeClient, BridgeError
from .state_paths import write_token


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
    register_parser.add_argument("client", choices=["claude-code", "codex"])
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
            result = client_config.register_client(args.client, executable)
        except ValueError as exc:
            print(f"register failed: {exc}", file=sys.stderr)
            return 1
        if result.registered:
            print(f"registered worldmap with {args.client}: {executable}")
            return 0
        if result.manual_command:
            print("Could not register automatically. Run this yourself:")
            print(" ".join(result.manual_command))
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
