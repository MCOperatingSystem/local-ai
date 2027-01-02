# SPDX-License-Identifier: GPL-3.0-or-later
"""Reading .zip files (and what is one inside, like .jar and .epub). A file in one has a path like ~/a.zip/folder/b.txt,
also when there's a zip in the zip.

A zip can come from anyone. So nothing is unpacked to where it says: one file at a time is read, and where a program
needs a real file it gets a temporary one with a name of ours. A few KB can also unpack to terabytes, so every read has
a limit that doesn't trust the sizes the zip gives."""

import contextlib
import lzma
import os
import re
import shutil
import tempfile
import zipfile
import zlib

ROWS = 5000                   # so many names are listed
ONE = 50_000_000              # the biggest file that's read out of one
INNER = 200_000_000           # the biggest zip in a zip
NAMES = 50_000_000            # bytes of names in one: about half a million files
DEEP = 4                      # zips in zips in zips
TRIES = 400                   # so many files are looked at to show what's in them
BROKEN = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, OSError, NotImplementedError, RuntimeError, ValueError)


def split(path):
    """(the zip, what's asked for in it or "") for a path to or into one, else None."""
    top, rest = path, []
    while not os.path.lexists(top):
        up, name = os.path.split(top)
        if up == top or not name:
            return None
        top = up
        rest.insert(0, name)
    if not os.path.isfile(top):
        return None
    try:
        with open(top, "rb") as f:
            # ("PK\5\6": one with nothing in it)
            if f.read(4) not in (b"PK\3\4", b"PK\5\6") and not (top.lower().endswith(".zip") and zipfile.is_zipfile(top)):
                return None
    except OSError:
        return None
    return top, "/".join(rest)


def _clean(name):
    """A name as it's shown and asked for: no way out of the zip, and nothing that looks like a new line."""
    name = "".join(c if c.isprintable() else "?" for c in name.replace("\\", "/"))
    return "/".join(p for p in name.split("/") if p not in ("", ".", ".."))


def _size(n):
    for unit in ("bytes", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


class Place:
    """A file or folder in an open zip. name: its whole path in there ("" for the zip itself)."""

    def __init__(self, z, name, prefix, files, info=None):
        self.zip, self.name, self.files, self.info = z, name, files, info
        self.prefix = prefix      # the folder in this zip, with a / behind it

    def rows(self):
        return [f"{n[len(self.prefix):]}  ({_size(i.file_size)}{', locked' if i.flag_bits & 1 else ''})"
                for n, i in self.files.items() if n.startswith(self.prefix)]

    def listing(self, most=ROWS):
        rows = self.rows()
        more = f"\n…and {len(rows) - most} more" if len(rows) > most else ""
        return ("\n".join(rows[:most]) or "(empty)") + more

    def copy(self, info, to, most):
        """One file of it, written to an open file."""
        if info.flag_bits & 1:
            raise ValueError("it's locked with a password")
        left = most
        try:
            with self.zip.open(info) as f:
                while data := f.read(1 << 16):
                    left -= len(data)
                    if left < 0:
                        raise ValueError(f"it's bigger than {_size(most)} when it's unpacked")
                    to.write(data)
        except NotImplementedError as e:
            raise ValueError("it's packed in a way that can't be read here") from e
        except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, RuntimeError) as e:
            raise ValueError("it's damaged") from e
        to.flush()

    @contextlib.contextmanager
    def file(self, info=None):
        """A temporary copy of one file, for what can only read real files. Only the ending of its name is kept."""
        info = info or self.info
        end = os.path.splitext(_clean(info.filename))[1]
        folder = tempfile.mkdtemp(prefix="mcos-zip-")
        try:
            path = os.path.join(folder, "file" + (end if re.fullmatch(r"\.\w{1,10}", end) else ""))
            with open(path, "xb") as f:
                self.copy(info, f, ONE)
            yield path
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class TooMany(ValueError):
    pass


def _names(path):
    """How many bytes the list of names takes: zipfile reads all of it at once."""
    with open(path, "rb") if isinstance(path, str) else contextlib.nullcontext(path) as f:
        end = zipfile._EndRecData(f)
        f.seek(0)
    return end[5] if end else 0


@contextlib.contextmanager
def at(path, name="", _before="", _deep=1):
    """The Place of something in a zip; ValueError with a plain reason."""
    try:
        if _names(path) > NAMES:
            raise TooMany("there are too many files in this zip")
        z = zipfile.ZipFile(path)
    except TooMany:
        raise
    except BROKEN as e:
        raise ValueError("this zip file is damaged or not finished downloading") from e
    with z:
        files = {c: i for i in z.infolist() if not i.is_dir() and (c := _clean(i.filename))}
        name = _clean(name)
        if not name:
            yield Place(z, _before, "", files)
            return
        found = name if name in files else None
        if not found and not any(n.startswith(name + "/") for n in files):
            # a zip in it, or only the end of the path (small AIs leave the first folder out)
            parts = name.split("/")
            inner = next((p for i in range(1, len(parts)) if (p := "/".join(parts[:i])) in files), None)
            if inner:
                if _deep >= DEEP:
                    raise ValueError("there are too many zips in each other")
                with tempfile.TemporaryFile() as f:
                    Place(z, inner, "", files).copy(files[inner], f, INNER)
                    f.seek(0)
                    if not zipfile.is_zipfile(f):
                        raise ValueError(f"{inner} in the zip isn't a folder or a zip")
                    f.seek(0)
                    with at(f, name[len(inner) + 1:], f"{_before}{inner}/", _deep + 1) as place:
                        yield place
                return
            ends = [n for n in files if ("/" + n.lower()).endswith("/" + name.lower())]
            if len(ends) != 1:
                raise ValueError(f"there's no {name} in the zip" + (
                    ". Did you mean one of these? " + ", ".join(ends[:10]) if ends else ""))
            found = ends[0]
        if not found:
            yield Place(z, _before + name, name + "/", files)
            return
        if files[found].filename.lower().endswith(".zip") and not files[found].flag_bits & 1:
            if _deep >= DEEP:
                raise ValueError("there are too many zips in each other")
            with tempfile.TemporaryFile() as f:
                Place(z, found, "", files).copy(files[found], f, INNER)
                f.seek(0)
                with at(f, "", _before + found, _deep + 1) as place:
                    yield place
            return
        yield Place(z, _before + found, "", files, files[found])


def texts(place, most, skip=lambda name: False):
    """(the texts of the files in a zip, up to most letters together; the names of those that are left out)."""
    out, left = [], []
    for n, (name, i) in enumerate(place.files.items()):
        if n >= TRIES or most <= 0:
            left += list(place.files)[n:]
            break
        text = None
        # (a letter takes up to 4 bytes)
        if i.file_size <= most * 4 and not skip(name):
            with contextlib.suppress(*BROKEN), tempfile.SpooledTemporaryFile(1 << 20) as f:
                place.copy(i, f, most * 4)
                f.seek(0)
                raw = f.read()
                text = None if b"\0" in raw[:8000] else raw.decode("utf-8")
        if text is None or len(text) > most:
            left.append(name)
            continue
        most -= len(text) + len(name) + 20
        out.append(f"--- {name} ---\n{text}")
    return out, left


def whole(path, most, rows=ROWS, skip=lambda name: False):
    """A zip as one text: what's in it, and its text files as far as they fit. (text, left out files)"""
    with at(path) as place:
        inside, left = texts(place, most, skip)
        n = len(place.files)
        text = f"A zip with {n} file{'' if n == 1 else 's'}:\n{place.listing(rows)}"
        return "\n\n".join([text, *inside]), left
