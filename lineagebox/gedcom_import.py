"""Merging a GEDCOM file into the family: a tree from Ancestry, FamilySearch, MyHeritage or Gramps, or a LineageBox
export coming back.

1. read: the file's people and families as plain data, kept with the import (JSON) until it is applied;
2. match: who in the file is who here. A UID settles it (a LineageBox export, or an earlier import of the same tree);
   otherwise names (all of them: maiden names, nicknames), birth years and sex, then the relatives already matched
   ("Jake" here and "Jake Thomas Miller" there, whose parents match too). Each match says why and how sure it is;
3. ask_ai: for the unsure ones, Ollama compares the two people (text only: names, dates, places, relatives) and says
   whether they are the same, and why;
4. the person looks over every match on the import page, and changes any;
5. apply: adds what the catalog doesn't have (people, names, events, families, relationships, groups, notes and life
   stories, sources and their citations, places' coordinates, photos). It never removes or overwrites what was entered
   here: where the two disagree (another birth date, another sex), what is here stays, and the report lists it. A fact
   LineageBox has no kind for (a description, a custom fact) becomes an "other event" (FACTS); a note joins the one
   here, its lines not there yet below it; and what has no place here at all is counted in the report by its tag.

Sources (SOUR records, and the 5.5.1 kind written in place) become written sources cited by the people and events
they are cited for, with where in them (PAGE); one already here (the same UID, or title and author) is used again, and
a LineageBox export's document (its UID) is that document again. Media (OBJE) are looked for in the library by file
name: a LineageBox export's media/<SHA-256>.jpg by its SHA-256, any other by its name when only one photo has it (a
camera's own name, IMG_1234.JPG, also by the folder it is in). A photo found has the person added to it, a document
(MEDI, TYPE) cites them; a file not found is kept as the other tree's (tree_media), listed on the person's page and
exported again. An event's place with coordinates (PLAC.MAP) puts the place on the map, unless someone placed it.
"""
import io
import json
import re
import sqlite3
import uuid
import zipfile
import zlib
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from functools import lru_cache

import httpx

from lineagebox import clock, documents, errors, events, family, gedcom, people, search
from lineagebox.catalog import VISIBLE
from lineagebox.config import Config
from lineagebox.folders import FolderIndex

MOST = 100 * 2**20  # the largest GEDCOM file taken, and the largest .ged unpacked from a zip
GROUP_MOST = 60  # a group's name, as people.add_to_group takes it
TYPE_MOST = 80  # an event's type, as events.save keeps it: a longer attribute ("1 OCCU ...") is the note too
PERSON_TAGS = set(events.PERSON_EVENTS)
COUPLE_TAGS = set(events.COUPLE_EVENTS)
# Facts GEDCOM (or the programs that write it) has a tag for and LineageBox no kind of its own: each is kept as an
# "other event" called this. None: what the file calls it (its TYPE, or what it says).
FACTS = {"FACT": None, "DSCR": "Description", "PROP": "Property", "CHRA": "Christened as an adult",
         "CAST": "Caste or tribe", "SEP": "Separation", "_SEPR": "Separation", "_MDCL": "Medical", "_HEIG": "Height",
         "_WEIG": "Weight", "_ELEC": "Elected", "_EMPLOY": "Employment", "_DEG": "Degree", "_ORIG": "Origin",
         "_NAMS": "Named after", "_FUN": "Funeral", "_CIRC": "Circumcised", "_MISN": "Mission", "_DNA": "DNA",
         "BAPL": "Baptized (LDS)", "CONL": "Confirmed (LDS)", "INIL": "Initiatory (LDS)", "ENDL": "Endowed (LDS)",
         "SLGC": "Sealed to parents (LDS)", "SLGS": "Sealed as a couple (LDS)"}
MILITARY = {"_MILT", "_MILI", "_MIL"}
FAMILY_NOTE = "Family note"  # a couple's note in the file: an other event of theirs, called this
# what is read of a person, a family and an event besides its facts; of the rest, BOOKKEEPING is the other program's
# own, and anything else is counted, for the report to say what the file has that didn't come in
PERSON_PARTS = {"NAME", "SEX", "FAMC", "FAMS", "NOTE", "SNOTE", "SOUR", "OBJE", "ASSO", "UID", "_UID", "_PET", "_GROUP"}
FAMILY_PARTS = {"HUSB", "WIFE", "CHIL", "NOTE", "SNOTE", "UID", "_UID", "_BOND"}
EVENT_PARTS = {"TYPE", "DATE", "PLAC", "ADDR", "NOTE", "SNOTE", "SOUR", "CAUS", "FAMC", "UID", "_UID"}
NAME_PARTS = {"GIVN", "SURN", "SPFX", "NSFX", "NICK", "TYPE"}
SOURCE_PARTS = {"TITL", "ABBR", "TEXT", "DATA", "AUTH", "PUBL", "NOTE", "SNOTE", "OBJE", "UID", "_UID"}
RECORDS = {"HEAD", "TRLR", "INDI", "FAM", "SOUR", "OBJE", "NOTE", "SNOTE"}
BOOKKEEPING = {"CHAN", "CREA", "RIN", "RFN", "AFN", "EXID", "RESN", "SUBM", "SUBN", "ANCI", "DESI", "_CREA", "_CHAN",
               "_UPD", "_APID", "_COLOR", "_PRIM"}
LEFT_WORDS = {"AGE": "ages", "AGNC": "who was in charge", "ASSO": "people linked in other ways", "DATA": "a source's own words",
              "EMAIL": "e-mail addresses", "IDNO": "identity numbers", "NCHI": "how many children",
              "NMR": "how many marriages", "NO": "what did not happen", "NPFX": "titles before a name", "OBJE": "files",
              "PHON": "telephone numbers", "QUAY": "how sure a source is", "REFN": "reference numbers",
              "RELI": "religion", "REPO": "archives", "SOUR": "sources", "SSN": "Social Security numbers",
              "WWW": "web addresses"}
# what a file is, by GEDCOM 7's MEDI or 5.5.1's TYPE: these are records of someone (documents); the rest, photos of them
DOCUMENT_MEDIA = {"book", "card", "certificate", "document", "electronic", "fiche", "film", "magazine", "manuscript",
                  "map", "newspaper", "tombstone", "census", "will", "letter"}
# a camera's or a scanner's own file names (IMG_1234, DSC01234, Scan_0001, 2015-06-12 13.45.10): many photos have one,
# so the folder it is in must match too
GENERIC_NAME = re.compile(r"^(?:[a-z]{0,6}[_ -]?)?[\d_ .-]+$", re.I)
SURE, LIKELY, UNSURE = 0.95, 0.8, 0.6  # match scores
# first names and their usual short forms, each group one name: Mike is Michael (a likely match, not a sure one)
NICKNAMES = [
    "michael mike mikey mick", "william bill billy will liam", "robert bob bobby rob robbie bert", "james jim jimmy jamie",
    "john jack johnny", "joseph joe joey", "thomas tom tommy", "richard rick ricky rich dick", "charles charlie chuck",
    "edward ed eddie ted ned", "elizabeth liz lizzie beth betty eliza", "margaret maggie peggy meg marge",
    "katherine catherine kathy kate katie cathy", "christina christine chris tina", "christopher chris",
    "daniel dan danny", "david dave", "steven stephen steve", "anthony tony", "andrew andy drew", "nicholas nick",
    "nicole nicky nikki", "jennifer jen jenny", "rebecca becky becca", "deborah debby debbie deb",
    "pamela pam", "patricia pat patty trish", "susan sue susie", "gregory greg", "douglas doug", "randall randy",
    "bradley brad", "angela angie", "alexander alex", "samuel sam", "benjamin ben", "matthew matt",
    "timothy tim", "kenneth ken kenny", "ronald ron ronnie", "donald don", "gerald jerry", "lawrence larry",
    "theodore ted teddy", "victoria vicky tori", "abigail abby", "zachary zach zack", "joshua josh",
    "jonathan jon", "cynthia cindy", "lucinda cindy", "alan allen allan al", "albert al bert", "alfred al alf",
    "russell russ rusty", "harold hal harry", "henry hank harry", "frederick fred freddie", "eugene gene",
    "leonard len lenny", "raymond ray", "walter walt wally", "jeffrey jeff", "phillip philip phil", "stanley stan",
    "francis frank", "franklin frank", "frances fran", "elizabeth libby", "rebekah becky becca bekah",
    "rebecca bekah", "jessica jess jessie", "kimberly kim", "dorothy dot dottie dolly", "virginia ginny ginger",
    "patricia patsy", "barbara barb", "carolyn carol", "caroline carrie", "theresa teresa terry tess",
    "sandra sandy", "angelena angelina angie", "isabelle isabel isabella izzy", "judith judy", "mildred millie",
    "sarah sally sadie", "helen nell nellie", "eleanor ellie nell", "emily emmy", "nathaniel nathan nate nat",
    "gwendolyn gwen", "patrick pat paddy", "josephine jo josie", "beverly bev", "marilyn lynn", "jacqueline jackie", "dennis denny"]
SAME_NAME = {}
for _group in NICKNAMES:
    for _name in _group.split():
        SAME_NAME.setdefault(_name, set()).update(_group.split())
AI_SCHEMA = {"type": "object", "properties": {"same": {"type": "boolean"}, "confidence": {"type": "number"},
                                              "reason": {"type": "string"}}, "required": ["same", "confidence", "reason"]}
AI_SYSTEM = """You help merge family trees. You are shown a person from a GEDCOM file and a person already in a family
photo catalog. Say whether they are the same person. Names can differ (nicknames, middle names, maiden and married
names, typos); dates can be missing. Weigh the relatives: the same parents, partners or children are strong evidence.
Different birth years more than a couple of years apart, or different sexes, mean different people. Answer with JSON:
same (true or false), confidence (0 to 1) and a short reason."""


class Problem(errors.Problem):
    """A file that cannot be read; the message is shown to the person who uploaded it."""


# ---- 1. reading ----------------------------------------------------------------------------------------------------

