"""Turning a PNG's picture itself, for Cleanup → Turned photos and a photo's page (orientation.turn, writeback.py).

A JPEG, TIFF or NEF is turned by its orientation tag, the way a camera marks a photo it took sideways, and other
programs show it that way. Many programs ignore that tag in a PNG, so a PNG is turned by its picture: its pixels are
turned and saved again. A PNG keeps every pixel exactly (it isn't squeezed with losses, as a JPEG is), so nothing of the
picture is lost.

Pillow turns the pixels and writes them; everything else in the file is copied from it as it was, in its order: the
color profile, the text (captions, XMP), the EXIF and the times. What says the picture is shown turned (an orientation
in the EXIF, the XMP or ImageMagick's copy of the EXIF) is set to upright, as the picture now is, and a quarter turn
swaps the width and height of a pixel (pHYs). A chunk this doesn't know is copied only when the PNG standard says it
may be once the picture is changed (a lower case last letter).

The new file is read back before it is used: it must hold the same pixels as Pillow turned, upright, or it isn't
written. Pillow reads a color PNG of 16 bits a color as 8, and only the first frame of a moving one, so those are
refused, as is a file that looks damaged (Pillow, as media.py sets it, would read a cut-off file without a word).
"""
import io
import re
import zlib

from PIL import Image, ImageOps

MAGIC = b"\x89PNG\r\n\x1a\n"
ORIENTATION = 0x0112
_TURNS = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,  # clockwise: Pillow's ROTATE_90 turns
          270: Image.Transpose.ROTATE_90}                                   # counter-clockwise
# copied as they are, whichever way the picture is: color, brightness, suggested palettes, the time it was changed
_KEEP = {b"iCCP", b"gAMA", b"cHRM", b"sRGB", b"cICP", b"mDCV", b"cLLI", b"sPLT", b"tIME"}
_SAME_KIND = {b"sBIT", b"bKGD", b"hIST"}  # go with the pixels' depth, colors and palette: kept while Pillow keeps those
_TEXT = {b"tEXt", b"zTXt", b"iTXt"}
_PICTURE = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"}  # Pillow writes its own
_RAW_EXIF = {b"Raw profile type exif", b"Raw profile type APP1"}  # ImageMagick's copy of the EXIF, in hex
_XMP_ORIENTATION = re.compile(rb"""(tiff:Orientation(?:="|='|>)\s*)[0-9]""")
_HEX = frozenset(b"0123456789abcdefABCDEF")
_STRIP = 512  # rows compared at a time when the new file is read back, so a big scan isn't copied whole twice more


class CantTurn(ValueError):
    """Why this PNG can't be turned here, in words for the page."""


