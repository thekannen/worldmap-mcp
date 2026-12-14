# Building release packages

Releases are published on GitHub from a version tag. The release workflow
(`.github/workflows/release.yml`) builds every download on Windows, the
Mac companions on macOS and the Linux companion on Linux, into a draft
release: the Python wheel and source archive, the Cartouche mod ZIP and its
`mod.json`, the Windows, Mac and Linux companions, and the Claude desktop
extension (`.mcpb`, Windows). After the
release is published, the workflow sends the wheel and source archive to
PyPI (see Publishing to PyPI). The Windows companion is unsigned; its
launcher is pinned across releases (see The Windows launcher). The Mac
companions (Apple silicon and Intel) are PyInstaller's own ad-hoc signed
program, not notarized. `cryptography` dropped Intel Macs in 49.0.0, so
`packaging/constraints.txt` gives Intel Macs 48.0.1, its last release with
Intel Mac wheels, and every other system the newest; builds install wheels
only. GitHub's last Intel runner, `macos-15-intel`, is expected to go in
fall 2027, and the Intel build with it. The Linux companion (64-bit
Intel/AMD) is unsigned and built on Ubuntu 22.04, so it needs glibc 2.35 or
newer; there is no Linux ARM build and no `.deb`: Cartouche installs the
ZIP.

## Versions and local builds

Keep the package, server, bridge and mod versions aligned. From the
repository root, on Windows:

```text
python tools/release.py check
python tools/release.py set-version 0.2.0
python tools/release.py check --tag v0.2.0
python tools/release.py build --out dist/release --companion --mcpb --tag v0.2.0
```

