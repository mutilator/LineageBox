# Changelog

What's new in each release of LineageBox, newest first. A release's section here is also its notes on GitHub: CI
copies it there when the version is tagged ([releases](docs/development.md#releases)).

A **catalog update** adds to the catalog's tables. LineageBox copies the catalog before it updates it, and earlier
versions can't open the updated one.

## 1.17.0 (2026-12-24)

**Catalog update** (migrations 052 to 059).

On its first pass after the update, the worker makes the search index again, reads originals with wide colors again and
tries again the videos and files a disk that was away had marked as unreadable. The site works meanwhile.

### New

- **A red note says when photo folders can't be read.** Status and Settings say when a watched folder isn't there,
  can't be read or looks disconnected, with which user LineageBox runs as and whom the folder belongs to, and the setup
  wizard warns about it too. Nothing in such a folder is marked missing until it is back. For a folder you emptied
  yourself, **I emptied it** in Settings → Watched folders says so.
- **The Whisper service can keep to one graphics card.** `--gpu` picks the card on a computer with several,
  `--device gpu` always uses it, and `--preload` with `--idle-minutes 0` keeps Whisper loaded, for a voice assistant
  that should answer at once ([speech to text](docs/whisper.md#on-a-windows-pc-with-an-nvidia-graphics-card)).
- **Family tree checks find people with too many parents or partners.** Someone with more than two birth parents, or
  two current partners, as merging two entries of one person can leave, is listed on Cleanup. A child adopted by a
  stepparent isn't listed as lacking a parent ([cleanup](docs/user-guide.md#cleanup)).

### Updated

- **A big library is much quicker.** Name faces, Confirm faces, People, the Family page, the family tree, Home, search
  for family words and every page of Cleanup open several times faster with tens of thousands of photos: the worker
  keeps ready who the unnamed faces may be, so nobody waits while they are compared.
- **Find more photos of these people works in the background.** The worker looks through the unnamed faces while the
  site stays quick for everyone, and People shows what it found when it is ready
  ([naming faces](docs/user-guide.md#naming-faces)).
- **Dates are read the way people write them.** The date box takes *Saturday, June 3rd, 1952* or *8/14/87*, a life event
  *Sept 12*, *6-12-1984* or *c.1950*, and search *April 19th, 2025*, *4/19/2025* or *apr 2025*. Backs of prints reads
  *2 19 77*, *1989-10* and *about 1950*, and Suggested dates *JUL 63* on a print's border
  ([dates](docs/user-guide.md#dates)).
- **New photos are described sooner.** Describing gets at least 20 minutes of every pass, so new photos don't wait
  until a whole library is checked or its videos are transcribed.
- **More can be undone.** Hiding a photo or a folder from family members, and changing whom an account sees, are on
  Recent changes with **Undo**. Dating a photo, moving photos to Removed and changing a family link say so in a message
  at the foot of the page, the first and last with **Undo** beside it.
- **On a phone there is more room and less to miss.** The bar for ticked photos takes a line or two, and **Do something
  with them** opens the rest. The search box opens across the top while you type in it. Small links, tags and boxes are
  easier to tap, and typing in one doesn't make an iPhone zoom in.
- **Pages are easier to read.** Small gray words, counts, chosen filters and the dark theme's red stand out more, and
  links inside sentences are underlined.
- **A removed photo's page says where it is**: in the Removed folder, why, and **Restore** beside it.
- **Adding a relative understands everyday words**, such as mom, dad and kid, and asks about a family word that looks
  misspelled instead of making a label of it.
- **Download everything also holds what your historical papers say**: their words page by page, their date, writer and
  recipient, whom they name, and which scans are their pages ([the export](docs/export.md)).
- **Assistants can read long answers in parts**: a book's pages, someone's long notes, long lists. They can add to
  someone's notes instead of writing them all again, and the page that lets an app in says which of its changes can be
  undone; bringing in a family tree file can't be ([AI assistants](docs/api.md)).
- **Uploading a kind of file LineageBox can't take is answered in one sentence**, and **Which kinds?** on the Upload
  page lists the kinds it takes.
- **Settings and the setup wizard say what the face models are licensed for**: InsightFace licenses them for
  non-commercial research purposes only.
- **The images are built from one tested set of packages**, and are started before they are published.

### Fixed

**Cleanup and the photo files**

- **Cleanup never moves or deletes a photo's last good copy.** Another copy counts only if it is on the disk at that
  moment and isn't damaged, and a copy changed in another program stays until it has been read again. The same goes for
  similar shots, and it is checked once more when the Removed folder is emptied.
- **An interrupted move to Removed is finished.** Files moved when LineageBox was stopped in the middle are listed
  there, to put back or delete. Emptying the Removed folder while a disk is away leaves what is on that disk listed.
  Removing a document of several pages moves all of them, and restoring it brings them all back.
- **A photo edited in another program keeps its names.** A photo, video or paper saved again under its own name keeps
  its names, date, tags, albums and hiding, as long as it is still the same picture (turned, brighter or smaller, not
  cropped). Another picture saved under a hidden photo's name is hidden too.
- **A folder renamed or moved on the share keeps what was set for it**: its meaning, its place on the map, whom it is
  shared with, and that it is hidden. Search finds its photos by the new name.
- **One bad file or folder doesn't stop the rest.** A file name that isn't readable text, a folder that can't be opened,
  a file date before 1970 on Windows, a file that makes the worker stop or a damaged preview is passed over, and Status
  names it, where it kept the photos after it from being read.
- **Damaged files lists damaged files.** Good scans, screenshots, pictures on a plain background and photos turned while
  files were being checked aren't on it, and a good copy put over a damaged file takes it off.
- **Two people changing one photo at once both have their change written into its file**, and a photo being written into
  when the power goes is put right at the next start. A damaged copy is left alone.
- **Photos of the same name uploaded at the same moment are all kept**, and an upload is safely on the disk before it is
  said to be saved. What an interrupted upload leaves on the photo disk is deleted after a day.
- **Photos show their full colors.** Previews of photos with wide colors, from iPhones and other cameras, are made again
  in the background. Phones' 200-megapixel photos are read.
- **Copying the library to a new disk doesn't make its photos disappear** while their previews are made again.
- **Reorganize folders** uses a folder that is already there as *photos* or *videos* in small letters, on disks that
  ignore case, so its files can be put back. Putting back can be tried again when no file could be moved.

**Faces and people**

- **What people say about a face always stays.** A name, or a "not a face", given while the worker was recognizing faces
  could be replaced by the name it recognized, and undoing a change after someone was removed or merged could put the
  next person added on their faces.
- **Each face is kept once.** A photo could get two boxes on every face when Look for faces again was used before the
  worker's first look, or by two people at once.
- **Someone whose birth is "before 1960" or "about 1950" is recognized in earlier photos**, and isn't taken for born in
  that very year by Ages to check, Suggested dates, the family checks or a person's life by age.
- **Putting a wrong name right on one face in a video** also puts it right on the video's other faces that took the name
  from it. **Undo** on Name faces brings the face or group back at once, and a yes or no on Seen together keeps to what
  others have said meanwhile.

**The family tree**

- **Brothers and sisters share only their birth parents.** Those entered as such share the birth parents entered for any
  of them when those can be one couple, and are half-siblings when they have different ones. Someone fostered or adopted
  doesn't give their foster or adoptive parents to their brothers and sisters: if those were adopted too, enter it for
  each.
- **The tree shows a line down to its last generation** instead of stopping after nine, and parents always stand above
  their children. A partner who is also a distant cousin is called a partner, and a brother's wife a sister-in-law.
- **Merging two entries of one person keeps what both say**: the fuller date of their births, deaths or weddings, the
  places and notes the kept one lacks, and the documents, sources and stories of both. **Undo** gives each back its own.
- **Changing one thing about a life event leaves the rest of it alone**: its note, what kind of wedding it was, and a
  date an import wrote in its own way.
- **Adding a birth name makes the name someone goes by their married name**, so pages and exports don't show two birth
  names. Jr. and III aren't taken for surnames.
- **Family tree files come in and go out whole.** Imports keep a second home, job or census of the same date, notes kept
  as separate records, surname prefixes (van, de la), Jr. and Sr., and weddings after a divorce, and their report lists
  what of the file has no place here. The GEDCOM 5.5.1 export keeps every paragraph of a long life story, and a tree
  exported from one LineageBox comes back the same in another, with former couples, foster parents and the name the
  family calls someone by. With portraits, it doesn't take minutes when some people have thousands of faces.
- **Pressing Bring it in twice doesn't add everyone twice**, and it follows the choices as the page shows them, saved or
  not. The import page of a big family tree opens at once.
- **Exporting the family tree takes along only what it is about**: the documents linked to someone in it or to one of
  their life events, and none that only admins see. With living people's details left out, the sources cited only for
  them stay out too, and any portrait photo a living person is named in.
- **Read into the family tree takes fewer people for the wrong ones.** Only the children listed after "their children"
  become the couple's, a wife or husband also called a best friend isn't left out, divorced parents with new partners
  aren't made husband and wife, "born in Germany" stays Germany, and two notices of the same family can be read before
  either one's changes are made. A date or a parent that doesn't fit the tree isn't ticked to begin with.

**Historical papers**

- **One page the AI can't read doesn't keep the rest of a paper from being read**, and reading or showing several typed
  PDFs at once can't crash the worker or the site.
- **A paper is summed up again when its pages change**, or its words are corrected. Summaries written by the family stay,
  and so does who you said is, or isn't, named in it.
- **"Mrs. John Miller" isn't taken for her husband**, nor John Miller Jr. for his father: when the names don't say for
  sure, you are asked.
- **Searching papers finds words that are on different pages of one paper**, leads to the right page after pages are
  moved, finds what you just typed or changed at once, and knows people by the name they were given since.
- **Searching for a war finds the moments about that war**, not every moment of the years around it, however it is
  written: *WWII*, *World War 2*, *the Great War*.
- **A paper's details can be saved whatever its date says**, and a date in words doesn't keep the days of an earlier
  one. Word and OpenDocument files locked with a password are kept to download instead of being listed as damaged.
- **Every document linked in the family tree shows its page and is read by the AI**, those from an import or a reading
  into the tree too.

**What family members see**

- **A hidden page stays hidden.** A page of a paper, or the back of a print, that is hidden from family members doesn't
  show its words, nor who is on it, on the paper, in search or in the paper's summary. Hiding a whole paper, a print or
  a Live Photo hides its pages, its back or its clip.
- **When an admin stops showing someone to a family member**, their memories and suggested tours stop naming that person
  at once. Someone outside your part of the family who shares with you isn't named, nor is their uploads folder.
- **Undoing photos added to a shared album closes them again** to those it is shared with. Undoing a new person, event
  or album is refused once someone has added to it.
- **After signing out, the browser's Back button asks for a sign-in** instead of showing the last page.
- **Visitors behind a reverse proxy aren't taken for someone at home** where LineageBox listens on IPv6 too.
- **The first visit after setting up shows Home's memories**, also when two people open it at the same moment.

**Dates**

- **An impossible date in a folder's name** ("Church picnic 6.31.15") doesn't stop search and AI descriptions for new
  photos, and photos dated that way are put right.
- **Every back of a print is read.** Backs already read were picked again on each pass, which could keep the rest
  waiting. A day and month with no year doesn't date the photo, and a name like Mary isn't taken for March. Backs nobody
  has checked whose date was misread or missed are dated again from the words already read. A date taken off the photo
  is taken out of its file too.
- **Wrong camera clocks stop where the clock was set right**, so new photos don't end up in the future.
- **Suggested dates opens quickly with thousands of scans in one folder**, and Looks too young finds all the childhood
  prints photographed together, not only a few of them.
- **File names with milliseconds date the photo to the second** (*IMG_20160811_182239123.jpg*), and a Pixel phone's
  *PXL_* names are read in local time. Photos already in the library are put right.
- **Photos known only by their year** aren't found as January's or winter's, and don't fill the "years ago" memories
  around New Year, a photo frame's memories of this week or a tour around someone's birthday.

**Search, the map and albums**

- **Search finds more of what is there**: a tag or person added to one of a group of similar shots, whichever it was;
  folders by their names as written ("21st Birthday", "McDonald wedding"); names typed without their accents; and, by
  meaning, many more photos when the search is narrowed to a person, a year or a place.
- **A photo dropped anywhere on a zoomed-out map can be saved**, a journey across the Pacific is drawn over the Pacific,
  and a photo put on the map shows there even when a near-duplicate of it is the one shown. Find a place reads the spot
  in more links from Apple Maps, Bing and Google Maps.
- **One place name that OpenStreetMap can't answer doesn't keep the names after it from being found.**
- **An album keeps the order shown when a photo is moved several places quickly**, and an admin who types an album's
  name adds photos to their own album of that name, not to a relative's.

**Videos, stories and slideshows**

- **Videos whose disk drops out for a while aren't marked as having no speech, no chapters or as damaged.** Those marked
  that way are tried again.
- **One long tape, odd video or read-only folder doesn't hold up the others.** Whisper gets more time for longer
  recordings, and one that still takes too long goes behind the others.
- **Lines of a transcript jump to the right moment** in videos whose sound starts after the picture.
- **Slideshows saved as a video** keep their music to the end with any number of videos, their shape with widescreen
  camcorder videos, and their voices in step with the picture. Music doesn't go quiet under silent films.
- **A Live Photo's page doesn't fill with garbage characters** ten seconds after it opens.
- **The Whisper service** goes on the graphics card with the most free memory, says truthfully when it runs on the
  processor, and starts Whisper afresh when it stops answering.

**On every page**

- **What you were typing is still there** after another change loads the page again or you step to another photo, marked
  "Not saved yet". It is kept only in that browser tab, never for passwords, codes or Settings, and signing out forgets
  it in every tab. A story recorded but not kept yet asks before you leave.
- **A comment or life event isn't saved twice** when its button is pressed again while the page is loading.
- **When LineageBox can't be reached, or you have been signed out, pages say so in plain words.**
- **On a phone, a swipe or a pinch that starts on a face works**; a tap on a face still names it. Pages that slid
  sideways stay put: Historical, Status, Accounts, a person's page while recording a story, and albums and family books
  with large text.
- **With the keyboard or a screen reader**, you stay where you were after a change, messages are announced, menus and
  tick boxes have names, and nothing you reach is hidden under the bars.

**Installing, updating and running it**

- **ONNX Runtime doesn't report the machine it runs on.** The library that runs the face models sent its processor,
  memory and system (no photos, names or faces) to Microsoft when it started. That is switched off.
- **iPhone photos (HEIC) are read with a libheif that has the fixes for its latest security holes.**
- **Update now keeps LineageBox's containers on one version.** An image that can't be downloaded doesn't leave the site
  on the old version with a catalog already upgraded. An update cut short, by a power cut say, even more than once, is
  put right within minutes and finished by itself, and so is one that Docker refused a part of. If a container doesn't
  stay up afterwards, the updater tries again every ten minutes and picks up a newer version when there is one. When a
  new version doesn't start, Status says why in its own words.
- **Every upgrade makes its own copy of the catalog first, once**, and only begins when there is room for it. One that
  is cut short goes on at the next start. The nightly backups include the family's own slideshow music.
- **A long search for faces doesn't hold up everything else.** Check now, saved settings, uploads and requested
  slideshow videos go ahead of it, and the last photos of an upload are read within about a minute.
- **One odd answer from the AI doesn't stop the others.** Photos it always fails on are tried again now and then,
  another program answering at Ollama's address doesn't hold up the rest of the work, and adding `:latest` to a model's
  name doesn't describe every photo again.
- **Status says what is so**: red notes stay until the service works again and go when it is switched off, the worker's
  work isn't said to stand still after new photos are added, and it says when the worker has stopped in the middle of
  something.
- **The setup wizard knows Docker Desktop.** On Windows and Mac it doesn't take Docker's own small Linux for your
  computer, uses your time zone, lists commands for PowerShell or Terminal, and its **Check** button reaches Ollama or
  Whisper on the same PC. It says when a disk keeps every file for one user, when an address couldn't work or a share's
  password is missing, and when it can't be reached itself, and saving again for another user gives that user the empty
  catalog folder too.
- **A free address is given up cleanly.** The settings that went by it are cleared, unless that would leave no admin a
  way to sign in. A certificate that can't be renewed stays shown, with an alert from about three weeks before it runs
  out, also when the address service can't be reached, and a second LineageBox using the same address is noticed within
  minutes.
- **`LINEAGEBOX_TELEMETRY_ENABLED=false` in `.env` turns usage reports off** in an install set up by hand, as the docs
  say ([usage reports](docs/telemetry.md)).
- **An assistant changing one part of a life event leaves the rest**, papers of hundreds of scans hold all their pages,
  a change refused partway leaves nothing behind, and an app is disconnected when a refresh token it already used is sent
  again, because someone may have copied it.
- **The user guide, the install guides and the in-app help say what the pages do**, with commands for Windows
  PowerShell.

## 1.16.2 (2026-12-12)

**Catalog update** (migration 051).

### Updated

- **A person's page shows two generations each way.** The family worked out from what was entered (grandparents,
  aunts and uncles, cousins, in-laws...) was listed whole on each person's page, hundreds of names for someone in a
  family read from a book, and its kinds ran together with nothing to show where one ended. Now the page lists their
  grandparents and grandchildren, with the parents and children above them, and **The rest of the family** below
  says how many more there are and opens them, each kind under its own heading
  ([the family tree](docs/user-guide.md#the-family-tree)).
- **A person's page starts with who they are.** Their years stand beside their name, and when and where they were
  born and died, their names, groups and sex are written out beside their portrait, where boxes to rename, merge and
  fill in each of those filled the first screen, a phone's whole screen. **✎ Edit** shows those boxes in their place,
  with **Remove** for admins, which was at the foot of the page; the keys for them open it too
  ([a person's page](docs/user-guide.md#a-persons-page)).
- **A person's page asks for what it lacks.** **+ Add to …'s page**, beside their name, lists every way to add to it,
  ticked where there is something already, and a few questions under their details ask for what it lacks most (when
  they were born, who their parents were, their life story); each opens its form in its place. Their family are cards
  with their faces, an empty box stands for a parent not entered yet, and how each is linked is under **⋯** on their
  card. Life events are changed with **✎** where they are in Life, by age, with those not dated yet at its end, where
  a Life events list of their own repeated them. The kinds of event to add start with Born, Died and Married, then go
  from A to Z. A life story, sources and recorded stories show once there is one, where empty panels stood
  ([a person's page](docs/user-guide.md#a-persons-page)).
- **Life, by age takes a third less room.** Its groups come ten years at a time, side by side, each as wide as its
  photos need: a year with one photo took a whole row.
- **Home shows your photos sooner.** Getting started is open in full for a new LineageBox's first two days; after
  that, while steps are left, it is one line at the top (how many are done, a bar and the next step) that opens the
  list, where it pushed memories below the first screen. The buttons to your closest family come right under the
  memories, and photos shared with you are a small shelf ([the first steps](docs/user-guide.md#the-first-steps)).
- **A photo's page puts first what it is about.** Its side panel starts with when and where it was taken, then the
  caption, the people in it, the AI's description, and comments and stories; the box to change the date is under
  **Change the date**, and an empty caption is **+ Add a caption**. **People** says how many faces are unnamed and
  shows each one to name; in a crowd of more than six unnamed faces the three largest are shown and the rest fold
  under one line, which a click on one of them on the photo opens ([a photo's page](docs/user-guide.md#a-photos-page)).
- **The Timeline goes by decade.** Buttons at the top jump to a decade, each decade has its heading and count, and
  the months' names stay above the bars while the years scroll by. A year's events show when it is pointed at or
  opened, for every year alike ([browsing](docs/user-guide.md#browsing)).
- **The map is bigger.** What the circles and colors mean is folded under **How the map works**, beside its name, and
  the years' bars and slider are closer together above it, so the map takes the rest of the screen. On a phone the
  box of what is drawn is folded into **Layers** at the top right, where it covered half the map.
- **The Family page starts with the tree.** **View in classic family tree style** and **A book of this family** are
  beside the name at the top, the tree is framed as a part of its own, and **Read into the family tree**, for admins,
  is near the foot, above family tree programs ([the family tree](docs/user-guide.md#the-family-tree)).
- **Cleanup sorts its cards as their numbers come.** Every card starts under **Loading** and moves to **Needs
  attention** or **No issues** once its number is worked out, so what needs doing is together and the page doesn't
  shuffle as you read it. Recent changes, Kept and Removed are always under No issues ([cleanup](docs/user-guide.md#cleanup)).
- **People picks out who has photos.** **With photos**, **No photos** and **All** beside the box to find someone
  pick out either, with their numbers, and **×** in the box clears what is typed
  ([naming faces](docs/user-guide.md#naming-faces)).
- **An album is renamed from its name.** **✎** beside the album's name at the top changes its name, words and
  category, in place of the Rename button. **Put them on the map** is gone from the top: **Select photos**, then
  **Select all**, places every photo in it ([albums](docs/user-guide.md#albums-and-favorites)).

### Fixed

- **The † after a name stays beside it.** On the Family page's cards, the mark after the name of someone who has died
  could wrap onto a line of its own.
- **Buttons on a phone keep their words in the middle.** On a touch screen, links and folds drawn as buttons (Through
  the years, A book of …, Edit) are made taller to tap, and their words stayed at the top.
- **A phone's page fits its screen with photos of guessed dates.** The note under a group of photos that explains ≈
  (a date guessed from a folder or file name) stayed on one line, so a phone showed the whole page wider than its
  screen, or scrolling sideways.
- **A place found by its name keeps it.** The list of towns that comes with LineageBox has none under 5,000 people,
  so photos put on the map at a village found by its name (or an address there) were called after the nearest bigger
  town, a few kilometers off, on the photo page, the map, an album's places and a journey's stops. Now they are called
  by the name it was found by (an address by its town), as long as the pin stays in that place, and photos clicked
  onto the map, or with GPS, within 2 km of it take that name too, unless a town in the list is nearer. Photos placed
  before keep their old name until one of them is put there again by name. The export keeps the name
  ([putting photos on the map](docs/user-guide.md#putting-photos-on-the-map)).
- **A trip around one place draws its journey.** Photos taken near one another are one stop, and near meant 25 km to
  begin with, so a week staying in one town with days out in the next was one stop, and no journey: not on the album,
  the Albums page or the map. An album taken all within 25 km is now read at 5 km to begin with, if that makes a
  journey of it.

## 1.16.1 (2026-12-10)

**Catalog update** (migrations 049 and 050).

### Updated

- **A journey can start and end at home.** A trip there and back seldom has photos of the morning it left or the
  evening it came back, so the journey began at the first photos and stopped at the last. Now the line above your own
  album's journey says where it starts and ends, and **say where it started** puts that on the map as a photo is put
  there (a town, an address, coordinates or a click), with a name such as *Home*; **It ended here too** sets the end
  as well. No photos are needed there, and photos taken near it at that end of the album join it. Home moves over the
  years, so each album keeps its own, and the places your other journeys started or ended at are offered, those of
  the nearest years first. An album whose photos were all taken in one place draws a journey once it has a start: out
  from home and back. The export keeps them with the album
  ([journeys](docs/user-guide.md#where-it-started-and-ended)).
- **The map shows a span of years.** The slider under the Map page's bars has two ends, so it shows the photos,
  family events and journeys of the years from one end to the other, not only one year or all of them. A year's bar
  still picks that year alone, and shift-clicking another takes in the years between; **All years** shows every one
  again.
- **An album shows where and when its photos were taken.** **Show places and dates**, at the top of an album, writes
  the town and the date on each photo, and marks in amber those with no place or no date, and those dated before
  the photo ahead of them (out of order, or a wrong date), with a count of each above the photos. While photos are
  selected, **Tick them** ticks just those, to put them on the map or date them together; in your own album the
  marks follow the photos as you drag them. Your browser keeps showing them until **Hide places and dates**
  ([albums](docs/user-guide.md#albums-and-favorites)).
- **Albums have categories, and an order.** **Rename** on an album takes its **Category** (Vacations, Holidays,
  School: your own words), and the Albums page has a button for each, to see only the albums of one category, or
  those with none. **By name** lists the albums in order of their names, beside **Latest changed** as before; your
  browser keeps the one you pick. The export keeps each album's category.
- **Albums have Select photos.** An album's photos can be ticked, in its order, to work on some of them together with
  the bar at the foot, as on any page of photos: date the ones from one day, put those from one place on the map, tag
  them, add someone to them, put them in another album, or take them out of this one (your own album; **Undo** puts
  them back). Videos are marked ▶ with their length while photos are ticked, on every page.
- **Getting started asks about usage reports.** A new LineageBox's first steps on Home list **Choose what usage
  reports send**, which links to Settings → Usage reports and is ticked off once an admin saves that page, whatever
  is ticked there. Nothing is sent before; the menu's **Usage reports** link still asks on a LineageBox past its first
  steps.

## 1.16.0 (2026-12-09)

### New

- **Usage reports.** Once a day LineageBox can send its project a short report about itself: how it is set up, how
  big the library is (as ranges such as 10k-50k), what is used, the AI models, the computer, problems and updates.
  Counts, ranges and yes-or-no answers, never anything about your family: no names, faces, photos, descriptions,
  places, dates, folder names or addresses. **Settings → Usage reports** has a box for each part (all but Country
  ticked to begin with), shows exactly what the next report holds and what the last one held, and can have the
  service delete every report this LineageBox sent. Nothing is sent until an admin has saved that page once: until
  then the menu shows **Usage reports** to admins. What all the reports add up to is public, at
  [telemetry.lineagebox.com](https://telemetry.lineagebox.com), and [usage reports](docs/telemetry.md) says what each
  part holds, field by field. `[telemetry] enabled = false` sends nothing.

### Updated

- **Putting photos on the map takes exact addresses, coordinates and map links.** The box above the map (now **Find a
  place**) found only towns of over 5,000 people, by the start of their name. It still finds those without going
  online, and also tells towns of one name apart by state or country (`Springfield, IL`), takes coordinates
  (`40.7128, -74.006`, or degrees, minutes and seconds) and a link pasted in from Google Maps, OpenStreetMap, Apple
  Maps or Bing. An exact address, or a village too small for the list, is looked up on OpenStreetMap when you press
  **Look it up on OpenStreetMap** (or Enter): only then, and only what you typed. When OpenStreetMap knows the street
  but not the house number, the pin goes on the street, to drag to the house. `[places] search` (Settings → Map, on)
  turns the button off.
- **A tour from Home's memories, or a suggestion on Tours, has Select photos** as a saved tour has: tick its photos
  to put them in an album, date them, tag them or add someone to them, without keeping it as a tour first.

### Fixed

- **Cleanup → Similar shots:** the card counted groups whose photos were all kept but the suggested keep, so it showed
  groups that its page, rightly, didn't list: there was nothing left in them to clear. The card now counts the groups
  the page lists.

## 1.15.4 (2026-12-07)

### New

- **A video's faces of one person come together on Name faces.** The same person turned away, in other light or small
  is kept as a face of their own, so a video left several faces of one person to name one by one. Now the faces of
  the same video that look like the card's face are shown under it, ticked, and every answer (a name, **Yes**, **Not
  them**, **Don't know**, **Not a face**) goes to the ticked ones too; tap one to leave it out. Recognition learns
  only from the clearest face of each person in a video, so the blurry ones named along with it don't teach it.
- **Ignore every unnamed face in a video, in one click**: on the video's page, on its card in **Name faces**, and on
  its row in **Cleanup → Confirm faces → Photos to finish**. Named and recognized faces stay as they are, and **Undo**
  puts the faces back.

### Updated

- **Cleanup → Similar shots** shows each photo's date and where it came from: the camera, set by hand (as it was set,
  such as "summer 1987"), a copy's camera date, another app, a folder or file name, or the file's time. It said "no
  camera date" under a photo dated by hand.
- **Cleanup → Similar shots leaves a copy unticked when it holds something the photos staying don't**, and says what:
  a date set by hand, the camera's date, GPS, people named, tags given by hand, an album, its place on the map, a
  caption, comments, a favorite or the back of the print. Moving the ticked photos from every group at once leaves it
  too. **Give this date to the suggested keep** dates the photo to keep as that copy is, so the copy can go. Of two
  copies the same size, the one dated by hand is the one suggested to keep.

## 1.15.3 (2026-12-07)

**Catalog update** (migration 048).

### New

- **Cleanup for family members, of every photo they see.** A family member's Cleanup page now has the lists of all
  the photos they see, not only those they uploaded: **Suggested dates**, **No faces found**, **Blank and blurry**,
  **Similar shots** and **Papers, screens, wiring and repairs**, beside **Confirm faces** and **Family tree**. They
  date scans, look for faces again, and mark a date, a face's age or a photo's faces right, each with its Undo.
  **Turned photos** and **Private papers** list the photos they uploaded and those shared with them (a folder, a
  photo, or their partner's uploads), to turn or hide. Where an admin moves photos to Removed, a family member
  presses **Suggest for removal** (or **Suggest removing it** on a photo's page), and the photos leave their lists.
- **Cleanup → Suggested for removal**, for admins: the photos family members suggested removing, each with who
  suggested it and from where, to move to Removed or keep.

## 1.15.2 (2026-12-07)

### Updated

- **Cleanup → Private papers** has **Move to Removed**, to send the ticked photos to the Removed folder all at once,
  as on the other Cleanup lists. A family member removes the photos they uploaded, as they hide them.
- **PNG photos can be turned**, on **Cleanup → Turned photos** and on a photo's page. Many programs ignore the
  orientation tag that turns a JPEG, TIFF or NEF, so a PNG's picture itself is turned and saved again, which loses
  nothing; its color profile, text and EXIF stay as they were. A PNG with 16 bits a color, or a moving one, still
  can't be turned here.

### Fixed

- **Cleanup → Turned photos:** a photo that can't be turned here, such as a HEIC, can be ticked and marked fine as it
  is. It had no tick box, so it stayed on the list.
- **Cleanup:** a card clicked while the page was still counting opened only once every count was done, which took
  up to half a minute on a big library. The counts now load one at a time and stop when you leave the page, and the
  slowest (Private papers, Family tree, Turned photos, Confirm faces) take half the time or less, so the page fills
  in about a quarter of the time it took. The other parts that load after a page, such as a person's stories and
  papers, load one at a time too.

## 1.15.1 (2026-12-06)

### Updated

- **Cleanup → Backs of prints** is checked one back at a time. Each back's box holds the date read on it, or the
  photo's own date when none was read, to keep or put right; **Apply date and remove back** gives the photo that date
  and sends the back to the Removed folder. Untick **Remove the back** to keep it, and the button says **Apply date**.
  A date left as it was changes nothing on the photo. When the date read on a back is wrong and the photo's own date
  is right, **Ignore date read** leaves the photo its own date. The ticks, **Dates right: remove**, **Keep the back**
  and **Read it again** are gone.
- **Cleanup → Suggested dates:** the date box starts with the date the photo has now, to change or keep and press
  **Date it**. The suggested dates' buttons are still there, and **Remove it** moves a scan to the Removed folder.

### Fixed

- **Backs of prints:** after a back was dated and removed, the page could come back with the next back's tick and date
  box filled in with what was typed for the last one.
- **The kinds of documents the AI gives** were often wrong: a receipt as a recipe, an employment letter as an email,
  a bowling scorecard as a book. The AI was held to the list of kinds, so it had to finish the word it began as one of
  them. It now answers in its own words, which are matched to a kind, and it sums up again every document it summed up
  before (not those whose details you set, nor those summed up through the API).

## 1.15.0 (2026-12-04)

**Catalog update** (migrations 046 and 047).

### New

- **Backs of prints.** A scanner that scans both sides of each print, like an Epson FastFoto, saves the back beside
  the front (`Photo_0001_b.jpg` beside `Photo_0001_a.jpg`). Switch on **Settings → Folders → Backs of prints**, and
  the AI reads what is written on each back, whichever way up it is, and gives the date written there to its photo,
  in the catalog and in its file. It reads dates as people write them (`2-19-77`, `11-89`, `summer 87`) and the date a
  lab printed on an APS print. A date set by hand stays. **Cleanup → Backs of prints** shows what was read: tick the
  backs whose date is right to remove them, or put a date right and the photo gets it. Backs with more written on them,
  such as a name, are kept, and what a back says shows on its photo's page.
- **Choosing an AI model:** a [new page in the docs](docs/models.md) compares the models tried on real family photos,
  backs of prints and family notices, side by side: the memory each needs, how often each was right and how fast.

### Updated

- **The default AI model is `qwen3.5:4b`**, in place of `ministral-3`.
- **Read into the family tree** has instructions tuned for `qwen3.5`.

## 1.14.1 (2026-12-03)

### New

- **Whisper for Home Assistant's voice assistant.** The Whisper service can also turn Home Assistant's spoken
  commands into text, over the Wyoming protocol, so one Whisper on the PC with the graphics card does both jobs. It is
  off until the service is started with `--wyoming-port 10300` (`start.ps1` and `autostart.ps1` pass it on). Then let
  TCP port 10300 through the PC's firewall, and add the **Wyoming Protocol** integration in Home Assistant with the
  PC's address and that port. It answers the home network only, and while a video is being transcribed, a command
  waits for it up to 15 seconds.

### Updated

- **Connected apps:** **Take it back** is now **Revoke**.
- **The README is shorter:** the demo, what LineageBox does, what it needs and how to install it. The rest is in the
  [docs](docs/README.md), the [wiki](https://github.com/mutilator/LineageBox/wiki) and on
  [lineagebox.com](https://lineagebox.com).

## 1.14.0 (2026-11-28)

**Catalog update** (migrations 043 to 045).

### New

- **AI assistants and the API.** Claude, ChatGPT, Cursor and other AI assistants can now work with LineageBox, and so
  can scripts of your own, through its MCP endpoint (`/mcp`) and its API (`/api/v1/`). Add LineageBox as a connector
  in the assistant: it opens LineageBox for you to sign in and choose whether it may only look, or also make changes.
  It works as you, and never does more than you can: a family member's assistant sees only their part of the family.
  It can look people up and add them, with their life events, names and family; read and make papers from scans, with
  each page's words; link people to the pages they are on; bring in a family tree file and settle its matches; and
  put right what came in wrong, such as merging two people who are one. Each change is on Cleanup → Recent changes,
  with Undo. **Connected apps**, in the round button's menu, lists the apps you let in, to take back, and makes
  tokens for scripts. ([The API and MCP](docs/api.md))
- **Music behind slideshows.** Tours, albums, favorites and Through the years play music while they show, a track at a
  time in a random order, and quieter while a video plays its own sound. The ♪ button (or m) turns it off in your
  browser. LineageBox comes with a few tracks, and anyone can add their own on the **♪ Music** page, beside Play;
  admins can have theirs play for everyone. A slideshow saved as a video has the music under it, on a loop.
  ([User guide](docs/user-guide.md#tours))

### Updated

- **Historical: moments and a timeline.** The Historical page starts with a few moments of each kind from the family
  history (immigration, military service, weddings, public office, land, honors), each leading to the paper that
  tells it. **Timeline** shows them by century and decade, for your own family, your husband's or wife's, either
  parent's side, or everyone. Searching the papers finds moments too ("immigration", "the Civil War"). **People**
  lists everyone in the papers, and each person's papers hang in galleries, as a museum would.
  ([User guide](docs/user-guide.md#moments-and-people))
- **Cleanup → Family tree** no longer lists namesakes as maybe one person entered twice: two of a name born years
  apart, one who died before the other was born, two with different parents, a wife known only by her first name and
  someone of another family, "Anna Mary" and "Anna Sofia", or anyone whose given name is unknown ("(unknown)
  Gossler"). A family history that names cousins after one
  grandparent made hundreds of such pairs; those left are worth a look.
- **Historical: the pages people are on.** When the AI links someone to a paper of several pages, such as a chapter
  of a family history, it notes the pages that name them. Their papers then open at their page and show it in its
  frame ("on pages 12-13 of 30"), and on the paper's own page each name says which pages it is on and each page lists
  the people on it. The pages follow along when pages are moved, taken out or put together.
  ([User guide](docs/user-guide.md#moments-and-people))

### Fixed

- **Merging two people** dropped the historical papers the one merged away was linked to, and the UID another family
  tree program knew them by. Both now go to the one kept, with the pages of each, and Undo puts them back.
- **Importing a family tree file** kept only the type of a life event that had both a type and what it was (an
  "Office" event, without "Constable of York Township"): what it was is now kept as the event's note.
- **Importing a family tree file** that named someone already in the tree by less of their name, such as a wife by
  her first name alone, cleared their surname for family tree programs and added the shorter name as another name.
  Their name now stays as it is; a fuller name in the file still fills it in.
- **Importing a family tree file** added a birth year, or "(imported)" when it had none, to the name of someone new
  whose name another person already had ("John Smith (1950)"). They now come in under their own name: the boxes names
  are typed in tell namesakes apart by their years, relationship and face.

## 1.13.0 (2026-11-26)

**Catalog update** (migration 042).

### New

- **Historical: the family's papers.** Letters, cards, certificates, awards, deeds, clippings and notes, scanned or
  photographed, or as PDF, Word, OpenDocument, RTF, text and email files, are listed in **Historical** by the folder
  they came from, by kind and by the decade they were written, and kept out of Home, memories, the Timeline, the map,
  tours and photo frames. The AI finds them among the photos and copies out every page's words, marking the lines it
  wasn't sure it read right; anyone who can see a paper can correct them. It also says what each paper is, who wrote
  it and to whom, and whom it names, matched to the family tree. Pages scanned one at a time are put together as one
  document. Search finds papers by their words, with the lines that matched, and each person's page lists their
  papers. The Historical page introduces each person to one paper of their own family's history at a time, their
  ancestors' first, until they have opened them all. ([User guide](docs/user-guide.md#historical-papers))

## 1.12.2 (2026-11-26)

### Updated

- **A family tree is checked before it comes in.** The import page's **To check** lists doubtful matches, people found
  through their families (a mother under her married name) and where the file and your tree disagree. A doubtful
  match waits for **The same person**; for each disagreement, keep yours or take the file's.
  ([User guide](docs/user-guide.md#the-family-tree))
- **Picking a suggested name uses it at once.** A click or a tap names the face or adds the person, with no Enter
  after it; Enter alone, or **Or someone new**, adds the name as typed. ([User guide](docs/user-guide.md#naming-faces))
- **Everyone connected, and Bloodline, in the classic family tree.** Beside **One line**, one chart of every family linked
  by parents, children and partners, each person once, a row for each generation; **Bloodline** shows only one
  person's blood relatives, with their partners. ([User guide](docs/user-guide.md#the-family-tree))
- **Holidays as dates:** type `Christmas 1987`, `Easter 1962` or `Thanksgiving 1987` under **Taken**.
  ([User guide](docs/user-guide.md#dates))
- **Pictures in the guides**, with short clips where a page moves.

### Fixed

- **A family tree exported without living people's details** no longer puts their portraits, or the documents
  only they are cited on, in the zip.
- **A photo uploaded again is kept once**, not as a second copy ("beach (2).jpg").
- **A kind of tour that asks only for the year** offers the years it has photos in, not every year.
- **Placing a photo on the map:** the pin lands where you click, and the years no longer push the map down.
- **On a phone, suggested names show above the keyboard** instead of behind it.
- **On a phone, a photo's details slide up and down with a swipe**, not only a tap.
- **Slideshows name the people added to a photo by hand**, and tours of people together count those photos.
- **A story just recorded plays back** before you keep it.
- **Suggested dates offer first the dates that fit** who is in the scan.
- **Reading into the family tree** puts a big city named alone ("of Pittsburgh") in its own state, not the
  obituary's.
- **An album's caption saved with Enter** no longer shows an error.
- **Dragging a photo in an album** no longer pops up the larger views of the photos it passes.
- **Removing or merging someone** no longer says it can't be undone.
- **Smaller things:** boxes and buttons drawn alike everywhere; spacing on the photo page, Upload, Stories and Family
  accounts; Home's family buttons two a row on a phone; counts that read right for one ("1 is fine as it is");
  tour kinds without "{person}" braces; **Check the connection** says to download a model when Ollama has
  none; and Check faces' faces named for screen readers.

## 1.12.1 (2026-11-25)

### Updated

- **Moving through the classic family tree.** A click on someone in **View in classic family tree style** glides the
  tree onto them and marks them. Click someone who married in, and the tree changes to the family they come from,
  from the top of their line, with them staying in view; **Back** returns to the tree before. A double click, or a
  click on the one marked, opens their page.

## 1.12.0 (2026-11-24)

### New

- **A free address, with its certificate.** **Settings → Address and HTTPS → Get a free address** gives LineageBox a
  name of its own, such as `maple-river.ourplace.here`, and a certificate from Let's Encrypt, with no account to
  make: passkeys, Sign in with Google and the phone app then work without a domain of your own. It can lead to the
  house from outside (with family accounts on) or to this machine on the home network only. LineageBox keeps it
  pointed at the house and renews the certificate by itself. A name from your own domain still works as before.
  ([Remote access](docs/remote-access.md#a-free-address-and-its-certificate))
- **Sign in with Google, with nothing to set up at Google.** A server with a free address can let the family sign in
  with Google through ourplace.here: **Family accounts → Sign in with Google → Through ourplace.here → Turn it on**.
  Your server checks Google's own signature on each sign-in, and ourplace.here keeps nothing about who signs in.
  ([Family accounts](docs/family-accounts.md#setting-it-up))

### Updated

- **Your own Google client is set up step by step.** Family accounts lists what to do at Google, with a link to each
  page and the address to copy, and **Test** says whether Google knows the client. Passkeys come first: they need
  nothing set up.
- **Sign-in cookies are kept to their own site.** Over HTTPS they are `__Host-` cookies, which no other name under the
  same domain can set or hide, and pages and photos tell browsers no other site may load them. Nobody is signed out
  by the change.

## 1.11.2 (2026-11-24)

### Updated

- **Birth and married names are kept whole.** A birth or married name typed as one word on someone's page ("Carter")
  asks first: it offers their first names in front ("Emma Carter") to check or change, or keeps the word alone. A
  family tree program then reads Carter as the surname, not as a first name.

### Fixed

- **Cleanup → Family tree lists to a family member only what is wrong in the whole tree.** Someone whose other
  parent is outside their part of the family (a stepchild's father) was listed as having only one parent, with a
  suggested parent that couldn't be added. A photo problem an admin marked fine as it is now stays hidden from family
  members too. The Family page's **Not placed yet** no longer lists people whose family links are outside their part.

## 1.11.1 (2026-11-23)

### Updated

- **Setup wizard asks less.** There is no catalog step: where LineageBox keeps its folders is under **Last details → More
  settings**, and the machine's usual folder suits most people. Each photo folder says where the family's PCs find
  it, and the machine's name is asked on the first step.

### Fixed

- On a phone, the wizard's last page no longer runs off the side of the screen.
- The wizard's hint for rootless Docker shows the whole socket path, `/run/user/<your id>/docker.sock`.

## 1.11.0 (2026-11-23)

### New

- **A setup wizard writes your compose file.** LineageBox's `compose.yaml` now starts it, in place of LineageBox. It
  asks:
  - where the photos are: folders of the machine, shares on another computer or NAS, or a new shared folder it helps
    you make;
  - where the catalog goes and who owns the files;
  - where Ollama and Whisper run.

  It then writes the `compose.yaml` that runs LineageBox there, with the steps for your NAS's own Docker app. It knows
  the usual users, folders and steps of Synology, QNAP, Unraid, TrueNAS, OpenMediaVault, UGREEN, ASUSTOR, TerraMaster
  and ZimaOS NASes, and of Linux, Raspberry Pi, Windows and Mac machines. On the machine itself it finds your folders,
  who owns them and your users, and saves the new file in place of its own: start that the same way, and LineageBox
  takes the wizard's place. It is also online, at [demo.lineagebox.com/setup](https://demo.lineagebox.com/setup/),
  where you type the paths and download the file ([the setup wizard](docs/install.md#the-setup-wizard)).

### Updated

- **Set up by hand, with `.env`? That compose file is now `compose.manual.yaml`.** `compose.yaml` is the setup
  wizard's now. An install that updates from the Status page or with `docker compose pull` keeps the compose file it
  has, so nothing changes for it. If you download the repository's files again (with `git pull`, say), first put
  `COMPOSE_FILE=compose.manual.yaml` in `.env`, or `compose.manual.yaml` in place of `compose.yaml` where
  `COMPOSE_FILE` lists it already. If the wizard comes up in LineageBox's place, do that and run
  `docker compose up -d` again: nothing is lost.

## 1.10.3 (2026-11-17)

**Catalog update** (migration 041).

### Updated

- **Memories on Home show at once.** Each person's memories are now kept for them, so Home shows them straight
  away instead of picking them again every few minutes, which took several seconds on a large library and was
  thrown away whenever anyone changed anything. New ones come once a day, and when that person has new photos to
  see (at most once an hour); they are made in the background and are there the next time Home is opened. An admin
  can keep them for minutes, hours, days or weeks on **Settings → Browsing**.
- **Admins' memories are their own.** An admin who is someone in the family tree gets memories that start with
  their own family's biggest days, as family members do, and their own tours rather than everyone's.

## 1.10.2 (2026-11-17)

### Updated

- **Home is quick again for family members.** On a large library, the memories on a member's Home could take minutes  to appear, and a year's events on the Timeline several seconds: each question about a few photos was answered by  going through every photo the member sees. Those now take a few seconds at most, and search, Family and most other  pages are faster for members too.

## 1.10.1 (2026-11-17)

**Catalog update** (migration 040).

### Updated

- **Photos open faster.** A photo's page compares each face in it with every face named by hand, and read all of
  those from the catalog each time a photo was opened; they are now kept in memory until one is named or taken off,
  which a large library on a small machine notices most. Uploading a large file no longer holds up the rest of the
  site while it is written to disk.

### Fixed

- **Put back finds every file Reorganize folders moved.** If LineageBox stopped (a restart, a power cut) while files
  were moving, the last few moved could be missing from what it had written down, and **Put back** left them where
  they were; each move is now written down before the file moves. A **Put back** stopped before it had moved
  anything can be tried again, where before the button was gone. And on a large share, working out where
  everything goes, or clearing empty folders afterwards, could take long enough for the run to look stopped, and
  the folder scan then started while files were still moving.
- **Nobody can be their own ancestor in the family tree.** Someone could be entered as a person's brother and as
  their father too, either way round, or linked through a brother or sister in some other way that made them their
  own ancestor. The person page now says why it can't, and **Read into the family tree** and a family tree import
  leave such a link out and list it with what they skipped.
- **A couple's anniversaries are of their marriage.** Since 1.8.0, an anniversaries tour also took in the photos of
  someone's boyfriends and girlfriends, past ones included; it is again of the people they married.
- **Two people in one video frame are never both named as the same person.** When a face is named in a video, the
  same person is looked for on its other frames, and two faces side by side could both be given that name; now only
  the closer match is.
- **Read into the family tree keeps what it made if it stops part-way.** If something unexpected stopped it while
  making the changes, the people already added were forgotten, and making the changes again added them a second
  time. The page now keeps what was made and says where it stopped. A photo picked for it that the browser can't
  open says why, not "[object ProgressEvent]".
- **British spellings are understood again**, after 1.8.0 made everything American: **Cleanup → Private papers**
  catches a photo the AI calls a "driving licence" or "driver's licence", a reading no longer takes a "Community
  Centre" for a town, and someone entered as a "neighbour" goes into a GEDCOM 7 file as a neighbor.

## 1.10.0 (2026-11-17)

**Catalog update** (migration 039).

### New

- **A couple see what each other adds.** A husband and wife — or any two people marked as current partners in the
  family tree, married or not — now see each other's albums, tours, journeys and uploads without either of them
  having to share anything. Each finds the other's under **Shared with you** on **Folders**, among their own albums
  and tours, and on Home. It follows the family tree: it starts when a couple are entered as partners and stops when
  they are not current ones any more, so there is nothing to stop sharing. What someone else shared with one of them
  is not passed on, and a photo an admin hid is never passed on. Admins can turn it off for the whole library under
  **Settings → Family accounts → Couples**. An album or tour used to be kept as the admins' own, without saying
  which admin made it; from now on it is recorded as its maker's, and where a library has a single admin the ones
  already in it become that admin's when the catalog updates. With several admins there is no telling who made
  which, so those stay the admins' own and are shared by hand as before.

- **A trip on the map: an album's journey.** An album is already a list of photos in the order you want them, and a
  trip is just that — New York, Colorado, Yellowstone, Mount Rushmore, the Mall of America, home again. Put a
  trip's photos in an album, in the order you traveled, and **🗺 See the journey** at the top of the album
  draws it on a map of its own: each place in turn, numbered, with the way from one to the next, arrows pointing
  which way it went, and dots running along the line. **Follow the journey** sends a light along it, waiting at each
  place and lighting that stop up in the list below. Photos taken near one another, one after another in the album,
  are one stop; going back at the end to the place you set out from is a stop of its own. **Places this close are one
  stop** (5, 25 or 100 km) says how near counts as the same place. Albums that draw a journey are marked as such on
  **Albums**. Nothing is kept in the catalog: the journey is read from the album every time it is shown, so putting
  its photos in another order, or on the map, changes it at once. The [user guide](docs/user-guide.md#journeys) says
  how to make one.
- **Photos put on the map many at a time.** Most photos have no GPS, and placing them one by one was the only way.
  Tick photos on any page of photos — a folder, a year, a search, a tag, a person — and **Put N on the map**
  in the bar at the foot opens the map and asks for one place for all of them; **Select all** first does a whole
  folder or a whole search. An album of your own has **Put them on the map** at the top for all of its photos. One
  **Undo** takes the lot back. A place given this way wins over the photos' own GPS, so it also puts a batch right.
- **Journeys on the Map page.** The map's box at the top right has a **Journeys** tick of its own, on to begin with:
  every journey of the albums you see is drawn on the main map, each leg with an arrow showing which way it went.
  They draw themselves when the map opens, all at once and the way a travel film does — a place, then a dashed
  arc bowing out to the next, a place again — and then stay as they are.
  Click a line for its stops, how far it went and a way into it. Picking a year leaves the journeys with a photo
  from that year.
- **Put in date order**, in your own album, puts its photos in the order they were taken, the earliest first: the
  order a trip was traveled, without dragging a few hundred photos. Photos with no date at all stay at the end, and
  **Undo** in the message puts the order back.

### Fixed

- **A hospital bill counts as a health record.** Cleanup → Private papers knew medical records, lab results and
  insurance cards, but not a bill or statement from a hospital, which says as much about someone's health: an
  itemized 1983 hospital statement sat in plain sight. It now also knows hospital bills, statements and accounts,
  medical bills and expenses, a doctor's bill and a discharge summary.

## 1.9.0 (2026-11-17)

### New

- **Everyone named is on the People page, photos or not.** Someone no photo in the library shows — a person in the
  family tree whose photos aren't here, someone a reading or an import added, a name typed by mistake — was left off
  the People page altogether, so there was no way to open them, change their name, place them in the family or take
  them out again. They are now at the end of the list, and **No photos** beside the groups picks them out.
- **Not placed yet tidies up as well.** The section at the foot of the Family page now lists people with no photos
  too, first, since nothing else in the library shows them. For an admin, a person with no photos who is in no part
  of the family tree and no group has a **×** on their card that takes them out of the catalog, with **Undo** in the
  message that follows.

### Fixed

- **A change to the ticked photos now says plainly that it was made.** Tagging the ticked photos, adding someone to
  them, dating them or putting them in an album left the page exactly as it was, with what you typed still in the
  box, and said what it had done in small gray words in the bar at the foot: it looked as though nothing had
  happened. The message now comes up over the bar with a ✓, and **Undo** beside it, the box you typed in is emptied,
  and the photos the change was made to light up for a moment in the list.
- **Files deleted from a Removed folder by hand are noticed.** The scan never looks inside the Removed folders, so
  photos deleted there over the share (rather than with **Empty the Removed folder**) went on counting towards
  **Removed files** in the storage on Home and Status — on one library, 341 GB of room that had been given back
  weeks before — and were still offered to be put back, although the files were gone. The worker now checks after
  each scan, forgets those files, and deletes the previews and thumbnails it had kept for them.

- **A person's Home keeps the photos whose date isn't certain.** It shows photos by the day they were taken, and a
  date taken from when the file was copied, or from a folder's or file's name, isn't a day to put a photo under, so
  those were left out of it altogether, as were photos with no date at all: a page could show 3 photos of someone
  who is in 32, and someone whose photos are all film scans had an empty one. They are now under the days, as
  **More photos of …**, newest first by whatever date they have, each with the ≈ mark that says the date is a guess.
  (Cleanup → Suggested dates can put real dates on them.)

## 1.8.0 (2026-11-16)

**Catalog update** (migrations 036 to 038).

### New

- **Settings → Reorganize folders:** moves every photo, video and recording in the watched folders into a folder for
  its year and month (`2016/2016-07`), by the date LineageBox has for it, keeping its name; ticked, **Folders by
  kind** puts `Photos`, `Scans`, `Videos` and `Recordings` at the top, each with its years and months. **See where
  everything goes** shows the new layout and moves nothing. A photo's own files go with it, everything else goes to
  `Other files`, and empty folders and other programs' leftovers (`Thumbs.db`, `.DS_Store`) can go with them. Names,
  tags, dates, captions, what the old folder names said, and hiding or sharing a folder all stay as they were, and
  **Put back** undoes the latest run.
- **Boyfriends and girlfriends** in the family tree: a couple can now be a husband and wife, partners who share a
  life without marrying, or a boyfriend and girlfriend, each of them current or former ("ex-wife",
  "ex-girlfriend"). Say which when you add them on a person's page, and the page says it beside them. Many families
  have people who never married, some with children together: their children belong to both parents and are family
  on both sides, as any other couple's are. Nobody marries in, so there are no in-laws and no step-family from going
  out together: a girlfriend's mother reads "girlfriend's mother", a sister's boyfriend "sister's boyfriend". Anyone
  entered as a boyfriend or girlfriend before, when it could only be typed as another relationship, becomes such a
  couple when the catalog updates.

### Updated

- **Former partners are family on Home:** the row of buttons holds the partners someone once had, last, so their
  photos and the years together are a click away like anyone else's. The last button, **Hide former partners**,
  leaves them out, and this browser remembers that choice.
- **A family member sees their own former partner.** Until now someone's former wife or girlfriend was part of their
  family only when they had children together, so an ex-wife of many years, in hundreds of photos, was missing from
  People and her photos were not shown. Other people's former partners are unchanged: those still need a child in
  the family.
- **American spelling throughout**, in what the site says and in the code: Favorites (was Favourites), colors,     recognized, catalog, license, center, gray, labeled, neighbor. `/favourites` still opens Favorites, and the  heart's old address still works, so bookmarks, shared links and a phone that cached the old page keep working.  An export's `photos.json` now writes `favorites` and `favorite_of`.
- **WebM videos** are read like any other, and play without a 720p copy when the browser can show them (VP8 or VP9
  with Opus or Vorbis sound).

## 1.7.2 (2026-11-14)

### Updated

- **Albums** can be put in order by dragging on a phone or tablet too: rest a finger on a photo a moment, then drag
  it where it goes (a quick swipe still scrolls). With a mouse or a finger, holding a photo near the top or bottom of
  the window scrolls the page, and Esc puts it back. ↑ and ↓ still work.
- The **[wiki](https://github.com/mutilator/LineageBox/wiki)** is brought up to date with each release, and has this
  changelog as a page of its own.

## 1.7.1 (2026-11-12)

### Updated

- **Name faces** asks about the likelier person. A recognized face that, after more faces were named, looks more
  like someone else (often a brother or sister) came first as "Is this … ? About 0% sure", asking about its less
  likely name. It now asks whether it is the person it looks like, says what it was recognized as, and answers
  **Yes**, **No, it's …** (keeps the name) or **Neither**. People born after a photo no longer make a recognized
  face in it look less sure.

## 1.7.0 (2026-11-12)

**Catalog update** (migration 035).

### New

- **How sure a face's name is:** People → Name faces says how sure it is of each face it recognized, or thinks looks
  like someone (at most 98%: even of the surest, about 1 in 50 is someone else), and asks about the least sure first.
  **Yes to the surest at once** names every face of a step at least 98%, 95% or 90% sure, with Undo. Check faces
  shows it under each face.
- **Cleanup → Private papers**, first on Cleanup and by itself: photos that look like driver's licenses,
  Social Security cards, bank cards, checks, tax forms, insurance cards, health records, or birth and marriage
  certificates of people living, found in the AI's descriptions. **Hide from family members** hides the ticked ones
  from every family member (whoever uploaded one still sees it); **Fine to show** stops listing one. Admins see the
  whole library's, family members the photos they uploaded. Admins are told on New for you when new ones are found.

### Updated

- **Groups** take in a whole family: putting a family friend in Family friends (or any group) asks whether their
  wife, children and the rest of their family go in it too, listing those not in it yet to untick. Your own family is
  never on the list.
- **Status** is more compact: the AI descriptions panel is gone, as its row under Work in progress says as much. The
  AI's work and transcripts now say what they wait for (the describing hours and when they start, Ollama or Whisper
  not answering, a model that can't look at pictures), a line above the rows says when they run, and Downloads shows
  only while something downloads.

## 1.6.1 (2026-11-11)

**Catalog update** (migration 034).

### Updated

- **The menu is at the side**, with every page in sight in sections: Library (Folders, Timeline, Map, Tags),
  Collections (Favorites, Albums, Tours), People, Tidy up (Name faces, Cleanup) and, for admins, Admin. **Add
  photos** is a button above them. It can shrink to its icons, and on a phone ☰ opens it. Nothing is under More any
  more.
- Colors, Photo tiles and Language moved to the round button at the top right.
- **Photo tiles** now apply to Home's photos by the day too: squares aimed at the faces, or whole photos, in three
  sizes.

### Fixed

- **Faces missed** and **No faces found** listed thousands of photos on the AI's wild guesses at how many people were
  in them (up to 5,000,000,000,000,000). The AI now counts the people in those photos again, on its own, and says how
  sure it is; a photo is listed only when it is at least 80% sure. The count and how sure show on the lists and on
  the photo's page, and a description's own count past belief isn't shown.

## 1.6.0 (2026-11-11)

### New

- **Through the years:** a person's face a year at a time, lined up on the eyes, from their page or their Home. Play
  it, step through it or pick a year, with faces from every photo or from portraits only.
- **Photo tiles** (Settings → Colors): squares cropped around the faces in them, so heads stay in sight, or whole
  photos in rows, in three sizes. On a phone, pinch to make them larger or smaller.
- **A closer look at every photo:** the worker looks at each photo again more closely, and turned each way where the
  AI sees people but no face was found, to find the small and sideways faces the first look missed. It looks again
  every 6 months, every year or only when asked (Settings → Faces).
- **Status → Work in progress:** a bar for each kind of work, with how many are done and the time left.
- JFIF photos (`.jfif`, `.jpe`) are read.

### Updated

- Uploads, sign-in, passkeys and the worker were hardened after a security review. A video or sound file is read only
  when it really is one of the usual kinds.
- Recent changes, and their undo, go back 90 days. Older changes are forgotten.

### Fixed

- Turning a camera raw photo gave an error.
- A video that ffmpeg took too long to read is tried again later.

## 1.5.1 (2026-11-09)

### New

- **Family buttons on Home:** a row of buttons opens the memories and newest photos of one person, you first and then
  each of your closest family. Admins who are in the tree have them too.

### Fixed

- **Read into the family tree** keeps names as the text spells them instead of "correcting" them, and no longer makes
  middle names into people of their own.
- Reading a text into the tree gave an error for someone whose birth name has no separate surname.

## 1.5.0 (2026-11-08)

### New

- **Demo mode**, for a public demo of LineageBox: one-click sign-in as a family member or an admin, small upload
  limits, the server's settings locked, and a reset to the saved demo on a schedule ([demo](docs/demo.md)). Try it
  at https://demo.lineagebox.com.
- **Cleanup → No faces found:** photos where no face was found at all. Tick those to look at again more closely, or
  those with no faces to find.
- **Suggested dates → Looks too young:** photos where a grown-up's face looks like their childhood, with a date
  suggested from their childhood photos.

### Updated

- A photo frame shows the next photo at a tap, a click or →.
- Status says when Ollama's model was stopped for running out of memory, and the docs say how much each model needs.

## 1.4.0 (2026-11-08)

**Catalog update** (migrations 022 to 033).

### New

- **Undo for everyone:** every change shows Undo at once, and stays on Cleanup → Recent changes.
- **Captions and comments** on photos, shown above the AI's description and found by search.
- **Search by meaning** ("kids sledding" finds children on a snowy hill), **More like this** on each photo, and search
  filters (people together, years, a place, photos or videos, faces to name).
- **Name faces:** one face at a time with Yes, No and Skip, easy on a phone.
- **A new photo viewer** with zoom, swipe and face boxes.
- **iPhone photos (HEIC), most cameras' raw files, TIFF and Live Photos.** Cassettes and voice memos are cataloged
  as sound recordings, played and transcribed; long videos list their chapters.
- **Recorded stories** about a photo, a person or a life event, written down by Whisper.
- **Life stories** on each person's page, by age, with **sources** (a book, a website, a census page) and **adoption
  and fostering**.
- **Albums, favorites, slideshow videos** to save and send, and **the family book** to print: a person's stories,
  life events, family, documents and best photos year by year.
- **New for you:** new photos of your family and faces someone asked about; for admins, also damaged files, a disk
  nearly full, a service with a problem and a new version.
- **Photo frames:** a link that shows memories, a tour or an album full screen, without signing in.
- **Phone app:** install LineageBox on a phone's home screen, and share photos from the gallery straight to Upload.
- **Backups and export:** a nightly copy of the catalog for your backup program, and **Download everything** in one
  file that other programs read.
- **Imports from other apps:** Google Photos (Takeout) comes in named, with faces, keywords, captions and dates. The
  family's names, captions and places can go out into XMP files beside the photos.
- **Places without going online:** photos with GPS are named after the nearest town, and anyone can put a photo on
  the map by hand.
- **Cleanup → Suggested dates** for scans, from the photos beside them and who is in them, and **Camera clocks**,
  which puts right a camera whose clock was wrong.
- **Getting started** on the first page, light and dark themes, and the site can be translated.

### Updated

- Tags: rename one across the library, merge two, or take one off every photo for good. **Describe again** asks the
  AI for a new description.
- The events and places read from a folder's name can be corrected on that folder's page.
- GEDCOM import and export carry sources, adoptions and places, and imported people's photos are found by name.
- Big folders and years load as you scroll. Tick photos on any list to tag, date or file them together.
- A person's portrait can be picked from any of their faces, and a photo keeps its place in the list after a change.

### Fixed

- The map hid the menus.
- Labels on Status ran out of their panel.

## 1.3.0 (2026-11-06)

**Catalog update** (migrations 020 and 021).

### New

- **Read into the family tree:** give the local AI an obituary, notes or a photo of a document. It lists the people it
  names and what it says of them, matched to your tree, as changes you tick one by one.
- **Passkeys:** relatives sign in with their phone's or computer's own lock, from a link an admin sends. Family
  accounts can use passkeys alone, without Google.
- **The family tree page:** the whole line down from any ancestor, to move around, zoom and save as one large picture.
- **Remove a person** added by mistake (admins, at the bottom of their page).
- **Events on the Timeline:** each year lists its biggest days of photos, named by what they were (a wedding, a
  birthday).

### Updated

- A family member's Home puts their own family first.
- Accounts are listed folded, each with its passkeys.
- The storage meter counts removed files still waiting in Removed folders.

## 1.2.0 (2026-11-05)

### New

- **Memories on Home:** this week in earlier years, a birthday coming up, someone through the years, and the newest
  photos by the day they were taken. **Keep as a tour** saves one.
- **Hover preview:** point at a photo or a face for a moment and the whole photo shows larger, with the face outlined
  (Settings → Browsing).
- **Storage meter** for admins: how full the disk is and what fills it.

### Updated

- Pages, searches and file handling are faster on big libraries. **Status → Slow pages** lists the slowest.
- **Fix**, next to a wrong name on a photo, takes the place of "Not (name)": type who the face really is, or pick
  don't know who.

## 1.1.0 (2026-11-04)

**Catalog update** (migration 019).

### New

- **Sharing:** share a folder of your uploads, one photo or a tour with one relative or with every family account.
  They see those photos even from outside their own branch, and a shared folder keeps sharing what is added to it.
- **Folders:** your uploads, what is shared with you and what you share. Admins can share any folder or tour, and
  move a whole folder to Removed.

### Updated

- Settings has a menu at the side that shows one part at a time.

## 1.0.0 (2026-11-04)

The first release.

### New

- **A family tree built from facts:** enter parents, partners and siblings, and every other relationship is worked
  out from anyone's point of view. Life events and documents, GEDCOM 7.0 and 5.5.1, and checks for mistakes.
- **Family accounts:** relatives sign in with Google and see their own branch and the photos its people are in. They
  name faces, fix dates, add relatives and upload photos; admins can undo anything a member changed.
- **Face recognition:** name a person's faces once, and LineageBox finds them in the rest of the library.
- **Search in plain words** across descriptions by a local AI (Ollama), tags, places, dates and what is said in videos
  (whisper.cpp).
- **Dates** from cameras, folder names and file names, and old scans dated as loosely as you know them.
- **Timeline, map and tours.**
- **Cleanup:** duplicates, burst shots, blank and blurry photos, photos on their side and damaged files, for you to
  pick from. Nothing is removed until you pick it, and removed files can be restored.
- **Every video plays in the browser**, with 720p copies of the formats browsers can't play.
- Docker images for x86-64 and 64-bit ARM, and admins are told when an update is out.
