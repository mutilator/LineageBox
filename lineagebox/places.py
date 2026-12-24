"""Places on the world map: where photos were taken (their GPS, else the place their folder names), and where family
events happened.

A place name (a folder's "Grand Canyon, Arizona", an event's "Portland, Oregon, USA") is found on the map by
OpenStreetMap's Nominatim, when places_lookup is on: that sends the names to nominatim.openstreetmap.org, so it is off
until switched on. Its usage policy (https://operations.osmfoundation.org/policies/nominatim/) is kept here:
- at most one lookup a second, and lookups that run on a schedule (the worker's) at most 4 a minute;
- a User-Agent that names the app, and the install's contact email when one is set (places_contact);
- every answer is kept, misses too, so each name is looked up once; a wrong one can be looked up again as something
  else, or taken off the map, on the map page;
- the server is a setting (places_url), so an install can move to another Nominatim without an update.

Photos with GPS are named after the nearest town without going online (towns.py, a list that comes with LineageBox).

While putting photos on the map by hand, the box above the map finds a town from that list, the spot of coordinates or
a map link typed or pasted in (spot_in), and, only when someone presses its button (places_search, on by default; the
policy has no searching as one types), an address on OpenStreetMap (find_address): what was typed and nothing else.

A photo or a folder can also be put on the map by hand, on the map page: a photo by anyone who can see it (tracked, so
it can be undone), a folder by an admin. Where a photo is, the first of:
1. its own place by hand (image_place): a phone's GPS can be wrong, and a person's word wins;
2. its GPS;
3. the nearest folder above it (or its own) that is placed by hand (folder_place) or whose name gives a place on the
   map; at one folder, by hand wins.
A place by hand is "confirmed GPS": it goes into the photo's XMP sidecar (sidecars.py) when those are on, and into the
file only when an admin asks (writeback.py). A place from a folder's name is a town's or landmark's center, so it stays
in the catalog.

A place by hand found by its name in the box (a town of the list, or a place or address OpenStreetMap found) keeps that
name ("Cooperstown, New York"; an address only its town), and is called by it: the list has no town of under 5,000
people, and named such a spot after the nearest bigger one, a town away. A spot within NAMED_KM of a place someone
named, and nearer to it than to any town of the list, is called by that name too (HandPlaces.label): photos of a trip
put on the map by a click, or by their GPS, next to the one put there by name.
"""
import bisect
import re
import sqlite3
import threading
import time
import urllib.parse
import zlib
from collections import defaultdict
from datetime import datetime

import httpx

from lineagebox import __version__, activity, errors, events, retry, settings, towns
from lineagebox.catalog import NOT_PAPER, ORIGIN, VISIBLE
from lineagebox.config import Config

AGENT = f"LineageBox/{__version__} (self-hosted family archive)"
PER_PASS = 20        # lookups per worker pass: about 5 minutes at WORKER_GAP
WORKER_GAP = 15      # seconds between the worker's lookups: 4 a minute, as the policy asks of scheduled work
ASKED_GAP = 1.1      # seconds between lookups someone asked for on the map page: under one a second
SAMPLES = 12         # photos shown for a place on the map
NAME_MOST = 120      # characters of the name a place by hand keeps
NAMED_KM = 2.0       # a spot this near a place someone named is called by its name, unless a town is nearer
_last = [0.0]        # when this process last asked, so lookups from different requests keep the gap too
_turn = threading.Lock()


class Problem(errors.Problem):
    """A change that cannot be made; the message is shown to the person who asked for it."""


def names_to_find(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in con.execute("""SELECT DISTINCT name FROM (
                                           SELECT trim(place) AS name FROM folder WHERE place IS NOT NULL AND NOT ignored
                                           UNION SELECT trim(place) FROM event WHERE place IS NOT NULL)
                                         WHERE name != '' AND name NOT IN (SELECT name FROM place) ORDER BY name""")]


def _ask(query: str, cfg: Config, http: httpx.Client | None, gap: float, limit: int,
         details: bool = False) -> list[dict]:
    """Nominatim's answer to one search, after waiting until `gap` seconds have passed since this process last asked.
    details: with each place's address in parts (its town, its state), to say what it is called."""
    params = {"q": query, "format": "jsonv2", "limit": limit}
    if details:
        params["addressdetails"] = 1
    if cfg.places_contact:
        params["email"] = cfg.places_contact
    with _turn:
        time.sleep(max(0.0, _last[0] + gap - time.monotonic()))
        _last[0] = time.monotonic()
    http = http or httpx.Client(timeout=20)
    r = http.get(cfg.places_url, params=params, headers={"User-Agent": AGENT, "Accept-Language": "en"})
    r.raise_for_status()
    found = r.json()
    if not isinstance(found, list):
        raise ValueError("not a list of places")
    return found


