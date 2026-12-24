"""A journey: an album read as a trip, stop by stop, to draw on the map.

An album already holds photos in the order its maker wants them (albums.py), and that is just what a trip is: the
photos of the first place, then those of the next, and so on. Walking an album in its own order and putting
consecutive photos taken near one another together gives the stops -- home, the mountains, the park, the monument,
the shopping trip, home again -- and the line from each to the next is the way the family traveled. Coming back at
the end to the place they set out from is a stop of its own, as it was a day of its own: only photos next to each
other in the album join up.

Where each photo was taken is worked out exactly as the map does it (places.py): a place put on it by hand wins, then
the camera's GPS, then the nearest folder put on the map by hand or named for a place that was found. A photo with no
place at all is counted and left out of the line, so the page can say how many there are and where to put them.

How near counts as the same place is the family's to pick (NEARNESS): 5 km keeps neighboring towns apart, 100 km
makes a day's drive one stop. Unless they pick, it is NEAR_KM, or the nearer one that makes a journey of an album all
taken within NEAR_KM: a week in the mountains, staying in one town and spending days in the next (`of_photos`). Nothing
else is kept in the catalog -- a journey is read from the album every time it is shown -- so putting the photos in
another order, or on the map, changes it at once, with nothing to keep up to date.

A stop is called by the name of the place its photos were put at by name (places.py: "Cooperstown, New York", a
village too small for the town list), else as the map calls where it is (HandPlaces.label).

But a trip mostly starts and ends at home, and nobody takes photos of the morning they left: the album's maker can say
where it started and where it ended (the album's start_* and end_* columns, albums.set_end), with no photos there.
That place is the first (or last) stop, at the very spot and by the name it was given ("Home"); photos taken near it
at that end of the album join it, as near photos join any stop. Home was one place in some years and another in
others, so each album keeps its own, and `used` offers the places the maker's other journeys started or ended at,
those of the nearest years first.
"""
import json
import sqlite3
from datetime import date

from lineagebox import albums, places, towns
from lineagebox.catalog import ORIGIN, VISIBLE

NEAR_KM = 25.0                  # photos this close to the first of a stop belong to that stop
NEARNESS = (5.0, 25.0, 100.0)   # what the page offers instead
SAMPLES = 8                     # photos of a stop the map shows in its bubble
LEAST = 2                       # stops before an album draws a journey at all
SIDES = ("start", "end")        # the ends of a journey its maker may put on the map
USED = 8                        # places other journeys started or ended at, offered for this one's


def nearness(km) -> float | None:
    """The distance a page asked for, if it is one of those offered; else None, the usual one (`of_photos`)."""
    try:
        asked = float(km)
    except (TypeError, ValueError):
        return None
    return asked if asked in NEARNESS else None


def where(con: sqlite3.Connection, image_ids, hand: places.HandPlaces | None = None) -> dict[int, dict]:
    """Where each of these photos was taken, as the map works it out: {image id: {lat, lon, how, name, called}}. `how`
    is "photo" (put on the map by hand), "gps", "folder" (a folder put there by hand) or "name" (a place a folder's
    name gives); `called` is the name of a place by hand found by its name, else None. Photos with no place at all are
    left out. On a member's connection, only what they may see."""
    ids = list(dict.fromkeys(image_ids))
    if not ids:
        return {}
    hand = hand or places.HandPlaces(con)
    coords = {r[0]: (r[1], r[2]) for r in con.execute("SELECT name, lat, lon FROM place WHERE lat IS NOT NULL")}
    found: dict[int, dict] = {}
    for r in con.execute(f"""SELECT i.id, i.gps_lat, i.gps_lon, min(f.folder_id) AS folder_id, min({ORIGIN}) AS origin
                             FROM image i JOIN file f ON f.image_id = i.id AND NOT f.missing
                             WHERE i.id IN (SELECT value FROM json_each(?)) AND {VISIBLE} GROUP BY i.id""",
                         (json.dumps(ids),)):
        if (own := hand.photos.get(r["id"])) is not None:
            found[r["id"]] = {"lat": own[0], "lon": own[1], "how": "photo", "name": None,
                              "called": hand.called.get(r["id"])}
        elif r["gps_lat"] is not None and r["gps_lon"] is not None:
            found[r["id"]] = {"lat": r["gps_lat"], "lon": r["gps_lon"], "how": "gps", "name": None, "called": None}
        elif (hit := hand.nearest(r["origin"], r["folder_id"], coords)) is not None:
            folder_id, name, by_hand = hit
            if by_hand is not None:
                found[r["id"]] = {"lat": by_hand[0], "lon": by_hand[1], "how": "folder",
                                  "name": hand.folder_name(folder_id), "called": hand.folder_called.get(folder_id)}
            else:
                found[r["id"]] = {"lat": coords[name][0], "lon": coords[name][1], "how": "name", "name": name,
                                  "called": None}
    return found


