"""Photos and videos family members upload from the browser, into their own uploads folder in the photo folders.

Each member's folder is <watched folder>/<uploads folder>/<their person's id> (accounts.upload_folder), so the worker
finds the files like any others. A file comes as the body of one request and is written as it arrives, as a hidden
.part file of its own beside where it goes, and put under its name once it is whole and on the disk: the scan only takes
known photo and video extensions, so a half-written file is never read, and files of one name sent at once never touch
each other's. One left behind by a restart in the middle of an upload is deleted later (clear_leftovers).

Names are cleaned part by part (no folders above, no characters Windows can't have, nothing hidden, no folder the scan
skips), only photo and video types the catalog reads are taken, their first bytes must look like that type (an .html
file named .jpg is refused), and a name already there gets " (2)", unless it is the same file sent again
(already_there): then it is kept once.
"""
import asyncio
import contextlib
import hashlib
import os
import re
import secrets
import shutil
import sqlite3
import time
import zipfile
from pathlib import Path

from lineagebox import errors, tools
from lineagebox.scan import is_ignored

MARGIN = 2 * 2**30  # free space the photo storage keeps after an upload
CHUNK = 1 << 20
ROOM_EVERY = 64 * CHUNK  # how often the free space is looked at again while a file is written
NAME_BYTES = 200  # the longest name kept, in bytes as file systems count them (most allow 255)
LEFT_OVER = 24 * 3600  # seconds since a .part file was last written to: no upload pauses this long
FULL = "The photo storage is nearly full: nothing more can be uploaded for now."
_BAD = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
ASF = b"\x30\x26\xb2\x75\x8e\x66\xcf\x11\xa6\xd9\x00\xaa\x00\x62\xce\x6c"  # Windows Media (.wmv, .wma)
MP3 = [(0, b"ID3"), *((0, b"\xff" + bytes([b])) for b in (0xfb, 0xfa, 0xf3, 0xf2, 0xe3, 0xe2))]  # tags, or a frame
HEAD = 256  # how much of the start of a file is looked at
# What the first bytes of each kind of file look like: (offset, bytes), or a tuple of those that must all be there;
# any one entry will do. Videos and recordings are held to more than their first few bytes: ffmpeg reads them, and
# would read a file whose start says something else as that other kind (video.READS limits which).
_SIGNATURES = {
    **{ext: [(0, b"\xff\xd8\xff")] for ext in (".jpg", ".jpeg", ".jpe", ".jfif")}, ".png": [(0, b"\x89PNG\r\n\x1a\n")],
    # TIFF, and BigTIFF (over 4 GB: big scans)
    **{ext: [(0, b"II*\x00"), (0, b"MM\x00*"), (0, b"II+\x00"), (0, b"MM\x00+")] for ext in (".tif", ".tiff")},
    ".heic": [(4, b"ftyp")], ".heif": [(4, b"ftyp")], ".hif": [(4, b"ftyp")], ".cr3": [(4, b"ftyp")],
    ".orf": [(0, b"IIRO"), (0, b"IIRS"), (0, b"MMOR")], ".rw2": [(0, b"IIU\x00")], ".rwl": [(0, b"IIU\x00")],
    ".raf": [(0, b"FUJIFILM")], ".mrw": [(0, b"\x00MRM")], ".crw": [(6, b"HEAPCCDR")],
    ".iiq": [(0, b"II*\x00"), (0, b"MM\x00*"), (0, b"IIII")],
    # the other raw files are TIFF files
    **{ext: [(0, b"II*\x00"), (0, b"MM\x00*")] for ext in (".nef", ".nrw", ".cr2", ".arw", ".srf", ".sr2", ".dng",
                                                         ".pef", ".srw", ".3fr", ".mos", ".mef", ".erf", ".kdc",
                                                         ".dcr")},
    ".mp4": [(4, b"ftyp")], ".m4v": [(4, b"ftyp")], ".mov": [(4, b"ftyp"), (4, b"moov"), (4, b"wide"), (4, b"mdat"),
                                                             (4, b"free"), (4, b"skip"), (4, b"pnot")],
    ".3gp": [(4, b"ftyp")], ".3g2": [(4, b"ftyp")],
    # AVCHD: 192-byte packets, each a 4-byte time and then the 0x47 every transport stream packet starts with
    **{ext: [((4, b"\x47"), (196, b"\x47"))] for ext in (".mts", ".m2ts")},
    ".avi": [((0, b"RIFF"), (8, b"AVI "))], ".wmv": [(0, ASF)],
    # Matroska, and WebM, which is one kind of it: both start with the EBML header
    ".mkv": [(0, b"\x1a\x45\xdf\xa3")], ".webm": [(0, b"\x1a\x45\xdf\xa3")],
    ".mpg": [(0, b"\x00\x00\x01\xba"), (0, b"\x00\x00\x01\xb3")], ".mpeg": [(0, b"\x00\x00\x01\xba"),
                                                                            (0, b"\x00\x00\x01\xb3")],
    # sound recordings
    ".mp3": MP3, ".aac": [(0, b"\xff\xf1"), (0, b"\xff\xf9"), (0, b"ADIF"), (0, b"ID3"), (4, b"ftyp")],
    ".m4a": [(4, b"ftyp")], ".wav": [((0, b"RIFF"), (8, b"WAVE")), ((0, b"RF64"), (8, b"WAVE"))], ".wma": [(0, ASF)],
    **{ext: [(0, b"OggS")] for ext in (".ogg", ".oga", ".opus")}, ".flac": [(0, b"fLaC"), (0, b"ID3")],
    ".amr": [(0, b"#!AMR")], **{ext: [((0, b"FORM"), (8, b"AIFF")), ((0, b"FORM"), (8, b"AIFC"))]
                                for ext in (".aif", ".aiff")},
    # historical papers (papers.py): PDFs; Word, OpenDocument and Pages files are zips; old Office files (.doc,
    # .wps, .msg) are OLE files; WordPerfect's own. Text and emails have none: see _text().
    ".pdf": [(0, b"%PDF-")], **{ext: [(0, b"PK\x03\x04")] for ext in (".docx", ".odt", ".pages")},
    **{ext: [(0, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")] for ext in (".doc", ".wps", ".msg")},
    ".wpd": [(0, b"\xffWPC")], ".rtf": [(0, b"{\\rtf")],
}
TEXT_KINDS = {".txt", ".eml"}  # held to looking like words, not to their first bytes (_text)
NOT_UPLOADED = {".htm", ".html"}  # a web page may hold scripts: such papers come from the photo folders, not uploads


class Problem(errors.Problem):
    """An upload that can't be taken; the message is shown next to the file."""


class TooBig(Problem):
    status = 413


def size_text(most: int) -> str:
    """An upload limit as people read it: 4 GB, or 10 MB (a demo's, demo.py)."""
    return f"{most // 2**30} GB" if most >= 2**30 and most % 2**30 == 0 else f"{most // 2**20} MB"


def clean_parts(text: str) -> list[str]:
    """A folder or file path as typed or dropped, as safe names: no '..', nothing hidden, no characters Windows
    can't have in a name, each shortened to NAME_BYTES with its extension kept."""
    out = []
    for part in re.split(r"[\\/]+", text):
        if part.strip().startswith(".") and part.strip() != ".":  # "..": a folder above; ".x": a hidden file
            raise Problem("A name can't start with a dot.")
        part = _BAD.sub("", part).strip().rstrip(". ")
        if not part:
            continue
        if part.split(".")[0].lower() in _RESERVED:
            part = f"_{part}"
        out.append(_shorten(part))
    return out


def _shorten(name: str) -> str:
    if len(name.encode()) <= NAME_BYTES:
        return name
    stem, suffix = os.path.splitext(name)
    if len(suffix.encode()) > 16:  # not an extension
        stem, suffix = name, ""
    return stem.encode()[:NAME_BYTES - len(suffix.encode())].decode(errors="ignore").rstrip(". ") + suffix


def wanted(cfg) -> set[str]:
    """The kinds of file that may be uploaded: photos, videos, recordings and papers (papers.py), as the scan reads,
    but web pages (NOT_UPLOADED)."""
    return {*cfg.image_extensions, *cfg.video_extensions, *cfg.audio_extensions, *cfg.document_extensions} - NOT_UPLOADED


def destination(share_root: Path, upload_folder: str, folder: str, path: str, extensions,
                skipped: tuple[str, ...] = ()) -> tuple[Path, str]:
    """Where an uploaded file goes: (the path on the share, the same from the share's root, '/' separated). folder:
    the name the uploader typed for this lot (may be empty); path: the file's own path as picked or dropped. A folder
    the scan would skip (named like one of `skipped`, the ignore_dirs setting, or ending in -Removed) is refused."""
    parts = clean_parts(folder) + clean_parts(path)
    if not parts:
        raise Problem("The file has no name.")
    if Path(parts[-1]).suffix.lower() not in extensions:
        raise Problem(f"{parts[-1]}: only photos, videos, recordings and documents can be uploaded.")
    for part in parts[:-1]:
        if is_ignored(part, skipped) or part.lower().endswith("-removed"):
            raise Problem(f"Photos in a folder called {part} are never shown here: use another name for it.")
    root = (share_root / upload_folder).resolve()
    for _ in range(3):  # in Windows, a path comes out written another way when an upload makes its folder just then
        target = root.joinpath(*parts).resolve()
        if root in target.parents:
            break
    else:
        raise Problem("That file can't go there.")
    target = free_name(target)
    return target, f"{upload_folder}/{target.relative_to(root).as_posix()}"


_COPY_NUMBER = re.compile(r"^(.*) \((\d+)\)$")


def free_name(target: Path) -> Path:
    """target, or "name (2).jpg" and so on when it is taken."""
    return next(name for name in _names(target) if not name.exists())


def _names(target: Path):
    """target, then "name (2).jpg", "name (3).jpg" and so on. One that is numbered already, with the "name.jpg" it was
    numbered for beside it, goes on from its number, so that already_there finds them all."""
    yield target
    stem, n = target.stem, 1
    if (m := _COPY_NUMBER.match(stem)) and target.with_name(f"{m[1]}{target.suffix}").exists():
        stem, n = m[1], int(m[2])
    while True:
        n += 1
        yield target.with_name(f"{stem} ({n}){target.suffix}")


def already_there(target: Path) -> Path | None:
    """The file target's name was taken by (free_name's "beach.jpg" for "beach (2).jpg", or a lower number), when it
    holds the same bytes: the same photo sent again, shared twice from a phone's gallery or picked again after a
    dropped connection. None when there is none: then it is another photo of the same name."""
    m = _COPY_NUMBER.match(target.stem)
    if not m:
        return None
    size = target.stat().st_size
    for n in range(1, int(m[2])):
        other = target.with_name(f"{m[1]}{target.suffix}" if n == 1 else f"{m[1]} ({n}){target.suffix}")
        with contextlib.suppress(OSError):  # gone while it is compared: another upload of the same photo, kept once
            if other.is_file() and other.stat().st_size == size and _digest(other) == _digest(target):
                return other
    return None


def _digest(path: Path) -> bytes:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.digest()


def _text(name: str, head: bytes) -> bool:
    """A text file or an email: words, not a program's bytes (no NUL bytes but in UTF-16), and an email starts with
    its first header ("From: ...", "Received: ...")."""
    utf16 = head.startswith((b"\xff\xfe", b"\xfe\xff"))
    if not head or (b"\x00" in head and not utf16):
        return False
    if Path(name).suffix.lower() == ".eml":
        return bool(re.match(rb"[!-9;-~]+:", head.lstrip(b"\xef\xbb\xbf")))
    return True


def looks_like(name: str, head: bytes) -> bool:
    if Path(name).suffix.lower() in TEXT_KINDS:
        return _text(name, head)

    def fits(entry) -> bool:
        return all(head[at:at + len(sig)] == sig for at, sig in (entry if isinstance(entry[0], tuple) else [entry]))
    return any(fits(entry) for entry in _SIGNATURES.get(Path(name).suffix.lower(), []))


def _room(folder: Path, need: int) -> None:
    if shutil.disk_usage(folder).free < need + MARGIN:
        raise Problem(FULL)


async def receive(chunks, target: Path, most: int, expected: int = 0) -> Path:
    """Write the chunks (an async iterator of bytes) to target, through a .part file of its own. Returns the path it was
    kept as: target, or the next free name when another file took that meanwhile. By then it is on the disk, so whoever
    sent it may delete theirs. Raises Problem (nothing kept) when it is too big, not the type its name says, or the disk
    it goes on is too full for `expected` bytes (the size the browser gave, if any) and MARGIN, then or while it is
    written. The disk is written in a thread: a slow one (a USB drive, a network share) keeps the web app answering
    everyone else meanwhile."""
    made = await asyncio.to_thread(_make_folder, target.parent)
    await asyncio.to_thread(_room, target.parent, expected)
    part = target.with_name(f".upload-{secrets.token_hex(6)}.part")  # short: a long name leaves little room on Windows
    size, looked, head, checked = 0, 0, b"", False
    writing = open(part, "xb")  # outside the try: what is deleted when it fails is this upload's file, never another's
    try:
        with writing as f:
            async for chunk in chunks:
                if not chunk:
                    continue
                size += len(chunk)
                if size > most:
                    raise TooBig(f"{target.name} is over {size_text(most)}, the most one upload may be.")
                if not checked:
                    head += chunk[:HEAD - len(head)]
                    if len(head) >= HEAD:
                        if not looks_like(target.name, head):
                            raise Problem(f"{target.name} isn't a {target.suffix.lstrip('.').upper()} file.")
                        checked = True
                await asyncio.to_thread(f.write, chunk)
                if size - looked >= ROOM_EVERY:
                    await asyncio.to_thread(_room, part.parent, 0)
                    looked = size
            await asyncio.to_thread(_on_disk, f)
        if size == 0:
            raise Problem(f"{target.name} is empty.")
        if not checked and not looks_like(target.name, head):
            raise Problem(f"{target.name} isn't a {target.suffix.lstrip('.').upper()} file.")
        return await asyncio.to_thread(_keep, part, target, made)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def _make_folder(folder: Path) -> list[Path]:
    """The folder made, with those above it. Returns the folders that got a new one in them."""
    into = [p.parent for p in (folder, *folder.parents) if not p.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    return into


def _on_disk(f) -> None:
    f.flush()
    os.fsync(f.fileno())


def _keep(part: Path, target: Path, made: list[Path]) -> Path:
    """part put under target's name, or the next free one: only one upload can have a name, however many of one name end
    at the same moment. made: folders to have on the disk with it."""
    for name in _names(target):
        try:
            _put(part, name)
        except FileExistsError:
            continue
        for folder in {name.parent, *made}:
            tools.sync_folder(folder)
        return name


def _put(part: Path, name: Path) -> None:
    """part under a name no other file has (FileExistsError when one does), whole from the first moment: the worker may
    be reading the folder just then."""
    if os.name == "nt":
        os.rename(part, name)  # refused there when the name is taken
        return
    try:
        os.link(part, name)
    except FileExistsError:
        raise
    except OSError:  # a disk or share without second names (exFAT, some shares): the name is taken by an empty file
        open(name, "xb").close()
        try:
            os.replace(part, name)
        except BaseException:
            with contextlib.suppress(OSError):
                name.unlink()
            raise
    else:
        part.unlink()


def clear_leftovers(con: sqlite3.Connection, share_root: Path, root: str) -> int:
    """Delete the .part files that uploads left behind (LineageBox stopped or updated in the middle of one), under root
    (the uploads folder) and the accounts' own folders. Returns how many."""
    folders = {root, *(f for (f,) in con.execute("SELECT upload_folder FROM account WHERE upload_folder IS NOT NULL"))}
    done, old = 0, time.time() - LEFT_OVER
    for folder in folders:
        for at, _, names in os.walk(share_root / folder):
            for name in names:
                if not name.startswith(".") or not name.endswith(".part") or name.startswith(".lineagebox-"):
                    continue  # (a photo LineageBox was writing into when it stopped: writeback.py settles those)
                path = Path(at, name)
                with contextlib.suppress(OSError):
                    if path.stat().st_mtime < old:
                        path.unlink()
                        done += 1
    return done


class _Pipe:
    """What zipfile writes into: kept until taken, so the zip goes out as it is made."""

    def __init__(self):
        self.buf, self.pos = bytearray(), 0

    def write(self, data) -> int:
        self.buf += data
        self.pos += len(data)
        return len(data)

    def tell(self) -> int:
        return self.pos

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


def zip_stream(files, first: tuple[str, bytes] | None = None, zip64: bool = True):
    """A zip of (path, name in the zip) made as it is sent: stored, not compressed (photos and videos are already),
    ZIP64 so that videos over 4 GB fit (zip64 False: for genealogy programs, which may not read it). first: a file
    made in memory, (name, contents), put before the others. Files gone meanwhile are left out. A path that is bytes is
    a file made in memory too (a photo's XMP sidecar, beside it)."""
    pipe = _Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        if first:
            z.writestr(first[0], first[1])
            yield pipe.take()
        for path, name in files:
            if isinstance(path, (bytes, bytearray)):
                z.writestr(zipfile.ZipInfo(name, date_time=time.localtime()[:6]), path)
                yield pipe.take()
                continue
            try:
                src = open(path, "rb")
            except OSError:
                continue
            with src:
                when = time.localtime(max(os.fstat(src.fileno()).st_mtime, 315532800))[:6]  # zip dates start in 1980
                with z.open(zipfile.ZipInfo(name, date_time=when), "w", force_zip64=zip64) as dst:
                    while chunk := src.read(CHUNK):
                        dst.write(chunk)
                        yield pipe.take()
            yield pipe.take()
    yield pipe.take()
