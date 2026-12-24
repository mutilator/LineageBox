import io
import os
import random
import struct
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import rawpy
from PIL import ExifTags, Image, ImageCms, ImageDraw, ImageEnhance

from lineagebox import check, cleanup, media, settings, uploads, writeback, xmp
from lineagebox import ingest as ingest_module
from lineagebox import scan as scan_module
from lineagebox.config import Config
from lineagebox.scan import scan
from tests.conftest import write_jpeg

# A real Nikon raw file to decode, when you have one: LINEAGEBOX_SAMPLE_NEF=/path/to/DSC_0001.NEF
SAMPLE_NEF = Path(os.environ.get("LINEAGEBOX_SAMPLE_NEF") or "no-sample.nef")


def test_rotated_jpeg_is_upright_with_metadata(tmp_path):
    p = write_jpeg(tmp_path / "a.jpg", size=(60, 30), orientation=6, taken="2012:06:03 10:00:00",
                   make="NIKON CORPORATION", model="NIKON D7000",
                   gps={1: "N", 2: (45.0, 30.0, 0.0), 3: "W", 4: (122.0, 30.0, 0.0)})
    d = media.decode(p.read_bytes(), ".jpg", max_side=100)
    assert (d.width, d.height) == (30, 60)
    assert d.image.size == (30, 60)
    # orientation 6 = rotate 90 clockwise: the marked top-left pixel ends up top-right
    assert sum(d.image.getpixel((27, 2))) < 120
    assert sum(d.image.getpixel((2, 2))) > 120
    assert d.format == "jpeg"
    assert d.taken_at == "2012-06-03T10:00:00"
    assert d.camera == "NIKON D7000"
    assert d.gps == (45.5, -122.5)


def test_downscales_to_max_side(tmp_path):
    p = write_jpeg(tmp_path / "big.jpg", size=(800, 400))
    d = media.decode(p.read_bytes(), ".jpg", max_side=100)
    assert max(d.image.size) == 100
    assert (d.width, d.height) == (800, 400)


def test_truncated_jpeg_still_decodes(tmp_path):
    data = write_jpeg(tmp_path / "t.jpg", size=(400, 300)).read_bytes()
    d = media.decode(data[:-66], ".jpg", max_side=100)
    assert (d.width, d.height) == (400, 300)


def test_mpo_is_reported_as_jpeg(tmp_path):
    p = tmp_path / "P1040195.JPG"
    Image.new("RGB", (400, 300), "red").save(p, "MPO", save_all=True, append_images=[Image.new("RGB", (400, 300))])
    assert Image.open(p).format == "MPO"
    d = media.decode(p.read_bytes(), ".jpg", max_side=100)
    assert d.format == "jpeg" and max(d.image.size) == 100


def test_png_alpha_becomes_white_rgb(tmp_path):
    p = tmp_path / "t.png"
    Image.new("RGBA", (10, 10), (255, 0, 0, 0)).save(p)
    d = media.decode(p.read_bytes(), ".png", max_side=100)
    assert d.image.mode == "RGB"
    assert d.image.getpixel((5, 5)) == (255, 255, 255)
    assert d.taken_at is None and d.camera is None and d.gps is None


@pytest.mark.parametrize("make, model, expected", [
    ("Canon", "Canon EOS 450D", "Canon EOS 450D"),
    ("Motorola", "MOTOG 1bc00001ffd800000a3a9a910501902c", "Motorola MOTOG"),
    ("Motorola\x00   ", "  MOTOG   ", "Motorola MOTOG"),
    ("samsung", "SM-G930V", "samsung SM-G930V"),
    (None, None, None),
])
def test_camera_name(make, model, expected):
    exif = Image.Exif()
    if make:
        exif[271] = make
    if model:
        exif[272] = model
    assert media.camera_name(exif) == expected


def test_raw_dates_from_either_rawpy():
    # LibRaw's date for a raw file: seconds since 1970 from rawpy up to 0.26, a datetime from 0.27 (turning a raw photo
    # failed on it); a file with no date is 0, or 1970 as a datetime
    taken = datetime(2012, 6, 3, 10, 5, 0)
    assert media._local_time(taken) == media._local_time(taken.timestamp()) == "2012-06-03T10:05:00"
    assert media._local_time(0) is None and media._local_time(datetime.fromtimestamp(0)) is None
    assert media._local_time(None) is None


def test_phash_fits_signed_64_bit():
    h = media.phash(Image.effect_noise((64, 64), 80).convert("RGB"))
    assert -(1 << 63) <= h < (1 << 63)


# ---- the same picture, saved again by another program ---------------------------------------------------------------

