"""Which country an address is in, for the reports whose admins ticked Country (telemetry.py): looked up as the
report comes in, and only the country is kept, never the address.

The table is DB-IP's free "IP to Country Lite" (https://db-ip.com/db/download/ip-to-country-lite, CC BY 4.0: the
public page credits it), a CSV of `first address,last address,country code` rows, gzipped or not, named by
TELEMETRY_COUNTRIES. Without it no country is looked up.

Its 700,000 ranges are kept in arrays, not as Python objects (which took 200 MB): IPv4 as 32-bit numbers, IPv6 by
their first 64 bits, the network a house is given (countries are handed out in whole /64s and larger).
"""
import bisect
import csv
import gzip
import ipaddress
import re
import socket
from array import array
from pathlib import Path

CODE = re.compile(r"[A-Z]{2}")


def _number(text: str) -> tuple[int, int] | None:
    """(4, the IPv4 address as a number) or (6, the first 64 bits of the IPv6 address); None when it is neither."""
    text = text.strip()
    try:
        if ":" in text:
            return 6, int.from_bytes(socket.inet_pton(socket.AF_INET6, text)[:8], "big")
        return 4, int.from_bytes(socket.inet_pton(socket.AF_INET, text), "big")
    except (OSError, ValueError):
        return None


class Countries:
    """The ranges, sorted by their first address, each family (IPv4, IPv6) apart."""

    def __init__(self, rows):
        self.starts = {4: array("L"), 6: array("Q")}
        self.ends = {4: array("L"), 6: array("Q")}
        self.codes = {4: bytearray(), 6: bytearray()}
        for first, last, code in rows:
            a, b = _number(first), _number(last)
            code = code.strip().upper()
            if a is None or b is None or a[0] != b[0] or not CODE.fullmatch(code) or code == "ZZ":
                continue
            family = a[0]
            self.starts[family].append(a[1])
            self.ends[family].append(b[1])
            self.codes[family] += code.encode("ascii")
        for family in (4, 6):  # DB-IP's are in order already; put them in order should a table not be
            starts = self.starts[family]
            if any(starts[i] > starts[i + 1] for i in range(len(starts) - 1)):
                order = sorted(range(len(starts)), key=starts.__getitem__)
                codes = self.codes[family]
                self.starts[family] = array(starts.typecode, (starts[i] for i in order))
                self.ends[family] = array(self.ends[family].typecode, (self.ends[family][i] for i in order))
                self.codes[family] = bytearray(b"".join(codes[2 * i:2 * i + 2] for i in order))

    @classmethod
    def load(cls, path: str | Path) -> "Countries":
        path = Path(path)
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8", newline="") as f:
            return cls(row[:3] for row in csv.reader(f) if len(row) >= 3)

    def __len__(self) -> int:
        return sum(len(s) for s in self.starts.values())

    def of(self, address: str) -> str | None:
        """The country's two-letter code, or None when the address isn't a public one in the table."""
        try:
            a = ipaddress.ip_address(address.strip())
        except ValueError:
            return None
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        if not a.is_global:
            return None
        family, n = (4, int(a)) if a.version == 4 else (6, int(a) >> 64)
        i = bisect.bisect_right(self.starts[family], n) - 1
        if i < 0 or n > self.ends[family][i]:
            return None
        return self.codes[family][2 * i:2 * i + 2].decode("ascii")
