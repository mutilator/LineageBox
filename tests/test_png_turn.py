"""A PNG turned by its picture (png_turn.py): every pixel kept, everything else in the file kept, upright."""
import io
import zlib

import pytest
from PIL import Image, ImageCms, PngImagePlugin

from lineagebox import png_turn

ORIENTATION = 0x0112


def sideways() -> Image.Image:
    """300 x 200, its left half dark, to see where it goes."""
    im = Image.new("RGB", (300, 200), (220, 220, 220))
    im.paste((0, 0, 0), (0, 0, 150, 200))
    im.paste((200, 30, 30), (0, 0, 20, 20))  # a red corner at the top left: a turn and a flip look different
    return im


def png(im: Image.Image, **options) -> bytes:
    out = io.BytesIO()
    im.save(out, "PNG", **options)
    return out.getvalue()


def chunk_types(data: bytes) -> list[bytes]:
    return [cid for cid, _ in png_turn._chunks(data)]


@pytest.mark.parametrize("kind", ["RGB", "RGBA", "L", "LA", "1", "I;16", "P", "P;4", "P transparent", "L;2",
                                  "RGB transparent"])
def test_every_kind_of_png_comes_back_exactly(kind):
    im = sideways()
    data = {"RGB": lambda: png(im), "RGBA": lambda: png(im.convert("RGBA")), "L": lambda: png(im.convert("L")),
            "LA": lambda: png(im.convert("LA")), "1": lambda: png(im.convert("1")),
            "I;16": lambda: png(im.convert("L").point(lambda v: v * 250).convert("I;16")),
            "P": lambda: png(im.convert("P", palette=Image.Palette.ADAPTIVE, colors=200)),
            "P;4": lambda: png(im.convert("P", palette=Image.Palette.ADAPTIVE, colors=8), bits=4),
            "P transparent": lambda: png(im.convert("P", palette=Image.Palette.ADAPTIVE, colors=8), transparency=1),
            "L;2": lambda: png(im.convert("L").point(lambda v: v // 64 * 85), bits=2),
            "RGB transparent": lambda: png(im, transparency=(0, 0, 0))}[kind]()
    out = png_turn.turned(data, 90)
    before, after = Image.open(io.BytesIO(data)), Image.open(io.BytesIO(out))
    assert after.size == (200, 300) and after.mode == before.mode
    assert after.tobytes() == before.transpose(Image.Transpose.ROTATE_270).tobytes()  # a quarter clockwise
    assert after.info.get("transparency") == before.info.get("transparency")
    assert png_turn._chunks(out)[0][1][8:10] == png_turn._chunks(data)[0][1][8:10]  # the same bits and colors


def test_everything_else_in_the_file_is_kept():
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "Grandma's birthday")
    info.add_itxt("Title", "Am Strand", lang="de", tkey="Beach")
    info.add(b"tIME", bytes([7, 210, 6, 1, 12, 0, 0]))
    info.add(b"prVt", b"safe to copy")  # a chunk nobody knows, safe to copy by its last letter
    info.add(b"prVT", b"not safe")      # and one that isn't: it may depend on the picture
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    data = png(sideways(), pnginfo=info, dpi=(300, 150), icc_profile=icc)
    out = png_turn.turned(data, 270)
    after = Image.open(io.BytesIO(out))
    after.load()
    assert after.text["Comment"] == "Grandma's birthday" and after.text["Title"] == "Am Strand"
    assert after.info["icc_profile"] == icc
    assert [round(d) for d in after.info["dpi"]] == [150, 300]  # a quarter turn: the pixels' width and height swap
    kept = chunk_types(out)
    assert b"tIME" in kept and b"prVt" in kept and b"prVT" not in kept
    assert kept.index(b"iCCP") < kept.index(b"IDAT")
    assert [round(d) for d in Image.open(io.BytesIO(png_turn.turned(data, 180))).info["dpi"]] == [300, 150]


def raw_profile(exif: bytes) -> str:
    """ImageMagick's copy of the EXIF in a text chunk: a blank line, its name, its length, then lines of hex."""
    digits = exif.hex()
    return "\nexif\n" + f"{len(exif):8d}\n" + "\n".join(digits[i:i + 72] for i in range(0, len(digits), 72)) + "\n"


def xmp(orientation: int) -> str:
    return ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            '<rdf:Description xmlns:tiff="http://ns.adobe.com/tiff/1.0/" '
            f'tiff:Orientation="{orientation}"/></rdf:RDF></x:xmpmeta>')


