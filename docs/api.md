# The API and MCP: AI assistants and scripts

LineageBox has an API and an MCP endpoint, so that an AI assistant (Claude, ChatGPT, Cursor, VS Code and others) or a
script of your own can work with the catalog the way you do on its pages. It can look people up, add them and their
life events and family, make historical papers from scans with each page's words, link people to the pages they are
on, bring in a family tree file and settle its matches, and put right what came in wrong. A family history holds more
than a GEDCOM file can carry, such as its pages, their words, who is on which page and the scans themselves, and the
API covers all of it.

An app works **as the account that let it in**, and never does more than that account could. A family member's app
sees only their part of the family, and only admins' apps do what only admins do (choose folders for files, import
trees, merge people, make backups). Changes to people, life events, family links and papers are listed on **Cleanup →
Recent changes** with an Undo, the same as changes made by hand. An import, an uploaded file and a tree problem marked
fine are not listed and can't be undone: make a backup before an import.

- [Connecting an AI assistant](#connecting-an-ai-assistant)
- [What an app may do](#what-an-app-may-do)
- [A token for a script](#a-token-for-a-script)
- [The tools](#the-tools)
- [Example: a scanned family history](#example-a-scanned-family-history)
- [How apps sign in](#how-apps-sign-in)
- [The MCP endpoint](#the-mcp-endpoint)
- [The API](#the-api)

## Connecting an AI assistant

The MCP endpoint is LineageBox's address followed by `/mcp`, for example `https://photos.example.com/mcp`. The
**Connected apps** page (in the round button's menu at the top) shows the exact address and has a Copy button.

1. In the assistant, add a connector, also called a custom connector or MCP server, with that address:
   - **Claude** (claude.ai and the desktop app): Settings → Connectors → Add custom connector.
   - **Claude Code**: `claude mcp add --transport http lineagebox https://photos.example.com/mcp`, then `/mcp` in
     Claude Code to sign in.
   - Other assistants: wherever they add a remote MCP server ("Streamable HTTP").
2. The assistant opens LineageBox in your browser. Sign in as usual, then pick **Look only** or **Look and make
   changes**, and press **Let it in**. You go back to the assistant, which is now connected.
3. Ask it to do things: "Who were my great-grandparents on my mother's side?", or "Read these scans of my grandmother's
   letters and add them as papers, with who they mention".

The assistant has to be able to reach the address. An assistant that runs in the cloud, such as claude.ai, needs
LineageBox's address on the internet, with HTTPS ([Remote access and HTTPS](remote-access.md)). An assistant on your
own computer, such as Claude Desktop or Claude Code, can also use its address at home.

For safety, an app can only be let in soon after you sign in: within 15 minutes, or 3 hours after your very first
sign-in (the same rule as for adding a passkey). If it has been longer, the page offers **Sign out and in again**,
and then brings you back to it.

## What an app may do

- **Look only** lets it read the family tree, the historical papers, the photos' files (their paths and ids) and how
  many photos each person is in. It can't change anything.
- **Look and make changes** lets it also add and change people, life events, family links and papers, and add files.
  Changes to people, life events, family links and papers show on **Cleanup → Recent changes**, where they can be
  undone. The answer to each includes its `undo` id, which the app can undo itself with `undo_change` (a member's app
  for 30 minutes; after that an admin can undo it on that page).
- Bringing in an import (`apply_import`), putting a file in the library (`upload_file`) and marking a tree problem fine
  (`family_check_ok`) have no undo. The way back from an import is a backup made before it (`make_backup`), which also
  loses everything done since.
- It sees and changes only what the account does. A member's app sees their part of the family
  ([access control](access-control.md)), and a member's files go into their own uploads folder. The admins' tools
  (folders, imports, merges, removals, backups, the worker's queue) are hidden from members' apps.
- **Connected apps** lists the apps and tokens you let in, with when each was last used. **Revoke** stops one at
  once. Admins also see everyone else's, and can take them back too.
- Without family accounts, nobody signs in. Whoever is on the home network lets an app in for the whole house, and it
  works only from the home network, as the site does. Once family accounts are turned on, such tokens stop working.
- A [public demo](demo.md) has no API: its visitors can't connect apps.

## A token for a script

A program of your own can use the API with a token made by hand. On **Connected apps**, under **A token for a
script**, give it a name, pick what it may do, and press **Make a token**. The token is shown only once: copy it and
keep it as you would a password. It starts with `lbt_` and lasts until you revoke it.

Send it with every request, in the `Authorization` header:

```sh
curl -H "Authorization: Bearer lbt_..." https://photos.example.com/api/v1/me
curl -H "Authorization: Bearer lbt_..." "https://photos.example.com/api/v1/people?q=anna+miller"
```

In Python:

```python
import httpx

lb = httpx.Client(base_url="https://photos.example.com/api/v1",
                  headers={"Authorization": "Bearer lbt_..."}, timeout=120)
anna = lb.get("/people", params={"q": "anna miller"}).json()["people"][0]
print(lb.get(f"/people/{anna['id']}").json()["events"])
```

## The tools

Each tool is both an address of the API and a tool of the MCP endpoint, and takes the same arguments by the same
names. Ids in an address (`{person_id}`) are given there. The rest go in the query for a `GET`, or as a JSON object in
the body for a `POST`. The MCP endpoint lists each tool with its JSON schema, and `GET /api/v1/...` answers with JSON.
"Changes" tools need a token that may make changes; "admins" tools are only for admins' apps.

| Tool | Address | | What it does |
|---|---|---|---|
| `about` | `GET /api/v1/me` | looks | Who the app acts as, what its token may do, how much it sees |
| `find_people` | `GET /api/v1/people` | looks | People by words of any of their names (`q`), or by a GEDCOM `uid` |
| `get_person` | `GET /api/v1/people/{person_id}` | looks | Names, events (with the papers cited), parents, partners, siblings, children, papers and pages, life story and notes |
| `add_person` | `POST /api/v1/people` | changes | Someone new, even when someone else has the name (with their file's `uid`, taken from someone they were mistaken for) |
| `update_person` | `POST /api/v1/people/{person_id}` | changes | Their name, how it splits, sex, life story, notes (`add_to_notes` adds to them) |
| `add_name` | `POST /api/v1/people/{person_id}/names` | changes | A birth, married or other name, kept whole |
| `remove_name` | `POST /api/v1/names/{name_id}/remove` | changes | Take another name off |
| `merge_people` | `POST /api/v1/people/{person_id}/merge` | changes, admins | Two who are one: everything goes to `into` |
| `remove_person` | `POST /api/v1/people/{person_id}/remove` | changes, admins | Someone added by mistake |
| `save_event` | `POST /api/v1/people/{person_id}/events` | changes | A life event, by GEDCOM tag, cited to a paper with `paper_id`; or, with its `id` (or a second birth or death), a change to one that is there |
| `delete_event` | `POST /api/v1/events/{event_id}/remove` | changes | Delete a life event |
| `move_event` | `POST /api/v1/events/{event_id}/move` | changes | Give a life event to someone else (people an import took for one) |
| `link_family` | `POST /api/v1/people/{person_id}/family` | changes | `other_id` is their father, wife, adopted son, friend... |
| `unlink_family` | `POST /api/v1/family/unlink` | changes | Take a family link off |
| `set_parent_kind` | `POST /api/v1/family/kind` | changes | Born to, adopted by or fostered by |
| `family_checks` | `GET /api/v1/family/checks` | looks | Cleanup → Family tree's problems: impossible dates, loops, one parent, maybe twice... |
| `family_check_ok` | `POST /api/v1/family/checks/ok` | changes, admins | A problem that is fine as it is (no undo) |
| `find_files` | `GET /api/v1/files` | looks | Files under a folder, with their photo ids once the worker has read them |
| `upload_file` | `POST /api/v1/files` | changes | A file into the library (admins pick the folder: `into`) |
| `check_for_new_files` | `POST /api/v1/worker/check` | changes | Ask the worker to look for new files now |
| `worker_status` | `GET /api/v1/status` | looks, admins | What the worker has left, stage by stage |
| `find_papers` | `GET /api/v1/papers` | looks | Papers whose words match, with the lines that do; or all of a kind |
| `get_paper` | `GET /api/v1/papers/{paper_id}` | looks | What a paper is, its pages and their words (`from_page` to `to_page`), who it names and on which pages |
| `make_paper` | `POST /api/v1/papers` | changes | A paper made of scans, in order, with each page's words |
| `update_paper` | `POST /api/v1/papers/{paper_id}` | changes | Its kind, title, date, writer, recipient, summary |
| `set_page` | `POST /api/v1/papers/{paper_id}/pages/{n}` | changes | One page's words (empty clears them), or that it is blank (`false`: it isn't, and the AI reads it again) |
| `add_paper_pages` | `POST /api/v1/papers/{paper_id}/pages` | changes | More scans after its last page |
| `link_people_to_paper` | `POST /api/v1/papers/{paper_id}/people` | changes | Who it tells of, and the pages each is on |
| `unlink_person_from_paper` | `POST /api/v1/papers/{paper_id}/people/{person_id}/remove` | changes | It isn't about them |
| `cite_paper` | `POST /api/v1/papers/{paper_id}/citations` | changes | It is a record of someone, or of one of their events |
| `find_moments` | `GET /api/v1/moments` | looks | The Historical page's moments: immigration, service, offices, land, honors, weddings |
| `start_import` | `POST /api/v1/imports` | changes, admins | Read a GEDCOM file and match its people (changes nothing yet) |
| `get_import` | `GET /api/v1/imports/{import_id}` | looks, admins | Its matches, and the checks to settle before it comes in |
| `choose_in_import` | `POST /api/v1/imports/{import_id}/choices` | changes, admins | Who they are here; doubts and clashes settled |
| `apply_import` | `POST /api/v1/imports/{import_id}/apply` | changes, admins | Bring it in (no undo: make a backup first) |
| `undo_change` | `POST /api/v1/changes/{change_id}/undo` | changes | Put back what one change did |
| `make_backup` | `POST /api/v1/backups` | changes, admins | A checked copy of the catalog, now |

The tools that change something that is there (`update_person`, `save_event`, `update_paper`, `link_people_to_paper`)
change only what they are given. What is left out stays as it is, and an empty text (or an empty list of pages: the whole
paper) clears it. A new `name` is split into given names and surname at its last word, unless they are sent too.

`get_import`'s answer explains its choices. Each is a key and a value:

- `"<xref>": "new"`, a person's id, or a name one person has here: who someone in the file is.
- `"confirm:<xref>": "<id>"`: a match with doubts is right.
- `"not:<xref>": "<id>"`: they aren't that person, so they come in as someone new.
- `"resolve:<xref>:<key>": "<choice>"`: how a clash is settled, with the check's `key` and one of its choices.

These are the same choices as on the import's page ([the family tree](user-guide.md#the-family-tree)).

## Example: a scanned family history

These are the steps an assistant follows to bring in a scanned book, letters or an obituary (the MCP endpoint gives it
the same steps when it connects). Using the API from a script, they go like this, for an admin's token:

```python
import pathlib

book = pathlib.Path("scans")              # page-001.tif, page-002.tif ...
lb.post("/backups")                        # a backup first
for scan in sorted(book.glob("*.tif")):    # 1. the scans, into a folder of the library
    lb.post("/files", params={"path": scan.name, "into": "photos/Family history/The Miller book"},
            content=scan.read_bytes())
lb.post("/worker/check")

# 2. once the worker has read them (each has an image_id, ready true)
files = lb.get("/files", params={"folder": "photos/Family history/The Miller book"}).json()["files"]
pages = [f["image_id"] for f in files]

# 3. a paper of chapter one: pages 1 to 12, each page's words as read from it (words_of_each_page: your reading)
chapter = lb.post("/papers", json={
    "image_ids": pages[:12], "kind": "Book or booklet", "title": "The first generation", "written": "1954",
    "summary": "John Miller's family, from Bremen to Illinois.",
    "pages": [{"words": text} for text in words_of_each_page[:12]]}).json()["paper_id"]

# 4. its people, from a GEDCOM file made of the book
started = lb.post("/imports", json={"gedcom": pathlib.Path("millers.ged").read_text(),
                                    "file_name": "millers.ged"}).json()
look = lb.get(f"/imports/{started['import_id']}").json()      # unsure matches and checks to settle
lb.post(f"/imports/{started['import_id']}/choices", json={"choices": {"@I12@": "new"}})
lb.post(f"/imports/{started['import_id']}/apply")

# 5. who is on which page, and the paper cited for what it tells
john = lb.get("/people", params={"uid": "0f6b..."}).json()["people"][0]
lb.post(f"/papers/{chapter}/people", json={"people": [{"person_id": john["id"], "pages": [1, 2, 7]}]})
lb.post(f"/people/{john['id']}/events", json={"tag": "IMMI", "date": "1851", "place": "New York",
                                              "note": "came over from Bremen", "paper_id": chapter})
```

Words given for a page are kept as the family's: the AI reading of papers never reads that page again. A new paper given
a summary, or any paper given `card_done`, is not summed up by the AI either, nor are its people guessed. When giving an
existing paper a summary with `update_paper`, send `card_done` with it. A summary holds 1,000 characters. A paper is made
of up to 500 scans at once, and `add_paper_pages` puts more after them. A file sent twice is kept once, and the answer
says `already`.

## How apps sign in

Apps sign in with OAuth 2.1: the authorization code flow, with PKCE (`S256`, required), and apps register
themselves. This is what MCP clients expect, so they need nothing set up by hand.

- An API or MCP request without a good token is answered `401` with
  `WWW-Authenticate: Bearer resource_metadata="https://photos.example.com/.well-known/oauth-protected-resource/mcp"`
  ([RFC 9728](https://www.rfc-editor.org/rfc/rfc9728)). That is the MCP endpoint's; for an API request the address ends
  at `oauth-protected-resource`, without `/mcp`.
- `GET /.well-known/oauth-protected-resource` (and `.../mcp`) names the authorization server: LineageBox itself.
  `GET /.well-known/oauth-authorization-server` ([RFC 8414](https://www.rfc-editor.org/rfc/rfc8414)) lists its
  endpoints, and the scopes `read` and `write`.
- `POST /oauth/register` ([RFC 7591](https://www.rfc-editor.org/rfc/rfc7591)) takes the app's `client_name` and
  `redirect_uris` and answers with its `client_id`. There is no client secret. A redirect URI must be `https`,
  `http` on this computer (`localhost`, `127.0.0.1` or `[::1]`, on any port), or an app's own scheme. Pages
  (`javascript:`, `data:` and the like) are refused. An app that nobody lets in within a day is forgotten.
- `GET /oauth/authorize` with `response_type=code`, `client_id`, `redirect_uri`, `code_challenge`,
  `code_challenge_method=S256`, `state` and `scope` is the page where the person signs in and lets the app in. They
  go back to `redirect_uri` with `code`, `state` and `iss`, or with `error=access_denied`, `state` and `iss`.
- `POST /oauth/token` (a form, or JSON) trades the code with `grant_type=authorization_code`, `code`,
  `redirect_uri`, `client_id` and `code_verifier`. A code works once, within 10 minutes. The answer has an
  `access_token` (`lba_...`, good for 8 hours) and a `refresh_token` (`lbr_...`). With
  `grant_type=refresh_token`, `refresh_token` and `client_id`, it gives new ones, and the refresh token sent is then
  used up. A used one sent again after half a minute ends the app's access, because someone else may have a copy: the
  person connects the app again. A refresh token lasts 60 days from when it was last used.
- Registering, and trading codes and refresh tokens, are limited to 60 an hour from one address.

LineageBox keeps only SHA-256 hashes of codes and tokens. A token is looked up on every request, so one taken back
stops at once, as does every token of an account that is turned off or removed.

## The MCP endpoint

`/mcp` is MCP's Streamable HTTP transport (versions 2024-11-05 to 2025-11-25). A `POST` with a JSON-RPC message is
answered with JSON: `initialize`, `ping`, `tools/list` and `tools/call`. Notifications are answered `202`, and a batch
(a list of messages) with a list. There is no stream to `GET` (`405`), and no resources or prompts. `initialize`'s
`instructions` tell the assistant how LineageBox is laid out and the steps for bringing in a family history.

`tools/list` lists only the tools the token may use. Each tool has its JSON schema, and `readOnlyHint` and
`destructiveHint` annotations for assistants that ask before a change. A tool's answer is JSON, both as text and as
`structuredContent`. A refusal (something not found, not allowed, that doesn't fit, or a catalog that is busy) is a
result with `isError` and the reason. A request from a page on another site (an `Origin` that isn't LineageBox's own)
is refused.

## The API

The API is the same tools at their own addresses, under `/api/v1/` (see [the tools](#the-tools)). Only a token
counts there, never a browser's session, so no other site's page can use the API through a browser signed in to
LineageBox.

- Answers are JSON. A refusal is `{"detail": "..."}` in plain words, with its status:
  - `400`: what was sent doesn't fit.
  - `401`: no good token.
  - `403`: not allowed, such as a token that may only look trying to make a change.
  - `404`: not there, or not the account's to see.
  - `409`: in the way of something else.
  - `413`: too large.
  - `429`: too many at once.
  - `503`: the catalog is busy for a moment.
- `upload_file` takes the file itself as the request's body (`POST /api/v1/files?path=page-001.tif&into=...`), up to
  the upload limit on Settings. Through MCP, it takes the file in base64 (`content_base64`), which suits smaller
  files.
- A GEDCOM file for `start_import` is sent as text in JSON (`{"gedcom": "0 HEAD ..."}`), up to 100 MB.
- `get_person` answers with at most 20,000 characters of someone's notes. `notes_length` says how long they are, and
  `notes_next`, when there are more, is what to send as `notes_from` to go on.
- `find_people`, `find_files`, `find_papers` and `find_moments` answer with `limit` at once, at most 500. `found` is how
  many there are in all, and `next_offset`, when there are more, is what to send as `offset` to go on. `family_checks`
  and `get_import` answer with everything unless given a `limit`, and then go on the same way. `start_import` and
  `choose_in_import` take a `limit` for the checks they answer with too.
- `get_paper` answers with every page unless given `from_page` and `to_page`. `page_count` is how many pages the paper
  has, and `next_page`, when there are more, the one to go on from. Ask for a book in parts: an assistant can't take in
  all its words at once.