def look_up(query: str, cfg: Config, http: httpx.Client | None = None,
            gap: float = ASKED_GAP) -> tuple[float, float, str] | None:
    """(latitude, longitude, what OpenStreetMap calls it), or None if it knows no such place. Waits until `gap`
    seconds have passed since this process last asked."""
    found = _ask(query, cfg, http, gap, 1)
    if not found:
        return None
    return float(found[0]["lat"]), float(found[0]["lon"]), found[0].get("display_name", "")[:300]


REFUSED_WAIT = 24 * 3600  # after OpenStreetMap refuses (403, 429), unless it says how long in Retry-After
WAIT_KEY = "places_wait_until"  # settings: unix time before which no lookups are made
AWAY = 3  # names failing one after another before it is taken to be OpenStreetMap that fails, not the names


def find_new(con: sqlite3.Connection, cfg: Config, stop=None, limit: int = PER_PASS) -> int:
    """Look up place names not looked up yet, WORKER_GAP seconds apart. Returns how many were found on the map. When
    OpenStreetMap can't be reached or refuses, the rest wait for the next pass, and the Status page says why; after a
    refusal (the usage policy's rate limit, or a block) nothing is asked for a day. A name it gives an error or no
    answer for (a search that takes too long each time), or that can't be asked for at all (a note thousands of
    characters long), is tried again later (retry.py), and the names after it go on."""
    if _paused(con):
        return 0
    found = failed = 0
    waiting = {r[0] for r in con.execute("SELECT item_id FROM retry WHERE stage = 'places' AND next_at > ?",
                                         (int(time.time()),))}
    names = [n for n in names_to_find(con) if _number(n) not in waiting]
    if not names:  # nothing to ask: what failed is on the Status page by its own line, until it is tried again
        settings.set_problem(con, "places", None)
    http = httpx.Client(timeout=20)
    for name in names[:limit]:
        if stop is not None and stop():
            break
        try:
            hit = look_up(name, cfg, http, gap=WORKER_GAP)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError) as e:
            why, unasked = _why(con, e), isinstance(e, httpx.InvalidURL)
            failed += not unasked
            if not _nobody_answers(e):
                short = name if len(name) <= 60 else name[:60] + "…"
                retry.later(con, "places", _number(name), f"{why} (for “{short}”)")
                if unasked or failed < AWAY:
                    continue
            activity.note_problem(con, "places", f"{why}. Place names wait to be put on the map.")
            break
        failed = 0
        _store(con, name, hit, "osm")
        retry.done(con, "places", [_number(name)])
        con.commit()
        activity.note_problem(con, "places", None)
        found += hit is not None
    return found


def _number(name: str) -> int:
    """A place name's number in the retry table, whose items have one: names have no row of their own until found."""
    return zlib.crc32(name.encode())


def _nobody_answers(e: Exception) -> bool:
    """Whether a lookup failed whatever was asked: OpenStreetMap can't be reached, or refuses this install."""
    return (isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))
            or isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403, 429))


def _paused(con: sqlite3.Connection) -> bool:
    return time.time() < (settings.get(con, WAIT_KEY) or 0)


def _why(con: sqlite3.Connection, e: Exception) -> str:
    """What went wrong asking OpenStreetMap, in words. After a refusal (the usage policy's rate limit, or a block) no
    lookups are made for as long as it says, else a day: the worker's and those asked for on the map alike."""
    if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (403, 429):
        after = e.response.headers.get("retry-after", "")
        wait = int(after) if after.isdecimal() else REFUSED_WAIT
        settings.put(con, WAIT_KEY, time.time() + wait)
        return (f"OpenStreetMap refused the lookups ({e.response.status_code}), so none are made for "
                f"{'a day' if wait == REFUSED_WAIT else f'{wait // 60} minutes'}")
    if isinstance(e, httpx.HTTPStatusError):
        return f"OpenStreetMap answered {e.response.status_code}"
    if isinstance(e, httpx.HTTPError):
        return f"OpenStreetMap could not be reached ({type(e).__name__})"
    if isinstance(e, httpx.InvalidURL):
        return "The name is too long to ask OpenStreetMap for"
    return "OpenStreetMap's answer could not be read"


