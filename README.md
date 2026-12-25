# Worldmap MCP: an MCP server for Wonderdraft

[![Listed on Cartouche](https://raw.githubusercontent.com/thekannen/cartouche-mods/main/badge.svg)](https://github.com/thekannen/cartouche-mods)

Build fantasy world maps by asking. Worldmap MCP lets your AI assistant
(Claude Desktop, Claude Code, Codex or any other MCP client) work in the
**Wonderdraft map you have open**: sketch continents and coastlines, raise
mountain ranges, carve rivers, plant forests, place towns, draw borders,
name it all and export the finished map, using Wonderdraft's own tools and
assets.

**Documentation: [knownframe.com/worldmap-mcp/docs](https://knownframe.com/worldmap-mcp/docs/)** ·
**Downloads: [Releases](https://github.com/thekannen/worldmap-mcp/releases)** ·
Free and unofficial ([details](#affiliation-and-legal))

[![thekannen/worldmap-mcp MCP server](https://glama.ai/mcp/servers/thekannen/worldmap-mcp/badges/score.svg)](https://glama.ai/mcp/servers/thekannen/worldmap-mcp)

## Quick start

You need **Wonderdraft 1.1.8.2** with **[Cartouche](https://github.com/thekannen/cartouche)**,
the mod loader for Wonderdraft, installed for it, and an AI app that runs
local MCP servers, on the same Windows, Mac or Linux computer.

**From Cartouche:**

1. In Cartouche, install **Worldmap MCP** from the community list.
2. Cartouche says the mod comes with a separate program. Tick **Also install
   the program**. Cartouche installs a program only after the list has
   approved that exact file; until then it installs the mod alone and says
   the program is waiting for the list's check. The list's approval is not
   a safety check; the program runs with your permissions when you start it.
3. Switch **Worldmap MCP bridge** on in Cartouche's mod list. A new mod
   starts switched off, for safety.
4. Cartouche never starts the program. Select the mod and press **Program
   folder** in its details pane (the folder is
   `%LOCALAPPDATA%\Cartouche\companions\worldmap-mcp` on Windows and
   `~/.local/share/cartouche/companions/worldmap-mcp` on a Mac or Linux), then open the
   `worldmap-mcp` folder inside it.
5. Quit your AI app, then double-click the shortcut for it there: **Connect Claude Code**,
   **Connect Codex**, **Connect Claude Desktop**, **Connect Cursor** or
   **Connect VS Code**. Claude Desktop and Cursor have no add command, so
   their shortcuts show the config file they will change, ask first, back it
   up and touch only their own entry. Claude Code, Codex and VS Code use
   that app's own add command. The Claude Desktop, Cursor and VS Code
   connections are untested in those apps. Start the app again afterwards.
   On Linux, if double-clicking opens the file as text, run it from a
   terminal in that folder: `./"Connect Claude Desktop.command"`.
6. Restart Wonderdraft and your AI app, open a map and ask your assistant to
   build something.

**Next time,** the mod is still on and your AI app still connected: start
Wonderdraft, open your map, then start your AI app and ask if it can see the
map.

To update, see [Updating](#updating): the mod and the program your AI app
runs are updated separately.

**Other ways** (the server alone, with uv or as a download):

```text
uv tool install worldmap-mcp
worldmap-mcp install
worldmap-mcp register claude-code
```

`install` adds the bridge to Cartouche as an ordinary mod (close Wonderdraft
first). `register` also takes `codex`, `claude-desktop`, `cursor` and
`vscode`. Then start Wonderdraft, open a map and ask your assistant to build
something. No uv? Download the Windows program or the Claude desktop
extension from [Releases](https://github.com/thekannen/worldmap-mcp/releases);
see [Get started](https://knownframe.com/worldmap-mcp/docs/get-started/).

## Updating

Worldmap MCP has two parts, and both need updating: the mod inside
Wonderdraft, and the program your AI app runs. Updating the mod in Cartouche
does not update a program you installed another way.

1. Quit your AI app and close Wonderdraft.
2. **The mod:** update Worldmap MCP in Cartouche.
3. **The program:** update it the way you installed it.
   - **Claude desktop extension:** download the new `.mcpb` from
     [Releases](https://github.com/thekannen/worldmap-mcp/releases/latest)
     and open it with the Claude desktop app.
   - **Cartouche's program:** tick **Also install the program** when Cartouche
     offers it. If it is waiting for the list's check, close and reopen
     Cartouche later and look for **Program available**.
   - **uv:** run `uv tool upgrade worldmap-mcp`.
   - **A downloaded companion ZIP:** replace the old program folder with the
     new one.
4. Start Wonderdraft, open a map, then start your AI app and ask it to ping
   Worldmap MCP. `bridge_version` and `companion_version` should match.

If they differ, the Worldmap MCP panel in Wonderdraft and the ping both say
which one is older.

## What you can ask for

- *"Make a 4000×3000 map of a cold northern kingdom: a long rugged coast to
  the west, a mountain spine down the middle, and three river valleys."*
- *"Add a chain of islands off the southern cape, biggest first, trailing
  east."*
- *"Place a capital where the two rivers meet, four towns along the coast
  road, and label everything."*
- *"Draw the borders of three rival duchies, then check the labels for
  overlaps and fix them."*
- *"Finish it: frame, title, compass rose, scale bar. Export a PNG and a VTT
  file."*

Your assistant reads the map back as it works (land, symbols, labels,
paths), checks its own result and fixes what fails, and you can undo any
step in Wonderdraft as usual.

## What it does

- **Land:** sketch, import or generate landmasses; natural, broken
  coastlines; islands, bays, lakes and sea level; ground and water colour.
- **Terrain:** mountain ranges, hills and forests scattered along the land;
  meandering rivers carved from source to coast or lake.
- **Settlements and borders:** cities, towns and roads; regions and
  territories with borders.
- **Labels:** names for seas, regions, ranges and towns, placed and checked
  for collisions; a name generator.
- **Finishing:** frames, grids, scale bars, compass roses, title boxes, map
  style and themes; PNG export and detail maps of a region.
- **Map-making procedures:** built-in guides for planning a map, coasts,
  terrain, settlements, labels and finishing, drawn from public-domain atlas
  plates, drafting manuals and real geography. They ship inside the mod, so
  they update when Cartouche updates it.

It does **not** generate art: every symbol, texture and frame comes from
your own Wonderdraft and the asset packs you have.

## Works with other Cartouche mods

Optional. When these mods are loaded, your assistant uses them too.

| Mod | What your assistant does with it |
|---|---|
| [UVTT Export](https://github.com/thekannen/uvtt-export) | Exports the map as a Universal VTT file (`.dd2vtt`) for virtual tabletops. |
| [Advanced Layers](https://github.com/thekannen/advanced-layers) | Puts roads and rivers on symbol layers, so hiding a layer hides its paths too, and applies, saves, renames and deletes your layer presets. |
| [Thin Rivers](https://github.com/thekannen/thin-rivers) | Carves rivers and streams down to 1 px wide, below Wonderdraft's usual 2 px. |
| [Symbols](https://github.com/thekannen/symbols) | Follows your rules when it places symbols: on land, off paths, in the middle of the grid's cells, tinted with the sea's color. Reads and changes those rules when you ask. |
| [Hex Crawl](https://github.com/thekannen/hex-crawl) | Numbers the grid's cells, marks which ones your players have explored, and exports player maps with the rest covered. |

## Inside Wonderdraft

The bridge adds a **Worldmap MCP** panel to Cartouche's mod dock and its
**Mods** menu: what the assistant last did, **Pause AI edits**, **Undo the
assistant's last step**, how many screenshots to keep, and a verbose log.

## Privacy and safety

- **Local only.** The bridge listens on 127.0.0.1 (port 8797 by default) and
  answers only requests signed with a per-install token. No telemetry. The
  server's one outgoing request is a daily check for a newer release on
  GitHub, which sends nothing about you or your maps; turn it off with
  `WORLDMAP_MCP_UPDATE_CHECK=0` ([privacy](docs/PRIVACY.md)).
- **Your files.** It writes only to `%USERPROFILE%\.worldmap-mcp` (token,
  log, screenshots, panel settings). Maps are saved or exported only where
  you ask, and an existing file is never replaced unless you allow it.
- **Try it on a copy.** Work on a map you can afford to lose until you know
  how it behaves.

## FAQ

**Does it make AI art?** No. It drives Wonderdraft's own tools with the
assets you already have.

**Do I need to own Wonderdraft?** Yes. Worldmap MCP includes no Wonderdraft
software, maps or art. Please buy Wonderdraft and support the artists whose
asset packs you use.

**Which AI apps work?** Any app that runs local MCP servers: Claude Code,
Codex, Claude Desktop, Cursor and VS Code are set up by the
Connect shortcuts or `register`; Claude Desktop also has the desktop extension.

**Mac or Linux?** Cartouche runs on Windows, macOS and Linux. Releases include
the program for Windows, for Macs (Apple silicon and Intel) and for 64-bit
Linux (Ubuntu 22.04 or later), and Cartouche offers the one for your computer.
Worldmap MCP is tested with Wonderdraft on Windows and on a Mac with Apple
silicon, and on Linux only on Ubuntu 24.04 under WSL2.

## Documentation

- [Get started](https://knownframe.com/worldmap-mcp/docs/get-started/) ·
  [Example prompts](https://knownframe.com/worldmap-mcp/docs/example-prompts/) ·
  [Tool reference](https://knownframe.com/worldmap-mcp/docs/tools/)
- [Troubleshooting](https://knownframe.com/worldmap-mcp/docs/troubleshooting/) ·
  [Privacy](https://knownframe.com/worldmap-mcp/docs/privacy/)
- Install details: [packaging/INSTALL.txt](packaging/INSTALL.txt) ·
  [Known limitations](docs/KNOWN_LIMITATIONS.md) ·
  [Privacy](docs/PRIVACY.md) · [Security](SECURITY.md)

For contributors: read [AGENTS.md](AGENTS.md), then

```text
cd server
uv sync
uv run python tools/gate.py
```

[Changelog](CHANGELOG.md).

## Glama listing

Worldmap MCP is listed on [Glama](https://glama.ai/mcp/servers/thekannen/worldmap-mcp),
where you can browse its tools and its quality score before installing.

## Affiliation and legal

Worldmap MCP is an independent, unofficial project and is **not** made,
sponsored or endorsed by Megasploot or Tailwind Games, LLC. It includes no
Wonderdraft software, maps or art: you need your own copy of Wonderdraft.
"Wonderdraft" is a trademark of Tailwind Games, LLC, used here only to say
what this tool works with.

MIT; see [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md).