The version above is an example. The builder works in fresh environments and
needs network access. Its build tools come from
`packaging/build-constraints.txt` and the companion's runtime from
`packaging/constraints.txt`, both with exact versions and hash checking; each
file's header says how to update it. The companion build compiles
PyInstaller's bootloader, so it needs the Microsoft C++ build tools
(GitHub's Windows runners have them). For a quick local test without them,
add `--stock-bootloader`; tagged builds refuse it.

On a Mac, `build --companion` makes the Mac companion for the processor of
the Python running it instead: Apple silicon, or Intel (an x86_64 Python
under Rosetta builds the Intel one). `--mcpb` and the launcher options are
for Windows. PyInstaller's Mac output can have symbolic links (a framework
Python's layout), which Cartouche refuses in a companion ZIP, so the build
replaces each with a copy of what it points to and refuses one that leaves
the folder; the ZIP keeps each file's
Unix mode, so the program and its `.command` shortcuts stay executable.
On 64-bit Linux it makes the Linux companion the same way; its shortcuts
are the same `.command` scripts, without Connect Claude Desktop.

Outputs:

| File | What it is |
|---|---|
| `worldmap_mcp-<version>-py3-none-any.whl`, `worldmap_mcp-<version>.tar.gz` | The Python package (it carries the mod and the skills), for PyPI and `uv tool install` |
| `worldmap-mcp-<version>.zip`, `mod.json` | The bridge as a Cartouche mod, and its release manifest for Cartouche's Install Mod... |
| `worldmap-mcp-companion-<version>-windows-x64.zip` | The Windows companion: the server as a program, no Python needed |
| `worldmap-mcp-companion-<version>-macos-arm64.zip` | The Mac companion for Apple silicon, with `.command` shortcuts |
| `worldmap-mcp-companion-<version>-macos-x64.zip` | The Mac companion for Intel Macs, with `.command` shortcuts |
| `worldmap-mcp-companion-<version>-linux-x64.zip` | The Linux companion (64-bit Intel/AMD), with `.command` shortcuts |
| `worldmap-mcp-<version>.mcpb` | The Claude desktop extension, carrying the Windows companion |
| `SHA256SUMS` | Checksums of all of the above |

Every build checks the wheel and the source archive against allowlists, and
smoke-tests the wheel in a fresh environment, the extracted companion and the
extracted bundle: the version, the packed bridge and skills, MCP startup and
the full tool list. To repeat a smoke test on a download:

```text
python tools/release.py smoke PATH_TO_FILE   # .whl, companion .zip or .exe, or .mcpb
```

The smoke tests do not establish live editor acceptance, signing or
reproducible binaries.

## Hosted builds

The workflow checks the repository identity, the version (and tag), and the
offline gate, then builds and smoke-tests everything on `windows-2022`, and
the Mac companions on `macos-15` (Apple silicon) and `macos-15-intel`
(Intel), and the Linux companion on `ubuntu-22.04`. The assembly step takes
exactly the named downloads, rewrites `mod.json` to declare every
companion, and writes
`SHA256SUMS`. A
manual run keeps its downloads as workflow artifacts for 14 days. Pushing a
`v` tag also creates a draft release with notes from the version's
CHANGELOG section, which must be dated (`## 0.2.0 — YYYY-MM-DD`). Only the
draft job can write to the repository; drafts are never published
automatically, and existing releases are not overwritten.

## The Windows launcher

The Windows companion is a small launcher, `worldmap-mcp.exe`, with the Python
program beside it in `worldmap-mcp.pkg`. Every release ships the **same
launcher bytes**, recorded in `packaging/windows-launcher.json`, so the
antivirus reputation and Microsoft clearance a launcher earns carry over from
release to release instead of starting again with each build. Only the
`.pkg` changes per release.

When a launcher is pinned, the build downloads it, checks its SHA-256 and
puts it in place of the one it just compiled; the smoke test of the extracted
archive checks the hash again. On a tag push the workflow refuses to build
without a pin, so the first launcher of a generation must be published, and
its pin committed, before the release that ships it is tagged.

A launcher changes only when PyInstaller is upgraded (a launcher runs only
its own PyInstaller's `.pkg` format) or when its icon changes. To publish one
(for the generation already set in `packaging/windows-launcher.json`, start
at step 2):

1. For a new generation, raise `generation` in
   `packaging/windows-launcher.json` and set `sha256` and `url` to `null`.
   For a PyInstaller upgrade, also raise `pyinstaller` in
   `packaging/build-requirements.txt`, regenerate
   `packaging/build-constraints.txt`, and set the same version in the pin.
2. Run the release workflow manually. Download the
   `windows-launcher-candidate` artifact: the launcher and its `SHA256`.
3. Scan it with VirusTotal. If Microsoft flags it, submit it to Microsoft as
   a false positive and wait for the clearance.
4. Publish it as a prerelease of its own:

   ```text
   gh release create windows-launcher-N worldmap-mcp.exe --prerelease --title "Windows launcher N" --notes "Pinned launcher for releases built with PyInstaller X.Y.Z."
   ```

5. Record its `sha256` and its download `url`
   (`https://github.com/thekannen/worldmap-mcp/releases/download/windows-launcher-N/worldmap-mcp.exe`)
   in `packaging/windows-launcher.json`, and commit. Tagged builds then ship
   exactly this file.

## Publishing to PyPI

The `pypi` job publishes `worldmap-mcp` by
[trusted publishing](https://docs.pypi.org/trusted-publishers/): PyPI trusts
this repository's `release.yml` and its `pypi` environment, and no API token
exists or is stored. It runs only for a pushed version tag.

**A version on PyPI can never be replaced.** So the job publishes only from a
published GitHub release: it downloads that release's wheel and source
archive, checks both against the release's `SHA256SUMS` and against the files
the same workflow run built and tested, and uploads those exact files.

For each release: on the tag push, the `published` job fails because the
release is still a draft, and `pypi` is skipped. That is expected. Publish
the GitHub release, then use **Re-run failed jobs** on that run: `published`
passes, and `pypi` waits for your approval under Actions. Do not re-run every
job: the draft job fails because the release exists. GitHub allows a re-run
only within 30 days of the run. Then check that
`uvx worldmap-mcp@latest --help` works. A bad upload can only be yanked on
PyPI and replaced by a new version number.

One-time setup, by the owner:

1. On GitHub, under the repository's **Settings > Environments**, create an
   environment named `pypi`. Add yourself as a **required reviewer** and
   leave **Prevent self-review** off, or you cannot approve a run you
   started. Under deployment branches and tags, allow only tags matching
   `v*`.
2. On PyPI, signed in with two-factor authentication, open **Account settings
   > Publishing** and add a **pending publisher** for GitHub:
   - PyPI project name: `worldmap-mcp`
   - Owner: `thekannen`
   - Repository name: `worldmap-mcp`
   - Workflow name: `release.yml`
   - Environment name: `pypi`
3. A pending publisher does not reserve the name; the first successful
   upload creates the project. Publish soon after adding it.

## Before publishing

1. Date the CHANGELOG heading before tagging; an undated heading is refused.
2. If the launcher pin is empty, publish the launcher first (see The Windows
   launcher).
3. Scan every download with VirusTotal, including the Python packages, the
   `.mcpb`, and the launcher and `worldmap-mcp.pkg` inside the companion ZIP.
4. Install the exact draft downloads, connect a client, and check a live map
   you can afford to lose, including save and reopen. Install the downloaded
   `.mcpb` in the Claude desktop app and connect it from a cold start.
5. Publish the draft, then re-run the failed jobs and approve `pypi`.