def place_words(con: sqlite3.Connection, image_ids) -> dict[int, dict]:
    """Where each of these photos was taken, in words, for the labels under an album's photos: {image id: {"place":
    "Springfield, Illinois", "full": with its country, "how": as where() says}}. A place put on the map by name, or
    a folder's name gives, is called by that name; anywhere else as the map calls it (HandPlaces.label). Photos with
    no place at all are left out."""
    out: dict[int, dict] = {}
    hand = places.HandPlaces(con)
    for image_id, spot in where(con, image_ids, hand).items():
        if spot["called"] or spot["how"] == "name":
            short = full = spot["called"] or spot["name"]
        else:
            bare = f"{spot['lat']:.3f}, {spot['lon']:.3f}"
            short = hand.label(spot["lat"], spot["lon"], short=True) or bare
            full = hand.label(spot["lat"], spot["lon"]) or bare
        out[image_id] = {"place": short, "full": full, "how": spot["how"]}
    return out


def _middle(lats: list[float], lons: list[float]) -> tuple[float, float]:
    """The middle of a stop's photos. Longitudes are averaged against the first one, so a stop that straddles the
    date line doesn't land on the other side of the world."""
    first = lons[0]
    lon = first + sum(((x - first + 180) % 360) - 180 for x in lons) / len(lons)
    return sum(lats) / len(lats), ((lon + 180) % 360) - 180


