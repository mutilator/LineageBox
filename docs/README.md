# LineageBox documentation

LineageBox is a private family archive: the family tree, with its people's life events and documents, linked to the
photos and home videos they appear in, and shared with relatives who sign in with Google or a passkey.

## Getting started

- [The setup wizard](install.md#the-setup-wizard): answer a few questions, online or on your NAS, and get the compose
  file that runs LineageBox there.
- [Quick start: everything on one machine](quick-start/docker.md): Docker, with the AI in containers next to LineageBox.
- [Quick start: a NAS, plus a PC with a graphics card](quick-start/nas-and-pc.md): the fastest setup for a big library.
- [Quick start: from source](quick-start/from-source.md): Python, without Docker.

## Running LineageBox

- [Installation guide](install.md): photo sources, network shares, permissions, host networking, updates and backups.
- [AI descriptions with Ollama](ollama.md): models, describing again, search by meaning, another machine or Docker,
  graphics cards.
- [Choosing an AI model](models.md): the models tried on real photos, backs of prints and family notices, side by
  side: memory, download, how often right and how fast.
- [Transcripts with Whisper](whisper.md): what is said in videos, sound recordings and recorded stories; on a PC
  with a graphics card or in Docker.
- [Reaching it by name, HTTPS and from outside](remote-access.md), and putting it on phones' home screens.
- [Family accounts](family-accounts.md): relatives signing in with Google or a passkey, who sees what, uploads,
  New for you, and photo frames' device links.
- [A public demo](demo.md): a made-up family's photos for anyone to try, signed in with one click and put back as
  they were every day.
- [Usage reports (telemetry)](telemetry.md): what LineageBox may tell its project once a day, part by part, what is
  never sent, and choosing what to send.
- [Troubleshooting](troubleshooting.md).

## Using LineageBox

- [User guide](user-guide.md): the first steps, the menu, light or dark and printing; search (by words and by
  meaning), people, the family tree and its book, historical papers (letters, certificates, deeds), New for you,
  the app on a phone, photo frames, the map and putting photos on it, other photo programs (their names brought in,
  XMP sidecars), dates, tags, tours, albums and favorites, journeys, cleanup, Status and Settings.

## Reference

- [Configuration](configuration.md): every setting, config file and environment variable.
- [Command line](command-line.md): every `python -m lineagebox` command.
- [The API and MCP](api.md): AI assistants (Claude and others) and scripts working with LineageBox as you: connecting
  them, what they may do, tokens, and every tool.
- [The export format](export.md): the zip that Settings → Backup → Download everything makes, file by file. The
  nightly copies of the catalog, and putting one back, are in the [installation guide](install.md#updating-and-backups).

## Development

- [Architecture](architecture.md): the processes, the pipeline, the catalog and the code.
- [Design notes and measurements](design-notes.md): why it is built this way.
- [Access control](access-control.md): sign-in, who sees what, and how it is enforced.
- [Development](development.md): setting up, tests, conventions, writing text that can be translated, and adding
  pages, settings and migrations.
- [Translating](translating.md): adding a language: extracting the text, translating it, compiling and choosing it.
