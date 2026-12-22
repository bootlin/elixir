# Unit tests for elixir/parse.py.
#
# This file is part of Elixir, a source code cross-referencer.
#
# Elixir is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of
# the License, or (at your option) any later version.
#
# Elixir is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public
# License along with Elixir (see the file COPYING); if not, see
# <http://www.gnu.org/licenses/>.

from pathlib import Path

from elixir import parse
from elixir.families import get_file_family

TREE = Path(__file__).resolve().parent / "tree"


def tree_files():
    """Every t/tree file as (bytes blob, bytes basename, family)"""
    out = []
    for p in sorted(TREE.rglob("*")):
        if p.is_file():
            name = p.name.encode()
            out.append((p.read_bytes(), name, get_file_family(p.name)))
    return out


def test_defs_chunk_matches_single():
    items = tree_files()
    assert parse.parse_defs(items) == [parse.parse_defs([item])[0] for item in items]


def test_docs_chunk_matches_single():
    blobs = [blob for blob, _, _ in tree_files()]
    assert parse.parse_docs(blobs) == [parse.parse_docs([blob])[0] for blob in blobs]


def test_defs_chunk_same_basenames():
    a = b"int shared_name(void) { return 1; }\nint only_a;\n"
    b = b"int shared_name(void) { return 2; }\nint only_b;\n"
    out = parse.parse_defs([(a, b"a.c", "C"), (b, b"a.c", "C")])
    assert out[0] == parse.parse_defs([(a, b"a.c", "C")])[0]
    assert out[1] == parse.parse_defs([(b, b"a.c", "C")])[0]
    assert ("only_a", "variable", 2) in out[0]
    assert ("only_b", "variable", 2) in out[1]


def test_defs_chunk_hostile_filenames():
    blob = b"int gated(void) { return 0; }\n"
    names = [b"weird name.c", b"na\xefve.c", b"a|b\tc.c", b"x" * 300 + b".c", b".c"]
    out = parse.parse_defs([(blob, n, "C") for n in names])
    for lines in out:
        assert lines == [("gated", "function", 1)]


def test_defs_chunk_dts_and_kconfig():
    dts = b"/ {\n\tlbl: node {\n\t};\n};\n"
    kconfig = b"config FOO\n\tbool\n\nconfig BAR\n\tbool\n"
    out = parse.parse_defs(
        [(dts, b"board.dts", "D"), (kconfig, b"Kconfig", "K"), (b"readme", b"README", None)]
    )
    assert out[0] == [("lbl", "label", 2)]
    assert out[1] == [("CONFIG_BAR", "config", 4), ("CONFIG_FOO", "config", 1)]
    assert out[2] == []


def test_doc_comments_gate(monkeypatch):
    """A blob without /** never reaches ctags"""

    def boom(*args, **kwargs):
        raise AssertionError("ctags called for a gated blob")

    monkeypatch.setattr(parse.subprocess, "run", boom)
    assert parse.parse_docs([b"int f(void);\n", b"/* plain comment */\n"]) == [[], []]


def test_docs():
    blob = b"""/**
 * f - adds
 * @a: one
 */
int
f(int a)
{
}

/**
 * struct s - a structure
 */
struct s {};

/** Not a header */
int g(void) { }

/**
 * M() - macro
 */
#define M(x) \\
	x
"""
    out = parse.parse_docs([blob])[0]
    assert sorted(out) == [("M", 18), ("f", 1), ("s", 10)]


def test_defs_assembly_and_special_names():
    blob = b"ENTRY(start)\nSYSCALL_DEFINE1(open, int, a)\n"
    assert parse.parse_defs([(blob, b"a.S", "C")]) == [
        [("start", "function", 1), ("sys_open", "function", 2)]
    ]
    blob = b"#define CONFIG_X 1\n#define Y 1\n"
    assert parse.parse_defs([(blob, b"a.h", "C")]) == [[("Y", "macro", 2)]]


def test_defs_syscalls():
    blob = b"""SYSCALL_DEFINE0(getppid)
{
}
SYSCALL_DEFINE(pread64)(unsigned int fd, loff_t pos)
{
}
COMPAT_SYSCALL_DEFINE2(truncate, const char __user *, path, compat_off_t, length)
{
}
#define SYSCALL_DEFINE1(name, ...) SYSCALL_DEFINEx(1, _##name, __VA_ARGS__)
"""
    defs = parse.parse_defs([(blob, b"a.c", "C")])[0]
    assert [d for d in defs if "sys_" in d[0]] == [
        ("sys_getppid", "function", 1),
        ("sys_pread64", "function", 4),
        ("compat_sys_truncate", "function", 7),
    ]


def test_defs_assembly_blocks():
    """ctags parses them with another parser than the rest of the file"""
    blob = b"""int before;
#ifdef __ASSEMBLY__
#define A(name) \\
	.globl name
.macro B
.endm
#else
#define C 1
#endif
#ifndef __ASSEMBLER__
int d(void);
#else
#define E 1
#endif
int after;
"""
    assert sorted(parse.parse_defs([(blob, b"a.h", "C")])[0]) == [
        ("A", "macro", 3),
        ("B", "macro", 5),
        ("C", "macro", 8),
        ("E", "macro", 13),
        ("after", "variable", 15),
        ("before", "variable", 1),
        ("d", "prototype", 11),
    ]


def test_doc_comments_gate_keeps_ordinary_comments():
    blob = b'char *s = "/**";\nint f(void) { return 0; }\n'
    assert parse.parse_docs([blob]) == [[]]


def test_compatibles():
    blob = b'{ .compatible = "ti,a" }, { .compatible = "ti,b" },\n\n.compatible = "c"'
    assert parse.parse_compatibles(blob, "C") == [("ti,a", 1), ("ti,b", 1), ("c", 3)]
    blob = b'compatible = "ti,a", "b";\nstatus = "okay";\n'
    assert parse.parse_compatibles(blob, "D") == [("ti,a", 1), ("b", 1)]
    blob = b"- ti,a: x\n"
    assert parse.parse_compatibles(blob, "B") == [("ti,a", 1)]
