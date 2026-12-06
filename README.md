# Worldmap MCP

An MCP server for Wonderdraft. It lets an AI assistant such as Claude drive a
**running Wonderdraft** on your own computer: place symbols, sketch land,
draw paths and rivers, add labels, style and export maps.

**Unofficial and free.** Worldmap MCP is an independent project. It is not
made, sponsored or endorsed by Megasploot or Tailwind Games, LLC, and it
includes no Wonderdraft software, maps or art: you need your own copy of
Wonderdraft. "Wonderdraft" is a trademark of Tailwind Games, LLC, used here
only to say what this tool works with.

## How it works

A small bridge script loads into Wonderdraft as an ordinary mod of
Cartouche, the mod loader for Wonderdraft. The MCP server talks to it and
exposes map tools to your AI client.

In Wonderdraft, the bridge adds a **Worldmap MCP** panel to Cartouche's mod
dock and its **Mods** menu: what the assistant last did, **Pause AI edits**,
**Undo the assistant's last step**, how many screenshots to keep, a verbose
log switch and a button that opens the screenshots folder.

## What it touches

- **Network:** the bridge listens on 127.0.0.1 only (your own computer, port
  8797 by default) and answers only requests signed with a per-install
  token. It makes no outgoing connections and sends no telemetry.
- **Files:** it writes only to `%USERPROFILE%\.worldmap-mcp`: the token
  (`bridge_token`), its log (`bridge_log.txt`), screenshots and other images
  it makes for the assistant (`captures\`, the oldest pruned) and the panel's settings
  (`bridge_settings.cfg`). Cartouche keeps the panel's own remembered
  values in its data folder for the mod. Maps are saved or exported only
  where the assistant is told to, and an existing file is not replaced
  unless you allow it.

It also serves map-making procedures (`get_skill`): planning a map, coasts
and islands, ranges, rivers and forests, towns and borders, labels,
finishing, and judging the result against a rubric. Their rules come from
public-domain atlas plates and charts, drafting manuals and measurements of
real geography.

## Install

See [packaging/INSTALL.txt](packaging/INSTALL.txt): install Cartouche, then
`worldmap-mcp install`.

## Develop

```text
cd server
uv sync
uv run python tools/gate.py
```

Read [AGENTS.md](AGENTS.md) before changing code.

## License

MIT; see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
