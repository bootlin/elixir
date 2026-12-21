# Links in the source pages, one test per filter
#
# This file is part of Elixir, a source code cross-referencer.
#
# SPDX-License-Identifier: AGPL-3.0-or-later

import re

import pytest

from elixir import repo
from elixir.query import Query
from elixir.web import generate_source

IDENTS = {"foo", "size_t", "CONFIG_FOO", "my_label"}
COMPATIBLES = {"ti,am33", "syscon"}
FILES = {
    "/include/linux/foo.h",
    "/drivers/sub/Makefile",
    "/drivers/dir/file.sh",
    "/scripts/gen.sh",
    "/src/plugins/acl/acl.h",
}


class FakeQuery(Query):
    repo_dir = None
    project = "linux"

    def __init__(self):
        pass

    def _tag(self, version):
        return version

    def _linked_words(self, family, words):
        return words & IDENTS

    def dts_comp_exists_many(self, idents):
        return set(idents) & COMPATIBLES

    def files_exist(self, version, paths):
        return {path for path in paths if "/" + path.strip("/") in FILES}


@pytest.fixture
def render(monkeypatch):
    def _render(path, data, project="linux"):
        if isinstance(data, str):
            data = data.encode()
        monkeypatch.setattr(repo, "get_file", lambda *args: data)
        return generate_source(FakeQuery(), project, "v1", path)

    return _render


@pytest.fixture
def links(render):
    """The (text, URL) of the links, URLs being relative to the version"""

    def _links(*args, **kwargs):
        html = render(*args, **kwargs)
        assert "__KEEP" not in html and "\033" not in html
        return [
            (text, url)
            for url, text in re.findall(
                r'<a (?:class="ident" )?href="/[\w-]+/v1/(.*?)">(.*?)</a>', html
            )
        ]

    return _links


FOO = ("foo", "C/ident/foo")


@pytest.mark.parametrize(
    "path, code, expected",
    [
        ("/a.c", "int x = foo(1);\n", [FOO]),
        ("/a.c", '\nfoo; // foo\nchar *s = "foo";\nfoo;\n', [FOO, FOO]),
        ("/a.c", "é = 'é'; foo;\n", [FOO]),
        ("/a.c", b"/* \xe9 */ foo;\n", [FOO]),
        ("/a.c", "\n\nint a;\r\nfoo;\r\n", [FOO]),
        ("/a.c", "\ufeff int a; foo;\n", [FOO]),
        ("/a.c", "#ifdef CONFIG_FOO\n", [("CONFIG_FOO", "K/ident/CONFIG_FOO")]),
        ("/d/a.c", '#include "b/c.h"\n', [("b/c.h", "source/d/b/c.h")]),
        ("/a.c", "#include <linux/foo.h>\n", [("linux/foo.h", "source/include/linux/foo.h")]),
        ("/a.c", "#include <linux/none.h>\n#include <asm/io.h>\n", []),
        ("/include/uapi/a.h", "#include <linux/foo.h>\n", []),
        ("/a.c", '{ .compatible = "ti,am33" },\n', [("ti,am33", "B/ident/ti%2Cam33")]),
        (
            "/d/a.dts",
            '/include/ "b.dtsi"\n&my_label {\n\tcompatible = "ti,am33", "ti,am33x";\n};\n',
            [
                ("b.dtsi", "source/d/b.dtsi"),
                ("my_label", "D/ident/my_label"),
                ("ti,am33", "B/ident/ti%2Cam33"),
                ("ti,am33x", "B/ident/ti%2Cam33x"),
            ],
        ),
        (
            "/Documentation/devicetree/bindings/a.txt",
            "compatible: ti,am33 or syscon\n",
            [("ti,am33", "B/ident/ti%2Cam33"), ("syscon", "B/ident/syscon")],
        ),
        (
            "/Kconfig",
            'config FOO\n\tbool "FOO"\nsource "drivers/Kconfig"\n',
            [("FOO", "K/ident/CONFIG_FOO"), ("drivers/Kconfig", "source/drivers/Kconfig")],
        ),
        (
            "/arch/a_defconfig",
            "CONFIG_A=y\n# CONFIG_B is not set\n",
            [("CONFIG_A", "K/ident/CONFIG_A"), ("CONFIG_B", "K/ident/CONFIG_B")],
        ),
        (
            "/drivers/Makefile",
            "obj-$(CONFIG_FOO) += a.o b/c.o sub/ none/\n",
            [
                ("CONFIG_FOO", "K/ident/CONFIG_FOO"),
                ("a.o", "source/drivers/a.c"),
                ("b/c.o", "source/drivers/b/c.c"),
                ("sub/", "source/drivers/sub/Makefile"),
            ],
        ),
        (
            "/Makefile",
            "dtb-y += a.dtb\nsubdir-y += sub\nX = $(srctree)/scripts/gen.sh scripts/gen.sh a/none.sh\n",
            [
                ("a.dtb", "source/a.dts"),
                ("sub", "source/sub/Makefile"),
                ("$(srctree)/scripts/gen.sh", "source/scripts/gen.sh"),
                ("scripts/gen.sh", "source/scripts/gen.sh"),
            ],
        ),
    ],
)
def test_links(links, path, code, expected):
    assert links(path, code) == expected


def test_words_that_are_not_indexed(links):
    code = "config BAR\n\tbool\n\thelp\n\t  Not FOO\n\nconfig FOO\n"
    assert links("/Kconfig", code) == [("FOO", "K/ident/CONFIG_FOO")]


# bluez has Makefiles like this. If this regresses then the test hangs.
def test_unclosed_string_with_many_escapes(links):
    data = 'A = \\"x\\"\n' + "\tfile.c \\\n" * 200
    for path in ("/Makefile", "/a.dts"):
        assert links(path, data) == []


def test_overlap(links):
    code = "subdir-y += sub/\n"
    assert links("/drivers/Makefile", code) == [("sub/", "source/drivers/sub/Makefile")]


def test_escape(render):
    html = render("/a.c", '#include "<b>&\'.h"\n')
    assert 'source//&lt;b&gt;&amp;&#x27;.h">&lt;b&gt;&amp;&#39;.h</a>' in html


def test_highlighting_of_links(render):
    assert '<span class="kt"><a class="ident"' in render("/a.c", " size_t x;\n")


def test_config_in(links):
    expected = [("extra/Config.in", "source/extra/Config.in")]
    assert links("/Config.in", 'source "extra/Config.in"\n', project="uclibc-ng") == expected


def test_include_prefixes(links):
    expected = [("acl/acl.h", "source/src/plugins/acl/acl.h")]
    code = "#include <acl/acl.h>\n#include <stdio.h>\n"
    assert links("/src/vnet/a.c", code, project="vpp") == expected
