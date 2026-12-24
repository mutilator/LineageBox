"""Names for places without going online: the nearest town to a photo's GPS, and towns found by name for placing a
photo on the map by hand, from a list that comes with LineageBox.

The list (data/towns.tsv.gz) is GeoNames' towns and cities of over 5,000 people, about 70,000 of them, trimmed to a
name, a position to about 100 m, the country and region, and how many people live there
(https://www.geonames.org/, CC BY 4.0: the map page and THIRD_PARTY_NOTICES.md say so). 5,000 people is the size that
keeps the list under a megabyte while a photo taken in the country is still near a town it can be named after; GeoNames'
list of towns over 1,000 is two and a half times the size. A photo is named after the nearest town, not the biggest one
near it: a village a kilometer away says more than a city twenty kilometers off.

It is read the first time a name is wanted (a fifth of a second), and kept in memory: about 10 MB.
"""
import gzip
import math
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent / "data" / "towns.tsv.gz"
NEAR_KM = 10      # closer than this, a photo was taken in the town: "Springfield"
AROUND_KM = 50    # closer than this, near it: "near Springfield"; farther, how far: "60 km from Springfield"
EARTH_KM = 6371.0
CELL = 1.0        # degrees: towns are kept by the square of the map they are in, to look at a few squares only
_lock = threading.Lock()
_loaded: "_Towns | None" = None
_missing = False  # the list couldn't be read


@dataclass(frozen=True)
class Town:
    name: str
    lat: float
    lon: float
    region: str     # "Illinois"; "" when GeoNames gives none
    country: str    # "United States"
    people: int     # in thousands

    @property
    def full(self) -> str:
        """"Springfield, Illinois, United States": the region left out when it is the town's own name (Berlin)."""
        return ", ".join(p for p in dict.fromkeys((self.name, self.region, self.country)) if p)

    @property
    def short(self) -> str:
        """"Springfield, Illinois": without the country where the region is known, for a label under a photo."""
        return ", ".join(dict.fromkeys((self.name, self.region))) if self.region else self.full


class _Towns:
    def __init__(self, path: Path):
        countries, regions, rows = {}, {}, []
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                part = line.rstrip("\n").split("\t")
                if part[0] == "C" and len(part) == 3:
                    countries[part[1]] = part[2]
                elif part[0] == "R" and len(part) == 3:
                    regions[part[1]] = part[2]
                elif len(part) == 6:
                    rows.append(part)
        self.towns = [Town(r[0], float(r[1]), float(r[2]), regions.get(f"{r[3]}.{r[4]}", ""),
                           countries.get(r[3], r[3]), int(r[5] or 0)) for r in rows]
        # what may follow a town's name after a comma: its region and country, by name or code ("IL", "US")
        self.within = [(t.region.casefold(), r[4].casefold(), t.country.casefold(), r[3].casefold())
                       for t, r in zip(self.towns, rows)]
        self.lat = np.radians(np.array([t.lat for t in self.towns]))
        self.lon = np.radians(np.array([t.lon for t in self.towns]))
        self.cells: dict[tuple[int, int], np.ndarray] = {}
        cells: dict[tuple[int, int], list[int]] = {}
        for i, t in enumerate(self.towns):
            cells.setdefault(_cell(t.lat, t.lon), []).append(i)
        self.cells = {k: np.array(v) for k, v in cells.items()}
        self.names = [t.name.casefold() for t in self.towns]

    def nearest(self, lat: float, lon: float) -> tuple[Town, float] | None:
        """The nearest town and how far it is (km): the squares around the point, wider until one has a town."""
        ci, cj = _cell(lat, lon)
        for reach in (1, 2, 4, 8, 16, 32, 64, 180):
            found = [self.cells[(i, ((j + 180) % 360) - 180)] for i in range(ci - reach, ci + reach + 1)
                     for j in range(cj - reach, cj + reach + 1) if (i, ((j + 180) % 360) - 180) in self.cells]
            if found:
                idx = np.concatenate(found)
                km = _distance(math.radians(lat), math.radians(lon), self.lat[idx], self.lon[idx])
                best = int(np.argmin(km))
                # a town in a square further out can still be nearer than this one: only sure within `reach` squares
                if km[best] <= reach * CELL * 111.0 * max(0.2, math.cos(math.radians(min(abs(lat), 80)))) \
                        or reach == 180:
                    return self.towns[int(idx[best])], float(km[best])
        return None

    def named(self, text: str, limit: int) -> tuple[list[Town], bool]:
        """Towns named as typed, the most people first: the start of a name ("Spring"), with its region and country
        after commas, by name or code ("Springfield, IL", "Springfield, Illinois, USA"), or the town of an address
        ("12 Elm St, Springfield, IL 62704": the first part that is a town's whole name, with what follows it). The
        second value is True for the town of an address, which is found from a part after the first."""
        parts = [p for p in (" ".join(x.split()).casefold() for x in text.split(",")) if p]
        for at, name in enumerate(parts):
            within = [w for w in map(_region_words, parts[at + 1:]) if w]
            hits = [i for i, n in enumerate(self.names) if (n.startswith(name) if at == 0 else n == name)
                    and all(self._in(i, w) for w in within)]
            if hits:
                hits.sort(key=lambda i: (self.names[i] != name, -self.towns[i].people))
                return [self.towns[i] for i in hits[:limit]], at > 0
        return [], False

    def _in(self, i: int, words: str) -> bool:
        region, region_code, country, country_code = self.within[i]
        return (region.startswith(words) or country.startswith(words) or words in (region_code, country_code)
                or COUNTRY_NAMES.get(words) == country_code)


