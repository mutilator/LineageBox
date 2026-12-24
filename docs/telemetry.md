# Usage reports (telemetry)

Once a day LineageBox can send a short report about itself to LineageBox's project, at
[telemetry.lineagebox.com](https://telemetry.lineagebox.com). The project uses the reports to know how many
LineageBoxes there are, which versions they run, what is used and what goes wrong, so that it works on what matters to
the families who use it. What all the reports add up to is public, on that page.

A report holds counts, ranges and yes-or-no answers about the LineageBox, never anything about your family. Each part
of it is a box on **Settings → Usage reports**: untick a box to leave that part out, or untick them all to send
nothing. Nothing is sent until an admin has saved that page once.

## What is never sent

- Names, faces, photos, videos, descriptions, captions, comments, tags or the family tree.
- Places, dates, file names, folder names or paths.
- Host names, addresses (the free address's name either), emails, accounts or passwords.
- Settings typed as text, such as whose photos these are or network paths.
- What an error said: only its kind, and the line of LineageBox's code it came from.
- The names of AI models of your own: a model that isn't one of the public ones listed under
  [The AI models](#the-ai-models-and-how-fast-they-go-ai) is sent as `other`.

Numbers that could tell one library from another, such as how many photos it has, are sent as ranges:

| Of | Ranges |
|---|---|
| things counted | `0`, `1-9`, `10-99`, `100-999`, `1k-10k`, `10k-50k`, `50k-100k`, `100k-250k`, `250k-500k`, `500k-1M`, `1M+` |
| people (`people`, `tree`) | `0`, `1-9`, `10-24`, `25-49`, `50-99`, `100-249`, `250-499`, `500-999`, `1k-2.5k`, `2.5k-5k`, `5k-10k`, `10k+` |
| member accounts | `0`, `1`, `2-4`, `5-9`, `10-24`, `25-49`, `50+` |
| memory | `under 2GB`, `2-4GB`, `4-8GB`, `8-16GB`, `16-32GB`, `32-64GB`, `64GB+` |
| room the files take | `under 10GB`, `10-100GB`, `100-500GB`, `500GB-1TB`, `1-2TB`, `2-5TB`, `5-10TB`, `10TB+` |

## Choosing what to send

**Settings → Usage reports** (admins) has a box for each part below. All but **Country** are ticked to begin with.
Nothing is sent until an admin presses **Save** on that page, whatever is ticked. Until then a new LineageBox lists
**Choose what usage reports send** in its [first steps](user-guide.md#the-first-steps), and the menu shows **Usage
reports** to admins, also on one updated to a version with usage reports.

The page also shows:

- **See exactly what the next report holds:** the report, word for word, as it would be sent with the boxes as saved.
- **The last report:** when it was sent, and exactly what it held.
- **Delete what was sent:** asks the service to delete every report this LineageBox sent. It then makes a new random
  number for itself, so a report sent later counts as a new LineageBox.

The worker sends the report once a day. If the service can't be reached, it tries again the next day. If the
service answers that it takes no more reports, LineageBox stops sending them for good.

A [public demo](demo.md) never sends a report.

## What each part sends

### Every report

Every report, whichever boxes are ticked, has these three, so that the reports can be read and each LineageBox is
counted once:

| Field | What it is |
|---|---|
| `schema` | The report's format: `1`. |
| `install` | A random number that stands for this LineageBox, made the first time it sends a report, from nothing about it. It is never shown on the public page. |
| `version` | The version of LineageBox that sent it, such as `1.16.0`. |

The parts follow under `sections`, each only when its box is ticked.

### How it is set up (`setup`)

| Field | What it is |
|---|---|
| `docker` | Whether LineageBox runs in Docker. |
| `arch` | The kind of processor: `amd64`, `arm64`, `arm` or `other`. |
| `os` | The operating system: `linux`, `windows`, `macos` or `other`. |
| `python` | Python's version, such as `3.12`. |
| `catalog` | The catalog's version (its migrations), a number. |

### How big the library is (`library`)

Each one is a range.

| Field | What it is |
|---|---|
| `photos` | Photos. |
| `videos` | Videos. |
| `recordings` | Sound recordings. |
| `papers` | Historical papers that are files of their own (PDFs, Word files…). |
| `people` | People, named or in the tree. |
| `tree` | People with a parent, a child or a partner in the family tree. |
| `faces_named` | Faces with a name, by hand or recognized. |
| `storage` | The room the photo and video files take. |

### What is used (`features`)

| Field | What it is |
|---|---|
| `accounts` | Family accounts are on. |
| `members` | Member accounts (a range). |
| `passkeys` | At least one passkey is set up. |
| `google` | Sign in with Google, with a Google client of its own. |
| `google_relay` | Sign in with Google through the free-address service. |
| `free_address` | It has a free address (the name itself is not sent). |
| `https` | It serves HTTPS itself (a certificate it was given, or the free address's). |
| `describe` | AI descriptions (Ollama) are on. |
| `transcribe` | Transcripts (Whisper) are on, with a Whisper address. |
| `faces` | Finding and recognizing faces is on. |
| `meaning` | Search by meaning is on. |
| `places` | Place names are looked up with OpenStreetMap. |
| `sidecars` | XMP sidecars are written. |
| `imports` | Names, tags and dates are brought in from other programs. |
| `photo_backs` | The backs of prints are read. |
| `backups` | The nightly copy of the catalog is on. |
| `update_check` | It looks for a newer version once a day. |
| `updater` | The updater service is running. |
| `apps` | Connected apps and tokens (a range). |
| `frames` | Photo frames' links (a range). |
| `language` | The pages' language when a browser asks for none LineageBox has: `en` unless one is set. |

### The AI models and how fast they go (`ai`)

| Field | What it is |
|---|---|
| `model` | The model that describes photos, when descriptions are on. |
| `read_model` | The model that reads historical papers, or `same` when it is the one that describes photos. |
| `embed_model` | Search by meaning's model, when it is on. |
| `described_last_day` | Photos described in the last 24 hours (a range). |
| `graphics_card` | Whether Ollama keeps the models it has loaded on a graphics card: `all`, `part` or `none`. Left out when it has none loaded or doesn't answer. |

A model's name is sent as Ollama lists it, such as `qwen3.5:4b`, only when it is one of the public families: Qwen,
Gemma, Ministral, Mistral Small, LLaVA, Llama (and its vision models), MiniCPM-V, Moondream, Granite Vision and Phi,
and for search by meaning nomic-embed-text, mxbai-embed-large, all-minilm, BGE, Snowflake Arctic Embed,
EmbeddingGemma and Qwen's embedding models. The size after the colon is kept only when it is a size (`4b`,
`12b-it-qat`). Any other name is sent as `other`.

### This computer (`computer`)

| Field | What it is |
|---|---|
| `cores` | How many processor cores it has, a number. |
| `memory` | How much memory it has (a range). Left out on Windows. |

### Problems (`problems`)

| Field | What it is |
|---|---|
| `retry` | For each kind of work (`describe`, `faces`, `ingest`…), how many items wait to be tried again (a range). |
| `damaged` | Files found damaged (a range). |
| `services` | The services with a problem now, as the Status page lists them: `ollama`, `whisper`, `https`, `ffmpeg`, `places`, `faces`, `backup`, `meaning`, `reading`, `folders`, `sidecars`, `address`. |
| `errors` | The worker's errors since the last report, up to 20 kinds. Each has the `stage` (the kind of work, such as `faces`), the `error` (its kind, such as `ValueError`), `at` (the file and line of LineageBox's code it came from, such as `faces.py:212`) and its `count` (a range). Never what the error said, which can hold a file's path or a name. |

### Updates (`updates`)

| Field | What it is |
|---|---|
| `from` | The version of the last report, when it was another: what this LineageBox was updated from. |
| `updater` | How the updater's last try went, when it was since the last report: `done` or `failed`. |

### Country (`country`)

Unticked to begin with. Nothing more is sent: the part is empty, and asks the service to work out the country from the
address the report comes from. The service keeps the country only, never the address.

## An example report

```json
{
  "schema": 1,
  "install": "3f9c0b6e8d2a41c7b5e09d4f6a1c2e78",
  "version": "1.16.0",
  "sections": {
    "setup": {"docker": true, "arch": "arm64", "os": "linux", "python": "3.12", "catalog": 48},
    "library": {"photos": "10k-50k", "videos": "1k-10k", "recordings": "10-99", "papers": "100-999",
                "people": "250-499", "tree": "100-249", "faces_named": "10k-50k", "storage": "500GB-1TB"},
    "features": {"accounts": true, "members": "2-4", "passkeys": true, "google": false, "google_relay": true,
                 "free_address": true, "https": true, "describe": true, "transcribe": false, "faces": true,
                 "meaning": true, "places": false, "sidecars": false, "imports": true, "photo_backs": false,
                 "backups": true, "update_check": true, "updater": true, "apps": "0", "frames": "1-9",
                 "language": "en"},
    "ai": {"model": "qwen3.5:4b", "read_model": "same", "embed_model": "nomic-embed-text",
           "described_last_day": "100-999", "graphics_card": "all"},
    "computer": {"cores": 4, "memory": "8-16GB"},
    "problems": {"retry": {"describe": "1-9"}, "damaged": "0", "services": [],
                 "errors": [{"stage": "faces", "error": "ValueError", "at": "faces.py:212", "count": "1-9"}]},
    "updates": {"from": "1.15.4", "updater": "done"}
  }
}
```

## What the service keeps

telemetry.lineagebox.com is run by LineageBox's project. Its code is in the repository
([`lineagebox/telemetry_service/`](../lineagebox/telemetry_service/server.py)), and the
[privacy page](https://lineagebox.com/privacy/) covers it.

- It keeps only the fields listed above, each only when it is what that field may be; anything else in a report is
  dropped.
- One report a day from each LineageBox: a second one the same day replaces the first, except for what the first said
  of errors and updates, which is sent once only. Each day's report is kept 90 days. After that only what the month
  adds up to is kept: how many LineageBoxes sent a report, and their versions.
- No address is kept, neither with the reports nor in the web server's log for the site. An address is used only as
  the report comes in: to limit how often one address (or one home's IPv6 network) may send, held in memory for an
  hour, and to look up the country when that box is ticked.
- The public page counts each LineageBox that sent a report in the last 30 days, at its latest report. It never shows
  a LineageBox's number, and counts a country with fewer than 3 LineageBoxes as "other".

## Turning usage reports off

- On the page: untick every box and press **Save**.
- In the config: `[telemetry] enabled = false`, or `LINEAGEBOX_TELEMETRY_ENABLED=false` in `.env` if you set
  LineageBox up by hand. With the setup wizard's `compose.yaml`, add the line `LINEAGEBOX_TELEMETRY_ENABLED: "false"`
  under its `environment:`. Then run `docker compose up -d`. Nothing is sent, whatever the page says, and the menu
  doesn't ask.
- `[telemetry] send` gives the boxes ticked to begin with, as a list (`["setup", "features"]`, or
  `LINEAGEBOX_TELEMETRY_SEND=setup,features`); what an admin saves on the page wins over it
  ([configuration](configuration.md)).

## A service of your own

A fork, or anyone who wants the reports for themselves, can run the service: `lineagebox telemetry serve`
([command line](command-line.md)), behind a web server that does HTTPS, and point LineageBox at it with
`[telemetry] url`. It keeps its reports in `--data`'s `reports.db`. Two environment variables change what it does:

- `TELEMETRY_COUNTRIES`: the path of DB-IP's free
  [IP to Country Lite](https://db-ip.com/db/download/ip-to-country-lite) table (the CSV, gzipped or not), for the
  country. Without it no country is looked up.
- `TELEMETRY_STOPPED`: set to a sentence, every report is answered that it is no longer taken, with that sentence,
  and LineageBoxes stop sending.