# Coordinates as people type them: 44.2619, -88.4154 / 44.2619 N 88.4154 W / 44°15'43"N 88°24'55"W
_ONE = (r"([-+\u2212]?)\s*(\d{1,3}(?:\.\d+)?)\s*(°|º|deg\b)?\s*"
        r"(?:(\d{1,2}(?:\.\d+)?)\s*['\u2032\u2019]\s*)?(?:(\d{1,2}(?:\.\d+)?)\s*(?:\"|\u2033|\u201d|'')\s*)?([NSEW])?")
_COORDINATES = re.compile(rf"\s*{_ONE}\s*(?:[,;/]\s*|\s+){_ONE}\s*", re.I)
_NUMBER = r"(-?\d{1,3}(?:\.\d+)?)"
_MAP_LINKS = (  # the spot in a map's link (spot_in undoes its %2C and +), the place's own pin before the view's middle
    re.compile(rf"!3d{_NUMBER}!4d{_NUMBER}"),                                       # Google Maps: the place's pin
    re.compile(rf"/maps/(?:search|place)/{_NUMBER}, ?{_NUMBER}(?=[/?&]|$)", re.I),  # Google Maps: coordinates looked up
    re.compile(rf"[?&]coordinate={_NUMBER}, ?{_NUMBER}", re.I),                     # Apple Maps: the place's pin
    re.compile(rf"[?&](?:q|query|ll|sll|center|daddr|destination)={_NUMBER}, ?{_NUMBER}", re.I),
    re.compile(rf"[?&]mlat={_NUMBER}&mlon={_NUMBER}"),                              # OpenStreetMap's marker
    re.compile(rf"[?&]cp={_NUMBER}~{_NUMBER}"),                                     # Bing Maps
    re.compile(rf"@{_NUMBER},{_NUMBER}"),                                           # Google Maps: the view's middle
    re.compile(rf"#map=\d+(?:\.\d+)?/{_NUMBER}/{_NUMBER}"))                          # OpenStreetMap's view


def spot_in(text: str) -> tuple[float, float] | None:
    """The spot of coordinates typed in, or of a map's link pasted in (Google Maps, OpenStreetMap, Apple Maps, Bing),
    as (latitude, longitude): None when the text is neither. Worked out here: nothing is asked online."""
    # one blank at most between the parts: _COORDINATES tries every way to share out a run of them, and a hundred
    # blanks after a number kept the whole site waiting
    text = " ".join(text.split())
    if re.search(r"https?://|maps\.|openstreetmap\.|google\.", text, re.I):
        link = urllib.parse.unquote_plus(text)
        for spot in _MAP_LINKS:
            if m := spot.search(link):
                lat, lon = float(m[1]), float(m[2])
                return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None
        return None
    m = _COORDINATES.fullmatch(text)
    if m is None:
        return None
    sides = []
    for sign, degrees, mark, minutes, seconds, side in (m.groups()[:6], m.groups()[6:]):
        # a number alone ("12 34") is more likely the start of an address: a coordinate shows it is one
        if "." not in degrees and not (mark or minutes or side):
            return None
        if float(minutes or 0) >= 60 or float(seconds or 0) >= 60:
            return None
        value = float(degrees) + float(minutes or 0) / 60 + float(seconds or 0) / 3600
        side = (side or "").upper()
        sides.append((-value if sign in ("-", "\u2212") or side in ("S", "W") else value, side))
    (a, side_a), (b, side_b) = sides
    if side_a and side_b and (side_a in "NS") == (side_b in "NS"):  # two latitudes, or two longitudes
        return None
    if side_a in ("E", "W") or side_b in ("N", "S"):  # the longitude first
        a, b = b, a
    if not (-90 <= a <= 90 and -180 <= b <= 180):
        return None
    return round(a, 6), round(b, 6)


ADDRESS_MOST = 300    # characters of an address sent to OpenStreetMap
ADDRESS_PLACES = 5    # places it offers for one address
ADDRESSES_KEPT = 200  # answers kept in memory, so the same address is asked once (the policy asks to keep answers)
HOUSE = re.compile(r"^[a-z]?\d+[a-z]?(?:[-/]\d+[a-z]?)?\s+(?=\D)", re.I)  # "123 ", "N1234 ", "12-14 ", "7b "
_addresses: dict[str, dict] = {}


