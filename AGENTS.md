# Contributor instructions

AGENTS.md is the canonical copy of these instructions; CLAUDE.md is a
byte-identical copy, and the gate checks that they match.

Worldmap MCP is an unofficial, free MCP server for Wonderdraft. It is not
made, sponsored or endorsed by Megasploot or Tailwind Games, LLC.

- Run the offline gate before claiming a change works:
  `cd server; python tools/gate.py`. Judge it by its exit code.
- After any `bridge/*.gd` edit, run `python tools/check_gdscript.py`, then
  reinstall the bridge and restart Wonderdraft: it reads the script only at
  startup. Wonderdraft runs on Godot 3.0, which lacks `:=`, `->`, typed vars
  and `Dictionary.get()`.
- Test map changes only on a throwaway map, never on a user's map.
- The bridge takes commands only from this computer (127.0.0.1, with a
  token). Never expose the token.
- Do not decompile, unpack or read Wonderdraft's scripts, patch its files or
  bypass its protections. Never commit Wonderdraft's files or art, asset
  packs or anyone's maps. The tool generates no art.
- When an action has no method to call, the bridge may feed synthetic input
  events to that tool inside the engine. Never OS-level clicks or keystrokes.
- Keep the package, server and bridge versions in step
  (`python tools/release.py check`).