def _unzip(data: bytes) -> bytes:
    """The .ged inside a GEDZIP (.gdz) or a .zip, read no further than MOST: a zip can unpack to a thousand times
    its size."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".ged")]
            if not names:
                raise Problem("The zip has no .ged file in it.")
            with z.open("gedcom.ged" if "gedcom.ged" in names else names[0]) as f:
                ged = f.read(MOST + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):  # damaged, locked, odd
        raise Problem("That zip file is damaged or can't be opened here: save the tree again from the program it "
                      "came from, as a .ged file.") from None
    if len(ged) > MOST:
        raise Problem(f"The family tree in that zip is over {MOST // 2**20} MB.")
    return ged


def read(data: bytes) -> dict:
    """{'people': {xref: person}, 'families': {xref: family}} from a .ged, or a .gdz/.zip holding one."""
    if data[:2] == b"PK":
        data = _unzip(data)
    records = gedcom.parse(data)
    if not records or records[0].tag != "HEAD":
        raise Problem("This isn't a GEDCOM file: it doesn't start with a HEAD record.")
    out = {"people": {}, "families": {}, "sources": {}}
    found = _Found({r.xref: r for r in records if r.xref and r.tag == "OBJE"},
                   {r.xref: r.payload for r in records if r.xref and r.tag in ("NOTE", "SNOTE")})
    for r in records:
        if r.tag == "INDI" and r.xref:
            out["people"][r.xref] = _person(r, found)
        elif r.tag == "FAM" and r.xref:
            out["families"][r.xref] = _family(r, found)
        elif r.tag == "SOUR" and r.xref:
            out["sources"][r.xref] = _source(r, found)
    if not out["people"]:
        raise Problem("The file has no people in it.")
    found.unread(records, RECORDS, "")
    # what the file has that LineageBox has no place for: '12 × AGE (ages), of events', the most of one first
    out["left"] = [f"{n} × {tag}" + (f" ({LEFT_WORDS[tag]})" if tag in LEFT_WORDS else "") + (f", of {of}" if of else "")
                   for (tag, of), n in sorted(found.left.items(), key=lambda kv: (-kv[1], kv[0]))]
    return out


def _family(r: gedcom.Node, found: "_Found") -> dict:
    evts = [_event(n, found, *fact) for n in r.children if (fact := _fact(n, COUPLE_TAGS)) and _happened(n)]
    if notes := "\n".join(t for t, _ in found.note_texts(r)):
        evts.append({"tag": "EVEN", "type": FAMILY_NOTE, "date": None, "sort": None, "place": None, "note": notes,
                     "lat": None, "lon": None, "sources": []})
    found.unread([n for n in r.children if not _fact(n, COUPLE_TAGS)], FAMILY_PARTS, "families")
    found.not_so(r, COUPLE_TAGS, "families")
    return {"partners": [n.payload for n in r.children if n.tag in ("HUSB", "WIFE") and n.payload.startswith("@")],
            "children": [n.payload for n in r.all("CHIL") if n.payload.startswith("@")], "events": evts,
            "bond": r.value("_BOND").strip().lower(),  # LineageBox's own (gedcom.py): 'dating former', 'none'...
            "uid": r.value("UID") or r.value("_UID") or None}


class _Found:
    """A file's OBJE records and shared notes, for the people, events and sources that point at them."""

    def __init__(self, objects: dict, notes: dict):
        self.objects, self.notes = objects, notes
        self.left = Counter()  # (tag, of what) of what LineageBox has no place for

    def unread(self, nodes: list[gedcom.Node], read: set[str], of: str) -> None:
        """Count, of these structures of a person, an event..., those not read."""
        self.left.update((n.tag, of) for n in nodes if n.tag not in read and n.tag not in BOOKKEEPING)

    def not_so(self, record: gedcom.Node, own: set[str], of: str) -> None:
        """Count what a person's or a family's record says did not happen ("1 DIV N"), as 7.0's NO, which says that."""
        self.left.update(("NO", of) for n in record.children if _fact(n, own) and not _happened(n))

    def media(self, node: gedcom.Node) -> list[dict]:
        """The files a person or a source links to: {'file', 'form', 'kind', 'title'}, from OBJE records (7.0 and
        5.5.1) or written in place (5.5)."""
        out = []
        for link in node.all("OBJE"):
            record = self.objects.get(link.payload, link) if link.payload.startswith("@") else link
            for f in record.all("FILE"):
                form = f.first("FORM") or record.first("FORM")
                kind = (form.value("MEDI") or form.value("TYPE")) if form else ""
                if f.payload.strip():
                    out.append({"file": _file(f.payload)[:1000], "form": (form.payload if form else "")[:60] or None,
                                "kind": (kind or record.value("TYPE")).lower() or None,
                                "title": (f.value("TITL") or record.value("TITL") or link.value("TITL"))[:200] or None})
        return out

    def note_texts(self, node: gedcom.Node) -> list[tuple[str, bool]]:
        """(text, whether it is a life story: LineageBox's _BIO) of each NOTE, a shared one's (SNOTE, @N1@) too."""
        out = []
        for n in node.children:
            if n.tag in ("NOTE", "SNOTE"):
                text = self.notes.get(n.payload, "") if gedcom.is_pointer(n.payload) else n.payload
                if text.strip():
                    out.append((text.strip(), n.value("_BIO") == "Y"))
        return out


def _file(text: str) -> str:
    """A media file as kept here: a Windows path with / ("C:/Users/x/a.jpg"), as 7.0's file:///C:/Users/x/a.jpg is
    read back, so a file kept from one import and exported is the same file when it comes in again."""
    text = text.strip()
    if re.match(r"^file:///[A-Za-z]:/", text, re.I):
        text = text[8:]
    return text.replace("\\", "/") if re.match(r"^[A-Za-z]:[\\/]", text) else text


def _citations(node: gedcom.Node, found: _Found) -> list[dict]:
    """The sources a person or an event cites: {'sour': its record, or None and 'title' for one written in place
    (5.5.1), 'page': where in it}."""
    out = []
    for c in node.all("SOUR"):
        page = (c.value("PAGE") or "").strip()[:300] or None
        found.unread(c.children, {"PAGE"} if c.payload.startswith("@") else {"PAGE", "TEXT"}, "citations")
        if c.payload.startswith("@"):
            out.append({"sour": c.payload, "page": page})
        elif c.payload.strip():  # "1 SOUR Family Bible of Ruth Baker"
            title, _, rest = c.payload.strip().partition("\n")
            out.append({"sour": None, "title": title[:200], "note": (rest + "\n" + c.value("TEXT")).strip()[:4000],
                        "page": page})
    return out


def _source(r: gedcom.Node, found: _Found) -> dict:
    text = r.value("TEXT") or r.first("DATA") and r.first("DATA").value("TEXT") or ""
    notes = "\n".join(t for t, _ in found.note_texts(r))
    found.unread(r.children, SOURCE_PARTS, "sources")
    title = r.value("TITL") or r.value("ABBR") or text.strip().split("\n")[0][:80] or "A source"
    return {"title": " ".join(title.split())[:200], "author": r.value("AUTH")[:120] or None,
            "publication": r.value("PUBL")[:200] or None,
            "note": "\n\n".join(x for x in (text.strip(), notes) if x)[:4000] or None,
            "uid": r.value("UID") or r.value("_UID") or None, "media": found.media(r)}


def _person(r: gedcom.Node, found: _Found | None = None) -> dict:
    found = found or _Found({}, {})
    names = []
    for n in r.all("NAME"):
        given, surname, suffix = _name(n)
        kind = n.value("TYPE").lower()
        names.append({"given": given, "surname": surname or None, "type": kind if kind in ("birth", "married", "aka")
                      else "maiden" if kind == "maiden" else "", "full": " ".join(f"{given} {surname} {suffix}".split())})
        found.unread(n.children, NAME_PARTS, "names")
        for nick in n.all("NICK"):
            names.append({"given": nick.payload, "surname": None, "type": "nickname", "full": nick.payload})
    sex = {"M": "male", "F": "female"}.get(r.value("SEX").upper()[:1])
    asso = []
    for a in r.all("ASSO"):
        role = a.first("ROLE")
        word = (role.value("PHRASE") or gedcom.ROLE_WORDS.get(role.payload) if role else "") or a.value("RELA")
        if a.payload.startswith("@") and word:
            asso.append([a.payload, word.lower()])
        else:
            found.left[("ASSO", "people")] += 1
    # an adoption told as an ADOP event (ADOP.FAMC: by whom) where the family link itself doesn't say
    adopted = {a.value("FAMC") for a in r.all("ADOP") if a.value("FAMC")}
    notes = found.note_texts(r)
    found.unread([n for n in r.children if not _fact(n, PERSON_TAGS)], PERSON_PARTS, "people")
    found.not_so(r, PERSON_TAGS, "people")
    return {"names": names or [{"given": "?", "surname": None, "type": "", "full": "?"}], "sex": sex,
            "events": [_event(n, found, *fact) for n in r.children
                       if (fact := _fact(n, PERSON_TAGS)) and _happened(n)],
            "famc": [[n.payload, n.value("PEDI").lower() or ("adopted" if n.payload in adopted else "birth")]
                     for n in r.all("FAMC")],
            "fams": [n.payload for n in r.all("FAMS")], "uid": r.value("UID") or r.value("_UID") or None,
            "note": "\n".join(t for t, bio in notes if not bio),
            "biography": "\n\n".join(t for t, bio in notes if bio) or None,
            "pet": r.value("_PET") == "Y", "groups": [n.payload for n in r.all("_GROUP")], "asso": asso,
            "media": found.media(r), "sources": _citations(r, found)}


def _name(n: gedcom.Node) -> tuple[str, str, str]:
    """A NAME's (given names, surname, what follows it: Jr., III). The surname as the name is written, between its
    slashes: SURN alone may be without the "van" of "van Beethoven", which GEDCOM has a place of its own for (SPFX).
    Commas (between several names of one part) are left out."""
    plain = lambda text: " ".join(text.replace(",", " ").split())  # noqa: E731
    m = re.match(r"^(.*?)/(.*?)/(.*)$", n.payload)
    before, between, after = (plain(m[1]), plain(m[2]), plain(m[3])) if m else (plain(n.payload), "", "")
    given = plain(n.value("GIVN")) or before
    if not given or norm(after) == norm(given):  # the surname first ("/Nagy/ Anna")
        given, after = given or after, ""
    surname = between or plain(f"{n.value('SPFX')} {n.value('SURN')}")
    return given, surname, plain(n.value("NSFX")) or after


