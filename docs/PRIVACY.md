# Privacy

Worldmap MCP runs on your computer. It has no account, no telemetry and no
analytics, and it sends none of your maps or files anywhere.

## The one network request: the update check

At most once a day, the server asks GitHub's public API for the latest
published Worldmap MCP release (`api.github.com/repos/thekannen/worldmap-mcp/releases/latest`).
The request names only the product: no version, no identifier, no map data.
GitHub sees your IP address, as with any web request. Only the version number
is read from the reply and kept in `update-check.json`. If a newer release is
out, your assistant tells you how to update; nothing is downloaded or
installed for you.

To turn it off, set the environment variable `WORLDMAP_MCP_UPDATE_CHECK=0` for
the server (in your MCP client's server settings, or for your Windows user).
Offline, blocked or rate-limited, the check fails silently.

Your AI app is a separate program with its own privacy terms: what the
assistant reads from Wonderdraft (map contents, screenshots, file paths you
give it) goes to your AI provider as part of your conversation.

## What stays on your computer

Everything the server and the bridge write goes in `%USERPROFILE%\.worldmap-mcp`:

- `bridge_token`, the per-install token the bridge checks on every request;
- the bridge's log (`bridge_log.txt`), with a verbose mode you can switch on;
- screenshots and images the assistant makes, kept up to the number you set
  in the Worldmap MCP panel;
- the panel's settings and the update check's last result.

Maps are saved or exported only where you ask, and an existing file is
replaced only when you allow it.

If you install the Windows program through Cartouche, Cartouche keeps it in
`%LOCALAPPDATA%\Cartouche\companions\worldmap-mcp` (the mod's "Program
folder" button opens it). That folder holds the program and its shortcuts, not
your data. The Claude Desktop and Cursor shortcuts edit that app's config file
only after showing it and asking, and save a backup beside it first; the
Claude Code, Codex and VS Code shortcuts use that app's own add command.
Removing the mod in Cartouche removes its program.

## Removing it

`worldmap-mcp uninstall --remove` removes the mod through Cartouche. Delete
`%USERPROFILE%\.worldmap-mcp` to remove its data, and uninstall the server
the way you installed it (for example `uv tool uninstall worldmap-mcp`).
