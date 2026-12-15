# Security

## Reporting a problem

Please report security problems privately, not in a public issue: on
this repository go to **Security → Report a vulnerability**. Include
what you did, what happened, and the Corpus version (it is in the name
of the file you downloaded).

## What Corpus exposes

- Corpus runs a local web server for its own window. It listens on
  `127.0.0.1` only, on a port chosen at start-up, and is not reachable
  from other computers.
- It reads and writes only the library folder you choose, plus its
  settings in `~/.corpus/`.
- API keys you enter (Semantic Scholar, OpenAlex) are kept in the
  operating system's keychain. Only if the keychain cannot be used are
  they written to `~/.corpus/config.json` instead.
- It contacts Crossref, OpenAlex and Semantic Scholar to look up
  papers.
- The installed app asks GitHub at most once a day whether there is a
  newer release, and downloads one only when you click. The request
  carries the program's name and version, nothing about you or your
  library. A download must have the published size and SHA-256 and pass
  its own check before it replaces the app.
- Nothing else is sent anywhere; there is no account and no telemetry.

Only the latest release receives fixes.
