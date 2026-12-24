# Command line

Everything LineageBox does is also a command, `python -m lineagebox <command>`. The worker runs them all on its own, so
you only need these to debug, to run one stage by hand, or to manage accounts and HTTPS.

- **In Docker:** `docker compose exec worker python -m lineagebox <command>`. Use `web` instead of `worker` for
  `accounts`, `https` and `demo`, and `copies` for `copies`: the worker only reads the photos. With LineageBox
  stopped, `docker compose run --rm --no-deps worker <command>`.
- **From source:** `.venv/bin/python -m lineagebox <command>`, or `.\.venv\Scripts\python.exe -m lineagebox <command>`
  on Windows.

`python -m lineagebox --config <file> <command>` reads another config file (the option goes before the command).
`python -m lineagebox <command> --help` lists a command's options.

Every long command is incremental and safe to stop with Ctrl+C. Running it again carries on where it stopped, and
failures are recorded per photo without stopping the run.

## Services

| Command | What it does |
|---|---|
| `serve [--host H] [--port P]` | The web UI. It binds `127.0.0.1:8000` by default (`0.0.0.0` in Docker). In LineageBox's image it starts the [setup wizard](install.md#the-setup-wizard) instead while no catalog folder is mounted, until the compose file says `LINEAGEBOX_SETUP: done`. |
| `worker [--once]` | Runs every stage for new photos, then again every interval. `--once` runs one pass and exits. |
| `copies [--once] [--limit N]` | Makes 720p copies of videos browsers can't play. |
| `updater` | Installs newer images when an admin presses **Update now**. The compose file's `updater` service runs it, and it needs the Docker socket. |
| `setup [--port P] [--hosted] [--idle M]` | The [setup wizard](install.md#the-setup-wizard): a page, on port 8080, that writes the compose file. It needs no config or catalog. The repository's `compose.yaml` starts it through `serve` (above); `docker run ... ghcr.io/mutilator/lineagebox setup` starts it on its own. Either way the machine's root is at `/host` and the folder to save in at `/install`. It prints its address with a key (looking at the machine and saving need it), and stops after `--idle` minutes unused (60; 0 never). `--hosted` is the public kind: no key, nothing of the machine, no saving. |
| `names serve\|list\|disable NAME\|enable NAME [--why W] [--data D]` | The [free-address service](remote-access.md#a-free-address-and-its-certificate) itself, which LineageBox's project runs at ourplace.here (a fork can run its own): its API on port 8090, behind a web server that does HTTPS. Its names are in `--data`'s `names.db` (`/data`). It needs `NAMES_ZONE` (the domain), and `CLOUDFLARE_ZONE_ID` and `CLOUDFLARE_API_TOKEN` (a token that can edit that zone's DNS only). `disable` switches a name off and stops it resolving, telling its server `--why`; `enable` lets it back. |
| `telemetry serve\|stats [--data D]` | The [usage report service](telemetry.md#a-service-of-your-own) itself, which LineageBox's project runs at telemetry.lineagebox.com: its API and public page on port 8091, behind a web server that does HTTPS. Its reports are in `--data`'s `reports.db` (`/data`). `TELEMETRY_COUNTRIES` names DB-IP's address-to-country table, for the reports that ask for their country; `TELEMETRY_STOPPED` makes it take no more reports. `stats` prints what the reports add up to, as the page shows it. |

## Stages, in the order the worker runs them

| Command | What it does |
|---|---|
| `scan` | Records folders and files in the watched folders. Files that disappeared are flagged missing, never deleted. |
| `ingest [--folder F] [--limit N] [--retry-errors]` | Reads each new file once: hash, metadata, fingerprint, thumbnail and preview. `--retry-errors` reads files that failed to decode again. |
| `dedup` | Groups near-duplicates: edited copies, smaller copies, burst shots. |
| `folders` | Reads places, events and dates from folder names (uses Ollama). |
| `faces [--limit N] [--cpu]` | Finds faces in the previews. `--cpu` leaves a graphics card to Ollama. |
| `people [--identify]` | Groups unnamed faces for naming. `--identify` first names faces that clearly match named people. |
| `sharpness` | Measures sharpness, for the Blank and blurry list. |
| `check-files [--all]` | Reads every file whole for damage, and has missing previews made again. `--all` checks files already checked. |
| `index` | Rebuilds the search index. |
| `transcribe [--limit N]` | Transcribes recorded stories, then videos and sound recordings, with the Whisper service. |
| `describe [--folder F] [--limit N] [--videos]` | Describes photos with Ollama. `--folder "Photos/2012/Zoo trip"` does one album. |

## Looking and managing

| Command | What it does |
|---|---|
| `status` | Catalog counts: watched folders, files read and waiting, unique photos, videos, formats and where dates came from. The Status page shows the rest. |
| `https [off]` | Shows the HTTPS certificate in use, or turns HTTPS off. |
| `accounts list` | Lists family accounts. |
| `accounts add <email> [--admin] --person "<name>"` | Adds an account tied to a person in the tree. |
| `accounts disable\|enable\|remove <email>` | Switches an account off or on, or removes it. |
| `accounts sign-out <email>` | Ends an account's sessions. |
| `accounts local-code <email>` | Makes an admin's code for signing in at home without the internet. |
| `accounts invite <email>` | Makes a link for making the account's passkey (one use; 7 days, a day for an admin). |
| `accounts passkeys <email>` | Lists the account's passkeys. |
| `accounts on\|off` | Turns family accounts on or off. |
| `backup` | Copies the catalog now, checks the copy and keeps it with the nightly ones (Settings → Backup's folder). |
| `demo save` | Keeps a [public demo](demo.md) as it is now: a checked copy of the catalog, the data folder and the watched folders, in `data_dir/demo-seed`. |
| `demo reset` | Puts a demo back as `demo save` kept it, deleting every account, change and upload made since. Only with `[demo] enabled` on, and with the web app and the worker stopped. |
| `backup --check <file>` | Reads a copy of the catalog whole and says what it holds: its catalog version, and how many photos, people and named faces. It needs no config or catalog, so it works before a copy is [put back](install.md#backups). |
| `export <file>` | Writes the family tree and what the family said about every photo as one zip, for other programs ([the export format](export.md)). Given a folder, it writes `lineagebox-export-<date>.zip` in it. |

## Running stages by hand, from source

On a first run from source, without the worker:

```sh
python -m lineagebox scan        # seconds
python -m lineagebox ingest      # reads every photo once: the longest step over a network share
python -m lineagebox dedup
python -m lineagebox folders     # needs Ollama
python -m lineagebox faces       # GPU if onnxruntime-gpu is installed, else the processor
python -m lineagebox people
python -m lineagebox describe    # needs Ollama; a few seconds a photo with a graphics card
python -m lineagebox serve
```

On one graphics card, run `faces` and `describe` one after the other: with Ollama running two photos at a time there
may not be room for both models.