def _fact(n: gedcom.Node, own: set[str]) -> tuple[str, str | None] | None:
    """(tag, what to call it) of the event a structure of a person or a family (own: the events they have) is kept as,
    or None when it isn't one. A tag of another program's own is one when it has a date or a place."""
    if n.tag in own:
        return n.tag, None
    if n.tag in FACTS or own is COUPLE_TAGS and n.tag in ("RESI", "CENS"):  # a family's home, a census of it
        return "EVEN", FACTS.get(n.tag, events.PERSON_EVENTS.get(n.tag))
    if n.tag in MILITARY and own is PERSON_TAGS:
        return "MILI", None
    if n.tag.startswith("_") and n.tag not in BOOKKEEPING and (n.first("DATE") or n.first("PLAC")):
        return "EVEN", n.tag.strip("_").replace("_", " ").capitalize()
    return None


def _happened(n: gedcom.Node) -> bool:
    """Not what some programs write for "it didn't" ("1 DIV N", "1 DEAT N": not divorced, alive); an attribute's, a
    fact's or an other event's payload is what it was, whatever it says."""
    return n.tag in events.ATTRIBUTES or n.tag in FACTS or n.tag == "EVEN" or n.payload.strip().upper() not in ("N", "NO")


def _address(n: gedcom.Node) -> str:
    """An event's address (ADDR) on one line: its lines, or its parts when those are all it has."""
    a = n.first("ADDR")
    lines = [a.payload, *("" if a.payload.strip() else a.value(t) for t in ("ADR1", "ADR2", "CITY", "STAE", "POST", "CTRY"))
             ] if a else []
    return ", ".join(x.strip(" ,") for line in lines for x in line.split("\n") if x.strip(" ,"))


def _event(n: gedcom.Node, found: _Found, tag: str, label: str | None = None) -> dict:
    """An event as it is kept: tag and label as _fact says."""
    kind, address = label or n.value("TYPE"), _address(n)
    place = n.value("PLAC") or address or None
    found.unread(n.children, EVENT_PARTS, "events")
    payload = n.payload.strip()
    # "1 OCCU Teacher", "1 EVEN Moved to Oregon"; not the place, nor what an export writes when it knows no more
    # ("1 RESI Lived in", "1 EVEN Event")
    note = "\n".join(t for t, _ in found.note_texts(n)) or None  # each of its notes, a shared one's (@N1@) too
    if payload not in ("", "Y", "Event", events.PERSON_EVENTS.get(tag), events.COUPLE_EVENTS.get(tag), place):
        if tag in events.ATTRIBUTES or tag == "EVEN" and not kind:
            kind = payload
        elif payload != kind:  # "1 EVEN Constable of York Township / 2 TYPE Office", "1 MILI Private, 3rd Infantry":
            # the type, and what it was (a LineageBox export says an other event's type twice)
            note = f"{payload}\n{note}" if note and payload not in note else note or payload
    for word, more in (("", n.value("TYPE") if label else ""), ("Cause: ", n.value("CAUS")),
                       ("Address: ", address if address != place else "")):
        if more.strip() and more.strip() != kind and more.strip() not in (note or ""):
            note = (f"{note}\n" if note else "") + word + more.strip()
    if kind and len(kind) > TYPE_MOST:  # a sentence ("1 OCCU farmer; the farm land purchased from ..."): all of it
        # is kept as the note, under a type short enough for one (before 1.14.0 it was cut off at 80 characters)
        note = f"{kind}\n{note}" if note and kind not in note else note or kind
        kind = shorter(kind)
    date, sort = _date(n.value("DATE"))
    lat = lon = None
    if (at := n.first("PLAC")) and (where := at.first("MAP")):
        lat, lon = _degrees(where.value("LATI"), "NS"), _degrees(where.value("LONG"), "EW")
    return {"tag": tag, "type": kind or None, "date": date, "sort": sort, "place": place,
            "note": note, "lat": lat, "lon": lon, "sources": _citations(n, found)}


