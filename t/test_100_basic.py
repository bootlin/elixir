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

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def lines(symbol):
    return str(symbol.line)


def search(query, ident, family):
    defs, refs, docs, exists = query.search_ident("v5.4", ident, family)
    return (
        [(s.path, lines(s) if family == "B" else s.line, s.type) for s in defs],
        [(s.path, lines(s)) for s in refs],
        [(s.path, lines(s)) for s in docs],
        exists,
    )


def update(env):
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "update.py")],
        env=env.env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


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
    with pytest.raises(AttributeError):
        query.search_ident("v0.1", "vendor,thing", "B")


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
def test_ident_dts_label_and_c_definition(query):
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
# not as bindings: it is not searched for compatible strings, nor its copies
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

    q = Query(env.data_dir, env.repo_dir)
    try:
        for version, expected in (
            ("v5.5", []),
            ("v5.6", []),
            ("v5.7", []),
        ):
            docs = q.search_ident(version, "vendor,thing", "B")[2]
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

    q = Query(env.data_dir, env.repo_dir)
    yield q
    q.close()


def test_definitions_in_files_with_the_same_content(special_query):
    defs = special_query.search_ident("v5.5", "same_content", "C")[0]
    assert [(s.path, s.line, s.type) for s in defs] == [("same1.c", 1, "variable")]


def test_many_doc_comments_in_a_file(special_query):
    docs = special_query.search_ident("v5.5", "two_docs", "C")[2]
    assert [(s.path, s.line, s.type) for s in docs] == [("two_docs.c", "10", None)]


def test_devicetree_search_shows_c_macros(special_query):
    defs = special_query.search_ident("v5.5", "in_dts", "D")[0]
    assert [(s.path, s.line, s.type) for s in defs] == [
        ("in_dts.c", 1, "variable"),
        ("in_dts.h", 1, "macro"),
        ("in_dts.dts", 2, "label"),
    ]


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
