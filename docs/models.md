# Choosing an AI model

LineageBox does most of its AI work with one model in Ollama, the one set on the Settings page (**AI (Ollama)**,
**Model**): it describes photos and videos, counts the people in them, reads folder names, copies out the words of
historical papers and the backs of prints (unless **Model for reading documents** names another one for those), and
reads family notices into the tree (**Read into the family tree**). This page compares the models tried on real family
photos and papers, to help you pick one for your machine. [Setting up Ollama](ollama.md) says how to install Ollama and
set the model.

## In short

- **`qwen3.5:4b`, the default.** About 4 GB of memory: a small graphics card, or a NAS or small PC with 8 GB on its
  processor alone (slowly). It read the dates on the backs of prints and counted the people in photos as well as any
  model tried. In family notices it finds fewer of the relationships than the larger models and gets more of them
  wrong; you see every one before anything changes.
- **`qwen3.5:9b`.** For a graphics card with 8 GB or more. The best at family notices (234 of 262 relationships, 11
  wrong), taking twice as long over them as `qwen3.5:4b`.
- **`ministral-3`.** It found the most life events in family notices, but read the fewest dates on the backs of
  prints, and counted people right less often than `qwen3.5` (every count it was sure of was right, though).
- **`gemma3:4b` and `gemma3:12b`**, from Google, under Google's own terms. Both read fewer dates on the backs of prints
  than `qwen3.5`. `gemma3:4b` is the fastest, but it was wrong about how many people were in half the photos while
  sure of it, and read family notices worst. `gemma3:12b` read family notices a little better than `qwen3.5:4b`,
  with fewer wrong, in more than twice the memory.

## Memory and download

| Model | Download | Memory while it works | License |
|---|---|---|---|
| `qwen3.5:4b` (the default) | 3.3 GB | 3.7 GB | Apache-2.0 |
| `qwen3.5:9b` | 6.6 GB | 6.2 GB | Apache-2.0 |
| `ministral-3` | 6.0 GB | 7.5 GB | Apache-2.0 |
| `gemma3:4b` | 3.3 GB | 3.3 GB | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) |
| `gemma3:12b` | 8.2 GB | 8.6 GB | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) |

**Memory while it works** is what Ollama held for the model with room for one photo or text at a time (Ollama's
8,192-token context), on a graphics card or, without one, in the machine's own memory. Leave at least 1.5 GB more
free: Ollama needs room beside the model as it loads it, and stops it part way without. Each more photo at a time
(**Photos at a time**, with `OLLAMA_NUM_PARALLEL`) needs some more.

## How right they were

| | `qwen3.5:4b` | `qwen3.5:9b` | `ministral-3` | `gemma3:4b` | `gemma3:12b` |
|---|---|---|---|---|---|
| **Backs of prints:** dates read right, of 71 | 69 | 69 | 58 | 64 | 64 |
| Backs told right as having more on them than a date, of 71 | 70 | 71 | 70 | 71 | 70 |
| **Photos:** people counted right in the description, of 20 | 20 | 20 | 20 | 19 | 20 |
| People counted right when asked to count carefully, of 20 | 19 | 19 | 13 | 10 | 16 |
| Counts it was 80% sure of, and right | 17 of 17 | 17 of 18 | 10 of 10 | 10 of 19 | 15 of 18 |
| **Family notices:** people found, of 280 | 262 | 271 | 269 | 232 | 266 |
| Relationships found right, of 262 | 209 | 234 | 224 | 143 | 218 |
| Relationships wrong | 26 | 11 | 23 | 68 | 15 |
| Life events found right (births, deaths, burials, weddings, work), of 75 | 64 | 69 | 72 | 63 | 69 |

What the rows mean:

- **Backs of prints:** the handwriting on the backs of prints scanned with a FastFoto, read by
  [Backs of prints](user-guide.md#dates): dates written every way people write them (`2-19-77`, `11-89`,
  `4th of July wk 1989`), upside down and sideways, and the date a lab printed on APS prints. "More than a date" is a
  name, a place or other words, which keep the back from being removed.
- **Photos:** 20 scanned prints of one to four people, counted by eye. Each description has a count of the people
  in the photo; where the faces found don't add up to it, the AI is asked again for a careful count of that photo
  alone. That is the one Cleanup's **Faces missed** and **No faces found** go by, and only when the AI is 80% sure of
  it or more: being sure when it was wrong matters more than how often it was sure.
- **Family notices:** 24 texts: 12 made up (wedding, birth, engagement and anniversary announcements, a Bible's
  family record, notes, a letter, a death certificate, a memorial card, a divorce, an immigrant's story and an
  obituary) and 12 real ones (eleven obituaries and death notices from the 1960s to the 1990s, and a page of a family
  history book), with everyone in them, how they are related and when they were born, died and married written down
  by hand. **Relationships wrong** are links the text doesn't say (a grandson made a son, guests made family). **Read
  into the family tree** shows each one to tick before the tree changes, so a wrong one costs a click, a missed one
  typing it in.

## How fast

Seconds each, with a desktop graphics card with 12 GB of memory, the model already loaded:

| | `qwen3.5:4b` | `qwen3.5:9b` | `ministral-3` | `gemma3:4b` | `gemma3:12b` |
|---|---|---|---|---|---|
| Describing a photo | 3.4 | 4.8 | 4.1 | 2.5 | 5.7 |
| Counting the people in a photo | 0.7 | 0.9 | 0.9 | 0.6 | 0.8 |
| Describing a video (4 frames) | 4.0 | 7.9 | 6.5 | 3.1 | 7.1 |
| Reading the back of a print | 1.1 | 1.4 | 2.3 | 1.6 | 2.8 |
| Reading a family notice | 9.6 | 19 | 17 | 8.5 | 18 |

On a desktop processor alone, without a graphics card (the model held in the machine's own memory):

| | `qwen3.5:4b` | `qwen3.5:9b` | `gemma3:4b` |
|---|---|---|---|
| Describing a photo, seconds | 41 | 99 | 30 |
| Memory | 3.7 GB | 6.8 GB | 3.3 GB |

Loading the model took about 30 seconds more, once: Ollama keeps it loaded while photos keep coming.

A NAS's processor is slower than a desktop's, often by several times: a 20,000-photo library described at a minute a
photo takes two weeks. LineageBox describes in the background, and everything else works while it does; **When the
AI may describe** on the Settings page keeps it to the hours the machine is free.

## Changing the model

- **Describing again.** Descriptions are kept per model, so changing the model describes every photo again with the
  new one (going back to an old model doesn't).
- **Read into the family tree** has instructions tuned for each model: `ministral-3` has its own, and every other
  model reads by those tuned with `qwen3.5`.
- **Another model for one job.** **Model for reading documents** reads historical papers and the backs of prints with
  another model (a larger one is worth the wait for handwriting), and **Describe again** on a photo can name another
  model for those photos.

## How it was tested

On 2026-12-04, with Ollama 0.40.21 on a desktop PC with a 12 GB graphics card, each model at Ollama's own 4-bit
download, every text and photo read once as LineageBox reads them (the same instructions, answer forms and settings).
A different machine will be faster or slower, and the order of the models is what to go by. Small differences are
within what a change of wording does: `qwen3.5:4b` found 222 relationships with instructions that differed from those
it has only in three example names, and 209 with these. A small model reads one text quite differently for a word, and
a text of a dozen relatives read wrong moves the total that much.