def exif_by_hand(orientation: int, kind: int) -> bytes:
    """EXIF whose one entry is the orientation, as a SHORT (3) or a LONG (4)."""
    value = orientation.to_bytes(2 if kind == 3 else 4, "big").ljust(4, b"\0")
    entry = ORIENTATION.to_bytes(2, "big") + kind.to_bytes(2, "big") + (1).to_bytes(4, "big") + value
    return b"MM\0*" + (8).to_bytes(4, "big") + (1).to_bytes(2, "big") + entry + bytes(4)


@pytest.mark.parametrize("where", ["exif", "exif long", "xmp", "xmp compressed", "raw profile"])
def test_a_png_shown_turned_is_turned_from_how_it_is_shown(where):
    """Its orientation (6: shown a quarter clockwise) is in the EXIF, the XMP or ImageMagick's copy of the EXIF: the
    turn goes on from how it is shown, and every one of them says upright after it."""
    exif = Image.Exif()
    exif[ORIENTATION] = 6
    info = PngImagePlugin.PngInfo()
    options = {"pnginfo": info}
    if where == "exif":
        options["exif"] = exif
    elif where == "exif long":  # as Android writes it
        options["exif"] = exif_by_hand(6, 4)
    elif where.startswith("xmp"):
        info.add_itxt("XML:com.adobe.xmp", xmp(6), zip=where == "xmp compressed")
    else:
        info.add_text("Raw profile type exif", raw_profile(exif.tobytes()), zip=True)
    data = png(sideways(), **options)
    with Image.open(io.BytesIO(data)) as im:
        assert im.getexif().get(ORIENTATION) == 6  # as media.decode reads it
        shown = im.transpose(Image.Transpose.ROTATE_270)

    out = png_turn.turned(data, 90)
    after = Image.open(io.BytesIO(out))
    after.load()
    assert after.getexif().get(ORIENTATION, 1) == 1
    assert after.tobytes() == shown.transpose(Image.Transpose.ROTATE_270).tobytes()  # upside down, as shown then
    if where.startswith("xmp"):
        assert 'tiff:Orientation="1"' in after.info["XML:com.adobe.xmp"]
    if where == "raw profile":
        text = after.info["Raw profile type exif"]
        assert text.split("\n")[:3] == raw_profile(exif.tobytes()).split("\n")[:3]  # its lines as they were


def test_an_android_screenshot_is_turned():
    """Android writes 0 (not known) as a LONG for a screenshot's orientation, which shows it as it is: the turn says 1."""
    data = png(sideways(), exif=exif_by_hand(0, 4))
    out = Image.open(io.BytesIO(png_turn.turned(data, 90)))
    out.load()
    assert out.getexif()[ORIENTATION] == 1 and out.size == (200, 300)
    assert out.tobytes() == sideways().transpose(Image.Transpose.ROTATE_270).tobytes()


def png_by_hand(depth: int, kind: int, channels: int, extra: list[tuple[bytes, bytes]] = ()) -> bytes:
    """A small PNG made chunk by chunk, of a kind Pillow doesn't write."""
    size = 4
    row = b"\0" + bytes(range(size * channels * depth // 8))
    header = size.to_bytes(4, "big") * 2 + bytes([depth, kind, 0, 0, 0])
    chunks = [(b"IHDR", header), *extra, (b"IDAT", zlib.compress(row * size)), (b"IEND", b"")]
    return png_turn.MAGIC + b"".join(png_turn._chunk(cid, d) for cid, d in chunks)


def test_what_cant_be_turned_without_losing_something():
    with pytest.raises(png_turn.CantTurn, match="16 bits"):  # Pillow reads 8 of them
        png_turn.turned(png_by_hand(16, 2, 3), 90)
    assert Image.open(io.BytesIO(png_by_hand(8, 2, 3))).size == (4, 4)  # the same, 8 bits a color, is a picture
    png_turn.turned(png_by_hand(8, 2, 3), 90)

    moving = io.BytesIO()
    sideways().save(moving, "PNG", save_all=True, append_images=[sideways().convert("L").convert("RGB")])
    with pytest.raises(png_turn.CantTurn, match="moving"):  # Pillow would keep its first frame only
        png_turn.turned(moving.getvalue(), 90)

    data = png(sideways())
    with pytest.raises(png_turn.CantTurn, match="damaged"):  # cut off: Pillow, as media.py sets it, reads it anyway
        png_turn.turned(data[:len(data) // 2], 90)
    with pytest.raises(png_turn.CantTurn, match="damaged"):  # a byte gone wrong in its picture
        png_turn.turned(data[:60] + bytes([data[60] ^ 1]) + data[61:], 90)
    with pytest.raises(png_turn.CantTurn, match="isn't a PNG"):
        png_turn.turned(b"\xff\xd8\xff" + data, 90)
