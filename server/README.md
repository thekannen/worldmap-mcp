# worldmap-mcp

Worldmap MCP is an unofficial, free MCP server for Wonderdraft. It lets your
AI assistant (Claude Desktop, Claude Code, Codex or any other MCP client)
build fantasy world maps in the Wonderdraft map you have open: coastlines,
mountains, rivers, forests, towns, borders, labels and the finished export,
with Wonderdraft's own tools and the assets you already have. It generates
no art.

This package is the **server** your AI app runs. Wonderdraft also needs the
**bridge**, a mod for [Cartouche](https://github.com/thekannen/cartouche), the
mod loader for Wonderdraft. The package carries the bridge, and its `install`
command adds it to Cartouche.

You need your own copy of **Wonderdraft 1.1.8.2** with Cartouche, on the same
Windows computer.

## Install

```text
uv tool install worldmap-mcp
worldmap-mcp install
worldmap-mcp register claude-code
```

Close Wonderdraft before `install`. `register` also takes `codex`. Then start
Wonderdraft, open a map and check with `worldmap-mcp ping`.

No uv? The [releases](https://github.com/thekannen/worldmap-mcp/releases)
also have a Windows program that needs no Python, and a Claude desktop
extension (`.mcpb`).

## Privacy

The bridge listens on 127.0.0.1 only and answers only requests signed with a
per-install token. No outgoing connections, no telemetry. It writes only to
`%USERPROFILE%\.worldmap-mcp`.

## Links

- Documentation: https://knownframe.com/worldmap-mcp/docs/
- Source and issues: https://github.com/thekannen/worldmap-mcp

Worldmap MCP is not made, sponsored or endorsed by Megasploot or Tailwind
Games, LLC, and includes no Wonderdraft software, maps or art. "Wonderdraft"
is a trademark of Tailwind Games, LLC, used here only to say what this tool
works with. MIT license.