def certificate(of: int, lines=12) -> Image.Image:
    """A printed form as a scanner gives it, filled in by hand for someone (of)."""
    im, hand = Image.new("RGB", (1100, 850), (244, 236, 214)), random.Random(of)
    draw = ImageDraw.Draw(im)
    draw.rectangle((30, 30, 1070, 820), outline=(90, 60, 30), width=8)
    draw.rectangle((300, 80, 800, 120), fill=(60, 40, 20))
    for y in range(170, 170 + 50 * lines, 50):
        draw.rectangle((100, y, 100 + y % 170, y + 12), fill=(60, 40, 20))
        draw.line((300, y + 26, 1000, y + 26), fill=(90, 60, 30), width=2)
        x = 320 + hand.randrange(60)
        for _ in range(hand.randrange(2, 5)):
            word = [(x + 6 * k, y + hand.randrange(-10, 24)) for k in range(hand.randrange(8, 20))]
            draw.line(word, fill=(20, 20, 90), width=4)
            x = word[-1][0] + 25
    return im


def group_shot(moved=0) -> Image.Image:
    """People in front of a house, one of whom has moved since the last shot."""
    im, r = Image.new("RGB", (900, 600), (150, 190, 230)), random.Random(4)
    draw = ImageDraw.Draw(im)
    for _ in range(80):
        x, y = r.randrange(900), r.randrange(600)
        draw.rectangle((x, y, x + r.randrange(20, 90), y + r.randrange(10, 60)), fill=tuple(r.choices(range(256), k=3)))
    for n, x in enumerate((180, 400 + moved, 640)):
        draw.rectangle((x - 70, 330, x + 70, 600), fill=(30 + 60 * n, 40, 90))
        draw.ellipse((x - 50, 210, x + 50, 340), fill=(235, 200, 180), outline="black", width=5)
        for eye in (-20, 20):
            draw.ellipse((x + eye - 9, 260, x + eye + 9, 278), fill="black")
    return im


def scratched(im):
    ImageDraw.Draw(im := im.copy()).line((250, 0, 330, im.height), fill="white", width=3)
    return im