def find_address(con: sqlite3.Connection, cfg: Config, text: str, http: httpx.Client | None = None) -> dict:
    """Places OpenStreetMap finds for an address, or a village too small for the town list, typed while putting photos
    on the map by hand: {"places": [{"name", "called", "lat", "lon", "box"}...], "street": True when it knew the street
    but not the house number, so the pin is on the street}; called is what photos put there are called (_called).
    Only when someone presses the button, never as they type (the usage policy forbids that), under the same gap as
    other lookups asked for; misses are kept too."""
    if not cfg.places_search:
        raise Problem("Looking up addresses is turned off in Settings → Map. Type the coordinates, or click the map.")
    text = " ".join(text.split())[:ADDRESS_MOST]
    if len(text) < 2:
        raise Problem("Type an address or a place first.")
    key = text.casefold()
    if key in _addresses:
        return _addresses[key]
    if _paused(con):
        raise Problem("OpenStreetMap asked for a pause in lookups. Meanwhile, type the coordinates or click the map.")
    http = http or httpx.Client(timeout=20)
    try:
        found, street = _places(text, cfg, http), False
        if not found and (bare := HOUSE.sub("", text, count=1)) != text:
            # OpenStreetMap hasn't every house number, but nearly every street
            found, street = _places(bare, cfg, http), True
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        why = _why(con, e)
        raise Problem(f"{why}. Type the coordinates, or click the map, instead.") from None
    answer = {"places": found, "street": street and bool(found)}
    while len(_addresses) >= ADDRESSES_KEPT:
        _addresses.pop(next(iter(_addresses)))
    _addresses[key] = answer
    return answer


def _places(text: str, cfg: Config, http: httpx.Client) -> list[dict]:
    out, names = [], set()
    for f in _ask(text, cfg, http, ASKED_GAP, ADDRESS_PLACES, details=True):
        lat, lon = float(f["lat"]), float(f["lon"])
        name = str(f.get("display_name") or f"{lat:.5f}, {lon:.5f}")[:200]
        if name in names or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        names.add(name)
        try:  # south, north, west, east: what the map shows of it, a house close up and a town whole
            south, north, west, east = (float(x) for x in f.get("boundingbox") or ())
            box = [south, west, north, east]
        except (TypeError, ValueError):
            box = None
        out.append({"name": name, "called": _called(f), "lat": lat, "lon": lon, "box": box})
    return out


SETTLEMENTS = ("city", "town", "village", "hamlet", "municipality")  # the parts of an address that name its town
SETTLED = {*SETTLEMENTS, "suburb", "borough", "quarter", "neighbourhood", "locality", "island", "county", "state",
           "province", "region", "country"}  # a place OpenStreetMap found that is itself a town or an area
ADDRESSED = {"place", "building", "road", "highway", "house", "postcode"}  # an address: a house, a street


def _called(found: dict) -> str:
    """What photos put at a place OpenStreetMap found are called, as under a photo: a town or an area by its own name
    and its state ("Cooperstown, New York"), an address by its town alone (no street or house: it says where, not
    whose), and anything else with a name of its own (a park, a lake, "Dollywood") by that name and its town, or its
    state. '' when it can't be said, and the nearest town of the list names the spot."""
    parts = found.get("address") if isinstance(found.get("address"), dict) else {}
    parts = {k: " ".join(str(v).split()) for k, v in parts.items() if isinstance(v, str) and v.strip()}
    town = next((parts[k] for k in SETTLEMENTS if k in parts), "")
    own = " ".join(str(found.get("name") or "").split())
    kind = found.get("addresstype") or found.get("type")
    region = parts.get("state") or parts.get("province") or parts.get("region") or parts.get("country", "")
    if own and not parts:  # an answer without its address in parts: its name alone
        words = (own,)
    elif not own or kind in ADDRESSED or "house_number" in parts:
        words = (town or parts.get("county", ""), region)
    elif own == town or kind in SETTLED:  # a state is in its country
        words = (own, region if region != own else parts.get("country", ""))
    else:
        words = (own, town or region)
    return ", ".join(dict.fromkeys(w for w in words if w))[:NAME_MOST] if words[0] else ""


