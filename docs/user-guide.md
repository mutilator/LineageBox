# User guide

What each part of LineageBox does, page by page. Every page also has its own help: press **?** (or the **?** at the top
right) for what the page does and its keyboard shortcuts.

## Getting started and getting around

### The first steps

A new LineageBox opens on **Getting started**, at the top of an admin's Home (and on the start page while no folder is
watched): the steps that make it worth opening, each a link to where it is done.

1. **Watch your photos folder** (Settings → Folders): LineageBox reads the photos in it in the background, and never
   changes them.
2. **Check the AI**: Settings → AI, speech and faces says whether the computer with Ollama answers; the step is done
   once a photo has been described, or when the AI is turned off on purpose.
3. **Choose what usage reports send** (Settings → Usage reports): nothing is sent until you press **Save** there,
   with the parts you want ticked, or none ([usage reports](telemetry.md)). The step is done once you have.
4. **Name yourself and press This is me** (with family accounts: pick yourself as your account's person), so that
   relationships and Home are worked out from you.
5. **Name the largest groups of faces** (Name faces, the groups): done once five people are named and no unnamed
   group is larger than the fifth one's faces.
6. **Start the family tree** on your own page, or bring one in from another program.
7. **Invite someone in the family** (with family accounts on). With them off, this is **Turn on family accounts when
   you're ready**: optional, so the list doesn't wait for it.

Each step ticks itself off from what is in the catalog, however it was done (the config file, a tree brought in), and
the list goes once all of them are done. For its first two days it is open in full; after that, while steps are
left, it is one line at the top of Home (how many are done, a bar, and the next step), and **Show the list** opens it
again. **Put this list away** hides it for good. Family members never see it.

### The menu

Every page is in the menu at the side, in sections:

- **Add photos** (with a family account), the button at the top: photos and videos from this computer or phone.
- **Home**.
- **Library:** **Folders**, **Timeline**, **Map**, **Tags** and **Historical** (for family members, once there are
  papers they can see), the ways to look through the photos and papers.
- **Collections:** **Favorites**, **Albums** and **Tours**.
- **People:** **People** and **Family**.
- **Tidy up:** **Name faces** and **Cleanup**.
- **Admin** (admins only): **Status** and **Settings**.

**Show icons only**, at its foot, makes it a narrow strip of icons (point at one for its name), kept in each browser;
press it again for the words. On a phone the menu is hidden: **☰** opens it over the page, and only the logo's picture
shows. At the top are the search box, the bell (**New for you**), **?** for help, and the round button: who is signed
in, with Sign out, and how the site looks (below). The LineageBox logo always goes to Home.

![The menu at the side, with Add photos at its top and Show icons only at its foot; along the top, the search box, New for you, help and the round button](screenshots/menu.webp)

### Light or dark

**Colors**, under the round button at the top right: **Automatic** follows the computer or phone (light, or dark when it
is set to dark), **Light** and **Dark** keep that one. The choice is kept in each browser, so a phone and a computer can
differ, and the page never flashes the other colors first. The map's popups and boxes follow it too; a picture of the
family tree is always drawn on white.

![The round button at the top right opened: Colors (Automatic, Light, Dark) and Photo tiles (Squares or Whole photos; Small, Medium, Large)](screenshots/colors-and-tiles.png)

**Photo tiles**, under Colors, sets how lists of photos look, Home's photos by the day too, in each browser the
same way:

- **Squares** (the default): every photo in a square, cropped around the faces in it, so heads in a tall photo and the
  people at the ends of a wide one stay in sight.
- **Whole photos**: every photo in its own shape, in rows.
- **Small**, **Medium** and **Large**: how big the tiles are. On a phone or tablet, pinch two fingers apart over the
  photos to make them larger, or together to make them smaller.

**Language**, below Colors, is there only once a translation has been added ([translating](translating.md)):
**Automatic** shows the site in the first language your browser asks for that LineageBox has, and picking one keeps it
in this browser. Names, captions and what the family wrote stay as they were written.

### Printing

A person's page and the Family page print as a page about the family: the top bar, buttons and boxes to type in are left
out, filled-in details print as words, the folded panels (a person's files from another family tree; everyone by
relationship) print unfolded, and dark pages print light on white. The ways to add to a person's page are left out. For
a book to keep, see the family book on a person's page.

## People and the family tree

### Naming faces

The **People** page lists everyone named, most photos first, with a box to find someone by name, group or relationship
(**×** in it clears it). **No photos**, beside the box, picks out those no photo here shows: people in the family tree
whose photos aren't in the library, people a reading or an import added, and names typed by mistake. They can be opened
and edited like anyone else. **With photos** picks out the rest, and **All** shows everyone again. **Name faces** at its
top asks about the faces still to name, one at a time: the face large, with the whole photo beside it (above it on a
phone) and the face outlined. Recognition learns from the faces you name, so each answer helps it find the rest. (Of a
video's faces of one person, it learns only from the clearest, since a video leaves several looks at the same person,
some of them blurry.)

![Name faces: a face recognized as someone, asking whether it is them, with Yes, Not them and Skip, and the face outlined on its photo](screenshots/name-faces.webp)

- **Is this …?** shows who the face most likely is. **Yes** names it as them; **Not them** says it isn't them, and the
  same face comes back with who else it may be, or a box to type who it is; **Skip** leaves it for later. The keys are
  `y`, `n` and `s` (or `→`), and every button is big enough to tap on a phone.
- The answers about a face have the same words everywhere: **Not them** (it isn't the person it is named, suggested
  or grouped as; on a small face picture it is the **×**), **Don't know** (nobody you know: stop asking; for a group,
  **Don't know them** sets it aside for everyone), **Not a face**, and **Ask the family**. On a group, `d` is Don't
  know them, as it is Don't know on one face.
- A face from a video often has more like it in the same video: the same person turned away, in other light or small.
  They are shown under the face, **ticked**, and every answer you give (a name, **Yes**, **Not them**, **Don't know**,
  **Not a face**) goes to the ticked ones too. Tap a small face to leave it out: it stays unnamed and comes up on its
  own later. The clearest of them is the one asked about, unless someone in the family asked about another of them.
  **Ignore every unnamed face in this video** sets aside all
  those nobody has named yet, for everyone (**Undo** brings them back). Some of them are the same person at a
  glance only, so look before you answer.
- A face nobody looks enough like has a box to type who it is, with the names suggested as you type. **Don't know**
  stops asking you about it; **Ask the family** puts it on everyone's Home under **Who is this?**.
- **Every box for a name works the same way.** As you type, the people whose names fit are listed under it (over it,
  when a phone's keyboard leaves no room below). Click or tap the right one and it is used at once: the face is named,
  or the person added. Where there is more to fill in (adding a relative: what they are to them), it moves on to that.
  Pressing Enter without picking anyone, or **Or someone new** at the foot of the list, adds the name as you typed it:
  someone new, unless it is exactly the name of someone here. So when the person is in the list, pick them from it.
- The faces come in this order: those someone in the family asked about; those in photos with people already named
  that look like someone else (nobody is in a photo twice, so each face is matched to the closest person not yet
  named in that photo); those recognized automatically that nobody has checked, the least sure first; and last,
  groups of faces that look like one person, down to groups of two or three, to name all at once. When a group's
  faces together look like someone already named, it asks **Are these …?** and **Yes** names them all; otherwise the
  folders the photos are in may suggest the name. The buttons at the top go through one kind only. Family members are
  asked only about photos and people they can see.
- **How sure a name is.** A face recognized, or one that looks like someone, says how sure it is: of faces that sure,
  how many are them. It comes from how alike the face is to the person's faces named by hand and how far ahead of the
  next likeliest person they are, measured on faces named by hand, and it never says more than 98%: even of the
  surest, about 1 in 50 is someone else, often a brother or sister. A recognized face that, after more faces are
  named, looks more like someone else is the least sure of its name, so it comes first, and asks about the one it
  looks more like: **Is this …?** says what it was recognized as, **Yes** names it as the one it looks like,
  **No, it's …** keeps the name it was given, and **Neither** says it is neither. The name stays until you answer.
  **Looks like someone** and **Recognized, to check** can say yes to every face at least 98%, 95% or 90% sure at once:
  each then counts as named by you, and recognition learns from it, so pick a bar you trust. **Undo**, in the message
  after, puts them all back.
- A video keeps faces from many frames, so strangers and crowds pile up. On its page, **Ignore the unnamed
  faces** sets aside, for everyone, every face in it that nobody has named or set aside; named and recognized faces
  stay as they are, and **Undo** puts them back.
- **Cleanup → Confirm faces** has the same faces as lists, for going through many at once: **Seen together** (untick
  the faces that aren't them, then confirm; unticked faces are never suggested or recognized as that person again),
  **Photos to finish** (**don't know** sets aside someone nobody knows; on a video, **Ignore every unnamed face in
  this video** sets them all aside at once) and **Unnamed groups** (the **×**, not them, on a face takes out one that
  doesn't belong; **Don't know them** sets aside a group nobody knows; who a group looks like is filled in). Two more
  lists check what was found:
  - **Ages to check:** faces named as someone who can't be them by their age: the photo is dated before they were
    born, or the face looks like a young child's while they were grown up then and the photo's date was set by hand
    or said to be right (otherwise it is under **Suggested dates → Looks too young**). Usually the name is right and
    the photo's date is wrong (see [Dates](#dates)); **Not them** takes the name off, and **Right as it is** stops
    listing one.
  - **Faces missed:** group photos where some faces were found and the AI is sure it sees more people, family photos
    first. **Look for faces again** looks more closely; the photo then leaves the list (**All found** takes it off as
    it is).
- **Cleanup → No faces found** lists the photos where the AI is sure it sees someone but no face was found at
  all, the newest first (hover over one for the description). Tick those with faces to find and press **Look
  again**: the worker looks at them more closely in the background, a few a minute, and recognizes the faces it
  finds. Tick those whose people face away or are too far off and press **No faces to find**: they aren't listed
  again (Undo, or Recent changes, lists them again).
- **How sure the AI is.** A description's count of the people in a photo can be far off (a hundred people at a concert
  with eight in sight), so for these two lists the AI counts again, on its own: how many people, and how many show
  their face. How sure it is comes from the chances it gave each digit of its answer, and a photo is listed only when
  it is at least 80% sure of its count, and not as sure that every face it sees was found (a hand holding something,
  people seen from behind). Each shows its count and how sure, as does the photo's page. It counts only the photos
  whose faces don't add up to their description's count, about a second each on a graphics card, in the describing
  hours (Status shows how many are left), so a list fills as it goes. It is rarely that sure of a group of more than
  three, so Faces missed lists few photos.
- **Every photo is looked at closely** by the worker on its own, in the background, some each pass: the same closer
  look as **Look for faces again**, at twice the size, which finds the small faces the first look misses in group
  photos. A photo where the AI sees people but no face is found is also looked at turned each way: a scan or an old
  photo on its side has its faces found that way, and then shows on **Turned photos**. New faces are recognized where
  they clearly match; a face marked as not a face stays so. A photo looked at closely leaves **Faces missed** and **No
  faces found**. New photos get it a little after they arrive, and **Settings → Faces** says how many are left and
  when to look at every photo again: every 6 months, every year, or only when you ask (**Look again at every photo
  now**). Looking again finds faces in photos turned since, or after an update that looks better.
- Admins' **Find more photos of these people**, on People, names the faces elsewhere that clearly match. The worker
  does it in the background, a minute or so, and the page shows what it found when it is ready.
- A face's look can't tell anyone's age (it takes children for adults), so ages are never used to recognize anyone.
  On the page of someone with no birth date, **Born** may say between which years the photos say they were born, when
  their face looks like a young child's in some of them.
- On a photo, **Fix** next to a wrong name lets you type who the face really is, or pick **not them** to take
  the name off so the face waits to be named. It is never suggested or recognized as the wrong person again. An
  unnamed face that looks like someone not yet in the photo offers their name to click.
- **Check faces** on a person's page lists their named faces, the least alike first, for spotting mistakes, and the
  faces recognized as them, the least sure first, each with how sure: **✓** says one is them (it then counts as named
  by you), **×** that it isn't, and **Yes, the ticked are …** confirms every face left ticked.

Names you give by hand always win: recognition never overwrites them.

### The family tree

Enter only facts on each person's page: parents, children, siblings, partners, sex, and other relationships such as
friends, teachers or pets. Everyday words do ("mom", "kid"), and a family word that looks misspelled is asked about,
because any other word is kept as a label, outside the tree. A couple can be a husband and wife, partners who share a
life without marrying, or a boyfriend and girlfriend, and each of those can be current or former ("ex-wife",
"ex-girlfriend"): say which when you add them, and the page shows it. Only one of them is current at a time; **Mark as a
former partner**, under **⋯** on the partner's card, says they no longer are. Children belong to both of a couple
whether they married or not. Brothers and sisters entered as such share their parents by birth: a parent entered for one
is everyone's, unless they have others entered. A brother with a father of his own is a half-brother, and the mother
stays everyone's. An adoptive or a foster parent is only the child's they are entered for. LineageBox works out the rest
(grandparents, nieces, in-laws, step-family) relative to the person marked **This is me**. Those words work in search,
too.

- The **Family** page shows the family around one person, starting with you; click anyone to put them in the middle.
  **View in classic family tree style** and **A book of this family** are at the top, beside who is in the middle.
  Below the tree, folded away, are everyone by relationship (point at a group to see who is in it, or click it to keep it
  open), friends and pets, groups, and the people not placed yet. Each person's page lists their family from their
  own point of view: their grandparents and grandchildren below the parents and children entered, two generations
  each way, and **The rest of the family** under them opens everyone else, each kind under its own heading
  (great-grandparents, aunts and uncles, cousins, in-laws and so on).

  ![The Family page: 1 Read into the family tree, 2 click anyone to put them in the middle, 3 the classic tree, 4 a book of this family, 5 everyone by relationship, 6 family tree programs, to export or bring in a tree](screenshots/family-page.webp)

- **Not placed yet**, at the foot of the Family page, is everyone with no relationship and no group entered, those
  with no photos first. Open one to say how they're related or to put them in a group. An admin tidying up can take
  someone out of the catalog for good with the **×** on their card; it is offered only for those with no photos at
  all, who are in no part of the family tree and no group, so nothing else is left referring to them — a name typed
  by mistake, or someone a reading or an import added who turned out not to belong. **Undo** in the message that
  follows puts them back.
- **View in classic family tree style** opens the whole line down from one ancestor on a page of its own: drag to
  move around the tree, scroll or pinch to zoom, and **Save as a picture** downloads the whole tree as one large PNG.
  Click someone to put them in the middle; click someone who married in, and the tree changes to the family they come
  from (Back returns to the one before). Double-click someone, or click the one marked, to open their page.
  **Everyone connected**, beside **One line** at its top, shows instead every family linked to this one by parents,
  children and partners on one chart, each person once: those who married in with their own parents and lines, a row
  for each generation. Your own family by blood has the bold frame, and the lines of the families others married in
  from are lighter. A large family makes a wide chart: zoom out, or save it as a picture. **Bloodline**, between the
  two, shows only one person's blood relatives: their ancestors and everyone descended from those, with their
  partners, but not the partners' own parents and families. An aunt's husband is there; his parents aren't. It starts
  with you; click someone to see their bloodline instead.

  ![The classic tree: a click on a grandfather who married in brings his own family's tree, and a click on a grandson brings him to the middle](screenshots/family-tree-clicks.webp)
- **Life events** (births, weddings, moves, graduations, adoption, bar and bat mitzvahs, censuses, probate and more,
  as GEDCOM 7 has them) are on each person's page, with dates as exact as you know them ("about 1950"). For a job, a
  religion, a title and the like, **What** says which. The kinds to add start with **Born**, **Died** and **Married**
  (with a partner), then list every kind from A to Z.
- **Adopted or fostered:** add someone as an adopted son, a foster daughter, an adoptive mother and so on, or change
  **by birth** under **⋯** on a parent's or child's card on their page. Relationships say so ("adoptive mother", "birth
  mother", "adopted son", "foster brother"), and search finds those words. Adoption makes family as birth does (an
  adoptive mother's mother is a grandmother, an adopted son is among the sons); a foster family is family through the
  foster link only ("foster grandmother"). A child can have two birth parents and two adoptive ones, and foster parents
  besides; the tree marks adopted and foster children.
- **Groups** hold people who aren't family: the kids' friends, family friends, a band from a concert. Groups are
  filters on the People page, and searchable. Putting someone in a group asks first whether their own family goes in
  it too: a family friend's wife, children, parents, brothers and sisters, grandchildren and in-laws, those not in it
  yet, each ticked, to untick any who don't belong (**Only …** leaves them all out). Your own family is never on the
  list, not even someone who married into it from theirs. With nobody to ask about, it is done at once.
- **Documents:** mark a photo of a certificate, an obituary or a letter as a document, and link it to the person or
  event it records.
- **Sources** (on a person's page): a book, a website, a census page or a register that bears out what is there, for
  the person or one of their life events, with where in it ("page 12, line 4", or the record's web address). One
  typed again by the same title is the same source. Family tree programs get documents and sources alike.
- **Stories** on a person's page are recordings of the family telling about them: how they met, the farm, the war.
  **Record a story** records with the microphone, or takes a recording you pick; choose **About** to make it a
  story of one of their life events (a wedding's story shows on both partners' pages). Anyone who can see the person
  can record one, up to 30 minutes. Whisper, when it is set up, writes down what is said; whoever recorded a story,
  or an admin, can **correct** its words and title or **take it away** (Undo brings it back for a month). Someone
  with stories can't be removed by mistake: take them away first, or merge the person into whoever it really is.
- **A family book**: **A book of …** on a person's page, or **A book of this family** beside View in classic family
  tree style, makes pages to print or keep as a PDF, a gift for a reunion or a memorial. A person's book has their
  portrait, life story, life events, family, the documents that record them, and their best photos year by year
  (favorites first) with the family's captions; a family's book has everyone descended from that person, a few pages
  each, with a list of contents. **Print or save as a PDF** opens the browser's print window: choose **Save as PDF**
  as the printer. It is made from what you see, as the tree and photos are now.
- **Export** (folded away at the bottom of the Family page, under **Family tree programs**) writes the tree as GEDCOM,
  for Ancestry, FamilySearch, MyHeritage, Gramps and the like: GEDCOM 7.0, or 5.5.1 for older programs. You can include
  each person's portrait (a GEDZIP: the whole photo, with where their face is in it), and leave out living people's
  details and photos for sharing. Life stories go as notes, adoptions as adopted, sources with where in them, and the
  places you put on the map with their coordinates. The documents linked to someone, or to a life event of theirs, go
  along by their title (with portraits, their pictures too). Papers linked to nobody stay out, and so do documents and
  photos only admins see.
- **Import** (admins) brings in a family tree: it reads a GEDCOM file and matches its people with yours, by ID, names,
  birth years and relatives, with the AI's opinion on the unsure ones. You check every match before anything is added,
  and nothing you entered is overwritten unless you choose the file's. **To check**, at the top of the import page,
  lists what may be wrong, with what you can do about each:

  ![To check on the import page: a match to confirm or add as new, one found through the family, and a parent the file and the catalog disagree on](screenshots/import-checks.png)

  - A match that may be someone else: only a first name is the same; their parents, or their children's parents,
    are other people here; the ages can't be (born after their own child, for one); they are in photos named by hand
    from after the file says they died; the import would make someone their own ancestor, or a couple of a brother
    and sister; or one person here is chosen for two in the file. Such a match isn't made by itself. One that is made
    (by you, or found through the family) is marked ⚠ and comes in only once you press **The same person**;
    **Not the same: add as new** undoes it, and that person isn't suggested again. Two in the file who fit one person
    here equally well are both left for you to pick.
  - People the names missed but their families point to: a mother under her married name, a husband known by his
    middle name, matched "through the family" for you to confirm; and the only father someone has here, under
    another name, suggested with **The same person as …**.
  - Where the file and the catalog disagree about someone matched: a birth, death, burial or cremation, a wedding or
    divorce, their sex or their name. Keep what is here, or use the file's (a name changed this way keeps the old one
    as another name). A child who would get another mother or father: keep the one here, put the file's in their
    place, say the two are the same person, or add the file's as an adoptive or foster parent.

  A file saved as UTF-8 or as Unicode (UTF-16) reads as it was written; one in the old ANSEL characters of some 5.5
  programs loses its accents, so save it again as UTF-8 if you can. A date in a year no calendar has (0000, or 9999 for
  "not known") is kept as the file wrote it, but gives no ages. Its sources come in cited where the tree cited them, and
  its places' coordinates put them on the map. Its photos are looked for in your photo folders by file name: one found
  has the person added to it (or, for a record, cites them); one not found is listed on the person's page, under **Files
  another family tree names**, so you can copy it in. A fact LineageBox has no kind for (a description, a custom fact)
  becomes another life event, and a note joins the notes here. When it is done, the page lists where the two disagreed
  and what of the file has no place here.
- **Read into the family tree** (admins; near the foot of the Family page, above family tree programs, or on a
  document photo's page) takes an obituary, a
  wedding or birth announcement, a letter or notes, pasted in or as photos, and the AI lists what it would add: new
  people, other names, life events, parents, partners. Each change is a box to tick. People already in the tree are
  found through their relatives ("his wife Kathy" is the wife the tree has, whatever her first name there), and you
  can pick someone else, add them as new or leave them out. Where the text and the tree disagree, the change is
  offered unticked, with what the tree has. Relatives the text doesn't place (grandchildren whose parents it doesn't
  name), and friends and pallbearers it names, are listed, not added. Your ticks are kept as you click them. Once you
  make the ticked changes, the page shows only what changed, and someone added by mistake can be removed from the tree
  right there; reading it again lists what you left unticked once more. It needs the AI (Ollama) on; it takes a minute
  or two (the page shows an hourglass meanwhile), and a long obituary is read in two halves. If the AI stops answering,
  photos it hasn't copied the text from yet are kept, and **Read it again** goes on with them.

  ![An obituary read into the tree: 1 who each person named is in the tree, 2 the changes for them, ticked, to untick any that are wrong, 3 Make the ticked changes](screenshots/read-into-tree.png)

- **Remove** (under **Edit** at the top of a person's page, for admins) takes someone out of the catalog: added by
  mistake, or a name you don't want any more. Every face named as them loses the name and goes back to the unnamed faces
  (Cleanup → Confirm faces), where it can be grouped, recognized or named as whoever it is; their family links, life
  events and other names go with them. Someone with an account stays until the account is removed. For a few faces named
  wrongly, use **Check faces**; for someone here twice under two names, **Merge**.

### A person's page

Each person's page tells their life, and asks for what it lacks:

- **+ Add to …'s page**, beside their name, lists every way to add to it: their life story, a life event, birth and
  death, another name, a group, the portrait, a relative or friend, a recorded story, a source, and for admins the
  notes. Those already there are ticked. Each opens its form in its place on the page; **Cancel** puts it away.
- **Questions** under their details ask for the few things the page lacks most, most useful first: when they were
  born, who their parents were, where they were born, when they died, their life story, when an event with no date
  was, a recorded story, a source, their portrait. **more ways to add…** opens the list above.
- **Who they are**, at the top: their years beside their name, then when and where they were born and died, their
  name as family tree programs get it, their other names, groups and sex, in words, with how many photos they're in.
  **✎ Edit**, under them, shows the boxes to change all of that in their place, and to rename them; for admins, to
  merge them into someone else or remove them too. Their keys (`b` birth date, `n` rename and so on) open it.
  Each row has its own **Save**. **Close** puts the boxes away, and says first if something typed isn't saved. A birth
  name added under **Other names** makes the name they go by their married name, or one they are also known as, unless
  you have said what kind it is.
- **Their portrait**, beside it: click it (or **Choose the portrait**) to pick, from the faces named as them, the one
  People, the Family page, the tree and exports show: their clearest faces, or a year's. On any photo of them, **☆
  portrait** beside their name makes that face it. Until you choose one, it is their clearest named face.
- **Through the years**, beside **Edit**: their face a year at a time, each photo lined up on the eyes and fading
  into the next. Press **Play** (or `p`), step with ‹ › or the arrow keys (or swipe the face on a phone), or pick a
  year in the strip under it; **Speed** sets how long each year shows, and with a birth date each year says how old
  they were. **Every photo** takes their clearest face each year from any photo (large, facing the camera, sharp,
  named by hand before recognized). **Portraits** takes only photos the AI described as a portrait or a selfie, or
  tagged portrait, selfie or headshot, with nobody else as near the camera: fewer years, but one follows on from the
  next more smoothly. **Another from this year** shows that year's next clearest face, and the browser remembers it.
  Photos with no date of their own, or dated across more than two years, are left out.
- **Life story**: what the family knows of their life, in your own words, shown once there is one. Anyone in the
  family who can see them can write or change it, and an admin can undo it on Cleanup → Recent changes. **Notes**,
  under it, hold where things came from: what reading an obituary added, notes from another family tree.
- **Family**: their parents, then them with their partners and their brothers and sisters, then their children, as
  cards with their faces; click one to open their page. **⋯** on a card changes how they're linked: by birth, adopted
  or foster, a former partner or the one now, the other parent of a child, or not related this way. A parent not
  entered yet is an empty box: click it to add them. Beside them on a wide screen, **Also in the family** has the
  grandparents and grandchildren worked out from these, and the rest of the family when asked.
- **Life, by age**: their life events (with the documents and sources that bear each out) and their photos, grouped
  by how old they were, from their first year on, with photos from before they were born or after they died, and
  those with no date, apart. They come ten years at a time (ages 20 to 29, or the 1940s), the years side by side, each
  as wide as its photos need. Open a group to see its photos; someone with only a few photos has them all open.
  Without a birth date, the groups are years. **✎** beside an event changes or removes it there; events with no date
  yet are listed at the end, under **No date yet**. **+ Add a life event** is beside the heading.
- **Stories**, **Sources** and **Documents**, as above: stories and sources show once there is one.

Keys on a person's page: `b` birth date, `e` add a life event, `1`–`9` change one, `r` add a relative, `l` write the
life story, `u` add a source.

### Sharing with the family

With [family accounts](family-accounts.md), relatives sign in with Google or a passkey (the lock of their own phone or
computer, from a link an admin sends them) and see their own branch of the tree and the photos
its people are in. They name faces, add relatives and events, fix dates and upload their own photos. **Who is this?**
on a face asks everyone who can see the photo, and those faces lead their Home page. Admins see every change under
**Cleanup → Recent changes**, with undo.

Members also share: a folder of their uploads, one photo they uploaded, or a tour or album they made, with one relative's
account or with everyone who has one. Whoever it is shared with sees those photos, including those from outside their
own branch, and a shared folder keeps sharing what is added to it later. **Folders** lists a member's uploads, what is
shared with them and what they share; admins find everything anyone shares there too, and can share any folder or tour.

A couple need not share with each other at all: unless an admin turns **Partners see what each other adds** off
(Settings → Family accounts → Couples), two people marked as current partners in the family tree see each other's
albums, tours, journeys and uploads as soon as either adds one.

### New for you

The bell at the top of every page counts what happened since you last looked, and opens **New for you**:

- something shared with you (or with everyone);
- **Who is this?** asked about a face in a photo you can see (not your own questions, and not once the face is named
  or you said you don't know them);
- new photos of your family, once the worker has looked for the faces in them (with a few of them; the line opens
  all of them). A member is told only of photos they can see; their own uploads aren't news to them;
- new documents of your family's history in **Historical**, once they have been read (not ones you uploaded);
- words someone wrote under a photo you uploaded, are in, or wrote on before.

Admins also see **alerts**, which are on the Status page too: photos that look like private papers, files the check
found damaged, a disk nearly full
(again each week while it stays so), a service with a problem (the AI's model missing, describing or transcribing
failing, videos that can't be converted, a backup that failed), Ollama not answering for three days, and a newer
version of LineageBox.

What each person sees is checked when the page is shown, against what they may see then: a share that was stopped, a
photo an admin hid or a comment taken away no longer shows. Opening the page marks everything on it as seen; each
account has its own. Without family accounts the house has one list, as an admin. Nothing is emailed or sent to
phones: it is all on this page. Lines older than 90 days are deleted.

### LineageBox on your phone

Over HTTPS ([remote access](remote-access.md)), a phone can put LineageBox on its home screen like an app, with no app
store: in Chrome on Android, the menu → **Install app** (or **Add to Home screen**); on an iPhone, Safari's Share →
**Add to Home Screen**. It then opens without the browser's bars, and starts faster: the site's own script, styles
and icons are kept on the phone. Pages and photos are always fetched from LineageBox, so signing out, or an account
switched off, works as it always has; with no connection, a page says LineageBox can't be reached.

On Android, once installed, and with family accounts, LineageBox is in the gallery's **Share** menu: pick photos or
videos, share them to LineageBox, and Upload opens and sends them into your uploads folder. A photo shared again is kept
once (Upload says it is already here). Over plain http at home nothing of this is offered, and every page works as
before.

### Photo frames and TVs

An old tablet, a smart TV's browser or a Home Assistant dashboard can show memories, a tour or an album full screen,
one photo
at a time with a slow fade, its date and caption small at the foot, and videos playing silently. It asks for its
photos again every half hour and keeps going while LineageBox restarts; where the browser allows it (over HTTPS) it
keeps the screen on, and elsewhere set the device's screen never to turn off. A tap or click anywhere on it (or → on a
keyboard) shows the next photo at once, to look through them all before you share its link.

- **On a device someone signs in on**, open `/photo-frame` for your own memories (this week in earlier years, then
  the best of other years), or **As a photo frame** on a tour's page.
- **On a device nobody signs in on**, an admin makes a link under **Settings → Photo frames**: a name, what it shows
  (memories as one account sees them, or the whole library's; a tour, as whoever made it sees it; or an album, in its
  order and with its captions), how long each
  photo stays, and whether it works only on the home network (ticked unless it's for another house). The link is shown
  once, with a QR code a tablet's camera can open; in Home Assistant, put it in a **Webpage** card. A link opens its
  frame and the photos on it, nothing else of the site, and never shows a photo hidden from family members. **Turn
  off** stops it at once; the list says when each was last used and from where.

  ![A new photo frame link, shown once, with its QR code](screenshots/photo-frame-link.png)

## Finding photos

### Search

The search box at the top matches:

- the AI's descriptions and tags, and the words it read in the photo (a sign, a cake, a gravestone);
- the captions and comments the family writes on photos, which count for more than the AI's words;
- people's names, including other names such as maiden names and nicknames;
- relationship words, worked out from the family tree: "nephews 2024", "grandma";
- places and events read from folder names, and the folder names themselves;
- dates: "2012", "june 2012", "summer", or a day as you would write it: "April 19, 2025", "4/19/2025";
- what is said in videos and sound recordings, and the text of documents read into the family tree (an obituary, a
  letter);
- the stories recorded on a photo: their titles, and what is said in them, which count like comments. Search for
  "recording" to find the sound recordings (cassettes, voice memos).

Every word must match. The last one may be the start of a word, so "birthd" already finds birthdays. Examples:
"goat", "emma zoo 2012", "christmas tree", "happy birthday". Results also list the people whose names match. Of a
group of similar shots, search shows one, found by the tags, people and words given to any of them.

Search also finds photos by what the words mean, not only the words themselves: "kids sledding" finds a photo described
as "children on a snowy hill", and "a pup by the seaside" a dog on the beach. Photos found both ways come first, then
the best of each mix. Names, family words and years still have to be in the photo: "emma sledding" finds only Emma's.
This needs the AI's computer to be on (Ollama, with the model for search by meaning:
[Ollama](ollama.md#search-by-meaning)); while it is off, search finds words alone, as it always did, and nothing waits
for it.

As you type, a list under the box offers the people, family words ("cousins"), places, tags and years that fit. Pick
one with a click or a tap (or ↓ ↑ and Enter): a tag or a family word goes into the search, and a person, a place or a
year is added as a filter. Pick two people to find the photos they are in together, with no words at all.

![Typing a name in the search box, picking the person from the list, then a second person: the photos of the two together](screenshots/search-suggest.webp)

On the results:

- each filter on the search shows at the top; click it to take it off;
- the buttons narrow the results to only photos or only videos, to photos with a face nobody has named yet (to name
  them), or to photos with no date of their own (to date them); below them, pick years and a place;
- they are sorted by best match, or the newest or the oldest first;
- words typed in the box at the top keep the filters on;
- when nothing is found, the page suggests what would find something: a word spelled like a tag, a name or a place in
  your photos, or the search without one of its words or filters.

A search's address holds its words and filters, so it can be bookmarked or sent to someone in the family (who finds
only the photos they may see). On a photo opened from the results, ← and → go through the same results in the same
order. Up to 5,000 photos are shown; more words or filters find the rest. A family member's search, like everything
else, finds only the photos they can see, and suggests only the people, places and tags of those.

### Browsing

- **Home** starts with a row of memories: photos from this week in earlier years ("5 years ago"), tours worth making (a
  birthday coming up, someone through the years, a holiday) and a few of your own tours. One opens like a tour, and
  **Keep as a tour** saves it. Each person's memories are kept for them and shown at once; new ones come each day (an
  admin can choose minutes, hours, days or weeks on **Settings → Browsing**) and when you have new photos to see (at
  most once an hour), and they are there the next time you open Home. Below come faces someone asked about, what others
  shared with you, then the newest photos by the day they were taken (Yesterday, Tuesday, then by month), older photos
  added lately, and your own uploads. A relative with a family account sees the newest photos of themselves and their
  closest family (parents, partner, brothers and sisters, children, and the partners they once had) first, however long
  ago they were taken, with **Show older photos of your family** to go further back, and then the rest. A row of buttons
  above them opens the memories and newest photos of one person: the first is their own, with only photos of them, then
  one for each of their closest family. A former husband, wife, boyfriend or girlfriend is one of them, since those
  years of photos are the family's too; the last button, **Hide former partners**, leaves them out for whoever would
  rather not see them (this browser remembers, and **Show former partners** brings them back). There, under the
  memories, **Through the years** plays their face a year at a time; click it to watch the whole of it (see A person's
  page). Anyone who is someone in the tree has these buttons, admins too (without family accounts, the person marked
  with **This is me**), though an admin's Home doesn't put their family's photos first. With a family account, admin or
  not, their memories start with their family's biggest days of photos and the latest, each named by a life event on
  those days, the event its folder is named for, or what its photos show (a wedding, Christmas). Admins also see how
  full the disk is, and on a new LineageBox, [the first steps](#the-first-steps) until they are done.
- **Folders** shows the watched folders as they are on disk. A photo with copies in several folders shows in each.
  At the top of a folder, **Sharing and removing** shares it with family accounts or moves the whole folder to
  Removed (for a family member: a folder of their own uploads). For an admin, **What this folder means** shows what
  its name was read as (a place, an occasion, a date, names) and corrects it: every photo in it and below takes that
  on, so one misread folder name can be put right for all of them at once. A correction is never read again by the AI
  (**Read the name again** gives it back), and Recent changes can undo it. Renaming or moving a folder on the share
  keeps what was set for it: this, its place on the map, whom it is shared with, and that it is hidden.

  A photo you edit in another program and save under its own name keeps its names, date, tags, comments and albums, as
  long as it is still the same picture: turned, brighter, smaller, or with something written into it, but not cropped.
  Another picture saved under that name, such as the next shot of a group or the next scan of the same form, is a photo
  of its own, and so is one that is edited and renamed at the same time.

  ![What this folder means, open on a folder's page: its place, occasion, date and names as its name was read, each a box to put right](screenshots/folder-meaning.png)

- **Timeline** shows every year with photos, the latest first, by decade: the buttons at the top jump to a decade,
  and the months' names stay in view above the bars as you scroll. Each year's bars show January to December, so busy
  and quiet months stand out. Click a year to see its photos. Point at it, or press **Events** beside it, to see its
  events: its biggest days of photos, named by what they were (a wedding, a birthday, the event a folder is named for)
  or by their dates. Click one to see its photos.
- **Map** shows where photos were taken, from their GPS or from a place in their folder's name, along with family events
  that have a place. Places named in folders and life events show once an admin turns on **Settings → Map → Find the
  places in folder names and life events on the map, with OpenStreetMap** (off to begin with; it sends the place names
  to OpenStreetMap). Places that came with coordinates in an imported family tree show without it. A slider with two
  ends picks the years shown, from one to the other; a year's bar picks that year alone, and shift-clicking another
  takes in the years between. Photos with GPS are named after the nearest town (Springfield, near Springfield, or 60 km
  from it), from a list of towns that comes with LineageBox, so nothing is looked up online for them. See [Putting
  photos on the map](#putting-photos-on-the-map) for photos with no place. **How the map works**, beside its name, says
  how to read it. The box at the map's top right says what each color is and turns each on or off (photos by where their
  place came from, family events, journeys); on a phone it is folded into **Layers**, to leave the map room.
- **Tags** lists every keyword the AI or you have given, with photo counts and a filter box. A tag's page shows its
  photos and the tags most often given with it. For admins, **Rename, merge or remove this tag** on a tag's page
  changes it across the whole library:
  - a new name renames it on every photo; another tag's name merges the two into that one (it asks first). Where a
    photo had both, what people said wins: a tag given by hand stays given by hand, and one taken off stays off;
  - **Remove from every photo** takes it off them all for good, as × does on one photo, and the AI doesn't give it to
    any photo again (someone may still add it by hand);
  - when the AI later uses the old name, describing a photo, it means the tag as it is now;
  - each shows **Undo** at once, and stays on Cleanup → Recent changes. On a big library, search finds photos by the
    new name a few minutes later, once the worker has been through them.

A small **≈** on a thumbnail means its date came from the file name or the file's time rather than the camera (the
page says so under the photos).

Long pages of photos (a folder, a year, a tag, a tour, a person's life by age) show the first 200 and load more as you
scroll down, so they open quickly on a phone and on a small LineageBox; without scripts, **Show more** at the foot
does the same. The years and months at the side (along the top on a phone) jump to them, and mark where you are as
you scroll; a year further down opens the page from there, with **Show earlier photos** at its top. Going back from
a photo returns to the same place, with the same photos loaded. A photo's ← → still step through the whole list.
Changing a photo's date can move it in a folder or a year, which go by date; its page keeps the place it had (107 of
320 stays 107, and → goes on to the photo that came after it), so you carry on from where you were.

On a sharp screen (most phones and some laptops), thumbnails are shown at twice their usual size so they don't look
soft. Each is made from the photo's preview the first time a sharp screen asks for it, and kept.

For screen readers, every thumbnail says who is in the photo (only the people you can see), when it was taken, and
whether it is a video or a recording.

Point at a photo or a face for a moment (half a second; **Settings → Browsing** changes it, or turns it off) and the
whole photo shows larger beside it, with the face outlined: a quick way to see who someone is on the Cleanup and
People pages without opening each photo. Once one shows, the next photo you point at shows at once. Clicking still
opens the photo, and ↗ still opens it in a new tab. On a phone or tablet, hold a finger on a face instead.

### A photo's page

![A photo's page: Back, the faces named on the photo, Faces, the heart, only the photo, and ‹ › to the photos before and after it](screenshots/photo-page.webp)

- **← and →** (or ‹ › on the photo) step through the folder, year, search or list you opened it from, and **Back**
  or **Esc** goes back to that list, where you were on it.
- On a phone, swipe to step, tap the photo to see only it (tap again for the rest), and pinch or double-tap to zoom;
  the details are in a sheet at the foot that you slide up. With a mouse, double-click to zoom, or hold Ctrl and use
  the wheel; **⛶** (or **v**) shows only the photo.
- The faces found on the photo are outlined on it, with their names; click or tap one to name it, or to fix its name.
  **☺ Faces** (or **f**) hides the outlines.
- **The side panel** starts with when and where it was taken (**Change the date** under them), then its caption, the
  people in it, the AI's description, and comments and stories; similar photos, albums, details, the files and tools
  come after. **People** says how many faces are still unnamed, and shows each one, ready to name. In a crowd, more
  than six unnamed faces, the three largest are shown and the rest are folded under **N more unnamed faces**; a click
  on one of them on the photo opens it.
- **The caption** is the family's own words for the photo: who, where, the occasion. Anyone who can see the photo can
  write it (**+ Add a caption**) or change it, and it shows above the AI's description, in search and on the photo's
  slide in a tour.
  **Comments** go under it ("I remember this day"); whoever wrote one, or an admin, can change it or take it away.
  What you typed and didn't send yet, here or on a person's or a paper's page, is still there when another change loads
  the page again or you come back to it, marked **Not saved yet**: in that browser tab, for a day, or until you sign out.
- **♡** at the top (or **h**) makes the photo one of your favorites: tours pick it before others like it, and
  memories show it. **Albums**, near the foot, lists the albums it is in and adds it to one.
- For admins, the side panel lists every copy of the file, with download and **Copy network path** (paste it into
  File Explorer's address bar; set the paths under **Settings → On the network**). Family members get **Download the
  original**. When the family has given the photo
  names, a caption, tags, a date or a place, **its sidecar (.xmp)** beside a download is a small file with them, for
  other photo programs: keep it next to the photo, with the same name plus .xmp ([other photo
  programs](#other-photo-programs)).
- **Details → Location** says where it was taken (the nearest town, and whether that is from the camera's GPS, put
  there by hand, or from its folder) with **Put it on the map** or **Move it on the map**
  ([putting photos on the map](#putting-photos-on-the-map)).
- **Tools → Write the names, caption and place into the file** (admins, for JPEG, TIFF and NEF files) writes them into
  the photo file itself, for programs that only read the photo, like phone galleries and Windows. It changes the file
  (every copy of it), as turning a photo does; nothing else in it changes.
- **× on a tag** takes it off for good: describing the photo again won't bring it back (**Undo** in the note that
  shows puts it back). **+ tag** adds one.
- **Someone else here?** adds a person whose face wasn't found.
- **Look for faces again** looks more closely, for small faces in group photos.
- **Describe again…**, under the AI's description, has the AI look at the photo again and write a new description. The
  worker does it soon, or in the hours the AI may work (**Settings → Schedule**); Status shows how many are waiting. The
  caption, and the tags people gave or took off, stay as they are. Admins may name another AI model in the box beside
  it, from those Ollama has, to try a better one on a photo the usual one got wrong
  ([Ollama](ollama.md#describing-again)). Sound recordings ticked with photos are left out: the AI has nothing to look
  at in them. Many photos asked for at once are described a little each time the worker looks at the library, before any
  others.
- **More like this**, under the similar photos, shows the photos whose descriptions are closest to this one's, from
  other days as much as there are (with search by meaning on).
- **Remove photo** and **Remove this copy** move files to the Removed folder, and say so at the foot of the page.
- **Stories:** under the comments, **Record a story** records what you remember about the photo, in your own words. Over
  the site's secure (https) address the page records with the microphone (**● Record**), on phones and computers alike.
  Over plain http, use **Or pick a recording**: on a phone it opens the phone's recorder; on a computer, record with its
  own recorder and pick the file. Listen to it, then **Keep this story**; it can be up to 30 minutes. Anyone who can see
  the photo can record one. Whisper, when it is set up, writes down what is said, and search finds the photo by it.
  Whoever recorded a story, or an admin, can correct its words or take it away (**Undo** brings it back).
- **Videos** play on the page. Under the player, **Said in the video** lists what was said, each line a link to its
  moment; **fix** beside a line puts right a word Whisper misheard (leave it empty to take out a line nobody said).
  Corrections are kept, searched, and never written over when the video is transcribed again; **as first heard**, in the
  fix box of a corrected line, puts it back. A long video (a digitized tape) lists its **chapters**: where each
  recording on the tape starts, or the picture changes completely, each with a picture and the first words said in it.
  Click one to go there. A video gets more frames the longer it is, spread evenly over it: one for about every 10
  seconds of a clip of up to three minutes or so, about 80 for an hour-long tape, 120 at most.
- **Sound recordings** (a cassette digitized to MP3, a phone's voice memo) are in the folders and lists like photos,
  marked 🎙 with their length, with a picture of their sound wave. Their page plays them, and shows what is said in
  them as for a video. **Whose voices are these?** adds the people speaking. A song from an album (tagged with its
  artist, album and track number) is left out as music.
- **TIFF scans** (`.tif`, `.tiff`, what scanners and photo editors save) are read like other photos: browsers can't
  show TIFF, so their page, the grids and slideshows show a JPEG copy LineageBox makes, and **Download** gives the
  TIFF itself. A 16-bit scan is shown in 8 bits; a TIFF of several pages is shown by its first.
- **A Live Photo** from an iPhone (the photo and the few seconds of video around it, copied off the phone as two files
  with the same name) is one photo here, as on the phone: its page plays the video, and removing or restoring the
  photo takes both files. Removing one copy of the photo, when another copy stays (one folder's copies in Cleanup),
  leaves the video where it is if it has no other copy: it then shows as a short video of its own.

### Putting photos on the map

A photo with no place (or the wrong one) is put on the map from its page: **Details → Put it on the map** opens the map
with a box above it. Click where it was taken, or find it in **Find a place**, then drag the pin to the very spot and
press **Save this place**. **Undo** in the message that shows takes it back; admins also find it later under Cleanup →
Recent changes. Anyone who can see a photo can place it; admins can also place a whole folder, from **Put it on the
map** at the top of the folder's page: its photos, and those of the folders in it, without a place of their own, are
then shown there. From the keyboard, move the map with the arrow keys (+ and − zoom) and press **Pin the middle of the
map**.

**Find a place** takes:
- **A town**, from the list that comes with LineageBox (towns of over 5,000 people): type the start of its name and
  pick it, or add the state or country after a comma to tell towns of one name apart (`Springfield, IL`,
  `Paris, France`).
- **Coordinates**, as a map app shows them: `40.7128, -74.006`, `40.7128 N 74.006 W` or `40°42′46″N 74°0′22″W`.
- **A map's link**, pasted in from Google Maps, OpenStreetMap, Apple Maps or Bing: the pin goes where the link points.
  A short share link (`maps.app.goo.gl/...`) doesn't hold the spot: open it, then copy the long link from the address
  bar.
- **An exact address**, or a village too small for the list: press **Look it up on OpenStreetMap** under the box (or
  Enter, when no town in the list has that name). This sends what you typed, and nothing else, to OpenStreetMap's
  Nominatim, only when you press it. If OpenStreetMap knows the street but not the house number, the pin goes on the
  street: drag it to the house. An admin can turn this off in Settings → Map; the rest needs nothing from the internet.

A place found by its name keeps that name: photos put at a village too small for the list are called by it, not by
the nearest bigger town, and those put at an address by its town (not its street). Dragging the pin to the very spot
keeps the name; a click somewhere else is a spot of its own, called by its nearest town. Photos placed by a click, or
by their GPS, within 2 km of a place someone named, and nearer to it than to any town in the list, are called by that
name too, so a trip's photos clicked onto the map follow the one put there by name.

![Putting a photo on the map: finding a town, dragging the pin to the spot, and Save this place](screenshots/put-on-map.webp)

A trip from place to place is a **journey**: put its photos in an album, in the order you traveled, and the album
draws the way you went on a map of its own, stop by stop ([journeys](#journeys)). **Journeys**, in the box at the
map's top right, draws them on this map as well, each leg with an arrow showing which way it went; click a line for
its stops and a way into it. Picking years leaves the journeys with a photo from those years.

**Many photos at once.** Most photos have no GPS, so places are usually given by hand. Tick photos on any page of
photos — a folder, a year, a search, a tag, a person — and press **Put N on the map** in the bar at the foot:
the map opens and asks for one place for all of them. **Select all** first places a whole folder's or a whole
search's photos in one go; on an album, **Select photos** and then **Select all** places every photo in it. One
**Undo** in the message takes the lot back. A place given this way wins over the photos' own GPS and
over a place one of them was given before, so it is also the way to put a batch right.

Which place a photo shows: one put there by hand wins (a phone's GPS can be wrong), then the camera's GPS, then the
nearest folder, up from its own, that is placed by hand or whose name gives a place (a name's place only once
it has been looked up: see **Map** under [Browsing](#browsing)). Places put there by hand go into
the photo's XMP sidecar, when those are on ([other photo programs](#other-photo-programs)), and into the file itself
only when an admin asks on its page; a folder's, only for its photos the camera gave no position.

## Historical papers

**Historical** in the menu holds the family's papers: letters, cards, certificates, awards, diplomas, deeds and
other property papers, clippings, diaries and notes. They are read for their words, so that they can be read on
their page and found by searching, and they stay out of the places for photos: Home, memories, the Timeline, year
pages, the map, tours and photo frames. Family members see the papers they would see as photos: those about people
in their part of the family, those they uploaded, and those shared with them.

### Moments and people

A family history can name a thousand people, too many to read through. So the Historical page starts with
**moments from the family history**, a few of each kind: crossing to a new country and becoming its citizens,
military service (with the war it was likely in), the weddings of your parents' and grandparents' generations,
offices people were elected or appointed to, land and farms bought and sold, and honors. Each card says who it was
and what they are to you, when and where, and what happened; open it to read the page of the paper that tells it.
**See all** lists every moment of that kind, your own line and closest family first, or the oldest first. Moments
come from the life events in the family tree (those a family tree program's file brings in, or added on someone's
page), so they grow with it.

**Timeline** shows the moments along the years, a century at a time and a decade under it, with the weddings of the
direct line in every generation; the buttons above it show one kind. It starts with **your family**, your blood
relatives (your ancestors and everyone descended from them). **Whose family** switches to your husband's or wife's
family, so that someone who married into the family can follow their partner's line as well as their own, or to each of
your parents' sides, or to **everyone**; **Direct line only** keeps to the parents, grandparents and further back, and
those they married. A search of the papers finds moments too: search for *immigration*, *the Civil War*, *weddings*
or a place, and the moments come first, above the papers whose words match.

Under the moments are the people in the papers closest to you; **People** lists everyone, A to Z by surname, with a box
to find someone by name. **Not linked to anyone yet** holds the papers no one is linked to: open one and add whom it is
about by name, or say **Yes** to the AI's guess. **All documents** lists every paper by collection, kind and decade.

Open someone to see their papers hung as a museum would. Under their portrait, a line runs across their life, from
birth to death when the tree knows them, with a dot for each year a paper was written; click a dot to go to that
paper. Then come the galleries, one for each part of a life: life records, in the news, letters and cards, school and
honors, work and service, home and money, identity and health, notes and recipes, keepsakes, and other papers. Each
paper is framed, with a card under it: its title, when it was written, its kind, and how it is theirs (about them,
written by them or to them, they are in it, or it names them). **Might be theirs too**, at the foot, lists the papers
in which the AI found a name like theirs but wasn't sure: **Yes** hangs one with the rest. The Papers part of a
person's own page leads there too.

A long paper, such as a chapter of a family history, may name someone on only a page or two of it. When the AI links
someone to a paper of several pages, it notes the pages that name them: their frame then shows their page, its card
says "on pages 12-13 of 30", and it opens at that page. On the paper's own page, each name says which pages it is on,
and each page lists the people on it under **On this page**.

### Adding papers

Put them in the photo folders, or upload them on **Add photos**:

- **Scans and photos of papers.** Scan them into a folder of their own, one folder for each box, binder or album they
  came from ("Grandma's letters", "Deeds to the farm"): **All documents** lists them by that folder, as a
  collection, and Reorganize folders leaves them where they are. 300 dots an inch in grayscale or color lets the AI
  read faint ink and handwriting; black and white loses them. The AI finds the documents among the photos (it says
  which are letters or certificates rather than screenshots), and copies out each page's words.
- **Files.** PDFs (scanned or typed, up to the first 2,000 pages), Word (.docx) and OpenDocument (.odt) files, RTF, plain
  text and emails (.eml) are read for their own words; a saved web page too, from the photo folders. An old Word
  file (.doc), WordPerfect, Works, Outlook's .msg and Apple Pages files, and files locked with a password, are kept to
  download, but their words can't be read here: save them as .docx or PDF, without a password, to have them searched.
  Files other than PDFs that are over 200 MB are kept but not read. A text file with too few words to be a paper
  (a camera's readme) is left out.

A letter scanned one page at a time is a document of several pages once its pages are put together: open its first
page, and under **Add pages** tick the scans that follow it in its folder. On a page, ↑ and ↓ move it, and **Take
this page out** makes it a document of its own again. A photo the AI took for a document that isn't one: open it
(**Open as a photo**) and say **Not a document**; one it missed: **Is this a document?** on its photo page. Moving a
document to Removed takes all its pages, and restoring it brings them all back.

### Reading a paper

A paper's page shows each page beside its words. What it is (its kind, title, when it was written, by whom and to
whom) and a sentence or two of what it says come from the AI's reading of its words, until someone saves them under
**What it is**; whoever is named in it is matched to the family tree. Someone the AI is sure of is linked at once,
as a recognized face is; one it isn't sure of is asked about ("Is “Ben Baker” Ben Baker?"), and anyone can be added
by name. Letters between the same two people are listed together.

The AI copies out every word, but old handwriting, faint print and odd spellings can trip it: the lines it wasn't
sure it read right are marked. **Correct the words** under a page to put them right, or to type the words of a page
it couldn't read. What someone corrects or types is kept, and the AI never reads it again; **Let the AI read it
again** is for a page it read badly, after a better model was picked (Settings → AI: the model for reading
documents). Corrections, like other changes, can be undone.

### Searching the papers

The search box at the top finds papers by their words too: they are listed under **Historical**, between the people
and the photos, each with the lines that matched, the words marked, and the page they are on. A name finds the
papers of that person by any of their names, and the search's people and years narrow these as well. The Historical
page has a search box of its own, for its papers alone; **All documents** narrows them by collection, kind and the
decade they were written, and to those not linked to anyone yet.

### From your family's history

The Historical page starts with one paper from your own family's history, chosen for you: your parents' and
grandparents' first, the nearer generations before the further ones, then the rest of the family; letters, cards and
clippings before deeds and tax papers, and one written on this day in an earlier year first that day. **Read it**
opens it; once opened, from anywhere, it isn't offered to you again. **Show me another** puts it behind the rest.
With a few papers you meet each one once; with hundreds, one at a time, and a mark by **Historical** in the menu says
one is waiting, once a day at most (Settings → Browsing → From the family's history: once a day, once a week or
never).

Someone whose account isn't anyone with family in the tree (a friend of the family) gets no introductions, unless an
admin has shown them someone "with their family" on their account (Settings → Family accounts): then papers of that
family. New for you says when new documents of your family have been read.

## Other photo programs

**Bringing in what other apps knew.** A library tagged in another app starts out named here. Each photo is read once,
and what is found comes in below anything set in LineageBox, which it never changes:

- **faces named** in digiKam, Lightroom, Picasa 3.9 or Windows Photo Gallery (written in the photo, or in an XMP file
  beside it), and in Picasa's `.picasa.ini` files (with the names from its contact list in the same file, or from a
  `contacts.xml` copied into the folder or one above it). Once the photo's faces are found here, each name goes on
  the face its box covers; a name whose face wasn't found adds the person to the photo. A name nobody here has adds
  that person to People; check those under **Settings → Other photo programs**, and merge two who are one;
- **keywords** become tags (one taken off here stays off), and a keyword that is someone's name adds them to the photo;
- **captions**, unless the photo has one here (cameras' own words, like "OLYMPUS DIGITAL CAMERA", are left out; a
  longer one than a caption here may be keeps its first 2,000 characters);
- **dates**, for photos dated only by their file's time, a folder or a file name (the day a file was made, which for an
  old print is the day it was scanned, only for those dated by their file's time); and **places**, for photos without
  GPS;
- **Google Takeout's** files beside the photos (IMG_1234.JPG.json or IMG_1234.JPG.supplemental-metadata.json): when a
  photo was taken, where, its description and the people Google Photos named in it. Its date is taken only for photos
  dated by their file's time or a folder: a date in the file's name is kept.

**Settings → Other photo programs** turns it on or off (**Bring in the names, tags, captions, dates and places other
apps left with the photos**) and counts what came in.

**Giving it to other programs.** With **Write what the family gives each photo into a small file beside it** on, each
photo the family has given something gets an XMP sidecar beside it, named after the photo (IMG_1234.JPG.xmp beside
IMG_1234.JPG): names on faces (as boxes, the way digiKam, Lightroom and Picasa mark faces), who is in it, the caption,
tags given by hand, a date set by hand and a place put on the map by hand. Names recognition guessed and nobody
confirmed, and the AI's words, are left out. digiKam, darktable, ExifTool and Lightroom (for raw files) read them. The
worker keeps them up to date as names and captions change, and takes LineageBox's away from a photo that has nothing
left to say. A file of that name another program made is left alone, and so is one of LineageBox's that another program
has written into since (darktable and digiKam add their own work to the sidecar they find). Cleanup moves a photo's
sidecar with it to the Removed folder and back. Photos downloaded as a zip, and Download everything, carry the same
sidecars whether this is on or not.

## Dates

LineageBox dates each photo from its camera date, else its file name, else its folder's name, else the file's time
(a folder's date replaces only a file's time).
**Status → Where dates come from** lists the photos dated by file time, which may be in the wrong year.

To fix a wrong date (a scan dated by its folder, a camera with its clock wrong), set it under **Taken** on the photo's
page, as exactly as you know it:

- `1987-08-14`, `June 1987`, `summer 1987`;
- `Christmas 1987`, `Easter 1987`, `Thanksgiving 1987` (and Christmas Eve, New Year's Eve and Day,
  Halloween, Valentine's Day, the Fourth of July);
- `the 1980s`, `about 1987`;
- `between summer 1987 and summer 1988`.

The photo is placed in the middle of that span, and searches find it under every year it may be from. **Use the
automatic date** goes back. To date many photos at once (a roll of film), use **Select photos**.

A photo dated only by its file's time or its folder may show **Probably …** under Taken: `June 2012` when the photos
beside it in its folder were all taken that month, `about 2012` when within a couple of years, or the years who is in it
allows (nobody is in a photo from before they were born, or after they died). **Why?** says how it was worked out, and
**Use it** dates the photo that way, as if you had typed it. Otherwise it may say **Not before 2014**, from who is in
it.

An edited, resized or scanned copy that lost its camera date takes the date of the photo it is a copy of (its
near-duplicate), shown as "camera date of a copy". A date set by hand always stays.

**A camera with its clock wrong:** **Cleanup → Camera clocks** (for admins) lists the cameras, those whose photos show
people before they were born first, the usual sign. Pick one to see its photos in the order it took them, a month at a
time, with the time its clock gave each; ⚠ marks a photo with someone named in it before they were born. Then:

1. Click the first photo it dated wrong and press **Its dates are wrong from this photo**.
2. Click the last one it dated wrong (in a later month if need be), or say **every photo after it**.
3. Click one of those you know the date of (a birthday, a holiday) and type when it was really taken: the day, and the
   time if you know it (left as it is, the camera's time of day stays). **Move the photos** moves them all as much as
   that one.
4. If its clock gained or lost time as it went, click another of those photos further on and date it too: the photos
   between the two move in step, a little more or less each, and those after the last one dated move as much as it.
   A clock that was right at first and drifted later: date its first photo as it is (leave its day and time as they
   are) and a later one as it really was.

![A camera whose clock was wrong: its first photo dated wrong, every photo after it, then one dated as it really was, and all of them move](screenshots/camera-clock.webp)

The panel of a photo put right also starts or ends the wrong dates at it, forgets a date you gave, or puts them all
back. Photos of that camera read later are moved the same way, dates set by hand stay, and **Recent changes** can undo
each change (photos of the camera read since go back too). With **every photo after it**, a photo read later that would
end up in the future shows that the clock was set right again: the photos from that one on keep the camera's dates, and
the page says so, with a button to end the wrong dates there.

**Scans:** a scanner, or a phone's scanning app, dates what it scans by the day it was scanned, so a letter from 1952
scanned this year is dated this year. **Cleanup → Suggested dates** lists them in three tabs:

- **Documents:** every photo marked as a document on its page, whatever date the camera or the folder gave it, and
  those the AI describes as one that were scanned or have no date but their file's time. One the AI found that is dated
  by its folder, and isn't a scan, is left alone: someone named that folder. A date set by hand takes a document off
  the list.
- **Scanned photos:** old prints scanned the same way.
- **Looks too young:** other photos where someone named looks as they did as a child while the photo's date makes
  them 18 or older: an old print photographed with a phone, a copy dated the day it was made. A face looks like their
  childhood when it looks like a young child's, or looks most like their own photos from when they were 12 or younger
  (photos with a camera's date, or dated by hand). Each face is shown with **Not them**, for a name that is wrong. It
  finds more as you name and date their childhood photos.

A scan is known by its scanner (its camera name, such as an HP ScanJet or Epson Perfection) or by "scan" in the name
of its folder or file (ScannedPhotos, CamScanner, Scan_0001). Under each, what can tell its real date, best first:

- a date written on it: the AI reads each scan on the list once, in the hours it describes photos (documents first),
  and **Read the date on it** asks now. A year may have two digits: "JUL 63" on a print's border is July 1963. Words
  it read that give no date with a year are shown too;
- a date the AI's description saw on it;
- the family tree: a document cited for someone's life event takes its date, and a marriage certificate, birth or
  death certificate, obituary or diploma of someone takes the date of that event;
- the scans just before and after it in its folder that you dated by hand (an album is scanned in its order);
  for a document that isn't a scan, the camera-dated photos beside it;
- who is in it: not before anyone in it was born, nor after anyone in it died; and for someone who looks as they did
  as a child in it, about when their childhood photos it looks most like were taken, or else their childhood (birth
  to 12).

**Date it** gives it that date, as if you had typed it on its page. The box below starts with the date it has now:
change it to the date as you know it, or keep it, and press **Date it** there. Either can be undone on Recent changes,
and the scan leaves the list. **Its date is right** leaves it as it is and takes it off. **Remove it** moves it to the
Removed folder, as on its own page; a family member has **Suggest removing it** instead (see [Cleanup](#cleanup)).

![A scan on Suggested dates: 1 the likeliest date, from the scans beside it, 2 what who is in it allows, 3 a box for the date as you know it, 4 Its date is right](screenshots/suggested-dates.webp)

**Backs of prints:** a scanner that scans both sides of each print, like an Epson FastFoto, saves the back beside its
front, as JPEG or TIFF: `Photo_0001_b.jpg` beside `Photo_0001_a.jpg` (touched up) and `Photo_0001.jpg` (as scanned,
when the originals are kept). With **Settings → Folders → Backs of prints** on, the AI reads what is written on each
back, in the hours it describes photos, with the model for reading documents. A date written there is given to its
photo, as if you had typed it on the photo's page, and written into its file (EXIF and XMP). A date someone set by
hand stays, unless you give the photo another on Cleanup. It reads dates as people write them on prints: `2-19-77`,
`11-89`, `1987`, `1989-90`, `summer 87`, `4th of July wk 1989`, `about 1950`, and the date a photo lab printed
(`01/APR/1 03:21`, `2004/07/12`). A day and month with no year (`June 12`, `5-24`) dates nothing: `'12` with an
apostrophe is a year. The writing is often upside down or sideways, so the AI looks at it each way up. **Cleanup →
Backs of prints** lists what it read, one back at a time. Each has a box with the date read on the back, or the
photo's own date when none was read. Put it right if it is wrong, and press **Apply date and remove back**: the photo
gets the date, in its file too (a date left as it was changes nothing), and the back goes to the Removed folder.
Untick **Remove the back** to keep it: the button then says **Apply date**. When the date read on the back is wrong
and the photo's own date is right, press **Ignore date read** (**Ignore date read and remove back** while the tick is
on): a date set by hand stays, and a date the back gave the photo goes back to its own, in its file too. Either way
the back leaves the list, and Recent changes can undo the date. The backs are in three tabs:

- **Only a date:** backs with nothing on them but the date.
- **More written:** backs with a name, a place or other words besides the date, or writing that no date with its year
  could be read from. They are always kept, so these have only **Apply date**.
- **Nothing written:** backs with nothing written by hand, or only a photo lab's numbers.

What a back says shows under **On its back** on its photo's page, also after the back is removed; a back you hide from
family members says nothing to them there. Leave the setting off when photos named `_a` and `_b` in your folders
aren't fronts and backs. Of the models tried on real backs, `qwen3.5` read the most dates right: 69 of 71, where
`ministral-3` read 58 ([Choosing an AI model](models.md)).

## Working on many photos at once

**Select photos**, on a folder, a year, a tag, a search, a tour (also one from Home's memories, not kept yet), an
album, a person's page (above their life by age) or a Status list, ticks photos: click a photo, or Tab to it and press
Space. Hold **Shift** and click another photo to tick every photo between the two. Ticks stay as more of the list
loads and on its other pages, until the photos are moved away or you press **Clear**; the bar says how many are
ticked, and how many of them aren't on the screen. **Select all** ticks the whole list, also the photos further down.
Then, all at once (on a phone, **Do something with them** opens these over the photos):

- tag them, or take a tag off;
- add someone to them;
- date them;
- put them all on the map, at one place (**Put N on the map**: see
  [putting photos on the map](#putting-photos-on-the-map));
- add them to an album (type its name; a new name makes a new album), or, on an album of your own, take them out of
  it;
- have the AI describe them again (an admin may name the model in the box beside it);
- move them to Removed. On a folder's page that takes only their files in that folder; copies elsewhere stay. A
  family member suggests them for removal instead, except on a folder of their own uploads;
- download their originals as one zip (**Download**).

![Select photos: a click ticks one, Shift and a click ticks those between, and the bar at the foot dates them all at once](screenshots/select-photos.webp)

At most 5,000 photos are changed in one go, an album holds up to 2,000 photos, and one download holds at most 2,000
photos: with more ticked, the bar says so, and nothing is done to only some of them.

## Tours

**Tours** are slideshows picked from the library, such as "the kids, summer 2021" or "grandpa through the years".

- Kinds of tour are set up on **Settings → Photo tours**: who, when, which words, how many photos, photos or videos.
- Whatever a kind leaves open, a wizard asks for. Tours are saved with a name made from the answers.

  ![A new tour: Birthdays asks whose, the name fills itself in, Make the tour, then Play: the title card, and each photo with who is in it](screenshots/tour-new.webp)

- Photos are picked afresh each time a tour opens: one per group of similar shots, never blurry, with the clearest
  faces, from different days.
- **Suggested tours** come from what the library holds, such as days that come back year after year.
- Your **favorites** (♡ on a photo's page) come first: of similar shots, in a year or a month, a photo with a heart
  is picked before the others. On an admin's tour everyone's hearts count, so a photo the family loves wins.
- **Play** starts with a title card (the tour's name and the time its photos span), then shows each photo with its
  caption, who is in it and when it was taken, as exactly as that is known: "Summer 1987" for a date typed as a
  season, "1990" for a photo dated by its folder. A video plays to its end, with its sound.
- **Music** plays behind the slideshow, a track at a time in a random order, and quieter while a video plays its own
  sound. The **♪** button in the slideshow (or **m**) turns it off in that browser, for every slideshow after, until
  it is turned on again. The same music plays behind albums, favorites and Through the years.
- **♪ Music**, beside Play, lists the music: LineageBox comes with a few tracks, and **Add** puts in your own (MP3,
  M4A, Ogg, WAV or FLAC). Your own tracks play behind your own slideshows, with LineageBox's unless you choose
  **Don't play them**. An admin can have a track play behind everyone's slideshows (**For everyone**); it stays when
  their account is removed, while anyone's own tracks go with their account.
- **Save as a video** makes the slideshow into one video file (an MP4, 1280 × 720) to send to someone or play on a TV,
  with the music under it, round again as often as it takes (untick **with music** for none).
  The worker makes it in a few minutes; the page says how far it has got and offers **Download the video** when it
  is ready. It holds what you see of the tour, and is kept 30 days (**Make it again** makes a new one). A slideshow
  of more than 300 photos, or longer than 40 minutes, is too long for one.
- With family accounts, a tour can be shared with a relative's account or with everyone who has one. They see the
  photos it picks as it shows them to whoever made it, and it keeps picking new ones for them.

## Albums and favorites

**Albums** hold photos picked by hand, in the order you want them, with a cover and a caption for each: a wedding, a
reunion, a trip. Tours pick their photos by rules and change as photos are added; an album holds just what you put in
it. They are listed on **Albums** (under Tours).

- **Make one** on Albums by its name, or tick photos on any page of photos (a folder, a year, a search, a person) and
  type an album's name under **Add to an album** in the bar at the foot: a name you have no album of makes a new one
  (an admin with none adds to a relative's album of that name if there is one, and the message says whose it is).
  A photo's page adds it too, under **Albums**, which also lists the albums it is in.
- In your own album, drag the photos into order (on a phone or tablet, rest a finger on a photo a moment, then drag
  it; or use ↑ and ↓, also with the keyboard). Held near the top or bottom of the window, a photo scrolls the page,
  and Esc puts it back. Press ★ on the one to be its cover, type a caption under a photo and press Enter, and press ×
  to take a photo out (it stays in your photos; **Undo** puts it back). **✎**, beside the album's name at the top,
  renames it and takes a few words about the album, and its **Category**.

  ![An album: a photo dragged to the front, made the cover with the star, and given a caption, then Enter](screenshots/album-arrange.webp)

- An album's caption for a photo is the album's own ("Grandma, who flew in from Ohio"). Where it has none, the photo's
  own caption shows, in gray, so nothing has to be written twice.
- **Put in date order**, in your own album, puts its photos in the order they were taken, the earliest first — the
  order a trip was traveled, without dragging a few hundred photos. Photos with no date at all stay at the end.
  **Undo** in the message puts the order back.
- **Play** shows it as a slideshow in its order, after a title card; **Save as a video** and **Download all** work as
  for a tour. Opening a photo from an album, **← →** go through the album in its order.
- **Select photos**, on an album, shows its photos to tick, in its order, to work on some of them together: date the
  ones from one day, put those from one place on the map, tag them, add someone to them, put them in another album
  or (in your own album) take them out of it, with the bar at the foot, as on any page of photos (see [working on
  many photos at once](#working-on-many-photos-at-once)). **Done selecting** goes back to arranging them.
- **Show places and dates**, at the top of an album, writes on each photo where (📍) and when (📅) it was taken, to
  check a trip's album at a glance. A photo with no place or no date is marked in amber, and so is one dated before
  the photo ahead of it (⚠): out of order, or its date is wrong. The line above the photos counts them, and while you
  select photos, **Tick them** beside each count ticks just those, ready for **Put N on the map** or a date in the
  bar at the foot. In your own album the ⚠ marks follow the photos as you drag them into place. Your browser keeps
  showing places and dates on every album until **Hide places and dates**.
- **Categories.** Give an album a **Category** under **✎** beside its name (Vacations, Holidays, School: your own
  words), and
  **Albums** gets a button for each category: press one to see only its albums, **No category** for those not given
  one yet, and **All** for every album again. Typing a category another album has offers it, so they stay one. A new
  album made while one category is showing is in it, and those you share an album with see its category too.
- **Order**, on Albums: **Latest changed** puts the album you worked on last first; **By name** lists them by their
  names (*Trip 2* before *Trip 10*). Your browser keeps the one you pick.
- **🗺 See the journey**, on an album whose photos were taken in two or more places, follows the album on the
  map, stop by stop: see [journeys](#journeys).
- With family accounts, each member has their own albums, and shares one as a tour is shared: they see its photos
  in its order, including those of your family they couldn't see before, but not photos others shared with you.
  Others may look at an album shared with them; only its maker, or an admin, changes it.
- **Favorites**: **♡** on a photo's page (or **h**) gives it your heart. Each account has its own. **Your
  favorites**, on Albums, lists them, the latest first, to play or to make into an album. Tours and Home's memories
  show favorites first.

## Journeys

A trip — Michigan to Colorado, on to Yellowstone, Mount Rushmore and the Mall of America, then home again — is
an album whose photos are in the order you traveled. **🗺 See the journey**, at the top of such an album,
draws it on a map of its own. It draws itself when the page opens, the way a travel film does: the first place, then
a dashed arc out to the next, a place again, and on to the end. Each leg keeps an arrow showing which way it went,
and once the whole way is there, dots run along it.

![An album's journey drawing itself on the map, then Follow the journey running along it](screenshots/journey.webp)

Nothing new has to be made or kept up to date. The journey is read from the album every time it is shown, so putting
its photos in another order, or on the map, changes it at once.

### Making one

1. **Put the trip's photos in an album.** Tick them on any page of photos (a folder, a year, a search) and type an
   album's name under **Add to an album** in the bar at the foot — a name you have no album of makes a new one.
   The same photos can be in as many albums as you like, so an album for the trip takes nothing away from the albums
   of each place you may already have.
2. **Put them in the order you traveled.** The album's own order is the order of the journey. **Put in date order**
   on the album's page is usually all it takes; otherwise drag the photos into place (on a phone or tablet, rest a
   finger on one a moment first).
3. **Make sure they have places.** A photo from a phone or a camera that recorded where it was is already on the map.
   For the others, tick the photos of one stop on any page of photos and press **Put N on the map** in the bar at the
   foot, which asks for one place for all of them at once ([putting photos on the map](#putting-photos-on-the-map));
   one photo at a time, it is **Put it on the map** in its Details. An admin can also place a whole folder from the
   folder's page, which covers every photo in it without a place of its own. The journey says how many of the album's
   photos still have none.
4. **Press 🗺 See the journey.** It comes up on the album's page as soon as its photos were taken in two or
   more places (or in one, once you say where the trip started and ended: below), and **Albums** marks such an album
   *a journey of N stops*.

### Where it started and ended

Most trips start and end at home, and nobody takes photos of the morning they leave or the evening they get back. On
your own album's journey, the line above the map says where it starts and ends: at its first and last photos, until
you say otherwise.

- **Say where it started** opens the map to put the start on it, as you put a photo there: find a town, an address or
  coordinates, or click the map, then drag the pin to the spot. **Call it** gives it a name, such as *Home* or
  *Grandma's*; left empty, it goes by its town. **It ended here too** is ticked for a trip there and back, so one
  **Save** sets both. **Say where it ended**, beside it, puts an end of its own somewhere else (a move, say).
- Home was one place in some years and another in others, so each album keeps its own. The places your other
  journeys started or ended at are offered as buttons, those of the years nearest this album's first, so the home
  of that time is a click away.
- The start and the end are stops of their own, with no photos needed. Photos at that end of the album that were
  taken near it are put with it, so the photos you took at home before leaving belong to *Home*.
- An album whose photos were all taken in one place (a week at the lake) draws a journey once it has a start: out
  from home, the lake, and home again.
- **Change** puts it somewhere else; on the map, **Start at its first photos instead** (or **End at its last photos
  instead**) takes it away. **Undo** in the message puts it back as it was. Those you share the album with see the
  start and the end on its journey too.

### Reading it

- **The stops** are the places, in the album's order: photos taken near one another, one after another in the album,
  are one stop. Going back at the end to the place you set out from is a stop of its own, as it was a day of its own.
- **Places this close are one stop** changes how near counts as the same place: **5 km** keeps neighboring towns
  apart, **25 km** is the usual, **100 km** makes a day's drive one stop. An album whose photos were all taken within
  25 km of one another (a week staying in one town, with days out in the next) is read at 5 km to begin with, so it
  still draws a journey.
- **A stop's name** is the place its photos were put at by name, else the nearest town.
- **Follow the journey** runs a light along the line, waiting at each place and lighting it up in the list below;
  press it again to stop. A computer or phone set to show less movement leaves the line still until you press it.
- **A numbered pin**, or a stop's name under the map, shows that stop's photos. Each stop says how far it is from the
  one before, as the crow flies, how many photos it has and when they were taken, and the album's caption for its
  first photo, if it has one.
- The line is the way **between** the stops, not the roads you drove: LineageBox knows where the photos were taken,
  not what lay in between.
- **On the Map page** too: tick **Journeys** in the box at its top right to see every journey at once. They all draw
  themselves together when the map opens, then stay as they are. It is on to begin with, and what you tick there is
  remembered in your browser.

### If it doesn't look right

- **A place in the wrong spot**, or one photo off on its own in the middle of the trip, is usually a photo whose
  place came from its folder rather than from itself. Open it and **Put it on the map** to say where it really was.
- **A stop that should be two** (or two that should be one): try another **Places this close are one stop**.
- **A stop called after the wrong town**: the list of towns that comes with LineageBox has none under 5,000 people,
  so a spot in a village is called after the nearest bigger town. Put one of its photos on the map by the village's
  name (**Find a place**, then **Look it up on OpenStreetMap**), and the photos within 2 km of it take that name too.
- **Stops in the wrong order**: the album's order is the journey's order. Press **Put in date order** on the album's
  page, or drag the photos into place. **Show places and dates** on the album marks with ⚠ each photo dated before the
  one ahead of it.
- **Photos with no place yet** are counted under the map and left off the line. They stay in the album. **Show places
  and dates** on the album shows which they are, and while you select photos, **Tick them** ticks them all.

## Cleanup

The **Cleanup** page lists what could go. Nothing is removed until you pick it, and removed files go to a Removed folder
next to their watched folder, keeping their folder path. **Removed** restores a whole cleanup step at once, or a single
photo from its page. **Empty the Removed folder** is the only thing in LineageBox that deletes your photos and
videos (Reorganize folders, under [Settings](#settings), can also delete other programs' junk files). You can also
delete files from a Removed folder yourself, over the share: the worker notices on its next check and forgets them, so
the storage on Status stops counting the room they took and they are no longer offered to be put back.

Its cards come under **Loading** while their numbers are worked out, a few seconds each on a big library, and each
then moves to **Needs attention**, when it has something to look at, or to **No issues**, so the page doesn't shift
under you as they come. **Recent changes**, **Kept** and **Removed** are lists of what was done, not work to do, so
they are always under No issues.

**Private papers** comes first: photos that look like identity cards (a driver's license, a
passport, a Social Security card), bank and credit cards, checks, tax forms, insurance cards, health records, or the
birth and marriage certificates of people still living. Family members shouldn't see these, but a family member sees
any photo with someone they see named in it, so a driver's license whose face is recognized is seen by that person's
whole family. The card turns red while there are some, and admins are told on **New for you** when new ones are found.
An admin sees the whole library's; a family member sees those among the photos they uploaded and the photos shared
with them, to hide or keep as they choose.

- Tick them and press **Hide from family members**: no family member sees them again, whoever is in them, on any page,
  share or photo frame. Whoever uploaded one still sees it, and admins do. **Fine to show** stops listing those that
  aren't private. **Undo**, or Recent changes, puts either back; a hidden photo's page has **Show to family members
  again**.
- **Move to Removed** (admins) takes the ticked photos out of the library, to the Removed folder, as on the other
  Cleanup lists: those you don't want to keep at all. An admin can put them back from **Removed** until it is emptied.
  A family member presses **Suggest for removal** instead; photos they uploaded they can also move to Removed
  themselves, from their folders or the photo's page.
- They are found in the AI's descriptions: a phrase such as "driver's license" or "tax form" in a description of a
  document or an object (not one of people, where "identification" is a badge at the zoo), or something in the text
  it read off the photo that looks like a Social Security number or a card number. That text is never shown on the
  list, only what it looked like. Photos not described yet aren't found, and some found are something else.
- Certificates of people who have all died (by their death, or born over 110 years ago) are family history and aren't
  listed.

- **Duplicate copies:** folders holding byte-identical copies of the same photos. You remove the copies on one side,
  and the photo stays on the other. A photo's last good copy is never removed this way: another has to be on the disk
  at that moment, and not be damaged. Nor is a copy that was changed in another program and not read again yet: it may
  be another picture now. For the similar shots below, too, one that stays has to be there, and it is looked at once
  more when the Removed folder is emptied: what is all there is of a photo stays there, for you to restore.
- **Similar shots:** burst shots and copies of the same picture, with a filter for each kind:
  - **Smaller copies:** the same picture at a lower resolution.
  - **Same-size copies:** saved twice, re-saved or renamed.
  - **RAW + JPEG:** choose whether to keep the raw file or the JPEG.
  - **Copies without the camera date.**
  - **Burst shots**, and groups of **4 or more photos**.

  Copy kinds have a button to move the ticked photos from every group at once, as one step you can restore. The
  suggested keeper is the largest, then the one with the best date (one set by hand, then the camera's), then the
  sharpest. Each photo shows its date and where it came from, and its folder, because the small copy is often the one
  in a named album.

  A photo that holds something none of the photos staying has is left unticked, and says what: a date set by hand,
  the camera's date or another app's, GPS, people named, tags given by hand, an album, its place on the map, a
  caption, comments, a favorite or the back of the print. Moving every group at once leaves it too. When it's the
  date, **Give this date to the suggested keep** dates the photo to keep as that copy is, and the copy is ticked once
  nothing else is only on it. Tick it yourself if it can go anyway.
- **Damaged files:** files a disk damaged: cut short, with a blank stretch where a block couldn't be read, or with
  different bytes than when they were cataloged. The worker reads every file whole once, a while each pass. Move them
  to Removed, or copy a good one from a backup over the damaged file, which keeps the photo's names, date and albums.
- **Blank and blurry:** ranked by a sharpness score measured from the pixels, worst first. Black frames and lens caps
  come first, and soft keepers further down. The cut-off is under **Settings → Cleanup**.
- **Papers, screens, wiring and repairs:** photos without people whose description mentions things like "receipt",
  "computer screen" or "wiring", to remove if they were only taken to remember something. These lists grow as
  descriptions finish. Papers that are private are under **Private papers**, to hide, whether or not they go.
- **Turned photos:** photos that are probably on their side, judged from the faces in them, with the AI as a second
  opinion when it is on. Confirming writes the rotation into the file too: into the orientation tag of a JPEG, TIFF
  or NEF (with ExifTool), without re-compressing it. Many programs ignore that tag in a PNG, so a PNG's picture itself
  is turned and saved again, which loses nothing, as PNG keeps every pixel. A PNG with 16 bits a color, or a moving
  one, can't be turned here; mark it fine if it is right as it is.
- **Family tree:** checks, with nothing to remove:
  - someone with only one parent entered, or with more than two by birth;
  - siblings with no parents;
  - dates that can't be right (born before a parent, or after a parent died). A date known only as before, after or
    about a year counts as wrong only when nothing it may mean is right;
  - photos that don't fit the dates: someone named in photos taken before they were born, or more than a year after
    they died, or in a photo from before a parent was born. The name may be wrong, or the photo's date (a scan of an
    old photo often has the day it was scanned); **see the photos** opens them. Marked fine, one comes back if more
    such photos are named;
  - two names that may be one person ("Jenny" and "Jenny Smith");
  - parents with no sex set;
  - a child's parents not entered as partners;
  - someone with two current partners, both living.

  **Fine as it is** stops listing one that is right.
- **Same person?:** people who may be in the catalog twice: added by a family member under a name already here, or
  two people anyone added whose faces look like one person's, though they were never named in one photo together
  and aren't linked in the family tree. **Same person: merge** makes them one (Recent changes can undo it);
  **Different people** stops listing them.
- **Camera clocks:** cameras whose photos show people before they were born, to put their dates right at once (see
  [Dates](#dates)).
- **Suggested dates:** scanned documents and photos dated by the day they were scanned, and photos where someone looks
  too young for the date, each with what can tell its real date (see [Dates](#dates)).
- **Backs of prints:** the backs of prints scanned front and back, with the date the AI read on each, to check and
  remove (see [Dates](#dates)). Only when Settings → Folders → Backs of prints is on.
- **No faces found:** photos where the AI sees people and no face was found, to look at again or set aside.
- **Suggested for removal:** photos family members suggested removing, each with who suggested it and from where
  (Blank and blurry, its own page...). Move the ticked ones to Removed, or press **Keep** for those to stay: either
  takes them off the list. Only when someone has suggested one.
- **Keep** takes photos off the lists for good. Tick them and press **Keep**, press **Keep all** on a group of similar
  shots, or **Keep both** on a pair of folders. **Kept** lists them all and can put any back.
- **Recent changes:** what was changed on the site (names given, people merged or removed, tags, dates, the family
  tree, folders' meanings, photos and folders hidden from family members), newest first, with **Undo** for each,
  whether or not family accounts are on. An undo never overwrites a change made over it since; it says so instead.
  Changes are kept for 90 days, then forgotten.

Any search result has **Select photos**, to tick some and move them to Removed (a family member suggests them for
removal instead).

A family member's Cleanup page has the lists of the photos they see: **Confirm faces**, **No faces found** and
**Family tree** for their part of the family, **Suggested dates**, **Blank and blurry**, **Similar shots**, and
**Papers, screens, wiring and repairs**. They mark faces, dates and problems right, look for faces again and date
photos, as an admin does; each change has its Undo. Where an admin moves photos to Removed, a family member presses
**Suggest for removal** (or **Suggest removing it** on a photo's page): an admin then finds them under **Suggested
for removal**, and the photos leave the family member's own lists. The photos they uploaded they still move to Removed
themselves, from their folders. **Private papers** and **Turned photos** list only the photos they uploaded and those
shared with them (a folder, a photo, or their partner's uploads): those they hide and turn as an admin does, since
turning changes the file. Keep, moving every group of similar shots at once, Duplicate copies, Damaged files, Camera
clocks, Backs of prints, Same person?, Kept, Removed and Recent changes are admins' only.

## AI assistants

An AI assistant, such as Claude or ChatGPT, can work with LineageBox for you: answer questions about the family ("who
were my great-grandparents on my mother's side?"), or do the typing, such as reading a pile of scanned letters into
papers with who they mention, or putting a family history book into the tree. Add LineageBox as a connector (an MCP
server) in the assistant, with the address shown on **Connected apps** in the round button's menu. The assistant
opens LineageBox for you to sign in, and you choose whether it may only look, or also make changes.

It works as you, and does no more than you can: a family member's assistant sees only their part of the family.
Changes to people, the family tree and papers are listed on **Cleanup → Recent changes** (admins), with Undo. Files it
adds, family trees it brings in and tree problems it marks fine are not: make a backup before an import. **Connected
apps** lists the assistants
you let in, when each was last used, and **Revoke** stops one at once. It also makes a token for a script of
your own. [The API and MCP](api.md) says how to connect each assistant, and lists everything they can do.

## Status

- what the worker is doing now (and when the AI last described a photo), and its recent activity;
- **Work in progress**: each kind of work (reading new files, finding faces, looking closely at every photo for
  faces, sharpness, the damage check, the search, descriptions, transcripts, chapters, video copies), with a bar of
  how far it is, how many of how many, and the time left at the pace of the last day. The worker notes what is left
  as each pass starts and ends, so the pace counts the hours between passes too; a pass or two after a start it can
  tell. **Not moving lately** means it is waiting for its turn after other steps. The AI's work and transcripts say
  what they wait for instead: the describing hours (with the next start), Ollama or Whisper not answering, a model
  that can't look at pictures, or that they are paused or off; the video copies say when folders are read-only for
  LineageBox. A line above the rows says when the AI's work and transcripts run;
- downloads (face models, Ollama models, Whisper models), while there are any;
- red notes when something needs attention, such as Ollama not answering, a model that can't look at pictures or a photo
  folder that can't be read;
- **Storage**: how full each disk is that holds the watched folders or LineageBox's data folder, and how much of it
  is photos and videos, removed files waiting in the Removed folders (emptying them gives that back), LineageBox's
  previews and catalog (measured once a day), and other files. It turns red when less than a tenth, or less than
  20 GB, is free.
- **Backups**: the last good nightly copy of the catalog (when, where, how big, how many are kept), and a red note
  when a copy failed or none has been made for two days.
- **Alerts**, at the top when there are any: the newest of the admins' alerts from New for you (photos that look like
  private papers, damaged files, a disk nearly full, a service with a problem, a newer version).

It refreshes itself every 10 seconds. The numbers link to their photos (all with GPS, all dated by file time, each
format), and pointing at a line says what it counts. **Check now** starts a worker pass at once.

## Settings

Changes here apply without a restart. They are kept in the catalog, so the web UI and the worker both see them, and
they win over `.env` and config files. On a new LineageBox, [the first steps](#the-first-steps) on Home point to the
parts to set first (the watched folder, the AI). Light or dark is not here: each browser chooses its own, under
the round button at the top → Colors.

The menu at the side shows one part at a time (on a phone, it is above the settings):

- **Folders:**
  - **Watched folders:** browse the photos and press **Watch**, or paste a network path. **Stop watching** hides a
    folder's photos but keeps their descriptions and names in case it comes back. A folder that had photos and
    lists none is taken for one whose disk is away, with a red note, and its photos stay on the pages: **I emptied it**
    says that they are gone.
  - **Scanning:** how many photos are read at once, and folder names to skip. A slow disk or share does better with
    fewer.
  - **On the network:** the network paths for **Copy network path**.
  - **Set in the config file:** the photo folders, the catalog folder and the network allow list. They are set only in
    the config, so a mistake on the page can't lock anyone out.
- **Reorganize folders:** moves every photo, video and recording in the watched folders into a folder for its year and
  month (`2016/2016-07`), by the date LineageBox has for it, keeping its name (a second of that name in the same month
  gets ` (2)`). Ticked, **Folders by kind** puts `Photos`, `Scans` (scanned prints), `Videos` and `Recordings` at the
  top, each with its years and months; a photo whose date gives only the year goes in the year's folder, one with none
  in `Undated`. **See where everything goes** shows the new layout, how many files move and a few examples, and moves
  nothing. A photo's own files go with it (its sidecars, Google Takeout's `.json`, a video's 720p copy, a Live Photo's
  clip); every other file goes to `Other files`, under the path it had, and the emptied folders go. The family's
  uploads, historical papers, the Removed folders, ignored folders, a disk mounted inside, and folders with photos the
  worker hasn't read yet stay as they are. Two more, ticked to begin with: **Take away empty folders** removes every
  folder with nothing in it, also those that were empty before; **Delete junk** deletes what other programs leave in
  photo folders that holds nothing of yours (`Thumbs.db`, `desktop.ini`, macOS's `.DS_Store` and `._` files, Dropbox's
  marks, thumbnail caches such as `.thumbnails` and `@eaDir`) rather than keep it in `Other files`, for good. With
  nothing to move, **Tidy now** does only those. LineageBox moves the files itself, so nothing is read again and nothing
  is lost: names, tags, dates and captions stay, what the old folder names said (a date, an event, a place, who is in
  it) and hiding or sharing a folder still go for its photos, and search finds them by those names. It takes minutes;
  the page shows how far it is, and the worker doesn't look through the folders meanwhile. **Put back** undoes the
  latest one that moved files, but for files moved or removed since (junk deleted stays deleted). Other programs and
  backups that know the photos by where they are will find them moved.

  ![Reorganize folders: 1 See where everything goes, 2 the new layout, with how many files move and a few examples, 3 Reorganize now](screenshots/reorganize-folders.png)

- **Schedule:** how often to look for new photos, and when the AI may describe: any time, certain hours and days, or
  paused.
- **AI, speech and faces:** **AI (Ollama)** and **Speech in videos, recordings and stories (Whisper)**: on or off, the
  address, the model, how many at a time, and a connection check; for speech, the **language spoken** (auto, for
  Whisper to tell from the speech, or a code such as en). **Faces:** on or off, and how often to look closely at
  every photo again (every 6 months, every year, or only when you ask), with how many are left.
- **Map:** looking up place names with OpenStreetMap's Nominatim. It is off until you turn it on, because it sends the
  place names (and nothing else) to nominatim.openstreetmap.org. It looks up a few a minute and each name only once, as
  Nominatim's [usage policy](https://operations.osmfoundation.org/policies/nominatim/) asks. That policy allows light
  use only: turning it on is your decision, and an install with thousands of place names, or many installs sharing one
  service, should use another Nominatim (`[places] url`, [configuration](configuration.md)). **Look up addresses**
  (on) is the button under the box that [puts photos on the map](#putting-photos-on-the-map): it sends an address
  only when someone presses it.
- **Other photo programs:** XMP sidecars beside the photos (off until you turn them on), and bringing in the names,
  tags, captions and dates other apps left with the photos, with what came in so far ([other photo
  programs](#other-photo-programs)).
- **Tours:** the kinds of tour.
- **Cleanup:** the Blank and blurry cut-off, and how sure Turned photos must be.
- **Browsing:** how long to point at a photo before it shows larger (0 turns that off).
- **Address and HTTPS:** host names, the reverse proxy and the HTTPS certificate ([remote access](remote-access.md)),
  and whether passkeys can be set up.
- **Updates:** whether to look for a newer version once a day.
- **Usage reports:** what LineageBox may tell its project about itself once a day, a box for each part: how it is set
  up, how big the library is (as ranges), what is used, the AI models, the computer, problems and updates, and the
  country (unticked to begin with). Never anything about your family. Nothing is sent until an admin presses
  **Save** there once; until then the menu shows **Usage reports** to admins. **See exactly what the next report
  holds** shows it word for word, and **Delete what was sent** asks the service to delete every report from this
  LineageBox ([usage reports](telemetry.md)).
- **Backup:** the nightly copy of the catalog, on unless you turn it off: where it goes (a folder in the data folder
  unless you name another, such as a second disk or a folder Dropbox or Google Drive keeps in sync), how many to keep,
  and **Back up now**. **Download everything** gives one zip of the family's work (the tree, names on faces, dates,
  tags, captions and comments, the words of documents) that any other program can read ([export](export.md)); restoring
  a copy is in [installation](install.md#updating-and-backups).
- **Photo frames:** links for a tablet, a TV or a Home Assistant dashboard that show memories, a tour or an album
  without anyone signing in, each with **Turn off** ([photo frames](#photo-frames-and-tvs)).
- **Family accounts:** **Accounts and sign-in** (with each account's passkeys and passkey links), and **Codes for
  signing in at home**, when accounts are used ([family accounts](family-accounts.md)).

## Keyboard

- `?` shows the page's help and keys.
- `/` searches.
- In a box for a name, `↓` `↑` go through the people suggested and Enter uses the one picked; Enter with none picked
  adds the name as typed.
- `g` then a letter goes to a page (the help lists them).
- On a photo, `←` `→` step through photos and `Esc` goes back; `h` gives it your heart, or takes it off.
- On a tour, an album or Your favorites, `p` plays the slideshow. The slideshow holds the keyboard while it plays:
  space pauses, `←` `→` step, `Esc` closes it and puts you back on **Play**; a screen reader stays in it.
- On someone's Through the years, `p` plays or pauses and `←` `→` step a year.
- On a journey, `p` follows it along the line, and stops it again. Tab reaches each numbered pin; Enter or Space
  opens it.
- The keys of one letter or sign (`?`, `/`, `g` and the letters on buttons) can be turned off at the foot of the help
  (**Keys of one letter or sign**), in each browser: for a screen reader or speech software of your own, or if they get
  pressed by mistake. The arrow keys, `Esc`, Tab and Enter still work, and the help opens from **?** at the top.
- On a long page of photos, Tab reaches the years and months at the side; one picked moves the keyboard to its first
  photo.
- On the map, Tab reaches each circle; Enter or Space opens it, and `Esc` closes it again.
- On Upload, Tab reaches **Pick photos or documents** and **Pick a folder**; Space or Enter opens the browser's picker.
- After a change made from the keyboard you stay at what you pressed, or go on to what follows it where that is gone,
  also when the page loads again.
- On a phone or tablet (a screen with no mouse to point with), the help and the pages leave the keys out: there is no
  keyboard to press them on.