COUNTRY_NAMES = {"usa": "us", "u.s.": "us", "u.s.a.": "us", "america": "us", "united states of america": "us",
                 "uk": "gb", "u.k.": "gb", "england": "gb", "scotland": "gb", "wales": "gb"}  # as people write them


def _region_words(part: str) -> str:
    """What names a region or country in one part of an address: "IL 62704" is "il", a postcode alone nothing."""
    return " ".join(w for w in part.split() if not any(ch.isdigit() for ch in w))


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return int(math.floor(lat / CELL)), int(math.floor(lon / CELL))


def _distance(lat: float, lon: float, lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Great-circle distances in km (haversine)."""
    a = np.sin((lats - lat) / 2) ** 2 + math.cos(lat) * np.cos(lats) * np.sin((lons - lon) / 2) ** 2
    return 2 * EARTH_KM * np.arcsin(np.sqrt(np.minimum(a, 1.0)))


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """How far apart two places are, in km as the crow flies (haversine). _distance, for two points at a time."""
    a, b = math.radians(lat1), math.radians(lat2)
    gap = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_KM * math.asin(math.sqrt(min(gap, 1.0)))


def _towns() -> _Towns | None:
    global _loaded, _missing
    if _loaded is None and not _missing:
        with _lock:
            if _loaded is None and not _missing:
                try:
                    _loaded = _Towns(DATA)
                # a copy of LineageBox without the list, or with it cut short: places just aren't named, and the
                # list isn't read again for every photo shown
                except (OSError, EOFError, ValueError, IndexError):
                    _missing = True
    return _loaded


def nearest(lat: float | None, lon: float | None) -> tuple[Town, float] | None:
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat, lon) == (0, 0):
        return None  # 0, 0 is a camera that wrote GPS without a fix: out at sea off Africa
    towns = _towns()
    return towns.nearest(lat, lon) if towns else None


def label(lat: float | None, lon: float | None, short: bool = False) -> str | None:
    """Where a GPS position is, in words: "Springfield, Illinois, United States", "near Springfield, ..." or
    "60 km from Springfield, ..."; None when it can't be said. short: without the country, where the town's region
    is known ("Springfield, Illinois"), for a label under a photo."""
    found = nearest(lat, lon)
    if found is None:
        return None
    town, km = found
    words = town.short if short else town.full
    if km < NEAR_KM:
        return words
    if km < AROUND_KM:
        return f"near {words}"
    return f"{km:,.0f} km from {words}"


def regions_of(name: str, country: str = "United States") -> dict[str, int]:
    """The regions (states) of one country that have a town of this name in the list, with how many thousand people
    live in the biggest of them: {} for a name the list doesn't have (a town of under 5,000 people)."""
    towns = _towns()
    if towns is None:
        return {}
    key = " ".join(name.split()).casefold()
    out: dict[str, int] = {}
    for i, n in enumerate(towns.names):
        t = towns.towns[i]
        if n == key and t.country == country and t.region:
            out[t.region] = max(out.get(t.region, 0), t.people)
    return out


def biggest(name: str) -> Town | None:
    """The town of this name with the most people, in any country, accents or none: Montreal in Canada."""
    towns = _towns()
    if towns is None:
        return None
    plain = lambda s: "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    key = plain(" ".join(name.split()).casefold())
    return max((towns.towns[i] for i, n in enumerate(towns.names) if (n if n.isascii() else plain(n)) == key),
               key=lambda t: t.people, default=None)


def search(text: str, limit: int = 8) -> list[dict]:
    """Towns to jump to on the map while placing a photo by hand (Town.named): in_address is True for the town of an
    address, a start to put the pin near rather than what was asked for. called: what photos put there are called
    (places.py keeps it)."""
    towns = _towns()
    if towns is None:
        return []
    found, in_address = towns.named(text, limit)
    return [{"name": t.full, "called": t.short, "lat": t.lat, "lon": t.lon, "in_address": in_address} for t in found]