def fix(con: sqlite3.Connection, cfg: Config, name: str, query: str = "") -> bool:
    """A place in the wrong spot: look it up again as `query` ("Grand Canyon Village, Arizona"), or with no query take
    it off the map. True if it is on the map afterwards. A lookup keeps to the settings and to a pause OpenStreetMap
    asked for, as every other."""
    if not con.execute("SELECT 1 FROM place WHERE name = ?", (name,)).fetchone():
        raise Problem("No such place.")
    hit = None
    if query.strip():
        if not (cfg.places_lookup or cfg.places_search):
            raise Problem("Looking places up is turned off in Settings → Map. Its folder can be put on the map by "
                          "hand, from the folder's page.")
        if _paused(con):
            raise Problem("OpenStreetMap asked for a pause in lookups. Try again later, or put its folder on the map by "
                          "hand, from the folder's page.")
        try:
            hit = look_up(query.strip(), cfg)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            raise Problem(f"{_why(con, e)}.") from None
        if hit is None:
            raise Problem(f"OpenStreetMap doesn't know {query.strip()!r}.")
    _store(con, name, hit, "user")
    return hit is not None


def confirm(con: sqlite3.Connection, name: str, right: bool = True) -> None:
    """A place is where the map shows it (or, right=False, that is taken back): it shows as confirmed."""
    if not con.execute("SELECT 1 FROM place WHERE name = ? AND lat IS NOT NULL", (name,)).fetchone():
        raise Problem("That place is not on the map.")
    con.execute("UPDATE place SET confirmed_at = ? WHERE name = ?",
                (datetime.now().isoformat(timespec="seconds") if right else None, name))


def _store(con, name: str, hit, source: str) -> None:
    """Where a place name is; stored again, it moves, so it is no longer confirmed."""
    lat, lon, found_as = hit if hit else (None, None, None)
    con.execute("""INSERT INTO place(name, lat, lon, found_as, source, looked_up) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET lat = excluded.lat, lon = excluded.lon, found_as = excluded.found_as,
                   source = excluded.source, looked_up = excluded.looked_up, confirmed_at = NULL""",
                (name, lat, lon, found_as, source, datetime.now().isoformat(timespec="seconds")))


