import ipaddress
import socket
import sys
from datetime import date, datetime

import numpy as np
import pytest
from PIL import ExifTags, Image

from lineagebox import db
from lineagebox.config import Config

LAN = ("192.168.7.50", 50000)  # TestClient's own default client ("testclient") is not an address, so it is refused
NOBODY = "http://127.0.0.1:9"  # a service that isn't there
SERVICES = (11434, 9300, 10300)  # Ollama's and Whisper's ports: on this computer they may be the ones a family uses
# the modules whose random generator makes up faces (like(), toward()), which other test files borrow, and the seed each
# test starts it from: not the module's own, or the first face drawn would be the one it is compared with
FACES = {"tests.test_face_checks": 12, "tests.test_people": 2}


def _here(host) -> bool:
    try:
        return host in (None, "", b"", "localhost") or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def nothing_outside():
    """No test reaches another computer, nor an Ollama or Whisper on this one: what it would have asked is refused, as
    where there is none, and the test fails, even when the code takes a refusal in its stride."""
    asked = []
    lookup, connect = socket.getaddrinfo, socket.socket.connect

    def look_up(host, *args, **how):
        name = host.decode() if isinstance(host, bytes) else host
        try:
            known = _here(name) or bool(ipaddress.ip_address(name))
        except ValueError:
            known = False
        if known:
            return lookup(host, *args, **how)
        if not str(name).endswith((".test", ".invalid")):  # names that never exist, for a service that is away
            asked.append(name)
        raise socket.gaierror(socket.EAI_NONAME, "no test looks up a name")

    def connects(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and self.type == socket.SOCK_STREAM:
            host, port = address[:2]
            if port == 9 and _here(host):
                raise ConnectionRefusedError("nobody there")  # said at once: Windows would try for two seconds
            if not _here(host) or port in SERVICES:
                asked.append(f"{host}:{port}")
                raise ConnectionRefusedError("no test asks a service")
        return connect(self, address)

    with pytest.MonkeyPatch.context() as patch:  # its own: a test's monkeypatch.undo() leaves it in place
        patch.setattr(socket, "getaddrinfo", look_up)
        patch.setattr(socket.socket, "connect", connects)
        yield
    assert asked == [], "fake what asks these (faces.ensure_models, llm.Ollama...): tests run without any service"


@pytest.fixture(autouse=True)
def the_same_faces():
    """The faces a test makes up don't depend on which tests drew some before it."""
    for name, seed in FACES.items():
        if name in sys.modules:
            sys.modules[name].RNG.bit_generator.state = np.random.default_rng(seed).bit_generator.state


def rel(*parts: str) -> str:
    """A path in the test library as the catalog stores it: from the share, '/' on every system."""
    if parts and (parts[0] + "/").startswith("lib/"):  # already one: rel(ZOO, "x.jpg")
        return "/".join(parts)
    return "/".join(("lib", *parts))


def write_jpeg(path, size=(60, 30), color="red", orientation=None, taken=None, make=None, model=None, gps=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, color)
    im.paste((0, 0, 0), (0, 0, 6, 6))  # marks the top-left corner so rotation can be checked
    exif = Image.Exif()
    if orientation:
        exif[ExifTags.Base.Orientation] = orientation
    if make:
        exif[ExifTags.Base.Make] = make
    if model:
        exif[ExifTags.Base.Model] = model
    if taken:
        exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = taken
    if gps:
        exif.get_ifd(ExifTags.IFD.GPSInfo).update(gps)
    im.save(path, "JPEG", exif=exif, quality=95)
    return path


class _LikeItsBase(type):
    """isinstance(x, the stopped datetime) is true of every datetime, as it is of the real one."""
    def __instancecheck__(cls, x):
        return isinstance(x, cls.__base__)


def stop_the_clock(monkeypatch, at: datetime) -> None:
    """For LineageBox it is `at` until the test ends, whatever day the tests run on and however long they take: for
    tests of what depends on the day. File times and SQLite's own clock go on."""
    class Date(date, metaclass=_LikeItsBase):
        today = classmethod(lambda cls: at.date())

    class Moment(datetime, metaclass=_LikeItsBase):
        now = classmethod(lambda cls, tz=None: at.astimezone(tz) if tz else at)
        today = classmethod(lambda cls: at)

    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] == "lineagebox":
            for kind, stopped in ((date, Date), (datetime, Moment)):
                if getattr(module, kind.__name__, None) is kind:
                    monkeypatch.setattr(module, kind.__name__, stopped)


@pytest.fixture
def library(tmp_path):
    """A small library covering rotation, duplicates, ignored folders, PNG alpha, a corrupt file and junk."""
    root = tmp_path / "lib"
    write_jpeg(root / "2016" / "IMG_20160811_182239.jpg", color="blue")
    write_jpeg(root / "2012" / "Zoo" / "DSC_0001.jpg", color="green", orientation=6,
               taken="2012:06:03 10:00:00", make="NIKON CORPORATION", model="NIKON D7000")
    (root / "Owen" / "Zoo").mkdir(parents=True)
    (root / "Owen" / "Zoo" / "DSC_0001.jpg").write_bytes((root / "2012" / "Zoo" / "DSC_0001.jpg").read_bytes())
    write_jpeg(root / "Portraits" / "Thumbs" / "small.jpg", color="yellow")
    Image.new("RGBA", (20, 20), (255, 0, 0, 0)).save(root / "transparent.png")
    (root / "broken.jpg").write_bytes(b"this is not an image")
    (root / "notes.txt").write_text("not a photo")
    return root


@pytest.fixture
def cfg(tmp_path, library):
    # no repository: a worker pass in a test never asks GitHub for releases (test_updates.py names one, and a fake);
    # nor sends a usage report anywhere real (test_telemetry.py fakes the service), nor asks the Ollama on this computer
    return Config(share_root=library.parent, folders=(library.name,), data_dir=tmp_path / "data", ingest_threads=2,
                  preview_size=48, thumb_size=16, update_repository="", telemetry_url="https://telemetry.test",
                  ollama_url=NOBODY)


@pytest.fixture
def con(cfg):
    c = db.connect(cfg)
    yield c
    c.close()
