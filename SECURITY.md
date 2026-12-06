# Security policy

## Supported versions

Security fixes ship in the next release. Use the latest release.

## Report a vulnerability

Do not disclose exploit details in a public issue. Report privately through
[Report a vulnerability](https://github.com/thekannen/worldmap-mcp/security/advisories/new)
(the repository's **Security** tab).

Include the affected version and component (the server, the Cartouche mod,
the Windows companion or the Claude desktop extension), your Windows version,
steps to reproduce, and relevant logs with the token removed. Never include
your bridge token, private maps or licensed assets. The maintainer will
coordinate assessment, a fix and disclosure; no response deadline is
guaranteed.

## What to report privately

Anything that could extend an attacker's access: the bridge answering beyond
127.0.0.1, its token readable by another Windows user, reading or writing
files outside what a tool is documented to touch, or running untrusted input.
If the impact is unclear, report privately; it can be made public later.

Bugs that extend no one's access, including ones that lose map work, can be
ordinary issues. They are added to [known limitations](docs/KNOWN_LIMITATIONS.md)
and the release notes.

## Security boundary

The server talks to your AI app over standard input and output. The bridge,
inside Wonderdraft, listens on 127.0.0.1 only and answers only requests
signed with a per-install token kept in `%USERPROFILE%\.worldmap-mcp`. The
traffic is not encrypted, so never forward its port beyond your own computer.
It is a local, single-user tool: it does not protect against administrators
or malicious software running as your Windows user. See the
[privacy page](docs/PRIVACY.md).

## Downloads

Downloads are published only on this repository's GitHub releases and on PyPI
as `worldmap-mcp`. Each release lists its files in `SHA256SUMS`; check a
download against it. A fix ships as a new version; a published file is never
replaced. The Windows companion is unsigned: a fixed launcher that runs
`worldmap-mcp.pkg` from its own folder without verifying it, so protect that
folder as you would any installed program.
