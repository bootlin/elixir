# Searches and files of t/tree, and the indexing.
#
# This file is part of Elixir, a source code cross-referencer.
#
# Elixir is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Elixir is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Elixir.  If not, see <http://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from elixir.families import FAMILIES

REPO_ROOT = Path(__file__).resolve().parents[1]


def lines(symbol):
    return ",".join(map(str, symbol.lines))


def search(query, ident, family):
    defs = query.get_definitions("v5.4", ident, family)
    refs = query.get_references("v5.4", ident, family)
    docs = query.get_documentation("v5.4", ident, family)
    return (
        [(s.path, lines(s) if family == "B" else s.lines[0], s.type) for s in defs],
        [(s.path, lines(s)) for s in refs],
        [(s.path, lines(s)) for s in docs],
        query.ident_exists(ident, family),
    )


def update(env):
    return subprocess.run(
        [sys.executable, "-m", "elixir", "-C", env.root, "update", "testproj"],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_duckdb_comps_and_docs_content(testenv):
    from elixir import data

    conn = data.connect_ro(str(Path(testenv.data_dir) / "data.duckdb"))

    conn.execute("""
        CREATE TEMP VIEW files AS
        SELECT blobid, parse_filename(filepath) AS filename FROM version_objects""")

    # Compatible strings of C files and devicetrees
    rows = conn.execute("""
        SELECT filename, d.defline, d.family FROM defs d
        JOIN idents i USING (identid) JOIN files USING (blobid)
        WHERE i.name = 'i2c-cbus-gpio' AND d.deftype = 'compatible'
        ORDER BY d.family, filename""").fetchall()
    assert rows == [("i2c-cbus-gpio.c", 259, "C"), ("omap2420-n8x0-common.dtsi", 16, "D")]

    # Compatible strings in the bindings
    rows = conn.execute("""
        SELECT filename, d.line FROM docs d
        JOIN idents i USING (identid) JOIN files USING (blobid)
        WHERE i.name = 'i2c-cbus-gpio' AND d.family = 'B'
        ORDER BY filename, d.line""").fetchall()
    assert rows == [
        ("i2c-cbus-gpio.txt", 1),
        ("i2c-cbus-gpio.txt", 4),
        ("i2c-cbus-gpio.txt", 15),
        ("retu.txt", 16),
    ]

    rows = conn.execute("""
        SELECT filename, d.line, d.family FROM docs d
        JOIN idents i USING (identid) JOIN files USING (blobid)
        WHERE i.name = 'i2c_acpi_get_i2c_resource'""").fetchall()
    assert rows == [("i2c-core-acpi.c", 45, "C")]

    rows = conn.execute("""
        SELECT r.refline, r.family FROM refs r
        JOIN idents i USING (identid) JOIN files USING (blobid)
        WHERE i.name = 'memset' AND filename = 'i2c-core-acpi.c'
        ORDER BY r.refline""").fetchall()
    assert rows == [(121, "C"), (185, "C"), (344, "C"), (473, "C")]

    rows = conn.execute("""
        SELECT r.refline FROM refs r
        JOIN idents i USING (identid) JOIN files USING (blobid)
        WHERE i.name = 'gpio4' AND filename = 'omap2420-n8x0-common.dtsi'
        ORDER BY r.refline""").fetchall()
    assert rows == [(25,), (121,)]

    fams = conn.execute("""
        SELECT def_fams, macro_fams FROM idents WHERE name = 'i2c_dev'""").fetchone()
    assert fams == (FAMILIES["C"].bit | FAMILIES["D"].bit, 0)
    conn.close()


# Long tags say where they are
def test_update_log_progress(testenv, tmp_path, monkeypatch, capsys):
    from elixir import update

    monkeypatch.setattr(update, "num_threads", 2)
    monkeypatch.setattr(update, "log_interval", 0)
    data_dir = tmp_path / "testproj" / "data"
    data_dir.mkdir(parents=True)
    (tmp_path / "testproj" / "repo").symlink_to(testenv.repo_dir)

    update.run(str(tmp_path / "testproj"))
    out = capsys.readouterr().out
    assert re.search(r"testproj v5\.4 \(1/1\): parsing files, \d+%, \S+ so far$", out, re.M)


def test_update_log_names_the_failed_tag(testenv, tmp_path, monkeypatch, capsys):
    from elixir import data, update

    monkeypatch.setattr(update, "num_threads", 2)
    monkeypatch.setattr(update, "load_refs", lambda *args: 1 / 0)
    data_dir = tmp_path / "testproj" / "data"
    data_dir.mkdir(parents=True)
    (tmp_path / "testproj" / "repo").symlink_to(testenv.repo_dir)

    with pytest.raises(ZeroDivisionError):
        update.run(str(tmp_path / "testproj"))
    assert "testproj v5.4 (1/1): stopped, ZeroDivisionError" in capsys.readouterr().out
    conn = data.connect_ro(data_dir / "data.duckdb")
    assert conn.execute("SELECT count(*) FROM versions").fetchone() == (0,)
    conn.close()
    assert os.listdir(data_dir) == ["data.duckdb"]


def test_update_compacts_into_a_new_file(build_env, tmp_path, monkeypatch, capsys):
    from elixir import data, update

    monkeypatch.setattr(update, "num_threads", 2)
    env = build_env(tmp_path)
    data_dir = Path(env.data_dir)
    db = data_dir / "data.duckdb"
    files = lambda: sorted(p.name for p in data_dir.iterdir())
    assert files() == ["data.duckdb"]
    git = ["git", "-C", env.repo_dir, "-c", "user.name=test", "-c", "user.email=test"]
    subprocess.run(git + ["commit", "--allow-empty", "-m", "v5.5"], check=True)
    subprocess.run(git + ["tag", "v5.5"], check=True)

    def staged_and_sorted():
        with data.connect_ro(db) as conn:
            return list(
                conn.execute("""
                    SELECT (SELECT count(*) FROM version_objects_stage),
                           (SELECT count(*) FROM version_objects)""").fetchone()
            )

    _, before = staged_and_sorted()

    # A failed run keeps what it indexed, and cleans up
    with monkeypatch.context() as m:
        m.setattr(data, "check_invariants", lambda conn: ["broken"])
        with pytest.raises(update.UpdateError, match="1 invariant violations"):
            update.run(env.project_dir)
    assert files() == ["data.duckdb"]
    assert staged_and_sorted() == [before, before]

    def disk_full(src, dst, *args):
        Path(dst).write_bytes(b"partial")
        raise update.duckdb.IOException("No space left on device")

    with monkeypatch.context() as m:
        m.setattr(data, "compact", disk_full)
        with pytest.raises(update.UpdateError, match="cannot sort the tables: No space left"):
            update.run(env.project_dir)
    assert files() == ["data.duckdb"]
    assert staged_and_sorted() == [before, before]

    # The next run finishes the job, also after it was killed
    (data_dir / "data.duckdb.new").write_bytes(b"partial")
    (data_dir / "data.duckdb.new.tmp").mkdir()
    capsys.readouterr()
    update.run(env.project_dir)
    assert "testproj: 0 new tags" in capsys.readouterr().out
    assert files() == ["data.duckdb"]
    assert staged_and_sorted() == [0, 2 * before]


def test_ident_nonexistent(query):
    defs, refs, docs, exists = search(query, "SOME_NONEXISTENT_IDENTIFIER_XYZZY_PLUGH", "C")
    assert not exists and defs == [] and refs == [] and docs == []


def test_ident_i2c_acpi_notify(query):
    defs, refs, docs, exists = search(query, "i2c_acpi_notify", "C")
    assert exists
    assert defs == [("drivers/i2c/i2c-core-acpi.c", 402, "function")]
    assert refs == [("drivers/i2c/i2c-core-acpi.c", "439")]


def test_ident_class_131(query):
    # #131: definitions and references in headers work
    defs, refs, docs, exists = search(query, "class", "C")
    assert exists
    assert ("issue131.h", 9, "struct") in defs
    assert ("issue131.h", "13") in refs


def test_ident_memset_150(query):
    # #150: definitions in assembly are found
    defs, refs, docs, exists = search(query, "memset", "C")
    assert exists
    assert defs == [("issue150.S", 7, "function")]
    assert ("drivers/i2c/i2c-core-acpi.c", "121,185,344,473") in refs


def test_ident_hypercall_paste_150(query):
    # #150: ENTRY(HYPERVISOR_##hypercall) is not a definition
    defs, refs, docs, exists = search(query, "HYPERVISOR_##hypercall", "C")
    assert not any("hypercall.S" in p for p, _, _ in defs)


def test_ident_hex_number_150(query):
    # #150: numbers are not definitions
    defs, refs, docs, exists = search(query, "0xfffffffe", "C")
    assert not any("bcm74xx_sprom.c" in p for p, _, _ in defs)


def test_ident_syscall_define_228(query):
    # #228: SYSCALL_DEFINE produces sys_* definitions
    defs, refs, docs, exists = search(query, "sys_init_module", "C")
    assert defs == [("syscall_define.c", 1, "function")]


# References in Makefiles and Kconfig files
def test_ident_kconfig_option(query):
    defs, refs, docs, exists = search(query, "CONFIG_TESTOPT_FOO", "K")
    assert defs == [("Kconfig", 2, "config")]
    assert refs == [("Makefile", "3"), ("drivers/Kconfig", "4"), ("drivers/Makefile", "4")]


def test_ident_kconfig_option_subdir(query):
    defs, refs, docs, exists = search(query, "CONFIG_TESTOPT_BAR", "K")
    assert defs == [("drivers/Kconfig", 2, "config")]
    assert refs == [("drivers/Makefile", "3")]


def test_ident_dts_label_and_reference(query):
    defs, refs, docs, exists = search(query, "led0", "D")
    assert exists
    assert defs == [("arch/arm/boot/dts/testproj-board.dts", 12, "label")]
    assert refs == [("arch/arm/boot/dts/testproj-board.dtsi", "13")]

    defs, refs, docs, exists = search(query, "testgpio", "D")
    assert exists
    assert defs == [("arch/arm/boot/dts/testproj-board.dtsi", 7, "label")]
    assert refs == [("arch/arm/boot/dts/testproj-board.dts", "14")]


def test_compatible_c_dts_and_bindings(query):
    defs, refs, docs, exists = search(query, "vendor,thing", "B")
    assert exists
    assert defs == [("drivers/i2c/i2c-boardinfo.c", "107", "compatible")]
    assert docs == [("Documentation/devicetree/bindings/vendor,thing.yaml", "4,19")]


def test_compatible_unknown_version(query):
    search = ("v0.1", "vendor,thing", "B")
    assert query.get_definitions(*search) == []
    assert query.get_references(*search) == []
    assert query.get_documentation(*search) == []


def test_compatible_dts_only(query):
    defs, refs, docs, exists = search(query, "vendor,testproj-board", "B")
    assert exists
    assert defs == []
    assert refs == [("arch/arm/boot/dts/testproj-board.dts", "7")]
    assert docs == []


def test_ident_dts_label_soci_referenced_by_board_files(query):
    defs, refs, docs, exists = search(query, "gpio3", "D")
    assert exists
    assert defs == [("arch/arm/boot/dts/ti/omap/omap2420.dtsi", 112, "label")]
    assert refs == [("arch/arm/boot/dts/ti/omap/omap2420-n8x0-common.dtsi", "17,18,19,120")]

    defs, refs, docs, exists = search(query, "gpio4", "D")
    assert exists
    assert defs == [("arch/arm/boot/dts/ti/omap/omap2420.dtsi", 124, "label")]
    assert refs == [
        ("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", "51"),
        ("arch/arm/boot/dts/ti/omap/omap2420-n8x0-common.dtsi", "25,121"),
    ]


def test_ident_dts_label_node_reference(query):
    defs, refs, docs, exists = search(query, "mcbsp2", "D")
    assert exists
    assert defs == [("arch/arm/boot/dts/ti/omap/omap2420.dtsi", 165, "label")]
    assert refs == [("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", "70")]

    defs, refs, docs, exists = search(query, "v28_aic", "D")
    assert exists
    assert defs == [("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", 17, "label")]
    assert refs == [("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", "59,60")]


# A name defined in C and in a devicetree
def test_ident_dts_label_and_c_definition(query, testenv):
    defs, refs, docs, exists = search(query, "i2c_dev", "A")
    assert exists
    assert defs == [
        ("drivers/i2c/i2c-dev.c", 40, "struct"),
        ("arch/arm/boot/dts/testproj-i2c.dts", 14, "label"),
    ]

    defs, _, _, _ = search(query, "i2c_dev", "C")
    assert defs == [("drivers/i2c/i2c-dev.c", 40, "struct")]
    defs, refs, _, _ = search(query, "i2c_dev", "D")
    assert defs == [("arch/arm/boot/dts/testproj-i2c.dts", 14, "label")]
    assert refs == []

    from elixir import data

    conn = data.connect_ro(str(Path(testenv.data_dir) / "data.duckdb"))
    try:
        fams = conn.execute("SELECT def_fams FROM idents WHERE name = 'i2c_dev'").fetchone()
        assert fams == (FAMILIES["C"].bit | FAMILIES["D"].bit,)
    finally:
        conn.close()


def test_compatible_i2c_cbus_gpio(query):
    defs, refs, docs, exists = search(query, "i2c-cbus-gpio", "B")
    assert exists
    assert defs == [("drivers/i2c/busses/i2c-cbus-gpio.c", "259", "compatible")]
    assert refs == [("arch/arm/boot/dts/ti/omap/omap2420-n8x0-common.dtsi", "16")]
    assert docs == [
        ("Documentation/devicetree/bindings/i2c/i2c-cbus-gpio.txt", "1,4,15"),
        ("Documentation/devicetree/bindings/mfd/retu.txt", "16"),
    ]


def test_compatible_nokia_retu(query):
    defs, refs, docs, exists = search(query, "nokia,retu", "B")
    assert exists
    assert defs == [("drivers/mfd/retu-mfd.c", "310", "compatible")]
    assert refs == [("arch/arm/boot/dts/ti/omap/omap2420-n8x0-common.dtsi", "24")]
    assert docs == [
        ("Documentation/devicetree/bindings/i2c/i2c-cbus-gpio.txt", "24"),
        ("Documentation/devicetree/bindings/mfd/retu.txt", "9,19"),
    ]


def test_compatible_regulator_fixed_yaml(query):
    defs, refs, docs, exists = search(query, "regulator-fixed", "B")
    assert exists
    assert defs == [("drivers/regulator/fixed.c", "361", "compatible")]
    assert refs == [("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", "11,18")]
    assert docs == [("Documentation/devicetree/bindings/regulator/fixed-regulator.yaml", "53,126")]


# A document that is moved into the bindings directory was indexed before, but
# not as bindings. Copies must not give twice the same lines
def test_moved_bindings(build_env, tmp_path):
    from elixir.query import Query

    env = build_env(tmp_path)
    repo = Path(env.repo_dir)
    git = ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test"]
    bindings = repo / "Documentation/devicetree/bindings"

    def tag(name):
        subprocess.run(git + ["add", "."], check=True)
        subprocess.run(git + ["commit", "-m", name], check=True)
        subprocess.run(git + ["tag", name], check=True)
        result = update(env)
        assert result.returncode == 0, result.stdout

    old = repo / "Documentation/moved.txt"
    old.write_text("compatible:\nvendor,thing\n")
    tag("v5.5")
    old.rename(bindings / "moved.txt")
    shutil.copy(bindings / "moved.txt", bindings / "copy.txt")
    tag("v5.6")
    (repo / "other.c").write_text("int other;\n")
    tag("v5.7")

    q = Query(env.project_dir)
    try:
        for version, expected in (
            ("v5.5", ["moved"]),  # found too, as data is per file content
            ("v5.6", ["copy", "moved"]),
            ("v5.7", ["copy", "moved"]),
        ):
            docs = q.get_documentation(version, "vendor,thing", "B")
            found = sorted((Path(d.path).stem, lines(d)) for d in docs)
            assert [x for x in found if x[0] in ("copy", "moved")] == [(n, "2") for n in expected]
    finally:
        q.close()


@pytest.fixture(scope="module")
def special_query(build_env, tmp_path_factory):
    """The test project, with a version v5.5 that has a few special cases"""
    from elixir.query import Query

    env = build_env(tmp_path_factory.mktemp("special"))
    repo = Path(env.repo_dir)
    (repo / "same1.c").write_text("int same_content;\n")
    (repo / "same2.c").write_text("int same_content;\n")
    function = "/**\n * two_docs() - %s\n */\nint two_docs(void)\n{\n\treturn 0;\n}\n"
    (repo / "d\xe9j\xe0.c").write_text("int accents;\n")
    (repo / "two_docs.c").write_text(
        "#ifdef A\n" + function % "with A" + "#else\n" + function % "without A" + "#endif\n"
    )
    (repo / "in_dts.h").write_text("#define in_dts 1\n")
    (repo / "in_dts.c").write_text("int in_dts;\n")
    (repo / "in_dts.dts").write_text("/ {\n\tin_dts: node {\n\t};\n};\n")
    git = ["git", "-C", env.repo_dir, "-c", "user.name=test", "-c", "user.email=test"]
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-m", "v5.5"], check=True)
    subprocess.run(git + ["tag", "v5.5"], check=True)
    result = update(env)
    assert result.returncode == 0, result.stdout

    q = Query(env.project_dir)
    yield q
    q.close()


def test_definitions_in_files_with_the_same_content(special_query):
    defs = special_query.get_definitions("v5.5", "same_content", "C")
    assert defs == [("same1.c", [1], "variable"), ("same2.c", [1], "variable")]


def test_file_name_with_accents(special_query):
    defs = special_query.get_definitions("v5.5", "accents", "C")
    assert defs == [("d\xe9j\xe0.c", [1], "variable")]


def test_many_doc_comments_in_a_file(special_query):
    docs = special_query.get_documentation("v5.5", "two_docs", "C")
    assert docs == [("two_docs.c", [2, 10], None)]


def test_devicetree_search_shows_c_macros(special_query):
    defs = special_query.get_definitions("v5.5", "in_dts", "D")
    assert defs == [("in_dts.h", [1], "macro"), ("in_dts.dts", [2], "label")]


def test_compatible_driver_and_bindings_without_dts(query):
    defs, refs, docs, exists = search(query, "nokia,tahvo", "B")
    assert exists
    assert defs == [("drivers/mfd/retu-mfd.c", "311", "compatible")]
    assert refs == []
    assert docs == [("Documentation/devicetree/bindings/mfd/retu.txt", "9")]

    defs, refs, docs, exists = search(query, "regulator-fixed-clock", "B")
    assert exists
    assert defs == [("drivers/regulator/fixed.c", "365", "compatible")]
    assert refs == []
    assert docs == [
        ("Documentation/devicetree/bindings/regulator/fixed-regulator.yaml", "25,54,69,70,138")
    ]


def test_compatible_board_strings_across_dts(query):
    defs, refs, docs, exists = search(query, "nokia,n8x0", "B")
    assert exists
    assert defs == [] and docs == []
    assert refs == [
        ("arch/arm/boot/dts/ti/omap/omap2420-n800.dts", "8"),
        ("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", "8"),
    ]

    defs, refs, docs, exists = search(query, "ti,omap2420", "B")
    assert exists
    assert defs == [] and docs == []
    assert refs == [
        ("arch/arm/boot/dts/ti/omap/omap2420-n800.dts", "8"),
        ("arch/arm/boot/dts/ti/omap/omap2420-n810.dts", "8"),
        ("arch/arm/boot/dts/ti/omap/omap2420.dtsi", "11"),
    ]


def test_file_nonexistent(query):
    assert query.get_file_with_idents("v5.4", "/SOME_NONEXISTENT_FILENAME_XYZZY_PLUGH") == ("", [])


def test_files_exist(query):
    paths = {
        "/drivers/i2c/i2c-dev.c",
        "drivers/i2c/i2c-dev.c",
        "/drivers/i2c",
        "/drivers/i2c/i2c-dev",
        "/nothing",
    }
    assert query.files_exist("v5.4", paths) == {
        "/drivers/i2c/i2c-dev.c",
        "drivers/i2c/i2c-dev.c",
        "/drivers/i2c",
    }
    assert query.files_exist("v0.1", paths) == set()
    assert query.files_exist("v5.4", set()) == set()


def test_file_c(query):
    code, idents = query.get_file_with_idents("v5.4", "/drivers/i2c/i2c-dev.c")
    assert "i2c-dev.c" in code
    assert "Vogl" in code
    assert "i2c_dev" in {i.name for i in idents}
    assert all(code[i.start : i.end] == i.name for i in idents)


def test_file_h(query):
    code, _ = query.get_file_with_idents("v5.4", "/drivers/i2c/i2c-core.h")
    assert "i2c-core.h" in code
    assert "We" in code


def test_autocomplete_prefix_scan(query):
    keys = query.autocomplete_keys("i2c_", "C")
    assert keys and all(k.startswith("i2c_") for k in keys)
    assert len(keys) <= 10

    keys = query.autocomplete_keys("nokia,", "B")
    assert keys == ["nokia,n800", "nokia,n810", "nokia,n8x0", "nokia,retu", "nokia,tahvo"]


def test_cli_versions(testenv, capsys):
    from elixir import cli

    query = ["-C", testenv.root, "query", "testproj", "ident"]
    outputs = []
    for version in ("v5.4", "latest"):
        cli.main([*query, version, "i2c_acpi_notify", "C"])
        outputs.append(capsys.readouterr().out)
    assert "drivers/i2c/i2c-core-acpi.c" in outputs[0]
    assert outputs[0] == outputs[1]
    with pytest.raises(SystemExit, match="unknown version v0.1"):
        cli.main([*query, "v0.1", "i2c_acpi_notify", "C"])


# Names are in byte order, not in that of a collation
def test_autocomplete_order_is_utf8_bytewise(tmp_path):
    from elixir import data
    from elixir.query import Query

    names = ["zz", "Zebra", "apple", "é", "eclair", "Éclair", "é0", "e~", "aa", "zebra"]
    data_dir = tmp_path / "testproj" / "data"
    data_dir.mkdir(parents=True)
    conn = data.connect_rw(str(data_dir / "data.duckdb"))
    try:
        for i, name in enumerate(names):
            conn.execute("INSERT INTO idents VALUES (?, ?, 1, 0, true, false)", [i, name])
            conn.execute("INSERT INTO defs VALUES (?, 0, 1, 'function', 'C')", [i])
    finally:
        conn.close()

    q = Query(str(tmp_path / "testproj"))
    try:
        got = q.autocomplete_keys("", "C")
        assert got == sorted(names, key=lambda s: s.encode("utf-8"))

        assert q.autocomplete_keys("é", "C") == ["é", "é0"]
        assert q.autocomplete_keys("e", "C") == ["eclair", "e~"]
    finally:
        q.close()