def _days(first: str | None, last: str | None) -> int | None:
    """How many days a journey took, both ends counted; None when either end has no date."""
    if not first or not last:
        return None
    try:
        return (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
    except ValueError:
        return None


def ends(album) -> dict:
    """Where an album's journey started and ended, as its maker put them on the map: {"start": {lat, lon, name} or
    None, "end": ...}. None: at its first (or last) photos."""
    out = {}
    for side in SIDES:
        lat, lon = album[f"{side}_lat"], album[f"{side}_lon"]
        out[side] = None if lat is None or lon is None else {"lat": lat, "lon": lon,
                                                             "name": album[f"{side}_name"] or ""}
    return out


def called(end: dict) -> str:
    """What a journey's start or end is called on its page: the name it was given, else its town, else its spot."""
    return end["name"] or towns.label(end["lat"], end["lon"]) or f"{end['lat']:.3f}, {end['lon']:.3f}"


def _stop(lat: float, lon: float, how: str, name: str | None) -> dict:
    return {"lat": lat, "lon": lon, "how": how, "name": name, "lats": [], "lons": [], "photos": [], "count": 0,
            "from": None, "to": None, "words": "", "given": None, "start": False, "end": False, "called": {}}


def _give(stop: dict, side: str, end: dict) -> None:
    """Make a stop the journey's start or end, at the spot its maker put it and by the name they gave it: the first
    of the two given wins its spot, as the start comes before the end."""
    stop[side] = True
    if stop["given"] is None:
        stop["given"] = end


def of_photos(photos: list[dict], found: dict[int, dict], near_km: float | None = None, given: dict | None = None,
              label=towns.label) -> dict:
    """The journey a list of photos in their order makes, given where each was taken (`where` above), and where its
    maker said it started and ended (`ends`), if anywhere. Each photo needs an "id"; "sha256", "taken_at", "caption"
    and "own" are used where they are there. label(lat, lon) says where a stop is (HandPlaces.label).

    near_km None is the usual nearness: NEAR_KM, or, for photos all taken within it, the nearer of NEARNESS that makes
    a journey of them, as a trip around one area (staying in one town, days out in the next) is still a trip. The
    answer's "near" says which."""
    if near_km is None:
        made = usual = _of_photos(photos, found, NEAR_KM, given, label)
        for km in sorted((k for k in NEARNESS if k < NEAR_KM), reverse=True):
            if len(made["stops"]) >= LEAST:
                break
            made = _of_photos(photos, found, km, given, label)
        return made if len(made["stops"]) >= LEAST else usual
    return _of_photos(photos, found, near_km, given, label)


def _of_photos(photos: list[dict], found: dict[int, dict], near_km: float, given: dict | None, label) -> dict:
    given = given or {}
    made: list[dict] = []
    if start := given.get("start"):  # the first stop, photos or not: those taken near it join it
        made.append(_stop(start["lat"], start["lon"], "given", None))
        _give(made[-1], "start", start)
    unplaced = 0
    for p in photos:
        spot = found.get(p["id"])
        if spot is None:
            unplaced += 1
            continue
        if not made or towns.km_between(made[-1]["lat"], made[-1]["lon"], spot["lat"], spot["lon"]) > near_km:
            made.append(_stop(spot["lat"], spot["lon"], spot["how"], spot["name"]))
        stop = made[-1]
        stop["count"] += 1
        stop["lats"].append(spot["lat"])
        stop["lons"].append(spot["lon"])
        if len(stop["photos"]) < SAMPLES:
            stop["photos"].append({"id": p["id"], "sha": p.get("sha256")})
        if when := (p.get("taken_at") or "")[:10]:
            stop["from"] = when if stop["from"] is None else min(stop["from"], when)
            stop["to"] = when if stop["to"] is None else max(stop["to"], when)
        if not stop["words"]:
            stop["words"] = " ".join(str(p.get("caption") or p.get("own") or "").split())
        if spot.get("called"):
            stop["called"][spot["called"]] = stop["called"].get(spot["called"], 0) + 1
    if end := given.get("end"):  # the last stop: the one the photos end at, if near, else one of its own
        if not made or towns.km_between(made[-1]["lat"], made[-1]["lon"], end["lat"], end["lon"]) > near_km:
            made.append(_stop(end["lat"], end["lon"], "given", None))
        _give(made[-1], "end", end)

    stops, last, km = [], None, 0.0
    for n, stop in enumerate(made, 1):
        town = None
        # the name most of its photos were put on the map by ("Cooperstown, New York")
        called = max(stop["called"], key=stop["called"].get) if stop["called"] else None
        if put := stop["given"]:  # where its maker put it, called what they called it, else by its town
            lat, lon = put["lat"], put["lon"]
            town = called or label(lat, lon)
            name = put["name"] or town
        else:
            lat, lon = _middle(stop["lats"], stop["lons"])
            # a place a folder's name gave is already a place's own name ("Yellowstone National Park"), as is one its
            # photos were put at by name; otherwise the nearest town says where this is, and failing that the folder
            # someone put on the map, or the bare position
            name = called or (stop["name"] if stop["how"] == "name" else label(lat, lon) or stop["name"])
        leg = towns.km_between(last[0], last[1], lat, lon) if last else 0.0
        km += leg
        stops.append({"n": n, "name": name or f"{lat:.3f}, {lon:.3f}", "lat": round(lat, 5), "lon": round(lon, 5),
                      "how": stop["how"], "count": stop["count"], "photos": stop["photos"], "words": stop["words"],
                      "from": stop["from"], "to": stop["to"], "km": round(leg), "start": stop["start"],
                      "end": stop["end"], "town": town if town != name else None})
        last = (lat, lon)
    dated = [d for s in stops for d in (s["from"], s["to"]) if d]
    return {"stops": stops, "unplaced": unplaced, "placed": sum(s["count"] for s in stops), "km": round(km),
            "days": _days(min(dated), max(dated)) if dated else None, "near": near_km}


def of_album(con: sqlite3.Connection, album_id: int, near_km: float | None = None) -> dict:
    """The journey an album draws, in the album's own order, as the connection sees its photos, from where its maker
    said it started to where it ended."""
    album = albums.get(con, album_id)
    photos = albums.photos(con, album_id)
    hand = places.HandPlaces(con)
    return of_photos(photos, where(con, [p["id"] for p in photos], hand), near_km, ends(album) if album else None,
                     hand.label)


def _albums(con: sqlite3.Connection, album_ids=None) -> dict[int, dict]:
    """The albums the connection sees (or these of them), newest changed first, by id."""
    rows = con.execute("SELECT * FROM album ORDER BY changed_at DESC, id DESC").fetchall()
    wanted = None if album_ids is None else set(album_ids)
    return {r["id"]: dict(r) for r in rows if wanted is None or r["id"] in wanted}


def on_map(con: sqlite3.Connection, near_km: float | None = None) -> list[dict]:
    """Every journey the map can draw: each album the connection sees whose photos (and the places its maker said it
    started and ended at) make LEAST stops or more, with its stops in the album's order and the years its photos on
    the map were taken (the map shows the years picked). Worked out for all the albums together, and kept for a minute
    by the page that asks (routes/places.py)."""
    every_album = _albums(con)
    if not every_album:
        return []
    order = {album_id: albums.photo_ids(con, album_id) for album_id in every_album}
    every = list(dict.fromkeys(i for ids in order.values() for i in ids))
    hand = places.HandPlaces(con)
    found = where(con, every, hand)
    taken = dict(con.execute("SELECT id, taken_at FROM image WHERE id IN (SELECT value FROM json_each(?))",
                             (json.dumps(every),)))
    out = []
    for album_id, ids in order.items():
        made = of_photos([{"id": i, "taken_at": taken.get(i)} for i in ids], found, near_km,
                         ends(every_album[album_id]), hand.label)
        if len(made["stops"]) < LEAST:
            continue
        years = sorted({int(taken[i][:4]) for i in ids if i in found and taken.get(i)})
        out.append({"album_id": album_id, "name": every_album[album_id]["name"], "km": made["km"],
                    "days": made["days"], "years": years,
                    "stops": [{"n": s["n"], "name": s["name"], "lat": s["lat"], "lon": s["lon"],
                               "count": s["count"]} for s in made["stops"]]})
    return out


def how_many(con: sqlite3.Connection, album_ids, near_km: float | None = None) -> dict[int, int]:
    """How many stops each of these albums makes, worked out together: which of them draw a journey (LEAST or more),
    for the album pages and the list of albums to offer it."""
    seen = _albums(con, album_ids)
    order = {album_id: albums.photo_ids(con, album_id) for album_id in dict.fromkeys(album_ids)}
    found = where(con, [i for ids in order.values() for i in ids])
    # the stops are counted, not named: the town list is never asked
    return {album_id: len(of_photos([{"id": i} for i in ids], found, near_km,
                                    ends(seen[album_id]) if album_id in seen else None, lambda lat, lon: None)["stops"])
            for album_id, ids in order.items()}


def _years(con: sqlite3.Connection, album_ids) -> dict[int, tuple[int, int]]:
    """The first and last year each album's photos were taken, as the connection sees them; none for an album of
    undated photos."""
    return {r[0]: (int(r[1][:4]), int(r[2][:4])) for r in con.execute(f"""
        SELECT a.album_id, min(i.taken_at), max(i.taken_at) FROM album_photo a JOIN image i ON i.id = a.image_id
        WHERE a.album_id IN (SELECT value FROM json_each(?)) AND i.taken_at IS NOT NULL AND {VISIBLE}
        GROUP BY a.album_id""", (json.dumps(list(album_ids)),))}


def used(con: sqlite3.Connection, album: dict) -> list[dict]:
    """The places the journeys of this album's maker started or ended at, to offer for this one's: home is mostly
    one of them, but which home depends on the years, so those of the albums whose photos were taken nearest this
    one's come first (this album's own before any). Each once, by name and spot: {lat, lon, name, town,
    years} (years: "2011" or "2011–2013", when the photos say)."""
    rows = [dict(r) for r in con.execute("""SELECT * FROM album WHERE account_id IS ?
                                            AND (start_lat IS NOT NULL OR end_lat IS NOT NULL)
                                            ORDER BY changed_at DESC, id DESC""", (album["account_id"],))]
    if not rows:
        return []
    years = _years(con, {album["id"], *(r["id"] for r in rows)})
    here = years.get(album["id"])

    def apart(other: dict) -> float:  # how many years between this album's photos and the other's
        if other["id"] == album["id"]:
            return -1
        there = years.get(other["id"])
        if here is None or there is None:
            return 1000
        return max(0, there[0] - here[1], here[0] - there[1])

    out, seen = [], set()
    for n, other in sorted(enumerate(rows), key=lambda e: (apart(e[1]), e[0])):  # nearest in time, then newest
        for side, end in ends(other).items():
            if end is None:
                continue
            key = (end["name"].casefold(), round(end["lat"], 3), round(end["lon"], 3))
            if key in seen:
                continue
            seen.add(key)
            span = years.get(other["id"])
            out.append({**end, "town": towns.label(end["lat"], end["lon"]),
                        "years": None if span is None else str(span[0]) if span[0] == span[1]
                        else f"{span[0]}–{span[1]}"})
    return out[:USED]
