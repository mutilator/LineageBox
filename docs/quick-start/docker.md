# Quick start: everything on one machine

This guide sets up LineageBox and its AI helpers together in Docker, on one NAS, home server or PC. It takes about 15
minutes, plus the downloads. Then the library is cataloged in the background.

If you also have a desktop PC with a graphics card, the AI runs much faster there. See
[A NAS, plus a PC with a graphics card](nas-and-pc.md) instead.

## 1. Install Docker

You need Docker with Compose v2, on x86-64 or 64-bit ARM:

- **Linux:** [Docker Engine](https://docs.docker.com/engine/install/).
- **Synology, QNAP, Unraid, TrueNAS:** the NAS's own Docker or Container Manager package, with SSH turned on.
- **Windows or macOS:** [Docker Desktop](https://www.docker.com/products/docker-desktop/). It works, but every
  client looks like the same internal address, so the home-network check can't tell devices apart. A Linux machine is
  better for a long-running install.

Check that it works: `docker compose version`.

## 2. Get LineageBox

**The easy way:** LineageBox's `compose.yaml` starts the [setup wizard](../install.md#the-setup-wizard), which writes
the compose file for you. In the folder LineageBox will live in (with `sudo` before `docker` on most NASes):

```sh
curl -fsSLO https://raw.githubusercontent.com/mutilator/LineageBox/main/compose.yaml
docker compose up -d
docker compose logs -f web
```

In Windows PowerShell, type `curl.exe` in place of `curl`.

Open the address it prints. The wizard covers steps 2 to 5: it finds your folders and who owns them (on Docker
Desktop, which hides them from it, you type their paths), asks where the
AI runs, and saves the new `compose.yaml` in place of its own. Start that the same way, `docker compose up -d`, and
LineageBox takes the wizard's place. Then carry on at step 6. The wizard is also online, at
[demo.lineagebox.com/setup](https://demo.lineagebox.com/setup/), where you type the paths and download the file.

By hand instead, with your settings in a `.env` file:

```sh
git clone https://github.com/mutilator/LineageBox lineagebox
cd lineagebox
cp .env.example .env
```

## 3. Say where your photos are

Open `.env` in a text editor and set:

```sh
PHOTOS=/volume1/photo        # the folder with your photos and videos (default: ./photos, next to this file)
TZ=Europe/London             # your time zone, for dates and the describing hours
PUID=1000                    # who owns those photos: `id -u` and `id -g` give your own
PGID=1000
```

Keep all your photos and videos inside that one folder. If they are in several places, see
[a folder of this machine](../install.md#a-folder-of-this-machine). LineageBox runs as that user, not as root, and
only reads this folder, except for 720p copies of videos browsers can't play and for what you ask of it (Cleanup,
Reorganize folders, uploads, and the settings and buttons that write into or beside files). The folder must be there
already ([users and permissions](../install.md#users-and-permissions)).

To try LineageBox out first, leave `PHOTOS` as it is and copy a few hundred photos into the `photos` folder next to
`.env`.

Photos on another NAS or a Windows share? See [network shares](../install.md#a-network-share-smbcifs).

## 4. Turn on the AI helpers

Still in `.env`, add Ollama (photo descriptions) and Whisper (what is said in videos) to the compose files, after
`compose.manual.yaml`:

```sh
COMPOSE_FILE=compose.manual.yaml:compose.ollama.yaml:compose.whisper.yaml
```

On Windows, separate them with `;` instead of `:`.

- **With an NVIDIA graphics card:** install the
  [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html),
  then add `:compose.ollama-nvidia.yaml` to the end.
- **With an AMD graphics card** (x86-64, supported by ROCm): add `:compose.ollama-amd.yaml` instead.
- **Without a graphics card:** this still works, but slowly. Pick a small model in step 6.
- **No AI at all:** leave `COMPOSE_FILE` as it was. What the AI does is then missing (descriptions, transcripts, folder
  names, search by meaning, reading family notices, papers and backs of prints); everything else works.

## 5. Start it

```sh
docker compose up -d
```

The first start downloads the images, which takes a few minutes. Later starts take seconds. New versions are installed
from the Status page ([updating](../install.md#updating-and-backups)).

Open **http://&lt;this machine's address&gt;:8000** in a browser. Use `http://localhost:8000` on the machine itself.
It opens on **Getting started**: the steps below and the next ones, each ticked off once it is done.

## 6. Pick your photos and the AI model

On the **Settings** page:

1. **Watched folders → Watch another folder:** open `local`, go to the folder with your photos and press **Watch**.
   You can watch more than one folder.

   ![Settings, Watch another folder: 1 the photo folders LineageBox sees, 2 the folder with your photos, 3 Watch](../screenshots/settings-folders.png)

2. **AI (Ollama):** press **Download qwen3.5:4b to Ollama**. That model is a 3.3 GB download and works in about 4 GB
   of memory, on a graphics card or, more slowly, on the processor alone (about 40 seconds a photo on a desktop
   processor). Without a graphics card it needs about 5 GB of the machine's memory free: with less, Ollama's model is
   stopped as it loads. With a graphics card of 8 GB or more, set **Model** to `qwen3.5:9b` first, then download that:
   it reads family notices into the tree better. [Choosing an AI model](../models.md) compares them.

   ![Settings, AI (Ollama): where Ollama is, the model, Check the connection and Download](../screenshots/settings-ai.png)

   Then press **Download nomic-embed-text to Ollama** too: a small model (274 MB) for search by meaning, so that
   "kids sledding" finds "children on a snowy hill".

3. Optional: **Whose photos**, e.g. "a family in Oregon, USA". This helps the AI read place names in folder names.

## 7. Let it work

The **Status** page shows what the worker is doing and how far it has got. It refreshes itself. The first pass:

1. **Reads every photo once** to make previews and thumbnails. Afterwards LineageBox works from those, not from the
   originals. A big library takes hours. Photos appear in **Folders** and **Timeline** as they are read.
2. **Looks for faces**, on this machine's processor: about one photo a second on a small ARM board, faster on a PC.
   The face models (about 280 MB) are downloaded the first time.
3. **Transcribes videos** once Whisper has downloaded its models.
4. **Describes each photo** with the AI. With a graphics card this takes a few seconds a photo. On a processor alone it
   can take a minute or more, so a big library takes weeks. **Settings → Schedule** can limit it to the night.

After that, the worker looks for new photos every hour. Every stage can be stopped and picks up where it left off.

## 8. What to do next

1. **Name people.** **Name faces** (in the menu) asks about groups of faces that look like one person, those in the
   most photos first. Type a name. Then, on the **People** page, press **Find more photos of these people**.
2. **Start the family tree.** On your own person's page, mark **This is me**, then add parents, partners, children
   and siblings. LineageBox works out everyone else's relationship to you. Already have a tree in Ancestry, FamilySearch
   or Gramps? Export it as GEDCOM and use **Family → Family tree programs → Import**.
3. **Invite the family.** Give LineageBox a public name with HTTPS ([remote access](../remote-access.md)), then set up
   [family accounts](../family-accounts.md). Each relative signs in with Google or a passkey and sees their own branch
   and its photos.

Also try **Search** ("dog", "snow 2014", someone's name), and **Cleanup** for duplicates and blurry shots. Press **?** on
any page to see what it does and its keyboard shortcuts. The [user guide](../user-guide.md) covers every page. Before
updating, [back up the catalog](../install.md#updating-and-backups).

## If something goes wrong

- `docker compose ps` shows whether the containers are running and healthy.
- `docker compose logs -f worker` (or `web`, `ollama`, `whisper`) shows what they are doing.
- A red note on the Status page names the problem. **Check the connection** on the Settings page tells you more.
- See [troubleshooting](../troubleshooting.md).
