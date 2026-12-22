#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#                           Maxime Chretien <maxime.chretien@bootlin.com>
#                           and contributors
#
#  Elixir is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as
#  published by the Free Software Foundation, either version 3 of the
#  License, or (at your option) any later version.
#
#  Elixir is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public
#  License along with Elixir (see the file COPYING); if not, see
#  <http://www.gnu.org/licenses/>.

"""Definitions, documentation comments and compatible strings of files.

The first two use ctags. Starting it is slow, so give it many files at once."""

import os
import re
import subprocess
import tempfile

from .families import ident_name, is_config
from .repo import decode


def _lines(data):
    lines = data.split(b"\n")
    if not lines[-1]:
        del lines[-1]
    return lines


def _temp_name(i, filename):
    """Unique name for file i, without spaces. ctags needs the extension."""
    stem, dot, extension = filename.rpartition(b".")
    if not dot:
        stem, extension = filename, b""
    stem, extension = (re.sub(rb"[^A-Za-z0-9._-]", b"_", part) for part in (stem, extension))
    return b"%d-%s%s%s" % (i, stem[:200], dot, extension[:48])


def _ctags(flags, files):
    """From {key: (blob, filename)} to {key: [(name, kind, line number)]}, with
    names as bytes"""
    tags = {key: [] for key in files}
    if not files:
        return tags

    with tempfile.TemporaryDirectory() as tmp:
        keys = {}
        for key, (blob, filename) in files.items():
            path = os.path.join(os.fsencode(tmp), _temp_name(key, filename))
            with open(path, "wb") as f:
                f.write(blob)
            keys[path] = key

        p = subprocess.run((b"ctags", b"-x") + flags + tuple(keys), capture_output=True)

    for line in _lines(p.stdout):
        # name, kind, line number, path and source code. Names with spaces,
        # such as "operator ==", are skipped.
        fields = line.split(None, 4)
        if len(fields) > 3 and fields[3] in keys:
            name, kind, number = fields[:3]
            tags[keys[fields[3]]].append((name, kind.decode(), int(number)))
    return tags


# The families of files that ctags parses
DEFS_FLAGS = {
    # guest: ctags parses the blocks of __ASSEMBLY__ as assembly, or skips them
    "C": (b"--kinds-c=+p+x", b"--extras=+{guest}-{anonymous}"),
    "K": (b"--language-force=kconfig", b"--kinds-kconfig=c", b"--extras-kconfig=-{configPrefixed}"),
    "D": (b"--language-force=dts",),
}

# Functions that ctags does not find, mostly in .S files
_ENTRY = re.compile(rb"\s*ENTRY\((\w+)\)")
# SYSCALL_DEFINE3(open, ...), or SYSCALL_DEFINE(pread64)(...) before Linux v3.10
_SYSCALL_DEFINE = re.compile(rb"SYSCALL_DEFINE[0-9]?\(\s*(\w+)\W")
_COMPAT_SYSCALL_DEFINE = re.compile(rb"COMPAT_SYSCALL_DEFINE[0-9]\(\s*(\w+)\W")


def _scan(blob, pattern, prefix=b""):
    for number, line in enumerate(_lines(blob), 1):
        m = pattern.match(line)
        if m:
            yield prefix + m.group(1), "function", number


def _family_defs(blob, family, tags):
    if family == "C":
        tags = [
            *(tag for tag in tags if tag[0] != b"operator"),
            *_scan(blob, _ENTRY),
            *_scan(blob, _SYSCALL_DEFINE, b"sys_"),
            *_scan(blob, _COMPAT_SYSCALL_DEFINE, b"compat_sys_"),
        ]
    defs = [(ident_name(decode(name), family), kind, line) for name, kind, line in tags]
    # Options are only defined in Kconfig files
    return [d for d in defs if family == "K" or not is_config(d[0])]


def parse_defs(files):
    """From (blob, filename, family) files to a list of (name, type, line) for
    each"""
    out = [[] for _ in files]
    for family, flags in DEFS_FLAGS.items():
        chunk = {
            i: (blob, os.fsencode(filename))
            for i, (blob, filename, f) in enumerate(files)
            if f == family
        }
        for i, tags in _ctags(flags, chunk).items():
            out[i] = _family_defs(files[i][0], family, tags)
    return out


