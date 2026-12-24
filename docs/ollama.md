# Setting up Ollama: descriptions of photos and videos

LineageBox sends each photo, and a few frames of each video, to [Ollama](https://ollama.com) running a model that can look at pictures. It keeps what the model answers: a description, tags, the setting, the season, any text in the picture. That is what lets a search for "snow", "birthday cake" or "goat" find photos. Ollama also reads folder names ("Emma5thBirthday", "GrandCanyon2019") for places, events and dates.

Ollama can run in three places:

| Where | Good for |
|---|---|
| [Another machine with a graphics card](#on-another-machine) | Fast. A desktop PC that is on in the evenings is enough. |
| [In Docker, next to LineageBox](#in-docker-next-to-lineagebox) | No other machine. Fast with a graphics card in the LineageBox machine, slow without one. |
| [Nowhere: turned off](#turning-it-off) | Everything else works; there are just no descriptions. |

## Which model

The model must be able to look at pictures (a "vision" model). LineageBox checks this:

- **Check the connection** on the Settings page says whether Ollama has the model and whether the model can look at pictures.
- The Status page shows a red note when it can't, or when Ollama answers every photo with an error.

| Model | Download | License | Notes |
|---|---|---|---|
| `qwen3.5:4b` (the default) | 3.3 GB | Apache-2.0 | About 4 GB of memory, on a small graphics card or a processor alone. Read the dates on the backs of prints and counted the people in photos as well as any model tried. |
| `qwen3.5:9b` | 6.6 GB | Apache-2.0 | For a graphics card with 8 GB or more: the best at reading family notices into the tree, at about half the speed. |
| `ministral-3` | 6.0 GB | Apache-2.0 | Found the most life events in family notices, but read fewer dates on the backs of prints and counted people less well. |
| `gemma3:12b` | 8.2 GB | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) | Read fewer dates on the backs of prints than `qwen3.5`, and slower. |
| `gemma3:4b` | 3.3 GB | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) | Small and fast, but often wrong about how many people are in a photo, and sure of it. |

[Choosing an AI model](models.md) puts them side by side: the memory each needs, how often each was right and how
fast, on real family photos, backs of prints and family notices.

On a processor alone, the model is held in the machine's own memory, with room to work beside it: plan on the
download's size and at least 1.5 GB more free. When that was tested, `qwen3-vl:2b`, a 1.9 GB download, didn't fit in a
container limited to 2.4 GB: Ollama turns part of the model into a larger form as it loads, and the limit stopped it
part way. Status then says the model was killed and most likely ran out of memory. On a machine that runs other things
too, a memory limit on Ollama's container (`mem_limit` in a compose override) keeps that from stopping them instead.

Each model comes with its own license, which applies to how you use it. The model's page on [ollama.com](https://ollama.com/library) names it.

**Reading documents.** The words of historical papers (letters, certificates, deeds: the user guide's
[Historical papers](user-guide.md#historical-papers)) are copied out page by page by the same model, or by another
one set as **Model for reading documents** on the same panel. Tried on real scanned family papers: `ministral-3` read
typed pages right in a few seconds each, but misread a handwritten date, which it marked as a line it wasn't sure
of; `qwen3.8:27b` read the date right, at about a minute a page. On the handwritten backs of 71 prints, `qwen3.5:4b`
and `qwen3.5:9b` read 69 dates right and `ministral-3` 58 ([Choosing an AI model](models.md)). For a box of
handwritten letters, a larger model is worth the wait; it only reads what isn't read yet.

You set the model on the Settings page (**AI (Ollama)**, **Model**). Changing it describes every photo again with the new one. Descriptions are kept per model, so going back to the old model doesn't redo them. A photo someone had described again with another model (below) keeps that description.

## Describing again

**Describe again**, on a photo's page under the AI's description, or for the ticked photos in the bar at the foot of a folder, a tag, a search or a list from Status, puts photos on the worker's list. The worker describes them before the rest, on its next pass (it starts one at once), as soon as describing is allowed (**When the AI may describe**) and Ollama answers. Status lists how many are waiting.

- Admins can name another model in the box beside the button, picked from the models Ollama has that can look at pictures: try a bigger model on the photos the usual one got wrong. A model Ollama doesn't have, or one that can't see, has its photos dropped from the list, with a line in Status's activity saying why; an error Ollama answers about it (busy, restarting) only makes them wait.
- The worker spends up to 20 minutes of each pass on them (and as long on search by meaning), then starts the next pass at once while some are left, so that a thousand photos asked for don't hold up its other work for hours.
- Sound recordings are never described, even ticked with photos.
- Family members may ask too, for the photos they see, with the usual model.
- What people did stays: the family's caption, and the tags people gave or took off (one taken off is never given back). Only the AI's own description and tags change.

## Search by meaning

A second, small model reads every description (and the family's captions), so that a search finds what its words mean, not only the words themselves: "kids sledding" finds "children on a snowy hill", and each photo's page shows **More like this**. It is set on the Settings page as **Model for search by meaning**, and downloaded with its own button there (or `ollama pull nomic-embed-text`).

| Model | Download | License | Notes |
|---|---|---|---|
| `nomic-embed-text` (the default) | 274 MB | Apache-2.0 | The most accurate of those tried. About 0.06 s a description on a desktop processor alone, so a 20,000-photo library takes about 20 minutes even without a graphics card. |
| `all-minilm` | 46 MB | Apache-2.0 | Three times as fast and a sixth of the size; finds a little less. |
| `mxbai-embed-large` | 670 MB | Apache-2.0 | About as accurate as nomic-embed-text, and slower. |

How it works:

- The worker reads new and changed descriptions on each pass, in the describing hours, while Ollama answers. Status shows how many are waiting. Changing the model reads them all again.
- A search asks Ollama what its words mean, and waits at most 2.5 seconds. When Ollama is off or slow, the search finds words only, as before, and asks again a minute later. Names, family words and years in a search are never read for their meaning: they must be in the photo, as they must for words alone.
- LineageBox keeps every photo's meaning in memory, to compare a search with all of them at once: about 3 KB a photo (60 MB for 20,000, with nomic-embed-text). A model changed lets the last one's go; one replaced under the same name by a version whose numbers don't match has every photo read again.
- Leave the model empty to switch search by meaning off. Search then finds words only.

## On another machine

1. **Install Ollama** from [ollama.com/download](https://ollama.com/download) (Windows, macOS or Linux).
2. **Let other machines reach it.** By default Ollama only answers its own machine. Set the environment variable `OLLAMA_HOST` to `0.0.0.0`, then restart Ollama:
   - **Windows:** *Settings → System → About → Advanced system settings → Environment Variables*. Add a user variable `OLLAMA_HOST` = `0.0.0.0`, then quit Ollama from the tray and start it again.
   - **macOS:** `launchctl setenv OLLAMA_HOST 0.0.0.0`, then restart the Ollama app.
   - **Linux** (installed as a service): `sudo systemctl edit ollama`, add the two lines below, then `sudo systemctl restart ollama`.

     ```ini
     [Service]
     Environment="OLLAMA_HOST=0.0.0.0"
     ```
3. **Open the firewall** for TCP port 11434, for your home network only. On Windows, in an administrator PowerShell (use your own network's range):

   ```powershell
   New-NetFirewallRule -DisplayName 'Ollama (TCP 11434)' -Direction Inbound -Protocol TCP -LocalPort 11434 -Profile Private -RemoteAddress 192.168.1.0/24 -Action Allow
   ```
4. **Point LineageBox at it:** `OLLAMA_URL=http://<that machine's address>:11434` in `.env`, or the **Address** on the Settings page.
5. **Download the model:** **Download qwen3.5:4b to Ollama** on the Settings page, or `ollama pull qwen3.5:4b` on that machine; and `nomic-embed-text` the same way, for [search by meaning](#search-by-meaning). The Status page's **Downloads** shows progress for downloads started from LineageBox.

Good to know:

- **More photos at once.** Set `OLLAMA_NUM_PARALLEL=2` on the Ollama machine, the same way as `OLLAMA_HOST`, and **Photos at a time** to 3 in LineageBox. When this was tested, 2 slots described photos about 1.7 times as fast as one; each slot needs some more graphics memory.
- **When the machine sleeps** or is off, descriptions wait. LineageBox checks every 5 minutes whether Ollama is back. **When the AI may describe** on the Settings page can limit describing to the hours the machine is free, such as nights.
- **Sharing with other programs** (such as Open WebUI) is fine. LineageBox leaves Ollama's context size at its default, so Ollama doesn't reload the model each time a request comes from the other program.

## In Docker, next to LineageBox

The [setup wizard](install.md#the-setup-wizard) writes Ollama into its compose file when you choose **Here, in Docker**, with the graphics card you pick: then only step 3 is left. Set up by hand, with `.env`:

1. In `.env`, add the Ollama file to the compose files. On Windows, separate them with `;` instead of `:`.

   ```sh
   COMPOSE_FILE=compose.manual.yaml:compose.ollama.yaml
   ```
2. `docker compose up -d`. LineageBox uses this Ollama, at `http://ollama:11434`, unless an address was already saved on the Settings page. If one was, change it there to `http://ollama:11434`.
3. **Download the model:** press **Download qwen3.5:4b to Ollama** on the Settings page and follow it under **Downloads** on the Status page. Or run `docker compose exec ollama ollama pull qwen3.5:4b`. Do the same for `nomic-embed-text`, the small model for [search by meaning](#search-by-meaning). The models are kept in the Docker volume `lineagebox_ollama`.

This Ollama is not published on your network; only LineageBox's containers can reach it. To use it from other machines too, add `ports: ["11434:11434"]` to it in `compose.ollama.yaml`.

**Without a graphics card**, Ollama runs on the processor. That works, but slowly: a NAS processor can take minutes per photo. The default `qwen3.5:4b` is a small model made for it: [Choosing an AI model](models.md#how-fast) has the times. Leave `OLLAMA_NUM_PARALLEL` at 1 and **Photos at a time** at 1 or 2.

**With an NVIDIA graphics card:**

1. Install the NVIDIA driver and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html) on the LineageBox machine, and restart Docker.
2. Add the NVIDIA file:

   ```sh
   COMPOSE_FILE=compose.manual.yaml:compose.ollama.yaml:compose.ollama-nvidia.yaml
   ```
3. `docker compose up -d`. `docker compose logs ollama` says which graphics card Ollama found ("inference compute").

**With an AMD graphics card** (x86-64, a card Ollama supports with ROCm), add `compose.ollama-amd.yaml` instead.

**Updating Ollama:** set `OLLAMA_VERSION` in `.env` to a newer version from [Ollama's releases](https://github.com/ollama/ollama/releases), then `docker compose up -d`.

## More than one graphics card

Ollama uses whichever card has room. To keep it on one NVIDIA card, set two variables on the Ollama machine, the same way as `OLLAMA_HOST`, and restart Ollama:

- `CUDA_VISIBLE_DEVICES`: the card's UUID, from `nvidia-smi -L` (`GPU-1a2b3c4d-...`). Use the UUID rather than a number: Ollama and `nvidia-smi` can number the cards differently.
- `OLLAMA_VULKAN=0`: without it, Ollama finds the other card again through Vulkan.

Ollama's log then lists only that card ("inference compute").

On Windows, `CUDA_VISIBLE_DEVICES` set for your account applies to every program that uses CUDA, not only Ollama. To set it for Ollama alone, put it in the shortcut that starts Ollama when you log on: press Windows+R, open `shell:startup`, and in the properties of **Ollama** change **Target** to this, with your card's UUID:

```bat
cmd.exe /c "set CUDA_VISIBLE_DEVICES=GPU-1a2b3c4d-...&& start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" hidden"
```

Then quit Ollama and open that shortcut. Opened from the Start menu instead, Ollama uses every card again.

The speech-to-text service has its own option, `--gpu` ([whisper.md](whisper.md#on-a-windows-pc-with-an-nvidia-graphics-card)).

## Turning it off

Untick **Describe photos and videos, and read folder names, with AI** on the Settings page. Then:

- nothing is sent to Ollama, and search finds words only;
- descriptions already made stay, and search keeps using them;
- search still finds dates, places and events in folder names, people, and what is said in videos.

Tick it again to carry on where it stopped.

## When something is wrong

**Check the connection**, under the AI's settings, says what it found:

![Check the connection: Ollama answers, but has no models yet](screenshots/ai-check.png)

The Status page shows a red note starting with **Ollama:**. The same note is on the Settings page. What the notes mean:

| The note says | What to do |
|---|---|
| Ollama has no model named … | Press **Download … to Ollama** on the Settings page, or pick a model it has. **Check the connection** lists them. |
| Search by meaning: Ollama has no model named … | Press **Download nomic-embed-text to Ollama** (or the model set) on the Settings page. Until then search finds words only. |
| … can't look at pictures | Pick a vision model (see [Which model](#which-model)). Folder names are still read with it. |
| Describing failed: Ollama answered 500: … | Ollama's own error. Most often the model doesn't fit in memory: pick a smaller one, or fewer **Photos at a time**. Ollama's log has more: `docker compose logs ollama`, or *server.log* in Ollama's folder on Windows. |
| (Status shows Ollama *not answering*) | The machine is asleep or off, the address is wrong, `OLLAMA_HOST` isn't set, or a firewall is in the way. |

The note disappears by itself once a photo is described again.