@pytest.mark.parametrize("of", [certificate, group_shot])
def test_a_picture_saved_again_is_the_same_one(of):
    was = of(1)
    for edited in (ImageEnhance.Brightness(was).enhance(1.6), ImageEnhance.Contrast(was).enhance(1.5),
                   was.convert("L").convert("RGB"), was.resize((was.width // 2, was.height // 2)), scratched(was),
                   was.crop((2, 1, was.width - 1, was.height))):
        assert media.same_picture(was, edited) == 0
        assert media.same_picture(was, edited.rotate(-90, expand=True)) == 90
        assert media.same_picture(was, edited.rotate(180)) == 180
    assert media.same_picture(was, was.resize((700, 700 * was.height // was.width)), surely=True) == 0


def test_the_same_form_and_the_next_shot_are_other_pictures():
    """Someone else's certificate on the same printed form, and the same people a moment later: what names, a date and a
    hidden mark must never go over to."""
    assert [media.same_picture(certificate(n), certificate(n + 1)) for n in range(1, 6)] == [None] * 5
    assert media.same_picture(certificate(1, lines=2), certificate(2, lines=2), surely=True) is None
    assert media.same_picture(group_shot(), group_shot(moved=25)) is None


def test_recordings_are_told_apart_by_their_sound():
    """Not by how their pictures look: the two sides of a tape are each a band across."""
    def side(n, gain=1.0):
        r, im = np.random.default_rng(n), Image.new("RGB", (1600, 600), (238, 241, 245))
        draw = ImageDraw.Draw(im)
        for x, loud in enumerate(gain * r.normal(150, 12, 1600)):
            draw.line((x, 300 - loud, x, 300 + loud), fill=(61, 90, 128))
        return im
    assert media.same_wave(side(1), side(1, gain=1.2)) and not media.same_wave(side(1), side(2))


def test_save_tolerates_locked_existing_file(tmp_path, monkeypatch):
    def refuse(src, dst):
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(media.os, "replace", refuse)
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    im = Image.new("RGB", (8, 8), "red")
    existing = tmp_path / "ab" / "ab12.webp"
    existing.parent.mkdir()
    existing.write_bytes(b"identical derivative already written")
    media.atomic_save(im, existing, "WEBP")
    assert list(existing.parent.iterdir()) == [existing]  # temp file cleaned up

    with pytest.raises(PermissionError):
        media.atomic_save(im, tmp_path / "ab" / "cd34.webp", "WEBP")


@pytest.mark.skipif(not SAMPLE_NEF.is_file(), reason="set LINEAGEBOX_SAMPLE_NEF to a real .NEF file")
def test_real_nef_uses_full_size_embedded_preview():
    d = media.decode(SAMPLE_NEF.read_bytes(), ".nef", max_side=2048)
    assert d.format == "nef"
    assert max(d.width, d.height) > 2048  # the full-size embedded JPEG, not the small thumbnail beside it
    assert max(d.image.size) == 2048 and abs(d.image.size[0] / d.image.size[1] - d.width / d.height) < 0.01
    assert d.camera.startswith("NIKON") and d.taken_at  # EXIF read from the raw file's TIFF container


# ---- HEIC ----------------------------------------------------------------------------------------------------------

def heic(size=(64, 32), orientation=None, taken=None, make=None, model=None) -> bytes:
    """A small HEIC made with pillow-heif, its top-left corner marked. Given an EXIF orientation, pillow-heif also
    writes it as HEIF's own turn of the picture, as phones do."""
    im = Image.new("RGB", size, "white")
    im.paste((0, 0, 0), (0, 0, 8, 8))
    exif = Image.Exif()
    if orientation:
        exif[ExifTags.Base.Orientation] = orientation
    if make:
        exif[ExifTags.Base.Make], exif[ExifTags.Base.Model] = make, model
    if taken:
        exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = taken
    out = io.BytesIO()
    im.save(out, "HEIF", exif=exif.tobytes(), quality=95)
    return out.getvalue()


def test_heic_is_read_with_its_metadata():
    d = media.decode(heic(taken="2021:07:04 10:11:12", make="Apple", model="iPhone 12"), ".HEIC", max_side=100)
    assert d.format == "heic" and (d.width, d.height) == (64, 32) and d.image.mode == "RGB"
    assert (d.taken_at, d.camera) == ("2021-07-04T10:11:12", "Apple iPhone 12")


def test_a_turned_heic_is_turned_once():
    data = heic(orientation=6)
    assert Image.open(io.BytesIO(data)).info["original_orientation"] == 6  # the file says it is on its side
    d = media.decode(data, ".heic", max_side=100)
    # libheif turns it upright; turning it again by its EXIF would put it upside down
    assert (d.width, d.height) == (32, 64) and d.image.size == (32, 64)
    assert sum(d.image.getpixel((29, 2))) < 120 and sum(d.image.getpixel((2, 2))) > 600  # the mark is top-right


def test_a_heic_isnt_turned_in_its_file():
    # HEIF keeps its turn apart from the EXIF orientation that turning writes: it is refused, and says so
    assert writeback.why_not({"media": "photo", "format": "heic"}).startswith("HEIC files can't be changed here")


def test_every_kind_cataloged_is_one_media_reads():
    defaults = set(Config.__dataclass_fields__["image_extensions"].default)
    assert defaults == media.JPEG_EXTENSIONS | {".png"} | media.TIFF_EXTENSIONS | media.HEIF_EXTENSIONS | media.RAW_EXTENSIONS
    assert all(e == e.lower() for e in defaults)  # the scan and uploads match them case-insensitively
    # an upload's first bytes are checked against its kind: photos, videos and recordings alike
    for kind in ("image_extensions", "video_extensions", "audio_extensions"):
        assert set(Config.__dataclass_fields__[kind].default) <= set(uploads._SIGNATURES), kind
    assert uploads.looks_like("IMG_0001.HEIC", heic()[:64])


def display_p3() -> bytes:
    """A Display P3 profile: Pillow's sRGB one (the same curves) with P3's primaries and name."""
    data = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    primaries = {b"rXYZ": (.51512, .24120, -.00105), b"gXYZ": (.29198, .69225, .04189), b"bXYZ": (.15710, .06657, .78407)}
    for i in range(struct.unpack(">I", data[128:132])[0]):
        tag, at, _ = struct.unpack(">4sII", data[132 + i * 12:144 + i * 12])
        if tag in primaries:
            data[at + 8:at + 20] = b"".join(struct.pack(">i", round(v * 65536)) for v in primaries[tag])
    return bytes(data).replace("sRGB built-in".encode("utf-16-be"), "Display P3   ".encode("utf-16-be"))


COAT = (200, 40, 40)


def iphone_photo(fmt="JPEG") -> bytes:
    """A red coat as an iPhone keeps it: as other numbers than it should look like, and a profile that says so."""
    profile, out = display_p3(), io.BytesIO()
    ImageCms.profileToProfile(Image.new("RGB", (640, 480), COAT), ImageCms.createProfile("sRGB"),
                              ImageCms.ImageCmsProfile(io.BytesIO(profile))).save(out, fmt, quality=100,
                                                                                  icc_profile=profile)
    return out.getvalue()


def close(shown, meant) -> bool:
    return all(abs(a - b) <= 4 for a, b in zip(shown, meant))


@pytest.mark.parametrize("ext, fmt", [(".jpg", "JPEG"), (".heic", "HEIF")])
def test_a_photo_in_its_own_colors_is_shown_in_them(ext, fmt):
    data = iphone_photo(fmt)
    assert not close(Image.open(io.BytesIO(data)).convert("RGB").getpixel((100, 100)), COAT)
    assert close(media.decode(data, ext, 2048).image.getpixel((100, 100)), COAT)


def test_a_profile_that_doesnt_fit_the_picture_changes_nothing():
    for mode, profile in (("CMYK", display_p3()), ("L", display_p3()), ("RGB", b"not a profile"),
                          ("RGB", ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()),
                          ("RGB", ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes())):
        out, plain = io.BytesIO(), io.BytesIO()
        im = Image.new("RGB", (64, 48), COAT).convert(mode)
        im.save(out, "TIFF", icc_profile=profile)
        im.save(plain, "TIFF")
        assert media.decode(out.getvalue(), ".tif", 64).image.getpixel((9, 9)) == \
            media.decode(plain.getvalue(), ".tif", 64).image.getpixel((9, 9))


def test_previews_made_in_the_wrong_colors_are_made_again(cfg, con, library):
    (library / "coat.jpg").write_bytes(iphone_photo())
    scan(con, cfg)
    ingest_module.ingest(con, cfg)
    assert ingest_module.recolor(con, cfg) == 0  # a new catalog: nothing to do
    ids = dict(con.execute("SELECT f.path, i.id FROM file f JOIN image i ON i.id = f.image_id"))
    coat = con.execute("SELECT * FROM image WHERE id = ?", (ids["lib/coat.jpg"],)).fetchone()
    others = {r["sha256"]: cfg.preview_path(r["sha256"]).stat().st_mtime_ns for r in con.execute(
        "SELECT sha256 FROM image WHERE error IS NULL AND id != ?", (coat["id"],))}
    dull = Image.new("RGB", (48, 36), (184, 55, 49))
    media.save_derivatives(dull, cfg.preview_path(coat["sha256"]), cfg.thumb_path(coat["sha256"]), 16)
    settings.put(con, ingest_module.COLORS_KEY, max(ids.values()) + 1)  # as the migration does with photos there
    assert ingest_module.recolor(con, cfg) == 1
    for path in (cfg.preview_path(coat["sha256"]), cfg.thumb_path(coat["sha256"])):
        with Image.open(path) as im:
            assert close(im.convert("RGB").getpixel((8, 8)), COAT)
    assert others == {sha: cfg.preview_path(sha).stat().st_mtime_ns for sha in others}
    assert settings.get(con, ingest_module.COLORS_KEY) is None


def test_photos_that_cant_be_read_dont_hold_up_the_others_colors(cfg, con, library, tmp_path, monkeypatch):
    """A folder LineageBox may not open and a watched folder whose disk is away are passed over; while nothing can be
    reached, it waits."""
    away = tmp_path / "Away"
    cfg = replace(cfg, folders=("lib", "Away"), ingest_threads=1)
    write_jpeg(away / "far.jpg", color="purple")
    (library / "coat.jpg").write_bytes(iphone_photo())
    scan(con, cfg)
    ingest_module.ingest(con, cfg)
    sha, newest = con.execute("""SELECT i.sha256, (SELECT max(id) FROM image) FROM file f JOIN image i ON i.id = f.image_id
                                 WHERE f.path = 'lib/coat.jpg'""").fetchone()
    media.save_derivatives(Image.new("RGB", (48, 36), (184, 55, 49)), cfg.preview_path(sha), cfg.thumb_path(sha), 16)
    settings.put(con, ingest_module.COLORS_KEY, newest + 1)
    opened = media.open_picture

    def locked(source):
        if isinstance(source, Path) and source.name != "coat.jpg":
            raise PermissionError(13, "Permission denied", str(source))
        return opened(source)
    monkeypatch.setattr(media, "open_picture", locked)
    monkeypatch.setattr(scan_module, "reachable", lambda *args: False)
    assert ingest_module.recolor(con, cfg) == 0 and settings.get(con, ingest_module.COLORS_KEY) == newest + 1
    monkeypatch.undo()
    monkeypatch.setattr(media, "open_picture", locked)
    away.rename(tmp_path / "Unplugged")
    assert ingest_module.recolor(con, cfg) == 1 and settings.get(con, ingest_module.COLORS_KEY) is None
    with Image.open(cfg.preview_path(sha)) as im:
        assert close(im.convert("RGB").getpixel((8, 8)), COAT)


def test_a_motion_photo_reads_as_its_photo(tmp_path):
    # Google's and Samsung's motion photos are JPEGs with the clip after the picture
    path = write_jpeg(tmp_path / "PXL_20200524_135649_MP.jpg", size=(400, 300), taken="2020:05:24 13:56:49")
    d = media.decode(path.read_bytes() + b"\x00\x00\x00\x18ftypmp42" + bytes(5000), ".jpg", max_side=100)
    assert (d.format, d.width, d.height, d.taken_at) == ("jpeg", 400, 300, "2020-05-24T13:56:49")


# ---- other cameras' raw files --------------------------------------------------------------------------------------

def tiff(tags: dict, exif: dict | None = None, gps: dict | None = None) -> bytes:
    """A little-endian TIFF header and directories, as a raw file starts: tags in its main directory, and its Exif
    and GPS ones."""
    t = Image.Exif()
    t.endian = "<"
    t.update(tags)
    if exif:
        t.get_ifd(ExifTags.IFD.Exif).update(exif)
    if gps:
        t.get_ifd(ExifTags.IFD.GPSInfo).update(gps)
    return t.tobytes()[6:]  # without "Exif\0\0"


def jpeg(tmp_path, size=(1200, 800), **exif) -> bytes:
    return write_jpeg(tmp_path / f"preview{len(list(tmp_path.iterdir()))}.jpg", size=size, **exif).read_bytes()


class FakeRaw:
    """What rawpy gives for a raw file: its embedded preview, LibRaw's turn (flip), sensor size and date."""

    def __init__(self, preview: bytes | None, flip=0, size=(6000, 4000), timestamp=0):
        self.preview = preview
        self.sizes = SimpleNamespace(flip=flip, width=size[0], height=size[1])
        self.other = SimpleNamespace(timestamp=timestamp)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_thumb(self):
        if self.preview is None:
            raise rawpy.LibRawNoThumbnailError()
        return SimpleNamespace(format=rawpy.ThumbFormat.JPEG, data=self.preview)

    def postprocess(self, **_):  # half size, and already upright
        w, h = self.sizes.width // 200, self.sizes.height // 200
        return np.zeros((w, h, 3) if self.sizes.flip >= 5 else (h, w, 3), np.uint8)


def box(name: bytes, body: bytes) -> bytes:
    return (8 + len(body)).to_bytes(4, "big") + name + body


CAMERA = {ExifTags.Base.Make: "Canon", ExifTags.Base.Model: "Canon EOS R6", ExifTags.Base.Orientation: 6}
TAKEN = {ExifTags.Base.DateTimeOriginal: "2019:08:17 15:30:00"}
GPS = {1: "N", 2: (45.0, 30.0, 0.0), 3: "W", 4: (122.0, 30.0, 0.0)}


def raw_file(kind: str, tmp_path) -> bytes:
    """The start of a raw file of each kind, holding CAMERA, TAKEN and GPS where that kind keeps them."""
    if kind == "tiff":  # Nikon, Canon's CR2, Sony, Pentax, DNG...
        return tiff(CAMERA, TAKEN, GPS) + bytes(100)
    if kind in ("olympus", "panasonic"):  # TIFF with a magic number of their own
        return (b"IIRO" if kind == "olympus" else b"IIU\x00") + tiff(CAMERA, TAKEN, GPS)[4:] + bytes(100)
    if kind == "cr3":  # Canon's newer cameras: each directory a TIFF of its own, in a box
        cmt = box(b"CMT1", tiff(CAMERA)) + box(b"CMT2", tiff(TAKEN)) + box(b"CMT4", tiff(GPS))
        return box(b"ftyp", b"crx " + bytes(8)) + box(b"moov", box(b"uuid", bytes(16) + cmt))
    # Fujifilm: the JPEG inside has it, its place given at byte 84
    inside = jpeg(tmp_path, orientation=6, taken="2019:08:17 15:30:00", make="Canon", model="Canon EOS R6", gps=GPS)
    head = b"FUJIFILMCCD-RAW 0201FF383501".ljust(84, b"\x00")
    return head + (100).to_bytes(4, "big") + len(inside).to_bytes(4, "big") + bytes(8) + inside


@pytest.mark.parametrize("ext, kind", [(".cr2", "tiff"), (".dng", "tiff"), (".orf", "olympus"),
                                       (".rw2", "panasonic"), (".cr3", "cr3"), (".raf", "raf")])
def test_raw_files_read_their_exif(monkeypatch, tmp_path, ext, kind):
    preview = jpeg(tmp_path)
    monkeypatch.setattr(media.rawpy, "imread", lambda f: FakeRaw(preview))
    d = media.decode(raw_file(kind, tmp_path), ext.upper(), max_side=100)
    assert d.format == ext[1:] and d.format in media.RAW_FORMATS
    assert (d.taken_at, d.camera, d.gps) == ("2019-08-17T15:30:00", "Canon EOS R6", (45.5, -122.5))
    # the sensor's size, not the preview's, turned by the EXIF orientation (6)
    assert (d.width, d.height) == (4000, 6000) and d.image.size == (67, 100)


def test_a_raw_file_whose_exif_isnt_found(monkeypatch, tmp_path):
    data = b"\x00MRM" + bytes(200)  # a kind whose EXIF isn't looked for: its preview's is used
    preview = jpeg(tmp_path, taken="2008:01:02 03:04:05", make="Minolta", model="DYNAX 7D")
    monkeypatch.setattr(media.rawpy, "imread", lambda f: FakeRaw(preview))
    d = media.decode(data, ".mrw", max_side=100)
    assert (d.taken_at, d.camera) == ("2008-01-02T03:04:05", "Minolta DYNAX 7D")
    # none there either: LibRaw's turn and date
    preview, when = jpeg(tmp_path), datetime(2008, 1, 2, 3, 4, 5).timestamp()
    monkeypatch.setattr(media.rawpy, "imread", lambda f: FakeRaw(preview, flip=6, timestamp=when))
    d = media.decode(data, ".mrw", max_side=1200)
    assert d.taken_at == "2008-01-02T03:04:05" and (d.width, d.height) == (4000, 6000)
    assert d.image.size == (800, 1200) and sum(d.image.getpixel((797, 2))) < 120  # the mark is top-right


@pytest.mark.parametrize("small", [True, False])
def test_a_raw_file_with_only_a_thumbnail_is_demosaiced(monkeypatch, tmp_path, small):
    preview = jpeg(tmp_path, size=(160, 120)) if small else None
    monkeypatch.setattr(media.rawpy, "imread", lambda f: FakeRaw(preview, flip=5))
    d = media.decode(tiff(CAMERA) + bytes(100), ".arw", max_side=100)
    # LibRaw turns its own picture upright, so the EXIF orientation isn't applied again
    assert (d.width, d.height) == (4000, 6000) and d.image.size == (20, 30)


def test_any_raw_kind_is_raw_in_similar_shots():
    members = [{"id": i, "format": fmt, "pixels": 6000 * 4000, "dated": True, "taken_at": "2019-08-17T15:30:00",
                "phash": 0, "kept_at": None, "sharpness": 50.0, "bytes": 1} for i, fmt in ((1, "cr3"), (2, "jpeg"))]
    assert cleanup._mark("raw", members, keep_raw=True)
    assert [m["id"] for m in members if m["tick"]] == [2]


# ---- TIFF: scanners' and photo editors' files, shown through a JPEG preview ----------------------------------------

def _tiff(im, **save) -> bytes:
    out = io.BytesIO()
    im.save(out, "TIFF", **save)
    return out.getvalue()


def test_a_16_bit_scan_is_scaled_not_cut_off_at_white():
    """A 16-bit gray TIFF (what scanners save): mid-gray stays mid-gray, it isn't turned white."""
    gray = Image.new("I;16", (40, 30), 32768)
    d = media.decode(_tiff(gray), ".tif", 2048)
    assert d.format == "tiff" and d.image.mode == "RGB" and (d.width, d.height) == (40, 30)
    assert 110 < d.image.getpixel((5, 5))[0] < 145


def test_cmyk_alpha_and_a_turned_tiff():
    cmyk = media.decode(_tiff(Image.new("CMYK", (30, 20), (0, 255, 255, 0))), ".tiff", 2048)
    r, g, b = cmyk.image.getpixel((3, 3))
    assert r > 200 and g < 60 and b < 60  # red
    see_through = media.decode(_tiff(Image.new("RGBA", (10, 10), (0, 0, 0, 0))), ".tif", 2048)
    assert see_through.image.getpixel((1, 1)) == (255, 255, 255)  # on white, as PNGs are
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Make], exif[ExifTags.Base.Model] = "EPSON", "Perfection V600"
    turned = media.decode(_tiff(Image.new("RGB", (60, 30), "blue"), exif=exif), ".tif", 2048)
    assert turned.image.size == (30, 60) and (turned.width, turned.height) == (30, 60)  # upright
    assert "Perfection V600" in (turned.camera or "")


def test_a_tiff_of_several_pages_is_shown_by_its_first():
    first, second = Image.new("RGB", (20, 20), "green"), Image.new("RGB", (20, 20), "red")
    out = io.BytesIO()
    first.save(out, "TIFF", save_all=True, append_images=[second])
    d = media.decode(out.getvalue(), ".tiff", 2048)
    assert d.image.getpixel((2, 2))[1] > 100 and d.image.getpixel((2, 2))[0] < 60  # green


def test_a_tiff_is_cataloged_with_jpeg_preview_and_thumbnail(cfg, con, library):
    """Browsers can't show TIFF: the photo page and grids use the JPEG preview and thumbnail ingest makes."""
    from fastapi.testclient import TestClient
    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    from lineagebox.web import app as webapp
    from tests.conftest import LAN
    (library / "Scans").mkdir()
    Image.new("RGB", (300, 200), (200, 120, 40)).save(library / "Scans" / "grandma 1952.TIF", "TIFF",
                                                       compression="tiff_lzw")
    scan(con, cfg)
    ingest(con, cfg)
    row = con.execute("""SELECT i.* FROM image i JOIN file f ON f.image_id = i.id
                         WHERE f.path LIKE '%grandma 1952.TIF'""").fetchone()
    assert row is not None and row["format"] == "tiff" and (row["width"], row["height"]) == (300, 200)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    r = client.get(f"/p/{row['sha256']}")  # the preview the photo page shows: a JPEG
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == bytes([255, 216, 255])
    r = client.get(f"/t/{row['sha256']}")  # the grids' thumbnail, as for every photo
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert f'src="/p/{row["sha256"]}"' in client.get(f"/image/{row['id']}").text
    assert writeback.why_not(dict(row)) is None  # it can be turned, in its file too


def test_a_jfif_is_cataloged_as_a_jpeg(cfg, con, library):
    """Windows and browsers save many pictures from the web as .jfif: a JPEG by another name."""
    from fastapi.testclient import TestClient
    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    from lineagebox.web import app as webapp
    from tests.conftest import LAN
    (library / "Saved").mkdir()
    Image.new("RGB", (300, 200), (40, 120, 200)).save(library / "Saved" / "reunion.JFIF", "JPEG")
    scan(con, cfg)
    ingest(con, cfg)
    row = con.execute("""SELECT i.*, f.id AS file_id FROM image i JOIN file f ON f.image_id = i.id
                         WHERE f.path LIKE '%reunion.JFIF'""").fetchone()
    assert row is not None and row["format"] == "jpeg" and (row["width"], row["height"]) == (300, 200)
    r = TestClient(webapp.create_app(cfg), client=LAN).get(f"/original/{row['file_id']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"  # shown, not a download of no kind
    assert uploads.looks_like("reunion.jfif", b"\xff\xd8\xff\xe0") and not uploads.looks_like("x.jfif", b"<html>")


def test_a_tiff_upload_is_checked_by_its_first_bytes():
    assert uploads.looks_like("scan.tif", b"II*\x00\x08\x00\x00\x00") and uploads.looks_like("scan.TIFF", b"MM\x00*")
    assert uploads.looks_like("big.tif", b"II+\x00\x08\x00")  # BigTIFF
    assert not uploads.looks_like("scan.tif", b"\xff\xd8\xff\xe0")


@pytest.mark.parametrize("compression", ["tiff_lzw", "tiff_adobe_deflate", "jpeg", "packbits"])
@pytest.mark.parametrize("orientation, corner", [(1, "top left"), (3, "bottom right"), (6, "top right"),
                                                 (8, "bottom left")])
def test_a_compressed_tiff_is_turned_upright_once(compression, orientation, corner):
    """Pillow turns a TIFF upright as it reads it, whatever its compression: decode() mustn't turn it again."""
    marked = Image.new("RGB", (60, 30), "white")
    marked.paste((0, 0, 0), (0, 0, 8, 8))  # its top left corner, as it is stored
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = orientation
    d = media.decode(_tiff(marked, compression=compression, exif=exif), ".tif", 2048)
    w, h = d.image.size
    assert (w, h) == ((60, 30) if orientation < 5 else (30, 60)) == (d.width, d.height)
    at = {"top left": (2, 2), "top right": (w - 3, 2), "bottom left": (2, h - 3), "bottom right": (w - 3, h - 3)}
    dark = [where for where, xy in at.items() if sum(d.image.getpixel(xy)) < 200]
    assert dark == [corner]


def test_grays_of_more_than_16_bits_and_floats():
    """32-bit grays within 16 bits' range are read as 16-bit; wider ones by their brightest; floats from 0 to 1."""
    assert media.decode(_tiff(Image.new("I", (20, 10), 32768)), ".tif", 2048).image.getpixel((2, 2))[0] in (127, 128)
    wide = Image.new("I", (20, 10), 1 << 20)
    wide.putpixel((0, 0), 1 << 21)  # the brightest: white, the rest half as bright
    d = media.decode(_tiff(wide), ".tif", 2048)
    assert d.image.getpixel((0, 0))[0] == 255 and 120 < d.image.getpixel((5, 5))[0] < 135
    ramp = Image.new("F", (20, 10), 0.5)
    ramp.putpixel((0, 0), 1.0)
    d = media.decode(_tiff(ramp), ".tif", 2048)
    assert d.image.mode == "RGB" and d.image.getpixel((0, 0))[0] == 255 and 120 < d.image.getpixel((5, 5))[0] < 135


def test_a_jpeg_of_any_size_is_read_and_other_kinds_are_refused_in_words(monkeypatch, tmp_path):
    """A phone's 200-megapixel mode: more than Pillow opens by itself, but read at a reduced scale here."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    im, exif = Image.new("RGB", (120, 90), "teal"), Image.Exif()
    exif[ExifTags.Base.Orientation] = 6
    exif[ExifTags.Base.Model] = "Phone"
    path = tmp_path / "a.jpg"
    im.save(path, exif=exif)
    d = media.decode(path.read_bytes(), ".jpg", 48)
    assert (d.width, d.height, d.camera, d.image.size) == (90, 120, "Phone", (36, 48))
    assert check._jpeg(path.read_bytes()) is None  # nor is it damaged
    assert xmp.embedded(path)[1] == 6
    monkeypatch.setattr(media, "MAX_JPEG_PIXELS", 5000)
    with pytest.raises(ValueError, match="10,800 pixels: too large a picture to read"):
        media.decode(path.read_bytes(), ".jpg", 48)
    monkeypatch.undo()
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    im.save(tmp_path / "a.png")
    with pytest.raises(ValueError, match="10,800 pixels: too large"):
        media.decode((tmp_path / "a.png").read_bytes(), ".png", 48)


def test_a_tiff_too_large_to_read_is_refused_before_it_is_decoded(monkeypatch):
    """A scan can say it is huge (a TIFF isn't decoded at a reduced scale, as a JPEG is): refused by its size alone."""
    data = _tiff(Image.new("RGB", (300, 200)), compression="tiff_lzw")
    monkeypatch.setattr(media, "MAX_FULL_PIXELS", 300 * 200 - 1)
    from PIL import TiffImagePlugin
    monkeypatch.setattr(TiffImagePlugin.TiffImageFile, "load", lambda self: pytest.fail("decoded"))
    with pytest.raises(ValueError, match="too large a TIFF"):
        media.decode(data, ".tif", 2048)


def test_big_scans_are_decoded_a_couple_at_a_time(monkeypatch):
    """Ingest decodes on several threads: a big picture that isn't a JPEG takes one of a few places first."""
    import threading
    taken = []

    class Places:
        def __init__(self):
            self.lock = threading.BoundedSemaphore(2)

        def __enter__(self):
            taken.append(True)
            return self.lock.__enter__()

        def __exit__(self, *exc):
            return self.lock.__exit__(*exc)

    monkeypatch.setattr(media, "BIG_PIXELS", 100)
    monkeypatch.setattr(media, "_BIG", Places())
    media.decode(_tiff(Image.new("RGB", (40, 30), "red")), ".tif", 2048)
    assert taken == [True]
    small = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(small, "JPEG")
    media.decode(small.getvalue(), ".jpg", 2048)  # JPEGs are read shrunk: no place needed
    assert taken == [True]
    # ... except a progressive one: the whole picture's coefficients are kept while it is read
    progressive = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(progressive, "JPEG", progressive=True)
    media.decode(progressive.getvalue(), ".jpg", 2048)
    assert taken == [True, True]
    monkeypatch.setattr(media, "MAX_PROGRESSIVE_PIXELS", 40 * 30 - 1)
    with pytest.raises(ValueError, match="too large a progressive JPEG"):
        media.decode(progressive.getvalue(), ".jpg", 2048)
    media.decode(small.getvalue(), ".jpg", 2048)  # a baseline one that size is still read