_DOCS_FLAGS = (b"--c-kinds=+p-m", b"--language-force=C")

_H = rb"[\t \xa0]"

_DEFINE = re.compile(_H + rb"*#" + _H + rb"*define")
# A line that can hold the return type of a function
_STARTS_IDENT = re.compile(rb"[a-z_]", re.IGNORECASE)
_FIRST_WORD = re.compile(_H + rb"*(\w+)\b")

_COMMENT_START = re.compile(_H + rb"*/\*\*(?:" + _H + rb"|$)")
# An empty line, the end of a comment or a line inside a comment
_SKIPPED = re.compile(_H + rb"*$|" + _H + rb"+\*(?:/|" + _H + rb"|$)")
# " * name", " * name(", " * struct name:"...
_HEADERS = [
    re.compile(_H + rb"+\*" + _H + rb"+" + prefix + rb"(\w+)(?:" + _H + rb"|\(|:|$)")
    for prefix in (rb"", rb"(?:struct|enum|union|typedef)" + _H + rb"+")
]


def _is_header(line, name):
    return any(m and m.group(1) == name for m in (h.match(line) for h in _HEADERS))


def _doc_comments(blob, tags):
    """The documentation comment of a definition is right above it"""
    lines = [None] + _lines(blob)  # as line numbers start at 1

    # Only the last definition of each line
    definitions = {line: (name, kind) for name, kind, line in tags}

    out = []
    for lineno in sorted(definitions, reverse=True):
        if lineno >= len(lines):
            continue
        name, kind = definitions[lineno]

        # Go to the first line of the definition
        if kind == "macro":
            while lineno and not _DEFINE.match(lines[lineno]):
                lineno -= 1
        elif kind == "function":
            # The return type can be on its own line: "int\nfoo()"
            m = _FIRST_WORD.match(lines[lineno])
            if m and m.group(1) == name:
                while lineno and _STARTS_IDENT.match(lines[lineno]):
                    lineno -= 1

        # Go up to the header, the first line of text of the comment
        lineno -= 1
        if lineno <= 0:
            continue
        while lineno and (_SKIPPED.match(lines[lineno]) or _is_header(lines[lineno], name)):
            lineno -= 1

        if (
            lineno > 0
            and _is_header(lines[lineno + 1], name)
            and _COMMENT_START.match(lines[lineno])
        ):
            out.append((decode(name), lineno))

    return out


def parse_docs(blobs):
    """From C files to a list of (name, line) for each, where line is the one of
    the opening /**"""
    chunk = {i: (blob, b"") for i, blob in enumerate(blobs) if b"/**" in blob}
    out = [[] for _ in blobs]
    for i, tags in _ctags(_DOCS_FLAGS, chunk).items():
        out[i] = _doc_comments(blobs[i], [tag for tag in tags if tag[0] != b"operator"])
    return out


_COMPATIBLE_C = re.compile(r"\s*{*\s*\.compatible\s*=\s*\"(.+?)\"")
_COMPATIBLE_DTS = re.compile(r"\s*compatible")
_QUOTED = re.compile(r'"(.+?)"')
# This gives a lot of wrong results, but only a few files are parsed with it
_COMPATIBLE_BINDINGS = re.compile(r"([\w-]+,?[\w-]+)")


def parse_compatibles(blob, family):
    """The (name, line) of the compatible strings of a C file, a devicetree or,
    if family is B, a bindings document"""
    out = []
    # Few files and lines have any: skip the others before the slow part
    if family != "B" and b"compatible" not in blob:
        return out
    for number, line in enumerate(_lines(blob), 1):
        if family != "B" and b"compatible" not in line:
            continue
        line = decode(line)
        if family == "C":
            names = _COMPATIBLE_C.findall(line)
        elif family == "D":
            names = _QUOTED.findall(line) if _COMPATIBLE_DTS.match(line) else []
        else:
            names = _COMPATIBLE_BINDINGS.findall(line)
        out.extend((name, number) for name in names)
    return out
