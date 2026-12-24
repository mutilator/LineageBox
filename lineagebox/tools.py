"""Running the programs LineageBox uses (ffmpeg and ffprobe for videos, ExifTool for writing photo files), so that a
program that fails, hangs or isn't there is reported the same way, in a sentence, from every one of them. And one call
of the system's own: having a file's name on the disk (sync_folder).
"""
import contextlib
import os
import subprocess
from pathlib import Path


class Error(Exception):
    """The program could not read or write this file: it is damaged, or not one the program knows. The message is the
    program's own last line about it."""


class Unavailable(Error):
    """The program isn't there (or can't be run): nothing is wrong with the file."""


class TimedOut(Error):
    """The program took longer than it should: a slow disk or share, or a file it struggles with. Tried again later."""


def sync_folder(folder: Path) -> None:
    """Have the names in a folder on the disk now, as os.fsync has a file's bytes: a file just renamed into place is
    otherwise gone after a power cut, name and all. Windows has no such call, and some shares refuse it: the names are
    then written down when the system sees fit."""
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def run(args: list[str], timeout: float | None = 300, nice: bool = False, to=None,
        said: list[str] | None = None) -> bytes:
    """What the program (args[0]) writes out. nice: at a lower priority, for long work on a machine that also serves
    the site. to: an open file its output goes to instead, when it is too much to hold in memory. said: gets the lines
    it wrote about its work, for what it gets over but the caller should know."""
    name = Path(args[0]).name
    if nice and hasattr(os, "nice"):
        args = ["nice", "-n", "10", *args]
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE if to is None else to, stderr=subprocess.PIPE, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except OSError as e:
        raise Unavailable(f"{name} could not be run: {e.strerror or e}") from None
    except subprocess.TimeoutExpired:
        raise TimedOut(f"{name} took over {timeout:.0f} s") from None
    message = p.stderr.decode("utf-8", "replace").strip().splitlines()
    if said is not None:
        said += message
    if p.returncode:
        raise Error(message[-1] if message else f"{name} stopped with exit code {p.returncode}")
    return p.stdout or b""
