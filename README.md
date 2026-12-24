# LineageBox

**Your family's history, photos and home videos in one private place, shared with the family.**

[![Latest release](https://img.shields.io/github/v/release/mutilator/LineageBox?style=flat-square)](https://github.com/mutilator/LineageBox/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/mutilator/LineageBox/image.yml?branch=main&label=tests&style=flat-square)](https://github.com/mutilator/LineageBox/actions/workflows/image.yml)
[![License: AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-blue?style=flat-square)](https://github.com/mutilator/LineageBox/blob/main/LICENSE)
[![Docker images for amd64 and arm64](https://img.shields.io/badge/docker-amd64%20%7C%20arm64-2496ED?style=flat-square&logo=docker&logoColor=white)](https://github.com/mutilator/LineageBox/pkgs/container/lineagebox)

<br>

<h2 align="center"><a href="https://demo.lineagebox.com">▶&nbsp;&nbsp;Try the live demo: demo.lineagebox.com</a></h2>

<p align="center">A made-up family's photos, papers and family tree to look around in and change.<br>
Sign in with one click, as a family member or as an admin. It all goes back as it was twice a day.</p>

![The family tree as a relative sees it: portraits, and how each person is related to them](docs/screenshots/family-tree.png)

<br>

LineageBox is a self-hosted family archive. It reads the photo folders you already have, recognizes the faces in them
and links every photo to the people in your family tree: open a great-grandmother's page and see her family, her life
events, her birth certificate and every photo she's in. Relatives sign in and see their own branch of the family, name
faces, add what they remember and upload their own photos. It all runs on your own hardware, the AI included, and your
files are never changed unless you ask.

## What it does

| Search knows the family | Each photo: who is in it, and what the AI saw |
|---|---|
| ![Searching "cousins": the cousins of whoever is signed in, then the photos they are in](docs/screenshots/search-cousins.jpg) | ![A photo with its faces named, the AI's description and tags, and how each person is related](docs/screenshots/photo.jpg) |
| **A relative's Home** | **Naming faces on a phone** |
| ![A relative's Home: memories, an album shared with them, and their closest family](docs/screenshots/home.jpg) | ![Name faces on a phone, one face at a time, beside Home](docs/screenshots/phone.jpg) |

- **A family tree built from facts.** Enter parents and partners, and every other relationship (great-aunt, second
  cousin once removed, step-brother) is worked out from anyone's point of view. Each person has a page with their life
  events, documents, historical papers and photos at each age. Imports and exports GEDCOM, reads obituaries into the
  tree with the AI, and prints a family book.
- **Recognizes faces** across decades: name someone once and LineageBox finds them in the rest of the library.
- **Search that knows the family:** "cousins 2019", "grandma christmas", "kids sledding". It searches the AI's
  descriptions ([Ollama](https://ollama.com)), what photos mean, text in them, captions, places, dates, and what is
  said in videos ([whisper.cpp](https://github.com/ggml-org/whisper.cpp)).
- **Shared with the family.** Relatives sign in with Google or a passkey and see their own branch. They name faces,
  write captions, record spoken stories and upload photos. Every change can be undone.
- **Gets the dates right:** camera dates, folder and file names, scans dated as loosely as you know them ("summer
  1987"), and a camera's wrong clock put right.
- **Timeline, map, memories, slideshows and albums,** with a trip's journey drawn on a map.
- **Plays every video in the browser,** and reads iPhone HEIC, Live Photos, raw files, digitized tapes and cassettes.
- **Tidies up safely:** duplicates, burst shots and blurry photos are listed, and nothing is removed until you pick it.
- **Phones and photo frames:** installs on a phone's home screen, and shows memories full screen on a tablet or TV.
- **Nothing locked in:** names from Picasa, digiKam, Lightroom or Google Takeout come in, XMP sidecars go out, and a
  checked copy of the catalog is made every night.

The [user guide](docs/user-guide.md) and [lineagebox.com](https://lineagebox.com) show everything it does.

## How it compares

[Immich](https://immich.app) replaces Google Photos for the pictures a phone takes every day. [Gramps
Web](https://www.grampsweb.org) and [webtrees](https://www.webtrees.net) are for researching a family's history.
LineageBox is the archive in between: decades of photos, scans and tapes, joined to the family tree and shared with
relatives who each see their own branch. It is one Python program with SQLite, with no database server to look after.

## Requirements

- **Docker** with Compose v2, on x86-64 or 64-bit ARM: a NAS, a home server, a PC or a small ARM board. Without Docker,
  Python 3.12 and ffmpeg.
- **Disk for the catalog:** about 0.5 MB per photo (10 GB for 20,000 photos), on the machine's own disk. The photos stay
  where they are, in a local folder or on a network share (SMB).
- **Memory:** about 2 GB free for LineageBox while it looks for faces. The AI's model needs its own on top, on
  whichever machine runs it.
- **AI (optional):** Ollama with a vision model, here or on another PC. A graphics card with 8 GB makes it fast; a
  processor alone works, slowly.
- **Family accounts (optional):** a domain name that reaches your home, HTTPS, and Google sign-in or passkeys alone.
- **Files:** JPEG, PNG, TIFF, HEIC, most cameras' raw files, most video formats and sound recordings
  ([the full list](docs/install.md#what-you-need)).

Every AI feature can be turned off, and the rest keeps working.

## Quick start

On the machine LineageBox will run on, in the folder it will live in (with `sudo` before `docker` on most NASes):

```sh
curl -fsSLO https://raw.githubusercontent.com/mutilator/LineageBox/main/compose.yaml
docker compose up -d
docker compose logs -f web
```

In Windows PowerShell, type `curl.exe` in place of `curl`.

This starts a **setup wizard** at the address it prints. It asks where your photos are, who owns them and where the AI
runs, then saves the `compose.yaml` that runs LineageBox in place of its own: start that the same way. The wizard also
runs [online](https://demo.lineagebox.com/setup/), with nothing to install.

**Or by hand,** with your settings in `.env`:

```sh
git clone https://github.com/mutilator/LineageBox lineagebox
cd lineagebox
cp .env.example .env          # set PHOTOS, TZ, and PUID/PGID to the photo folder's owner (id -u, id -g)
docker compose up -d
```

To run the AI in Docker beside it, first set `COMPOSE_FILE=compose.manual.yaml:compose.ollama.yaml:compose.whisper.yaml`
in `.env` (`;` instead of `:` on Windows).

Then open `http://<that machine>:8000`. **Getting started**, on the first page, walks you through the rest: watch your
photo folder, download the AI model and name the people.

Step by step: [everything on one machine](docs/quick-start/docker.md) ·
[a NAS plus a PC with a graphics card](docs/quick-start/nas-and-pc.md) · [from source](docs/quick-start/from-source.md)
· [the setup wizard](docs/install.md#the-setup-wizard) · [the installation guide](docs/install.md)

## Privacy

Photos, faces, descriptions and the catalog stay on your machines, and the AI runs locally. LineageBox goes online
only to:

- download its face models (about 280 MB) the first time it looks for faces;
- show the map, whose background each browser loads from OpenStreetMap;
- send OpenStreetMap's Nominatim an address you typed on the map, when you press **Look it up on OpenStreetMap**
  (**Settings → World map** turns it off), and look up the place names of folders and life events there if you turn
  that on;
- download what you ask for: AI models (Ollama's own downloads, and the speech-to-text service's from Hugging Face)
  and new versions of LineageBox (**Update now**);
- give your server a free address and its certificate, if you get one (ourplace.here and Let's Encrypt);
- sign relatives in with Google, if you set that up;
- ask GitHub once a day for the newest version number (**Settings → Updates** turns it off);
- send LineageBox's project a usage report once a day, with the parts an admin leaves ticked in **Settings → Usage
  reports**, and nothing until an admin has saved them: counts, ranges and yes-or-no answers, never anything about
  your family ([what each part holds](docs/telemetry.md)).

It writes in your photo folders only when someone asks (Cleanup, Reorganize folders, uploads, turning a photo, writing
names into a file), for 720p copies of the videos browsers can't play, and, once you turn them on, for XMP sidecars and
the dates read on the backs of prints; a folder mounted read-only is never written to. Without family accounts, it
answers your home network only.

## Documentation

- [Installation guide](docs/install.md), [family accounts](docs/family-accounts.md),
  [remote access and HTTPS](docs/remote-access.md), [Ollama](docs/ollama.md), [Whisper](docs/whisper.md) and
  [troubleshooting](docs/troubleshooting.md)
- [User guide](docs/user-guide.md): every part of LineageBox, page by page
- [Configuration](docs/configuration.md), [command line](docs/command-line.md), [the API and MCP](docs/api.md),
  [architecture](docs/architecture.md) and [development](docs/development.md)

Everything is listed in [docs/](docs/README.md), and the [wiki](https://github.com/mutilator/LineageBox/wiki) has it
all too.

## Updating

Admins see **Update available** in the menu, under **Admin**, and **Status → Version and updates → Update now**
installs it. LineageBox keeps a copy of the catalog before a new version changes it. By hand: `docker compose pull`,
then `docker compose up -d`. [CHANGELOG.md](CHANGELOG.md) says what is new in each version.

## Contributing

Bug reports, ideas and pull requests are welcome: [CONTRIBUTING.md](CONTRIBUTING.md) explains how to get set up and
run the tests.

## License

Copyright © 2026 Scott Gusler.

LineageBox is free software under the [GNU Affero General Public License, version 3](LICENSE) (`AGPL-3.0-only`), and
comes with no warranty. You may use, change and share it. If you share a copy, changed or not, or let people use a
changed copy over a network, you must offer them its source code under the same license.
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#additional-permission-for-openssl) adds one permission, for the
OpenSSL libraries that come with OpenCV, and lists the software LineageBox and its Docker images include. The license
doesn't cover the name: a changed copy you share needs another one ([TRADEMARKS.md](TRADEMARKS.md)).

LineageBox finds and recognizes faces with InsightFace's `buffalo_l` models, which it downloads the first time it looks
for faces. They are not part of LineageBox, and InsightFace licenses them for **non-commercial research purposes only**.
Check that your use fits, or turn faces off (**Settings → Faces**). For other licensing, InsightFace can be reached at
recognition-oss-pack@insightface.ai.

## Acknowledgments

LineageBox is built on [InsightFace](https://github.com/deepinsight/insightface), [Ollama](https://ollama.com),
[whisper.cpp](https://github.com/ggml-org/whisper.cpp), [FFmpeg](https://ffmpeg.org),
[ExifTool](https://exiftool.org), [FastAPI](https://fastapi.tiangolo.com), [SQLite](https://sqlite.org),
[Leaflet](https://leafletjs.com), [OpenStreetMap](https://www.openstreetmap.org) and
[GeoNames](https://www.geonames.org).