def map_data(con: sqlite3.Connection, year: int | None = None, *, first: int | None = None,
             last: int | None = None) -> dict:
    """What the map shows for one year, for the years from `first` to `last` (either may be open), or for every year:
    photo places with how many photos and a few of them, family events with places, the photos per year (with a
    camera or folder date, or only a file time; always every year, for the bars), and how many photos of those years
    have no place."""
    if year is not None:
        first = last = year
    one_each = "(i.dup_group_id IS NULL OR i.dup_group_id = i.id)"
    years = defaultdict(lambda: {"dated": 0, "undated": 0})
    for y, dated, n in con.execute(f"""SELECT substr(i.taken_at, 1, 4), i.taken_at_source != 'mtime', count(*)
                                       FROM image i WHERE {VISIBLE} AND {NOT_PAPER} AND {one_each} AND i.taken_at IS NOT NULL
                                       GROUP BY 1, 2"""):
        years[int(y)]["dated" if dated else "undated"] += n
    in_year, in_event_year, args = "", "", []
    for bound, side in ((first, ">="), (last, "<=")):
        if bound is not None:
            in_year += f" AND substr(i.taken_at, 1, 4) {side} ?"
            in_event_year += f" AND substr(e.sort_date, 1, 4) {side} ?"
            args.append(f"{bound:04d}")

    places: dict[tuple, dict] = {}

    # key[0] is how the place is known: "placed" by hand (a photo's or a folder's), "gps", or from a folder's name,
    # "confirmed" by someone or "folder" (not yet)
    def add(key, name, lat, lon, image, folder=None):
        p = places.setdefault(key, {"name": name, "lat": lat, "lon": lon, "count": 0, "photos": [], "folder": folder,
                                    "kind": key[0]})
        p["count"] += 1
        if len(p["photos"]) < SAMPLES:
            p["photos"].append({"id": image["id"], "sha": image["sha256"]})

    names: dict[tuple, str] = {}

    hand = HandPlaces(con)

    def town(lat, lon, otherwise):
        if (lat, lon) not in names:
            names[(lat, lon)] = hand.label(lat, lon) or otherwise
        return names[(lat, lon)]
    coords = {r["name"]: (r["lat"], r["lon"]) for r in con.execute("SELECT * FROM place WHERE lat IS NOT NULL")}
    confirmed = {r[0] for r in con.execute("SELECT name FROM place WHERE lat IS NOT NULL AND confirmed_at IS NOT NULL")}
    # a group of near-duplicates counts once, as the photo that stands for it (one_each): it is where someone put
    # another of them, or where another's GPS says, when it has no such place of its own. The circle then shows the
    # one that has it. Read on the viewer's connection, so only from copies they see.
    others = {"hand": {}, "gps": {}}
    for r in con.execute(f"""SELECT i.id, i.sha256, i.gps_lat, i.gps_lon, i.dup_group_id FROM image i
                             WHERE i.dup_group_id != i.id AND {VISIBLE} AND {NOT_PAPER}
                             AND (i.gps_lat IS NOT NULL OR i.id IN (SELECT image_id FROM image_place)) ORDER BY i.id"""):
        others["hand" if r["id"] in hand.photos else "gps"].setdefault(r["dup_group_id"], r)
    unplaced = 0
    for r in con.execute(f"""SELECT i.id, i.sha256, i.gps_lat, i.gps_lon, min(f.folder_id) AS folder_id,
                                    min({ORIGIN}) AS origin FROM image i
                             JOIN file f ON f.image_id = i.id AND NOT f.missing
                             WHERE {VISIBLE} AND {NOT_PAPER} AND {one_each} {in_year} GROUP BY i.id ORDER BY i.taken_at DESC""", args):
        if (one := r if r["id"] in hand.photos else others["hand"].get(r["id"])) is not None:
            own = hand.photos[one["id"]]
            lat, lon = round(own[0], 4), round(own[1], 4)  # each spot someone picked: about 10 m
            add(("placed", lat, lon), hand.called.get(one["id"]) or town(round(own[0], 2), round(own[1], 2),
                                                                        "Placed by hand"), lat, lon, one)
            continue
        if (one := r if r["gps_lat"] is not None else others["gps"].get(r["id"])) is not None:
            lat, lon = round(one["gps_lat"], 2), round(one["gps_lon"], 2)  # about a kilometer
            add(("gps", lat, lon), town(lat, lon, "Taken here (GPS)"), lat, lon, one)
            continue
        hit = hand.nearest(r["origin"], r["folder_id"], coords)
        if hit is None:
            unplaced += 1
            continue
        fid, name, spot = hit
        if spot is not None:  # a folder placed by hand
            add(("placed", "folder", fid), hand.folder_called.get(fid) or hand.folder_name(fid), *spot, r, folder=fid)
        else:
            add(("confirmed" if name in confirmed else "folder", name), name, *coords[name], r, folder=fid)

    family_events = []
    for e in con.execute(f"""SELECT e.*, coalesce(p.name, a.name || ' and ' || b.name) AS who FROM event e
                             LEFT JOIN person p ON p.id = e.person_id LEFT JOIN person a ON a.id = e.couple_a
                             LEFT JOIN person b ON b.id = e.couple_b
                             WHERE e.place IS NOT NULL {in_event_year}""", args):
        if (name := e["place"].strip()) in coords:
            kinds = events.PERSON_EVENTS if e["person_id"] is not None else events.COUPLE_EVENTS
            family_events.append({"place": name, "lat": coords[name][0], "lon": coords[name][1], "who": e["who"],
                                  "label": (e["type"] if e["tag"] == "EVEN" and e["type"] else
                                            kinds.get(e["tag"], e["tag"])).lower(),
                                  "date": events.show_date(e["date"]), "person": e["person_id"] or e["couple_a"]})
    return {"years": [{"year": y, **years[y]} for y in sorted(years)], "places": list(places.values()),
            "events": family_events, "unplaced": unplaced,
            "to_find": len(names_to_find(con)), "not_found": con.execute(
                "SELECT count(*) FROM place WHERE lat IS NULL AND source = 'osm'").fetchone()[0]}


# ---- placed by hand -----------------------------------------------------------------------------------------------