def shorter(text: str, most: int = TYPE_MOST) -> str:
    """A long attribute's type, short enough for one: its first part, before a semicolon or colon ("farmer",
    "Syntex Inc."), else its words up to the most, with "…"."""
    text = " ".join(text.split())
    if len(text) <= most:
        return text
    for mark in ("; ", ": "):
        first = text.split(mark, 1)[0].strip()
        if 2 < len(first) <= most:
            return first
    return text[:most - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _degrees(text: str, signs: str) -> float | None:
    """'N45.5' or 'W122.68' (GEDCOM), or '-122.68': degrees, south and west below zero; None when unreadable."""
    text = text.strip().upper()
    sign = -1 if text[:1] == signs[1] else 1
    try:
        value = float(text.lstrip(signs)) * sign
    except ValueError:
        return None
    return value if abs(value) <= (90 if signs == "NS" else 180) else None


def _date(text: str) -> tuple[str | None, str | None]:
    """A GEDCOM date as stored here; one this can't read (a phrase, another calendar) is kept as written. A year no
    calendar has (0000, or 9999 that some programs write for "not known") is kept too, but sorts nowhere: ages and
    the life by age are worked out from the sort date, and Python has no day in those years."""
    if not text.strip():
        return None, None
    try:
        d = events.parse_date(text)
        written, sort = d.gedcom, d.sort
    except events.Problem:
        year = re.search(r"\b(\d{4})\b", text)
        written, sort = text.strip().upper()[:80], year[1] if year else None
    return written, sort if sort and 1 <= int(sort[:4]) < 9999 else None


# ---- 2. matching ---------------------------------------------------------------------------------------------------

def norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def birth_year(evts) -> int | None:
    for e in evts:
        if e.get("tag") == "BIRT" and e.get("sort"):
            return int(e["sort"][:4])
    return None


def people_here(con: sqlite3.Connection) -> dict[int, dict]:
    out = {}
    for r in con.execute("SELECT id, name, given_name, surname, sex, uid FROM person"):
        variants = {norm(r["name"])}
        if r["given_name"]:
            variants.add(norm(f"{r['given_name']} {r['surname'] or ''}"))
        given, surname = (r["given_name"], r["surname"]) if r["given_name"] else events.split_name(r["name"])
        out[r["id"]] = {"name": r["name"], "sex": r["sex"], "uid": r["uid"], "variants": variants, "born": None,
                        "parts": [(norm(given or "").split()[:1], norm(surname or ""))]}
    for pid, name, given, surname in con.execute("SELECT person_id, name, given_name, surname FROM person_name"):
        out[pid]["variants"].add(norm(name))
        out[pid]["parts"].append((norm(given or name).split()[:1], norm(surname or "")))
    for pid, sort in con.execute("SELECT person_id, sort_date FROM event WHERE tag = 'BIRT' AND sort_date IS NOT NULL"):
        out[pid]["born"] = int(sort[:4])
    return out


# a father and son, told apart by what follows their name
GENERATIONS = {"jr": "Jr.", "junior": "Jr.", "sr": "Sr.", "senior": "Sr.", "ii": "II", "iii": "III", "iv": "IV"}


def generation(name: str) -> str:
    """"Jr." of "John Smith Jr.", "" of a name with nothing of the kind at its end."""
    words = norm(name).split()
    return GENERATIONS.get(words[-1], "") if len(words) > 1 else ""


def name_score(theirs: dict, ours: dict) -> tuple[float, str]:
    """How alike two people's names are, 0 to 1 (_names_alike), John Smith Jr. and Sr. not the same for all that, and
    John Smith Jr. likely, not surely, a John Smith."""
    score, why = _names_alike(theirs, ours)
    mine, other = generation(theirs["names"][0]["full"]) if theirs["names"] else "", generation(ours["name"])
    if not score or mine == other:
        return score, why
    if mine and other:
        return min(score, 0.55), f"{why}, but one is {mine}, the other {other}"
    return min(score, 0.88), f"{why}, but only one is {mine or other}"


def _names_alike(theirs: dict, ours: dict) -> tuple[float, str]:
    """How alike two people's names are, 0 to 1: first names and surnames apart (a shared surname alone makes no
    match: Ruth and Walter Miller), over every name either has (maiden names, nicknames). The same one-word name alone
    is no more than unsure: "Edna" in a file is not, by that, Edna Baker (whom the family calls Edna). A nickname
    goes with the surname: Robert Edward "Ted" Miller is a Ted Miller."""
    best, why = 0.0, ""
    if same := _written(theirs) & ours["variants"]:
        if any(len(s.split()) > 1 for s in same):
            return 1.0, f"same name ({ours['name']})"
        best, why = UNSURE, f"only the one name {sorted(same)[0]!r} is the same as {ours['name']!r}"
    main_surname = norm(theirs["names"][0].get("surname") or "") if theirs["names"] else ""
    for n in theirs["names"]:
        first, surname = norm(n["given"] or "").split()[:1], norm(n["surname"] or "")
        if n.get("type") == "nickname" and not surname:
            surname = main_surname
        for our_first, our_surname in ours["parts"]:
            if not first or not our_first:
                continue
            fs = _first_alike(first[0], our_first[0])
            if fs < FIRST_LEAST:
                continue
            if surname and our_surname:
                ss = _alike(surname, our_surname)
                score = min(0.95, fs * ss)  # only the very same name is certain
            elif not our_surname and len(ours["name"].split()) == 1:
                score = 0.75 * fs  # a one-word name here: Jake, Nana, Grandpa
            else:
                score = 0.6 * fs
            if score > best:
                best, why = score, (f"same first name and surname as {ours['name']}" if score >= 0.95
                                    else f"name {n['full']!r} ≈ {ours['name']!r}")
    return best, why


FIRST_LEAST = 0.6  # first names less alike than this are two people's, whatever the surnames


@lru_cache(maxsize=100_000)  # a tree of thousands has some hundreds of names, each compared over and over
def _alike(a: str, b: str) -> float:
    return 1.0 if a == b else SequenceMatcher(None, a, b).ratio()


def _first_alike(a: str, b: str) -> float:
    return 0.8 if a != b and b in SAME_NAME.get(a, ()) else _alike(a, b)  # Mike and Michael


class _Namesakes:
    """The people here someone in the file may be by name, for match: those _names_alike gives a score, without
    asking it about everyone here for everyone in the file."""

    def __init__(self, ours: dict[int, dict]):
        self.by_name, self.by_first = defaultdict(set), defaultdict(set)
        for pid, o in ours.items():
            for name in o["variants"]:
                self.by_name[name].add(pid)
            for first, _ in o["parts"]:
                if first:
                    self.by_first[first[0]].add(pid)

    def of(self, p: dict) -> list[int]:
        out = set().union(*(self.by_name.get(name, ()) for name in _written(p)))
        for first in {w for n in p["names"] for w in norm(n["given"] or "").split()[:1]}:
            for ours, pids in self.by_first.items():
                if _first_alike(first, ours) >= FIRST_LEAST:
                    out |= pids
        return sorted(out)


def _written(p: dict) -> set[str]:
    """Someone's names in the file, whole and without a Jr. or Sr., to look the same ones up."""
    return {norm(full) for n in p["names"] for full in (n["full"], f"{n['given'] or ''} {n['surname'] or ''}")}


def _first_names_meet(p: dict, others: list[dict]) -> bool:
    """Whether someone in the file has the first name (or a short form of it) of one of these people here."""
    mine = {w for n in p["names"] for w in norm(n["given"] or "").split()[:1]}
    return any(first and (first[0] in mine or mine & SAME_NAME.get(first[0], set()))
               for o in others for first, _ in o["parts"])


def match(con: sqlite3.Connection, data: dict) -> dict:
    """GEDCOM id -> {'choice': person id or None (a new person), 'how': uid|sure|likely|family|unsure|new, 'why',
    'candidates': [[person id, score, why]], 'ai': None}. By names and birth years, made likelier by relatives who
    match too, or whose first names are the same; two in the file who fit one person here as well as each other are
    left unsure, both. Then gedcom_checks.settle: a match with a doubt is unmade, and people the names missed are
    found through their families."""
    from lineagebox import gedcom_checks  # it reads this module's names and relatives

    ours = people_here(con)
    namesakes = _Namesakes(ours)
    by_uid = {o["uid"]: pid for pid, o in ours.items() if o["uid"]}
    by_uid.update(dict(con.execute("SELECT uid, person_id FROM external_id")))
    g = family.load(con)
    theirs = data["people"]
    rel = their_relatives(data)
    scores: dict[str, dict[int, tuple[float, str]]] = {}
    out = {}
    for x, p in theirs.items():
        if p["uid"] and p["uid"] in by_uid:
            out[x] = {"choice": by_uid[p["uid"]], "how": "uid", "why": "the same person (same UID)",
                      "candidates": [[by_uid[p["uid"]], 1.0, "same UID"]], "ai": None}
            continue
        born = birth_year(p["events"])
        cands = {}
        for pid in namesakes.of(p):
            o = ours[pid]
            if p["sex"] and o["sex"] and p["sex"] != o["sex"]:
                continue
            if born and o["born"] and abs(born - o["born"]) > 2:
                continue
            score, why = name_score(p, o)
            if score >= 0.5:
                if born and o["born"]:
                    score, why = min(1.0, score + 0.05), why + f", born {o['born']}"
                cands[pid] = (score, why)
        scores[x] = cands
    names_only = {x: dict(c) for x, c in scores.items()}
    raw: dict[tuple[str, int], float] = {}  # the scores before they are capped at 1, to tell two good ones apart
    for _ in range(2):  # relatives that match each other make a match likelier, and the other way round
        chosen = {x: m["choice"] for x, m in out.items()}
        chosen.update({x: max(c, key=lambda pid: c[pid][0]) for x, c in scores.items() if c})
        for x, cands in names_only.items():
            for pid, (score, why) in cands.items():
                ours_rel = {kind: our_relatives(g, pid, kind) for kind in ("parents", "children", "partners")}
                agree = sorted({kind for kind, other in rel[x] if chosen.get(other) in ours_rel[kind]})
                soft = sorted({kind for kind, other in rel[x] if kind not in agree and _first_names_meet(
                    theirs[other], [ours[q] for q in ours_rel[kind] if q in ours])})
                raw[(x, pid)] = score + 0.1 * len(agree) + 0.05 * len(soft)
                scores[x][pid] = (min(1.0, raw[(x, pid)]),
                                  why + (f", and {' and '.join(agree)} match" if agree else "")
                                  + (f", and {' and '.join(soft)} have the same first names" if soft else ""))
    # two in the file whose best is the same person here, as good as each other and good enough to be made: neither
    # is made by itself (weaker likenesses, William and Liam, aren't made anyway)
    rivals: dict[int, list[tuple[float, str]]] = defaultdict(list)
    for x, cands in scores.items():
        if cands:
            pid = max(cands, key=lambda q: raw.get((x, q), cands[q][0]))
            if raw.get((x, pid), cands[pid][0]) >= LIKELY:
                rivals[pid].append((raw.get((x, pid), cands[pid][0]), x))
    contested: dict[str, list[str]] = {}
    for xs in rivals.values():
        xs.sort(reverse=True)
        close = [x for s, x in xs if xs[0][0] - s < 0.05]
        for x in close if len(close) > 1 else ():
            contested[x] = [y for y in close if y != x]
    held = {pid for pid, xs in rivals.items() if any(x in contested for _, x in xs)}  # given to nobody by itself
    taken = {m["choice"] for m in out.values()}
    for x in sorted(scores, key=lambda x: -max((s for s, _ in scores[x].values()), default=0)):
        ranked = sorted(scores[x].items(), key=lambda kv: -kv[1][0])
        cands = [[pid, round(s, 3), why] for pid, (s, why) in ranked[:5]]
        free = [c for c in cands if c[0] not in taken and (c[0] not in held or x in contested)]
        best = free[0] if free else None
        second = free[1][1] if len(free) > 1 else 0.0
        if best and best[1] >= SURE and best[1] - second >= 0.1:
            how = "sure"
        elif best and best[1] >= LIKELY:
            how = "likely"
        elif best and best[1] >= UNSURE:
            how = "unsure"
        else:
            how, best = "new", None
        why = best[2] if best else "nobody here like them"
        if best is None and cands and cands[0][0] in held and x not in contested and cands[0][1] >= UNSURE:
            how, why = "unsure", f"{cands[0][2]}; but two others in the file fit them as well"  # theirs to pick
        if x in contested and how in ("sure", "likely"):
            how = "unsure"
            why += f"; {' and '.join(theirs[y]['names'][0]['full'] for y in contested[x])} in the file fit as well"
        if best and how in ("sure", "likely"):
            taken.add(best[0])
        out[x] = {"choice": best[0] if best and how in ("sure", "likely") else None, "how": how,
                  "why": why, "candidates": cands, "ai": None}
        if x in contested:  # for the page: who here they compete for, and with whom (gedcom_checks' "pick")
            out[x]["rivals"] = contested[x]
    gedcom_checks.settle(con, data, out)
    return out


def their_relatives(data: dict) -> dict[str, list[tuple[str, str]]]:
    """GEDCOM person -> [(kind, other GEDCOM person)]: their parents, partners and children."""
    out = defaultdict(list)
    for fam in data["families"].values():
        for p in fam["partners"]:
            out[p] += [("partners", q) for q in fam["partners"] if q != p] + [("children", c) for c in fam["children"]]
        for c in fam["children"]:
            out[c] += [("parents", p) for p in fam["partners"]]
    return out


def our_relatives(g: family.Graph, pid: int, kind: str) -> set[int]:
    if kind == "parents":
        return set(g.parents.get(pid, ()))
    if kind == "children":
        return set(g.children.get(pid, ()))
    return set(g.partners.get(pid, {}))


# ---- 3. asking the AI ----------------------------------------------------------------------------------------------

def ask_ai(con: sqlite3.Connection, cfg: Config, import_id: int, limit: int = 20) -> int:
    """Ask Ollama about up to `limit` unsure matches not asked about yet, each about the likeliest person here nobody
    said they aren't. Returns how many it answered. It takes minutes, while people go on with the page: each answer is
    written as it comes, into the matches as they are by then, and chooses only where nobody has meanwhile."""
    from lineagebox.llm import Ollama, OllamaError

    row, data, matches = load(con, import_id)
    client, g, done, tried = Ollama(cfg), family.load(con), 0, set()
    while done < limit and not row["applied_at"]:
        x, pid = next(((x, pid) for x, m in matches.items() if x not in tried and (pid := _to_ask(m)) is not None),
                      (None, None))
        if x is None:
            break
        tried.add(x)
        asked, prompt = matches[x], (f"In the GEDCOM file:\n{_describe_theirs(data, x)}\n\n"
                                     f"In the catalog:\n{_describe_ours(con, g, pid)}")
        try:
            answer, _ = client.chat_json(AI_SYSTEM, prompt, AI_SCHEMA, temperature=0.0, max_tokens=300)
            same, confidence = bool(answer.get("same")), float(answer.get("confidence") or 0)
            ai = {"same": same, "confidence": round(confidence, 2), "reason": str(answer.get("reason", ""))[:300],
                  "about": pid}
        except (OllamaError, ValueError, httpx.HTTPError) as e:  # an error, or Ollama is away: ask again later
            same, confidence, ai = False, 0.0, {"error": f"{type(e).__name__}: {e}"[:200]}
        row, matches = _to_change(con, import_id)
        m = matches[x]
        unchanged = m == asked
        m["ai"] = ai
        if same and confidence >= 0.7 and unchanged:
            m["choice"], m["how"] = pid, "ai"
        save_matches(con, import_id, matches)
        if "error" in ai:
            break
        done += 1
    return done


def _to_ask(m: dict) -> int | None:
    """Whom to ask the AI about for an unsure match: the likeliest they were not said not to be, unless it has been."""
    if m["how"] != "unsure":
        return None
    pid = next((c[0] for c in m["candidates"] if c[0] not in m.get("not", ())), None)
    return None if pid is not None and (m["ai"] or {}).get("about") == pid else pid


def _describe_theirs(data: dict, x: str) -> str:
    p, fams = data["people"][x], data["families"]
    name = lambda y: data["people"].get(y, {}).get("names", [{"full": "?"}])[0]["full"]
    lines = [f"Name: {p['names'][0]['full']}"]
    if len(p["names"]) > 1:
        lines.append("Other names: " + ", ".join(n["full"] for n in p["names"][1:]))
    lines.append(f"Sex: {p['sex'] or 'unknown'}")
    for e in p["events"]:
        lines.append(f"{events.PERSON_EVENTS.get(e['tag'], e['tag'])}: {e['date'] or ''} {e['place'] or ''}".strip())
    parents = [name(q) for f, _ in p["famc"] for q in fams.get(f, {}).get("partners", [])]
    partners = [name(q) for f in p["fams"] for q in fams.get(f, {}).get("partners", []) if q != x]
    children = [name(c) for f in p["fams"] for c in fams.get(f, {}).get("children", [])]
    for label, names in (("Parents", parents), ("Partners", partners), ("Children", children)):
        if names:
            lines.append(f"{label}: {', '.join(names)}")
    return "\n".join(lines)


def _describe_ours(con: sqlite3.Connection, g: family.Graph, pid: int) -> str:
    lines = [f"Name: {g.name(pid)}"]
    others = [r[0] for r in con.execute("SELECT name FROM person_name WHERE person_id = ?", (pid,))]
    if others:
        lines.append("Other names: " + ", ".join(others))
    lines.append(f"Sex: {g.sex(pid) or 'unknown'}")
    for e in events.for_person(con, pid):
        if e["person_id"] == pid:
            lines.append(f"{events.PERSON_EVENTS.get(e['tag'], e['tag'])}: {e['date'] or ''} {e['place'] or ''}".strip())
    for label, ids in (("Parents", g.parents.get(pid, ())), ("Partners", g.partners.get(pid, {})),
                       ("Children", g.children.get(pid, ()))):
        if ids:
            lines.append(f"{label}: {', '.join(g.name(q) for q in ids)}")
    return "\n".join(lines)


def review_rows(con: sqlite3.Connection, data: dict, matches: dict) -> list[dict]:
    """The import page's rows, the ones to look at first on top: unsure, then new, likely, the AI's, and the sure."""
    names = dict(con.execute("SELECT id, name FROM person"))
    born_here = dict(con.execute("""SELECT person_id, substr(min(sort_date), 1, 4) FROM event
                                    WHERE tag = 'BIRT' AND sort_date IS NOT NULL GROUP BY person_id"""))
    fams = data["families"]
    their = lambda y: data["people"].get(y, {}).get("names", [{"full": "?"}])[0]["full"]
    order = {"unsure": 0, "new": 1, "family": 2, "likely": 2, "ai": 3, "chosen": 4, "sure": 5, "uid": 6}
    rows = []
    for x, p in data["people"].items():
        m = matches[x]
        born = next((e["date"] for e in p["events"] if e["tag"] == "BIRT" and e["date"]), None)
        died = next((e["date"] for e in p["events"] if e["tag"] == "DEAT"), None)
        parents = [their(q) for f, _ in p["famc"] for q in fams.get(f, {}).get("partners", [])]
        cands = [{"id": pid, "name": names.get(pid, "?"), "born": born_here.get(pid), "score": score, "why": why}
                 for pid, score, why in m["candidates"] if pid in names]
        if m["choice"] and m["choice"] not in [c["id"] for c in cands] and m["choice"] in names:
            cands.insert(0, {"id": m["choice"], "name": names[m["choice"]], "born": born_here.get(m["choice"]),
                             "score": None, "why": "chosen"})
        rows.append({"xref": x, "name": p["names"][0]["full"], "other_names": [n["full"] for n in p["names"][1:]],
                     "born": events.show_date(born) if born else "", "died": died is not None,
                     "died_on": events.show_date(died) if died and died != "Y" else "", "parents": parents,
                     "pet": p["pet"], "how": m["how"], "why": m["why"], "choice": m["choice"], "candidates": cands,
                     "ai": m["ai"]})
    return sorted(rows, key=lambda r: (order.get(r["how"], 9), r["name"].lower()))


# ---- stored imports ------------------------------------------------------------------------------------------------

def start(con: sqlite3.Connection, file_name: str, raw: bytes) -> int:
    data = read(raw)
    matches = match(con, data)
    import_id = con.execute("""INSERT INTO gedcom_import(file_name, created_at, data, matches) VALUES (?, ?, ?, ?)""",
                            (file_name[:200], clock.now(), json.dumps(data), json.dumps(matches))).lastrowid
    con.commit()
    return import_id


def load(con: sqlite3.Connection, import_id: int) -> tuple[sqlite3.Row, dict, dict] | None:
    row = con.execute("SELECT * FROM gedcom_import WHERE id = ?", (import_id,)).fetchone()
    return (row, json.loads(row["data"]), json.loads(row["matches"])) if row else None


def _to_change(con: sqlite3.Connection, import_id: int) -> tuple[sqlite3.Row, dict]:
    """The import and its matches as they are now, to change and save (save_matches) with nobody else changing them
    in between: another tab's choices, or the AI's answers, are in them and not written over."""
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    row = con.execute("SELECT * FROM gedcom_import WHERE id = ?", (import_id,)).fetchone()
    return row, json.loads(row["matches"])


def save_matches(con: sqlite3.Connection, import_id: int, matches: dict) -> None:
    con.execute("UPDATE gedcom_import SET matches = ? WHERE id = ?", (json.dumps(matches), import_id))
    con.commit()


def set_choices(con: sqlite3.Connection, import_id: int, choices: dict[str, str]) -> None:
    """The person's choices from the import page, all saved or, with a Problem, none:
    - GEDCOM id -> 'new', a person id, or a person's name. A name must be one person's (namesakes are told apart by
      picking from the suggestions, which sends the id): a name that is nobody's or several people's, or someone
      merged or removed since, is refused.
    - 'confirm:<GEDCOM id>' -> the person here: a match with doubts (gedcom_checks) said to be right. It stays
      confirmed while they are matched to that person.
    - 'not:<GEDCOM id>' -> a person here they are not: that match is undone (they are added as new), and the person
      isn't suggested for them again.
    - 'resolve:<GEDCOM id>:<what>' -> how a clash about them is settled (gedcom_checks.CLASH_CHOICES); for a parent,
      'same:<person id>' says the file's parent is that parent here, and 'replace:<person id>' puts the file's in
      their place.
    Nothing is changed once the import is brought in (by another press of the button, meanwhile)."""
    row, matches = _to_change(con, import_id)
    if row["applied_at"]:
        con.rollback()
        return
    try:
        _choose(con, matches, choices)
    except BaseException:
        con.rollback()
        raise
    save_matches(con, import_id, matches)


def _choose(con: sqlite3.Connection, matches: dict, choices: dict[str, str]) -> None:
    """set_choices' work, on the matches."""
    from lineagebox import gedcom_checks

    later = []
    for x, value in choices.items():
        kind, colon, rest = x.partition(":")
        if colon:
            later.append((kind, rest, str(value).strip()))
            continue
        if x not in matches or not value:
            continue
        value = str(value).strip()
        if value == "new":
            matches[x]["choice"], matches[x]["how"] = None, "new"
        else:
            try:
                pid = people.person_from_box(con, value)
            except people.Problem as e:  # this import's own, as its page expects
                raise Problem(str(e)) from None
            if matches[x]["choice"] != pid:
                matches[x]["choice"], matches[x]["how"] = pid, "chosen"
    for kind, rest, value in later:  # after the choices, so that one sent with its confirmation is the one confirmed
        x, _, what = rest.partition(":") if kind == "resolve" else (rest, "", "")
        if x not in matches or not value:
            continue
        m = matches[x]
        if kind == "confirm":
            if not value.isdigit() or int(value) != m["choice"]:
                raise Problem("Who they are matched to has changed since: look at them again.")
            m["confirmed"] = int(value)
        elif kind == "not" and value.isdigit():
            m["not"] = sorted(set(m.get("not", [])) | {int(value)})
            if m["choice"] == int(value):
                m["choice"], m["how"], m["why"] = None, "new", "you said they are someone else"
        elif kind == "resolve":
            code = what.split(":", 1)[0]
            if code == "parent" and value.startswith("same:") and value[5:].isdigit():
                parent = what.split(":", 1)[1]
                if parent in matches:  # the file's parent is that parent here: matched, and taken as confirmed
                    matches[parent].update(choice=int(value[5:]), how="chosen", confirmed=int(value[5:]))
                m.setdefault("resolve", {}).pop(what, None)
            elif value in gedcom_checks.CLASH_CHOICES.get("couple" if code == "fam" else code, ()) or (
                    code == "parent" and value.startswith("replace:") and value[8:].isdigit()):
                m.setdefault("resolve", {})[what] = value
            else:
                raise Problem("That isn't one of the choices.")


# ---- 5. applying ---------------------------------------------------------------------------------------------------

def apply(con: sqlite3.Connection, import_id: int) -> dict:
    """Add what the file has that the catalog doesn't, once: pressed again while it is still working (a big tree
    takes a while), or later, it answers with the first one's report. Returns the report (also kept with the
    import)."""
    from lineagebox import gedcom_checks

    con.commit()
    while True:
        row, data, matches = load(con, import_id)
        if row["applied_at"]:
            return json.loads(row["report"])
        _still_here(con, data, matches)
        items = gedcom_checks.check(con, data, matches)
        if stops := [i for i in items if i.stop]:
            names = ", ".join(f"{i.their} as {i.ours}" for i in stops[:5])
            raise Problem(f"Check {len(stops)} match{'' if len(stops) == 1 else 'es'} first: say each is the same "
                          f"person, or choose someone else ({names}{' and others' if len(stops) > 5 else ''}).")
        con.execute("BEGIN IMMEDIATE")  # the checks took a while, for a big tree: is it still as they saw it?
        now = con.execute("SELECT applied_at, matches FROM gedcom_import WHERE id = ?", (import_id,)).fetchone()
        if not now["applied_at"] and now["matches"] == row["matches"]:
            break
        con.rollback()  # brought in meanwhile (its report, then), or a choice changed: looked at again
    try:
        _still_here(con, data, matches)
        report = _bring_in(con, import_id, data, matches, items)
    except BaseException:  # all of it or nothing
        con.rollback()
        raise
    return report


def _still_here(con: sqlite3.Connection, data: dict, matches: dict) -> None:
    here = {r[0] for r in con.execute("SELECT id FROM person")}
    gone = sorted(data["people"][x]["names"][0]["full"] for x, m in matches.items()
                  if m.get("choice") and m["choice"] not in here)
    if gone:  # merged into someone else, or removed, while the import was being looked over
        raise Problem(f"{', '.join(gone[:5])}{' and others' if len(gone) > 5 else ''}: matched to someone merged or "
                      f"removed since. Pick again, save, then bring it in.")


def _bring_in(con: sqlite3.Connection, import_id: int, data: dict, matches: dict, items: list) -> dict:
    """apply, once it is checked (items: gedcom_checks.check's) and the catalog is this import's to write."""
    # each clash as the page shows it: the choice made, or else what is here kept
    resolve: dict[str, dict] = defaultdict(dict)
    for x, m in matches.items():
        resolve[x].update(m.get("resolve", {}))
    for i in items:
        if i.kind == "clash":
            resolve[i.owner].setdefault(i.key, i.chosen)
    report = {"new": 0, "matched": 0, "names": 0, "events": 0, "links": 0, "notes": 0, "sources": 0, "citations": 0,
              "photos_found": 0, "files_kept": 0, "places": 0, "conflicts": [], "skipped": [], "replaced": [],
              "renamed": [], "kept": [], "left": data.get("left", [])}
    found = _Sources(con, data, _Library(con), report)
    pid_of: dict[str, int] = {}
    for x, p in data["people"].items():
        chosen = matches.get(x, {}).get("choice")
        pid_of[x] = chosen if chosen else _new_person(con, p)
        report["matched" if chosen else "new"] += 1
        _merge_person(con, pid_of[x], p, report, matched=bool(chosen), found=found, resolve=resolve[x])
    for x, p in data["people"].items():
        for other, word in p["asso"]:
            if other in pid_of and pid_of[other] != pid_of[x]:
                con.execute("INSERT OR IGNORE INTO relation(person_id, of_id, kind) VALUES (?, ?, ?)",
                            (pid_of[other], pid_of[x], word))
    # a late wife before the one he married since: both stay his (family.add_partner refuses only a second one while
    # the first is living)
    died = {r[0] for r in con.execute("SELECT id FROM person WHERE deceased")}
    for fx, fam in sorted(data["families"].items(),
                          key=lambda kv: sum(pid_of.get(x) not in died for x in kv[1]["partners"])):
        _merge_family(con, fam, pid_of, data, report, found, resolve=resolve, fx=fx)
    for x in data.get("sources", {}):  # and the sources cited nowhere yet
        found.record(x)
    con.execute("UPDATE gedcom_import SET applied_at = ?, report = ? WHERE id = ?",
                (clock.now(), json.dumps(report), import_id))
    con.commit()
    if found.photos:  # people added to photos: those photos are found by their names now
        folders = FolderIndex(con)
        for image_id in search.with_copies(con, found.photos):
            search.index_image(con, image_id, folders)
        con.commit()
    return report


def _new_person(con, p: dict) -> int:
    """Someone the file brings who isn't here yet, under the name it gives them. Someone here may have that name too
    (two John Smiths): names needn't differ, and the name boxes tell namesakes apart by their years, relationship and
    face. (Before 1.14.0 the second one became "John Smith (1950)", or "(imported)" with no birth year.)"""
    first = p["names"][0]
    name = first["full"] or "?"
    uid = p["uid"] if p["uid"] and not con.execute("SELECT 1 FROM person WHERE uid = ?", (p["uid"],)).fetchone() else None
    return con.execute("""INSERT INTO person(name, uid, given_name, surname, name_type, names_checked, sex)
                          VALUES (?, ?, ?, ?, ?, 1, ?)""",
                       (name, uid or str(uuid.uuid4()), first["given"] or None, first["surname"],
                        first["type"] if first["type"] in ("birth", "married", "aka") else "birth", p["sex"])).lastrowid


def _merge_person(con, pid: int, p: dict, report: dict, matched: bool, found: "_Sources | None" = None,
                  resolve: dict | None = None) -> None:
    """What the file has of someone, added to them. resolve: how the clashes about them were settled on the import
    page (gedcom_checks): the file's name, sex, birth, death, burial or cremation taken instead of what is here."""
    resolve = resolve or {}
    here = con.execute("SELECT * FROM person WHERE id = ?", (pid,)).fetchone()
    if matched and p["uid"] and p["uid"] != here["uid"]:
        con.execute("INSERT OR IGNORE INTO external_id(uid, person_id) VALUES (?, ?)", (p["uid"], pid))
    first = p["names"][0]
    if matched and resolve.get("name") == "theirs" and first["full"] and norm(first["full"]) != norm(here["name"]):
        old = here["name"]  # renamed as in the file; the name they had here is kept as another name
        new = first["full"]
        people.rename(con, pid, new, merge_same=False)
        con.execute("UPDATE person SET given_name = ?, surname = ?, names_checked = 1 WHERE id = ?",
                    (first["given"] or None, first["surname"], pid))
        events.add_name(con, pid, old, "aka")
        report["renamed"].append(f"{old} → {new}")
        here = con.execute("SELECT * FROM person WHERE id = ?", (pid,)).fetchone()
    elif matched and not here["names_checked"] and first["given"] and _better_parts(first, here):
        con.execute("UPDATE person SET given_name = ?, surname = ? WHERE id = ?", (first["given"], first["surname"], pid))
    have = {norm(here["name"]), norm(f"{here['given_name'] or ''} {here['surname'] or ''}")}  # Grandpa Joe, Joe Baker
    for n in p["names"] if matched else p["names"][1:]:
        if n["full"] and norm(n["full"]) not in have and not (
                n["type"] in ("", "aka", "nickname") and _adds_nothing(n["full"], here["name"])):
            kind = {"maiden": "birth", "": "aka"}.get(n["type"], n["type"])
            if con.execute("INSERT OR IGNORE INTO person_name(person_id, name, given_name, surname, type) "
                           "VALUES (?, ?, ?, ?, ?)", (pid, n["full"], n["given"], n["surname"], kind)).rowcount:
                report["names"] += 1
    if p["sex"] and here["sex"] and p["sex"] != here["sex"] and resolve.get("sex") == "theirs":
        con.execute("UPDATE person SET sex = ? WHERE id = ?", (p["sex"], pid))
        report["replaced"].append(f"{here['name']}: {p['sex']}, as in the file (was {here['sex']})")
    elif p["sex"] and here["sex"] and p["sex"] != here["sex"]:
        report["conflicts"].append(f"{here['name']}: the file says {p['sex']}, here {here['sex']} (kept)")
    elif p["sex"] and not here["sex"]:
        con.execute("UPDATE person SET sex = ? WHERE id = ?", (p["sex"], pid))
    chosen = {e["tag"] for e in p["events"] if resolve.get(f"event:{e['tag']}") == "theirs"}
    for e, eid in zip(p["events"], _merge_events(con, p["events"], report, here["name"], person_id=pid, chosen=chosen)):
        if eid and found:
            found.cite(f"e:{eid}", e.get("sources", ()))
    if p.get("biography") and not here["biography"]:
        con.execute("UPDATE person SET biography = ? WHERE id = ?", (p["biography"], pid))
        report["notes"] += 1
    elif p.get("biography") and norm(p["biography"]) != norm(here["biography"]):
        report["conflicts"].append(f"{here['name']}: the file has another life story, “{shorter(p['biography'], 200)}” "
                                   f"(the one here kept)")
    _add_note(con, pid, p["note"], report)
    for group in p["groups"]:
        try:
            people.add_to_group(con, pid, shorter(group, GROUP_MOST))
        except people.Problem as e:  # one odd group doesn't stop the whole tree
            report["skipped"].append(f"{here['name']}: the group “{shorter(group, 200)}”. {e}")
    if found:
        found.cite(f"p:{pid}", p.get("sources", ()))
        for m in p.get("media", ()):
            found.media_of(pid, m)
    events.sync_person(con, pid)


def _add_note(con, pid: int, note: str, report: dict) -> None:
    """A note of someone's in the file, with their notes here."""
    here = con.execute("SELECT notes, biography FROM person WHERE id = ?", (pid,)).fetchone()
    # the life story too: in 5.5.1 a LineageBox export has it as one more note
    if (notes := _with_note(here["notes"], note, here["biography"])) != here["notes"]:
        con.execute("UPDATE person SET notes = ? WHERE id = ?", (notes, pid))
        report["notes"] += 1


def _with_note(here: str | None, theirs: str | None, also: str | None = None) -> str | None:
    """What is written here, with the file's lines that aren't in it (nor in also) below: a note is never written over,
    and brought in again nothing is added twice. "@N1@" alone is what was kept, up to 1.16.2, of an event's note the
    file had elsewhere: the note itself takes its place."""
    here = "" if gedcom.is_pointer((here or "").strip()) else here or ""
    have = f" {norm(here)} | {norm(also or '')} "
    lines = [line.rstrip() for line in (theirs or "").split("\n")]
    new = [line for line in lines if norm(line) and f" {norm(line)} " not in have]
    if not new:
        return here or None
    if len(new) == sum(1 for line in lines if norm(line)):  # none of it is here: as it was written, blank lines too
        new = lines
    return "\n".join([here, *new] if here else new).strip("\n")


def _adds_nothing(name: str, to: str) -> bool:
    """A name that is only part of the one someone has here, so not worth keeping as another name: "Betty" for Betty
    Miller, "Ann M. Baker" for Ann Marie Baker, "Ann Baker" for Ann Baker (1950), as namesakes are told apart."""
    have = norm(to).split()
    return all(w in have or len(w) == 1 and any(h.startswith(w) for h in have) for w in norm(name).split())


def _better_parts(first: dict, here) -> bool:
    """Whether the file's first and last name are worth taking for someone whose name here was split by guesswork.
    The same name, as a family tree program split it ("Anna /Van Dyke/"), or a fuller one ("Lucas James /Miller/" for
    Lucas, written so in an export): yes. Only part of the name here ("Betty" for Betty Miller), or a name with no
    surname for someone who has one here: no, it would lose what is here (a sheet that names a wife by her first name
    alone cleared her surname)."""
    if norm(first["full"]) == norm(here["name"]):
        return True
    return not _adds_nothing(first["full"], here["name"]) and bool(first["surname"] or not here["surname"])


# a person has one of each of these, and a couple one of theirs (they may marry again): one of the same date is the
# same one, wherever it was. The others (homes, jobs, censuses) can be two of one date, or of none, in two places.
ONCE = {*events.ONE_EACH, "ADOP", "BAPM", "CHR", "BLES", "FCOM", "BARM", "BASM", "CONF", *COUPLE_TAGS} - {"EVEN"}


def _near(a: str | None, b: str | None) -> bool:
    """Whether two places are, or may be, one: the same, one of them not known, or said less fully ("Salem" for
    "Salem, Oregon, USA")."""
    a, b = norm(a or ""), norm(b or "")
    return a == b or not a or not b or a.startswith(b + " ") or b.startswith(a + " ")


def _same_event(e: dict, o) -> tuple | None:
    """How alike the file's event and another (here, or in the file) are, the least the most alike: (0) the same in
    everything, (1) but for the note, (2) with the place said more or less fully, (3) or known in one only, (4) one
    of a kind there is one of, in another place, (5) or of another date (and by how many years); None for two events."""
    one_each = e["tag"] in events.ONE_EACH
    if e["tag"] != o["tag"] or not one_each and (e["type"] or "") != (o["type"] or ""):
        return None
    if e["date"] == o["date"]:
        if norm(e["place"] or "") == norm(o["place"] or ""):
            return (0, 0) if norm(e["note"] or "") == norm(o["note"] or "") else (1, 0)
        if _near(e["place"], o["place"]):
            return (2, 0) if e["place"] and o["place"] else (3, 0)
        return (4, 0) if e["tag"] in ONCE else None
    if not one_each and e["tag"] not in ("MARR", "DIV"):
        return None
    sorts = e["sort"], o["sort"] if "sort" in o.keys() else o["sort_date"]
    return 5, abs(int(sorts[0][:4]) - int(sorts[1][:4])) if all(sorts) else 0


def pair_events(theirs: list[dict], ours: list) -> list[tuple[str, int] | None]:
    """Which event here (ours: rows of event, of one person or couple) each of the file's is: ("here", its place in
    ours), ("file", its place in theirs) for one the file has twice, or None for one to add. The surest pairs first,
    and each one here for one of the file's at most: with a home in Boston and one in Denver, both undated, the
    second isn't the first again, and brought in once more each finds its own. What the file says twice (another
    birth date) is the same one here too, whichever of the two it is that agrees with it."""
    out: list[tuple[str, int] | None] = [None] * len(theirs)
    alike = sorted((how, i, k) for i, e in enumerate(theirs) for k, o in enumerate(ours)
                   if (how := _same_event(e, o)) is not None)
    taken = set()
    for _, i, k in alike:
        if out[i] is None and k not in taken:
            out[i] = ("here", k)
            taken.add(k)
    paired = [j for j, pair in enumerate(out) if pair]
    for i, e in enumerate(theirs):
        if out[i] is not None:
            continue
        for j in (*paired, *range(i)):
            f, how = theirs[j], _same_event(e, theirs[j])
            if how is None:
                continue
            if (how[0] == 0 or how[0] == 1 and not (e["note"] and f["note"])  # written twice
                    or e["tag"] in events.ONE_EACH or e["tag"] in ONCE and how[0] < 5
                    or how[0] == 5 and not (e["date"] and f["date"]) and _near(e["place"], f["place"])):  # a wedding, less said
                out[i] = out[j] if j in paired else ("file", j)
                break
    return out


def _merge_events(con, theirs: list[dict], report: dict, who: str, person_id: int | None = None,
                  couple: tuple[int, int] | None = None, chosen: set[str] = frozenset()) -> list[int | None]:
    """The file's events of a person or a couple, brought in: for each, the event added, or the one here it is (filled
    in), or None when the two disagree (what is here stays, unless its tag is in chosen: the file's date and place
    were chosen on the import page)."""
    from lineagebox import gedcom_checks

    where = "person_id = ?" if person_id is not None else "couple_a = ? AND couple_b = ?"
    key = (person_id,) if person_id is not None else (min(couple), max(couple))
    ours = con.execute(f"SELECT * FROM event WHERE {where} ORDER BY sort_date IS NULL, sort_date, id", key).fetchall()
    out, ids = [], []  # ids: the event each is, disagreeing or not
    for e, pair in zip(theirs, pair_events(theirs, ours)):
        _place(con, e, report)
        if pair is None:
            a, b = (min(couple), max(couple)) if couple else (None, None)
            report["events"] += 1
            ids.append(con.execute("""INSERT INTO event(person_id, couple_a, couple_b, tag, type, date, sort_date, place,
                                                        note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                   (person_id, a, b, e["tag"], e["type"], e["date"], e["sort"], e["place"],
                                    e["note"])).lastrowid)
            out.append(ids[-1])
            continue
        ids.append(ours[pair[1]]["id"] if pair[0] == "here" else ids[pair[1]])
        # of two the file gives, the one the import page showed is the one chosen (gedcom_checks.clashes)
        taken = False
        if e["tag"] in chosen and pair[0] == "here":
            o = ours[pair[1]]
            taken = gedcom_checks.differ(e, (o["date"], o["place"], o["sort_date"]))
            chosen = chosen - {e["tag"]} if taken else chosen
        out.append(ids[-1] if _merge_event(con, e, ids[-1], report, who, taken) else None)
    return out


def couple_events(fam: dict) -> list[dict]:
    """A couple's events in the file, to bring in: not "they married" or "they divorced" and no more, which the
    couple's married and former already say."""
    return [e for e in fam["events"] if e["tag"] not in ("MARR", "DIV") or e["date"] or e["place"] or e["note"]
            or e.get("sources")]


def _merge_event(con, e: dict, eid: int, report: dict, who: str, theirs: bool) -> bool:
    """The file's event merged into the one it is here; whether the two agree now (else what is here stayed)."""
    here = con.execute("SELECT * FROM event WHERE id = ?", (eid,)).fetchone()
    label = (events.PERSON_EVENTS if here["person_id"] is not None else events.COUPLE_EVENTS).get(e["tag"], e["tag"])
    if e["date"] and here["date"] and e["date"] != here["date"]:
        if not theirs:
            said = (f". Its note in the file: “{shorter(e['note'], 200)}”"
                    if e["note"] and _with_note(here["note"], e["note"]) != here["note"] else "")
            report["conflicts"].append(f"{who}: {label.lower()} {events.show_date(e['date'])} in the file, "
                                       f"{events.show_date(here['date'])} here (kept){said}")
            return False
        con.execute("UPDATE event SET date = ?, sort_date = ?, place = coalesce(?, place) WHERE id = ?",
                    (e["date"], e["sort"], e["place"], eid))
        report["replaced"].append(f"{who}: {label.lower()} {events.show_date(e['date'])}, as in the file (was "
                                  f"{events.show_date(here['date'])})")
    elif e["place"] and here["place"] and norm(e["place"]) != norm(here["place"]):
        if theirs:
            con.execute("UPDATE event SET place = ? WHERE id = ?", (e["place"], eid))
            report["replaced"].append(f"{who}: {label.lower()} in {e['place']}, as in the file (was {here['place']})")
        elif not _near(e["place"], here["place"]):
            report["conflicts"].append(f"{who}: {label.lower()} in {e['place']} in the file, {here['place']} here "
                                       f"(kept)")
    if (e["date"] and not here["date"]) or (e["place"] and not here["place"]):  # already here: fill in what it lacks
        con.execute("UPDATE event SET date = coalesce(date, ?), sort_date = coalesce(sort_date, ?), "
                    "place = coalesce(place, ?) WHERE id = ?", (e["date"], e["sort"], e["place"], eid))
        report["events"] += 1
    if (note := _with_note(here["note"], e["note"])) != here["note"]:
        con.execute("UPDATE event SET note = ? WHERE id = ?", (note, eid))
        report["notes"] += 1
    return True


def _place(con, e: dict, report: dict) -> None:
    """An event's place with its coordinates in the file (PLAC.MAP): on the map from now on, unless it was placed
    there by hand or checked; a lookup's guess gives way."""
    if e.get("lat") is None or e.get("lon") is None or not (e.get("place") or "").strip():
        return
    report["places"] += con.execute(
        """INSERT INTO place(name, lat, lon, found_as, source, looked_up) VALUES (?, ?, ?, NULL, 'gedcom', ?)
           ON CONFLICT(name) DO UPDATE SET lat = excluded.lat, lon = excluded.lon, found_as = NULL, source = 'gedcom',
           looked_up = excluded.looked_up WHERE place.source = 'osm' AND place.confirmed_at IS NULL""",
        (e["place"].strip(), e["lat"], e["lon"], clock.now())).rowcount


def _merge_family(con, fam: dict, pid_of: dict, data: dict, report: dict, found: "_Sources | None" = None,
                  resolve: dict | None = None, fx: str = "") -> None:
    """A family's couple, their wedding and divorce, and their children's links to them. resolve: the clashes as the
    import page settled them (gedcom_checks), by GEDCOM id: the file's wedding date taken (on the first partner's,
    'fam:<id>:MARR'), and a parent the child already has another of here ('parent:<id>' on the child's) kept out
    ('keep'), put in place of that one here ('replace:<person id>'), or linked as adoptive or foster."""
    resolve = resolve or {}
    partners = [pid_of[x] for x in fam["partners"] if x in pid_of]
    kids = [x for x in fam["children"] if x in pid_of]
    names = lambda ids: " and ".join(con.execute("SELECT name FROM person WHERE id = ?", (i,)).fetchone()[0] for i in ids)
    if len(partners) == 2 and partners[0] != partners[1]:
        a, b = sorted(partners)
        tags = {e["tag"] for e in fam["events"]}
        row = con.execute("SELECT * FROM partner WHERE a = ? AND b = ?", (a, b)).fetchone()
        said = (fam.get("bond") or "").split()
        if row is None and (tags or "none" not in said):  # not only the parents of the same children
            married = bool(tags & {"MARR", "DIV", "ANUL", "DIVF"})
            bond = "married" if married else "dating" if "dating" in said else "partner"
            current = "current" in said or "former" not in said and not gedcom.parted(
                [(e["tag"], e["sort"]) for e in fam["events"]])
            uid = fam["uid"] if fam["uid"] and not con.execute("SELECT 1 FROM partner WHERE uid = ?",
                                                               (fam["uid"],)).fetchone() else None
            try:
                family.add_partner(con, a, b, current, bond, uid=uid)
            except family.Problem:
                family.add_partner(con, a, b, False, bond, uid=uid)
                report["conflicts"].append(f"{names((a, b))}: added as former partners, since one of them has "
                                           f"another current partner here")
            report["links"] += 1
        evts = couple_events(fam)
        chosen = {t for t in ("MARR", "DIV") if resolve.get(fam["partners"][0], {}).get(f"fam:{fx}:{t}") == "theirs"}
        for e, eid in zip(evts, _merge_events(con, evts, report, names((a, b)), couple=(a, b), chosen=chosen)):
            if eid and found:
                found.cite(f"e:{eid}", e.get("sources", ()))
    elif evts := [e for e in fam["events"] if e["date"] or e["place"] or e["note"] or e.get("sources")]:
        if len(partners) == 1:  # someone's wedding with nobody the file names: an other event of theirs
            pid, who = partners[0], names(partners)
            for e in evts:
                if e["type"] == FAMILY_NOTE:
                    _add_note(con, pid, e["note"], report)
            evts = [{**e, "tag": "EVEN", "type": e["type"] if e["tag"] == "EVEN" else ": ".join(
                x for x in (events.COUPLE_EVENTS[e["tag"]], e["type"]) if x)[:TYPE_MOST]}
                    for e in evts if e["type"] != FAMILY_NOTE]
            for e, eid in zip(evts, _merge_events(con, evts, report, who, person_id=pid)):
                if eid and found:
                    found.cite(f"e:{eid}", e.get("sources", ()))
        else:
            report["skipped"] += ["Of a family with no couple in the file: " + ", ".join(x for x in (
                events.COUPLE_EVENTS.get(e["tag"]) if e["tag"] != "EVEN" else e["type"], events.show_date(e["date"]),
                e["place"], shorter(e["note"] or "", 200)) if x) for e in evts]
    for x in kids:
        child = pid_of[x]
        pedi = next((how for f, how in data["people"][x]["famc"] if data["families"].get(f) is fam), "birth")
        for px in fam["partners"]:
            parent = pid_of.get(px)
            if parent is None or parent == child or con.execute(
                    "SELECT 1 FROM parent WHERE child_id = ? AND parent_id = ?", (child, parent)).fetchone():
                continue  # how a link entered here belongs (birth, adopted) stays as it is
            how, kind = resolve.get(x, {}).get(f"parent:{px}"), pedi if pedi in family.PEDI else "birth"
            if how == "keep":
                report["kept"].append(f"{names((child,))}: {names((parent,))} not linked as a parent, as chosen")
                continue
            if how and how.startswith("replace:") and how[8:].isdigit():  # in place of that parent here
                other = int(how[8:])
                if con.execute("DELETE FROM parent WHERE child_id = ? AND parent_id = ?", (child, other)).rowcount:
                    report["replaced"].append(f"{names((child,))}: {names((parent,))} as a parent in place of "
                                              f"{names((other,))}, as chosen")
            elif how in ("adopted", "foster"):
                kind = how
            try:
                family.add_parent(con, child, parent, pedi=kind)
                report["links"] += 1
            except family.Problem as e:
                report["skipped"].append(str(e))
    if not partners and len(kids) > 1:  # siblings whose parents aren't known
        for i, x in enumerate(kids):
            for y in kids[i + 1:]:
                a, b = pid_of[x], pid_of[y]
                try:
                    if a != b and family.add_sibling(con, a, b):
                        report["links"] += 1
                except family.Problem as e:
                    report["skipped"].append(str(e))


class _Library:
    """The library's photos by file name, to find the photo a family tree's media file is (see the module's
    docstring). The names are read once, the first time one is looked for."""

    def __init__(self, con):
        self.con, self.by_name = con, None

    def find(self, file: str) -> int | None:
        parts = [x.lower() for x in re.split(r"[\\/]", file.strip().split("?")[0]) if x]
        if not parts:
            return None
        name = parts[-1]
        stem = name.rsplit(".", 1)[0]
        if re.fullmatch(r"[0-9a-f]{64}", stem):  # a LineageBox export's media/<SHA-256>.jpg
            row = self.con.execute(f"SELECT i.id FROM image i WHERE i.sha256 = ? AND {VISIBLE}", (stem,)).fetchone()
            return row[0] if row else None
        if self.by_name is None:
            self.by_name = defaultdict(list)
            for path, image_id in self.con.execute(f"""SELECT f.path, f.image_id FROM file f
                                                       JOIN image i ON i.id = f.image_id
                                                       WHERE NOT f.missing AND {VISIBLE}"""):
                self.by_name[path.rsplit("/", 1)[-1].lower()].append((path.lower().split("/"), image_id))
        need = 2 if GENERIC_NAME.fullmatch(stem) else 1  # IMG_1234 alone could be anyone's: its folder too
        hits = {image_id for path, image_id in self.by_name.get(name, ())
                if len(parts) >= need and path[-need:] == parts[-need:]}
        return hits.pop() if len(hits) == 1 else None


class _Sources:
    """The file's sources and media as they are brought in: each SOUR record made a written source here (or found
    here) once, and cited wherever the file cites it."""

    def __init__(self, con, data: dict, library: _Library, report: dict):
        self.con, self.data, self.library, self.report = con, data, library, report
        self.made: dict[str, tuple[str, int] | None] = {}  # SOUR record -> ("source", id) or ("document", image id)
        self.taken: set[tuple[str, int] | None] = set()  # what they are here, for one of them each
        self.documents: dict[str, int] | None = None
        self.photos: set[int] = set()  # photos people were added to

    def _document(self, uid: str) -> int | None:
        if self.documents is None:  # a LineageBox export's documents, by the UID it gave them
            self.documents = {gedcom.document_uid(sha): image_id for image_id, sha in self.con.execute(
                "SELECT d.image_id, i.sha256 FROM document d JOIN image i ON i.id = d.image_id")}
        return self.documents.get(uid)

    def record(self, xref: str) -> tuple[str, int] | None:
        """What a SOUR record of the file is here: made, or found, the first time it is asked for."""
        if xref in self.made:
            return self.made[xref]
        src = self.data.get("sources", {}).get(xref)
        out = None
        if src:
            uid = src.get("uid")
            if uid and (row := self.con.execute("SELECT id FROM source WHERE uid = ?", (uid,)).fetchone()):
                out = ("source", row[0])
            elif uid and (image := self._document(uid)):
                out = ("document", image)
            for m in src.get("media", ()) if out is None else ():  # a photo of the record, in the library
                if (image := self.library.find(m["file"])) is not None:
                    if documents.get(self.con, image) is None:
                        kind = src["note"] if src.get("note") in documents.KINDS else "Other"
                        documents.save(self.con, image, kind, src["title"])
                    out = ("document", image)
                    self.report["photos_found"] += 1
                    break
            if out is None:
                sid = documents.find_source(self.con, src["title"], src.get("author") or "")
                if uid and ("source", sid) in self.taken:  # another record of the file's, by its UID: two papers may
                    sid = None  # both be called "Letter"
                if sid is None:
                    taken = uid and self.con.execute("SELECT 1 FROM source WHERE uid = ?", (uid,)).fetchone()
                    sid = documents.save_source(self.con, None, src["title"], src.get("author") or "",
                                                src.get("publication") or "", src.get("note") or "",
                                                uid=None if taken else uid)
                    self.report["sources"] += 1
                    for m in src.get("media", ()):
                        self.report["files_kept"] += self.con.execute(
                            "INSERT OR IGNORE INTO tree_media(source_id, file, form, title) VALUES (?, ?, ?, ?)",
                            (sid, m["file"], m["form"], m["title"])).rowcount
                out = ("source", sid)
        self.made[xref] = out
        self.taken.add(out)
        return out

    def cite(self, target: str, cites) -> None:
        """Cite the sources a person or event ('p:<id>', 'e:<id>') cites in the file."""
        for c in cites:
            if c.get("sour"):
                found = self.record(c["sour"])
            elif c.get("title"):  # written in place: one source per title
                sid = documents.find_source(self.con, c["title"]) or documents.save_source(
                    self.con, None, c["title"], note=c.get("note") or "")
                found = ("source", sid)
            else:
                continue
            if found is None:
                continue
            kind, ident = found
            before = self.con.total_changes
            if kind == "document":
                documents.cite(self.con, ident, target)
            else:
                documents.cite_source(self.con, ident, target, c.get("page") or "")
            self.report["citations"] += self.con.total_changes > before

    def media_of(self, pid: int, m: dict) -> None:
        """A file the tree links to someone: the photo in the library it is (they are added to it, or it cites them,
        for a record), or else kept as the tree's."""
        image = self.library.find(m["file"])
        if image is None:
            self.report["files_kept"] += self.con.execute(
                "INSERT OR IGNORE INTO tree_media(person_id, file, form, title) VALUES (?, ?, ?, ?)",
                (pid, m["file"], m["form"], m["title"])).rowcount
            return
        if (m.get("kind") or "") in DOCUMENT_MEDIA:
            if documents.get(self.con, image) is None:
                documents.save(self.con, image, "Other", m["title"] or "A record")
            documents.cite(self.con, image, f"p:{pid}")
            self.report["photos_found"] += 1
        elif not self.con.execute("""SELECT 1 FROM face WHERE image_id = :i AND person_id = :p
                                     UNION SELECT 1 FROM image_person WHERE image_id = :i AND person_id = :p""",
                                  {"i": image, "p": pid}).fetchone():
            self.con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, ?)",
                             (image, pid, clock.now()))
            self.photos.add(image)
            self.report["photos_found"] += 1