def turned(data: bytes, degrees: int) -> bytes:
    """This PNG with its picture turned clockwise by 90, 180 or 270 degrees from how it is shown (after any
    orientation it has), and marked upright. Raises CantTurn."""
    chunks = _chunks(data)
    depth, kind = chunks[0][1][8], chunks[0][1][9]
    if any(cid == b"acTL" for cid, _ in chunks):
        raise CantTurn("A moving PNG can't be turned here.")
    if depth == 16 and kind != 0:
        raise CantTurn("A PNG with 16 bits a color can't be turned here without losing some of its colors.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            shown = im.getexif().get(ORIENTATION, 1)
            ImageOps.exif_transpose(im, in_place=True)  # as it is shown (media.decode turns it the same way)
            picture = im.transpose(_TURNS[degrees])
        out = io.BytesIO()
        # no color profile from Pillow (the file's own is copied); 1, 2 and 4 bits a pixel stay so
        picture.save(out, "PNG", icc_profile=None, **({"bits": depth} if depth < 8 else {}))
    except (OSError, ValueError, Image.DecompressionBombError):
        raise CantTurn("Its picture couldn't be read, so it was left as it is.") from None
    made = _chunks(out.getvalue())
    new = {cid: [d for c, d in made if c == cid] for cid in _PICTURE}
    plte = [d for c, d in chunks if c == b"PLTE"]
    same_kind = made[0][1][8:10] == chunks[0][1][8:10] and (kind != 3 or new[b"PLTE"] == plte)
    swap = (shown in (5, 6, 7, 8)) != (degrees in (90, 270))  # whether its width and height trade places

    body = [(b"IHDR", new[b"IHDR"][0])]
    for cid, chunk in chunks[1:-1]:
        if cid == b"PLTE":
            body += [(cid, d) for d in new[b"PLTE"]] if kind == 3 else [(cid, chunk)]  # else a suggested palette
        elif cid == b"IDAT":
            if new[b"IDAT"]:  # the picture where its first part was, its transparent color just before it
                body += [(b"tRNS", d) for d in new[b"tRNS"]] + [(cid, d) for d in new[b"IDAT"]]
                new[b"IDAT"] = []
        elif cid == b"pHYs":
            body.append((cid, chunk[4:8] + chunk[:4] + chunk[8:] if swap else chunk))
        elif cid == b"eXIf":
            body.append((cid, _upright_exif(chunk)))
        elif cid in _TEXT:
            body.append((cid, _upright_text(cid, chunk)))
        elif cid in _KEEP or (cid in _SAME_KIND and same_kind) or (cid not in _PICTURE | _SAME_KIND
                                                                   and cid[3:4].islower()):
            body.append((cid, chunk))
    result = MAGIC + b"".join(_chunk(cid, d) for cid, d in body) + _chunk(b"IEND", b"")

    try:
        with Image.open(io.BytesIO(result)) as check:
            check.load()
            same = (check.getexif().get(ORIENTATION, 1) == 1 and _same_picture(check, picture))
    except (OSError, ValueError):
        same = False
    if not same:
        raise CantTurn("It couldn't be turned without changing its picture, so it was left as it is.")
    return result


def _upright_exif(exif: bytes) -> bytes:
    """These EXIF bytes (a TIFF header and its first directory, maybe after "Exif\\0\\0") with the orientation set to
    upright; anything else, or EXIF this can't follow, as it was."""
    start = 6 if exif.startswith(b"Exif\0\0") else 0
    order = {b"II": "little", b"MM": "big"}.get(exif[start:start + 2])
    if order is None:
        return exif
    out = bytearray(exif)
    at = start + int.from_bytes(exif[start + 4:start + 8], order)
    for n in range(int.from_bytes(exif[at:at + 2], order)):
        entry = at + 2 + 12 * n
        if len(exif) >= entry + 12 and int.from_bytes(exif[entry:entry + 2], order) == ORIENTATION:
            # held in the entry itself: a SHORT, as cameras write it, or a LONG, as Android writes it (0 in screenshots)
            if size := {3: 2, 4: 4}.get(int.from_bytes(exif[entry + 2:entry + 4], order)):
                out[entry + 8:entry + 8 + size] = (1).to_bytes(size, order)
    return bytes(out)


def _upright_text(cid: bytes, chunk: bytes) -> bytes:
    """A text chunk with any orientation in it set to upright: the XMP's, or the one in ImageMagick's hex copy of the
    EXIF. Other text, and text this can't read, is as it was."""
    keyword, _, rest = chunk.partition(b"\0")
    if keyword != b"XML:com.adobe.xmp" and keyword not in _RAW_EXIF:
        return chunk
    try:
        if cid == b"tEXt":
            head, text, packed = b"", rest, False
        elif cid == b"zTXt":  # its compression method, then the text, compressed
            head, text, packed = rest[:1], zlib.decompress(rest[1:]), True
        else:  # iTXt: compressed or not, the method, a language and a translated keyword, then the text
            language, _, after = rest[2:].partition(b"\0")
            translated, _, text = after.partition(b"\0")
            head, packed = rest[:2] + language + b"\0" + translated + b"\0", rest[:1] == b"\1"
            text = zlib.decompress(text) if packed else text
    except (IndexError, zlib.error):
        return chunk
    fixed = _XMP_ORIENTATION.sub(rb"\g<1>1", text) if keyword == b"XML:com.adobe.xmp" else _upright_hex(text)
    if fixed == text:
        return chunk
    return keyword + b"\0" + head + (zlib.compress(fixed) if packed else fixed)


def _upright_hex(text: bytes) -> bytes:
    """ImageMagick's copy of the EXIF (a blank line, its name, its length, then lines of hex), upright: only the
    digits that change are written, so its lines stay as they were."""
    lines = text.split(b"\n", 3)
    if len(lines) < 4:
        return text
    start = len(text) - len(lines[3])
    digits = [start + i for i, c in enumerate(lines[3]) if c in _HEX]
    try:
        exif = bytes.fromhex(bytes(text[i] for i in digits).decode())
    except ValueError:
        return text
    upright = _upright_exif(exif)
    out = bytearray(text)
    for n in (n for n in range(len(exif)) if exif[n] != upright[n]):
        out[digits[2 * n]], out[digits[2 * n + 1]] = upright[n:n + 1].hex().encode()
    return bytes(out)


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """A PNG's chunks, (type, data), from IHDR to IEND; CantTurn when it isn't whole."""
    damaged = CantTurn("Its file looks damaged, so it was left as it is.")
    if not data.startswith(MAGIC):
        raise CantTurn("It isn't a PNG inside, so it was left as it is.")
    out, at = [], len(MAGIC)
    while at + 12 <= len(data):
        size, cid = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
        chunk, crc = data[at + 8:at + 8 + size], data[at + 8 + size:at + 12 + size]
        if len(crc) < 4 or zlib.crc32(cid + chunk) != int.from_bytes(crc, "big"):
            raise damaged
        out.append((cid, chunk))
        at += 12 + size
        if cid == b"IEND":
            break
    if not out or out[0][0] != b"IHDR" or len(out[0][1]) != 13 or out[-1][0] != b"IEND":
        raise damaged
    return out


def _chunk(cid: bytes, data: bytes) -> bytes:
    return len(data).to_bytes(4, "big") + cid + data + zlib.crc32(cid + data).to_bytes(4, "big")


def _same_picture(a: Image.Image, b: Image.Image) -> bool:
    """The same pixels, palette and transparent color, compared a strip at a time."""
    if (a.mode, a.size, a.getpalette(), a.info.get("transparency")) != \
            (b.mode, b.size, b.getpalette(), b.info.get("transparency")):
        return False
    return all(a.crop((0, y, a.width, y + _STRIP)).tobytes() == b.crop((0, y, b.width, y + _STRIP)).tobytes()
               for y in range(0, a.height, _STRIP))
