# Tests of elixir/formatter.py
#
# This file is part of Elixir, a source code cross-referencer.
#
# SPDX-License-Identifier: AGPL-3.0-or-later

from pathlib import Path

import pygments
import pytest
from pygments.formatters import HtmlFormatter
from pygments.lexers import CLexer, guess_lexer_for_filename
from pygments.token import Token
from pygments.util import ClassNotFound

from elixir.filters import Link
from elixir.formatter import LinkFormatter

TREE = Path(__file__).resolve().parent / "tree"


# LinkFormatter replaces a private method of HtmlFormatter
@pytest.mark.parametrize(
    "path", [p for p in sorted(TREE.rglob("*")) if p.is_file()], ids=lambda p: p.name
)
def test_same_as_pygments(path):
    code = path.read_text()
    try:
        lexer = guess_lexer_for_filename(path.name, code)
    except ClassNotFound:
        lexer = CLexer()
    options = {"linenos": True, "anchorlinenos": True, "linespans": "codeline"}
    expected = pygments.highlight(code, lexer, HtmlFormatter(**options))
    assert pygments.highlight(code, lexer, LinkFormatter([], **options)) == expected


def format_tokens(tokens, links):
    return pygments.format(tokens, LinkFormatter(links, nowrap=True))


def test_links_within_a_token():
    links = [Link(0, 1, "/a"), Link(2, 3, "/c", is_ident=True)]
    assert format_tokens([(Token.Name, "abcd")], links) == (
        '<span class="n"><a href="/a">a</a>b<a class="ident" href="/c">c</a>d</span>\n'
    )


def test_link_over_several_tokens():
    tokens = [(Token.Name, "ab"), (Token.Operator, "/"), (Token.Name, "cd")]
    assert format_tokens(tokens, [Link(1, 4, "/x")]) == (
        '<span class="n">a<a href="/x">b/c</a>d</span>\n'
    )
