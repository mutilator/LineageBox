"""The free-address service (ourplace.here): the server side of address.py, run by LineageBox's project for anyone.

It gives a LineageBox at home a name of its own under one domain (maple-river.ourplace.here), keeps that name
pointed at the house, and publishes the DNS check Let's Encrypt asks for when that LineageBox gets its own certificate.
There are no accounts: a name belongs to whoever holds its token. server.py is the web API (behind nginx), zone.py
the DNS host it writes to, words.py what names are made of. `lineagebox names serve` runs it (docs/remote-access.md).
"""
import ipaddress

# The ports the service looks at (Check from the internet) and sends a Google sign-in back to; address.py says so
CHECK_PORTS = frozenset({443, 8443, *range(8000, 8100)})
PORTS_SAID = "443, 8443 or 8000 to 8099"


def one_home(ip: str) -> str:
    """An address as the project's services count its requests: an IPv6 one's /64, which one home or one server is
    given whole (each of its billions of addresses would count afresh), else the address."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])  # (a link's own address names the link after a %)
    except ValueError:
        return ip
    if a.version == 6 and a.ipv4_mapped is None:
        return str(ipaddress.ip_network(f"{a}/64", strict=False))
    return str(getattr(a, "ipv4_mapped", None) or a)