class HandPlaces:
    """Photos and folders placed on the map by hand, read once for many photos (the map, the sidecars, the export).
    On a member's connection, only theirs to see."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con
        self.photos, self.called = {}, {}  # where, and what it is called when it was found by name
        for r in con.execute("SELECT image_id, lat, lon, name FROM image_place"):
            self.photos[r[0]] = (r[1], r[2])
            if r[3]:
                self.called[r[0]] = r[3]
        self.folders, self.folder_called = {}, {}
        for r in con.execute("SELECT folder_id, lat, lon, name FROM folder_place"):
            self.folders[r[0]] = (r[1], r[2])
            if r[3]:
                self.folder_called[r[0]] = r[3]
        self._tree = None
        self._named = None
        self._near: dict[tuple[int, bool], tuple | None] = {}
        self._labels: dict[tuple, str | None] = {}
        # each place someone named, once: a trip's photos are mostly put at a few. From south to north, so that label
        # looks at the few near a spot, not at every place ever named
        self._spots = sorted(dict.fromkeys(
            [(round(lat, 4), round(lon, 4), name) for i, name in self.called.items() for lat, lon in [self.photos[i]]]
            + [(round(lat, 4), round(lon, 4), name) for f, name in self.folder_called.items()
               for lat, lon in [self.folders[f]]]), key=lambda s: s[0])
        self._spot_lats = [s[0] for s in self._spots]

    def label(self, lat: float, lon: float, short: bool = False) -> str | None:
        """Where a spot is, in words: the name of the nearest place someone put on the map by name, within NAMED_KM and
        nearer than the nearest town of the list, else as the list says (towns.label: "near Springfield, Illinois,
        United States"; short leaves out the country)."""
        key = (round(lat, 4), round(lon, 4), short)
        if key not in self._labels:
            named, km = None, NAMED_KM
            near = NAMED_KM / 111  # degrees of latitude: over 111 km each, everywhere
            for there_lat, there_lon, name in self._spots[bisect.bisect_left(self._spot_lats, lat - near):
                                                          bisect.bisect_right(self._spot_lats, lat + near)]:
                if (far := towns.km_between(lat, lon, there_lat, there_lon)) <= km:
                    named, km = name, far
            town = towns.nearest(lat, lon) if named else None
            self._labels[key] = named if named and (town is None or km <= town[1]) else towns.label(lat, lon, short)
        return self._labels[key]

    @property
    def tree(self) -> dict:
        if self._tree is None:
            self._tree = {r[0]: (r[1], (r[2] or "").strip(), r[3]) for r in
                          self.con.execute("SELECT id, parent_id, place, name FROM folder")}
        return self._tree

    @property
    def named(self) -> dict:
        """Place names found on the map, as a folder's name gives one: (lat, lon) by name."""
        if self._named is None:
            self._named = {r[0]: (r[1], r[2]) for r in
                           self.con.execute("SELECT name, lat, lon FROM place WHERE lat IS NOT NULL")}
        return self._named

    def folder_name(self, folder_id: int) -> str:
        return (self.tree.get(folder_id) or (None, "", ""))[2] or "Placed by hand"

    def folder(self, folder_id: int | None, coords: dict | None = None):
        """The nearest folder, up from this one, placed by hand or (given the coordinates of place names) named for a
        place on the map: (folder id, the place's name, (lat, lon) when by hand), or None."""
        key = (folder_id, coords is not None)
        if key in self._near:
            return self._near[key]
        path, fid, found = [], folder_id, None
        while fid is not None and fid not in path:  # up the tree; a cycle would be a damaged catalog
            path.append(fid)
            if (fid, coords is not None) in self._near:
                found = self._near[(fid, coords is not None)]
                break
            if fid in self.folders:
                found = (fid, None, self.folders[fid])
                break
            parent, name, _ = self.tree.get(fid, (None, "", ""))
            if coords is not None and name and name in coords:
                found = (fid, name, None)
                break
            fid = parent
        for f in path:
            self._near[(f, coords is not None)] = found
        return found

    def nearest(self, origin: int | None, folder_id: int | None, coords: dict | None = None):
        """folder(), for a photo's file: from the folder it came from (catalog.ORIGIN), and then, for one a
        reorganization moved into a year and month folder (reorganize.py), from where it is now, should someone have
        placed that folder by hand since."""
        hit = self.folder(origin, coords)
        if hit is None and folder_id != origin:
            hit = self.folder(folder_id, coords)
        return hit

    def of(self, image_id: int, folder_id: int | None = None) -> tuple[float, float, str] | None:
        """Where a photo was taken by someone's word: (lat, lon, "photo" or "folder"), or None. folder_id: its first
        file's folder, if known."""
        if image_id in self.photos:
            return (*self.photos[image_id], "photo")
        if not self.folders:
            return None
        origin = folder_id
        if folder_id is None:
            row = self.con.execute(f"""SELECT min(folder_id), min({ORIGIN}) FROM file f
                                       WHERE image_id = ? AND NOT missing""", (image_id,)).fetchone()
            folder_id, origin = row if row else (None, None)
        # the nearest folder with a place, as on the map: one named for a place, below one placed by hand, wins, and
        # its place (a town's center) stays in the catalog
        hit = self.nearest(origin, folder_id, self.named)
        return (*hit[2], "folder") if hit and hit[2] else None


def check_spot(lat, lon) -> tuple[float, float]:
    """A spot on the map, to the 10 cm any click means; Problem when it isn't one."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        raise Problem("A place is a latitude and a longitude.") from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Problem("That isn't a place on the map.")
    return round(lat, 6), round(lon, 6)  # about 10 cm: more than any map click means


def place_name(name) -> str:
    """The name a place by hand keeps, as given: one line, NAME_MOST characters at most; '' for none."""
    return " ".join(str(name or "").split())[:NAME_MOST]


def place_photo(con: sqlite3.Connection, image_id: int, lat, lon, account_id: int | None = None,
                name: str = "") -> None:
    """Put a photo on the map by hand (or move it there), called `name` when it was found by one: '' for a spot
    clicked on the map, which its nearest town names. Doesn't commit."""
    lat, lon = check_spot(lat, lon)
    con.execute("""INSERT INTO image_place(image_id, lat, lon, account_id, at, name) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(image_id) DO UPDATE SET lat = excluded.lat, lon = excluded.lon,
                   account_id = excluded.account_id, at = excluded.at, name = excluded.name""",
                (image_id, lat, lon, account_id, datetime.now().isoformat(timespec="seconds"), place_name(name)))


def place_folder(con: sqlite3.Connection, folder_id: int, lat, lon, account_id: int | None = None,
                 name: str = "") -> None:
    """Put a folder on the map by hand: its photos, and those of the folders in it, without a place of their own.
    `name` as for place_photo."""
    lat, lon = check_spot(lat, lon)
    con.execute("""INSERT INTO folder_place(folder_id, lat, lon, account_id, at, name) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(folder_id) DO UPDATE SET lat = excluded.lat, lon = excluded.lon,
                   account_id = excluded.account_id, at = excluded.at, name = excluded.name""",
                (folder_id, lat, lon, account_id, datetime.now().isoformat(timespec="seconds"), place_name(name)))


def unplace_photo(con: sqlite3.Connection, image_id: int) -> None:
    con.execute("DELETE FROM image_place WHERE image_id = ?", (image_id,))


def unplace_folder(con: sqlite3.Connection, folder_id: int) -> None:
    con.execute("DELETE FROM folder_place WHERE folder_id = ?", (folder_id,))


def photo_place(con: sqlite3.Connection, image_id: int, image) -> dict | None:
    """Where the photo page says a photo was taken: {lat, lon, how, label, folder, called}. how: "photo" (placed by
    hand), "gps", "folder" (its folder placed by hand) or "name" (a place its folder's name gives, found on the map);
    called: the name a place by hand was found by, else None."""
    hand = HandPlaces(con)
    folder_id, origin = con.execute(f"""SELECT min(folder_id), min({ORIGIN}) FROM file f
                                        WHERE image_id = ? AND NOT missing""", (image_id,)).fetchone()
    spot, how, folder, name = None, None, None, None
    if image_id in hand.photos:
        spot, how, name = hand.photos[image_id], "photo", hand.called.get(image_id)
    elif image["gps_lat"] is not None and image["gps_lon"] is not None:
        spot, how = (image["gps_lat"], image["gps_lon"]), "gps"
    else:
        coords = {r[0]: (r[1], r[2]) for r in con.execute("SELECT name, lat, lon FROM place WHERE lat IS NOT NULL")}
        hit = hand.nearest(origin, folder_id, coords)
        if hit is None:
            return None
        folder, name, by_hand = hit
        spot, how = (by_hand, "folder") if by_hand else (coords[name], "name")
        if by_hand:
            name = hand.folder_called.get(folder)
    label = name or hand.label(*spot)
    return {"lat": spot[0], "lon": spot[1], "how": how, "label": label, "folder": folder,
            "called": name if how in ("photo", "folder") else None}
