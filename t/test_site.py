# Follow all the links of the site, on the project of history.py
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

import html
import posixpath
import re
from urllib.parse import quote, unquote, urldefrag, urljoin

import history
import pytest
from falcon import testing

from elixir import repo
from elixir.web import get_application

# Defined in a newer version, when the file that has it was already indexed: it
# is a link, but its page has nothing in older versions
LATE_IDENTS = {"/linux/v6.1/C/ident/late_name", "/linux/v6.2/C/ident/late_name"}


@pytest.fixture(scope="module")
def client(history_dir):
    return testing.TestClient(get_application(str(history_dir.parent)))


@pytest.fixture(scope="module")
def pages(client):
    """All the pages found by following links from /: URL -> response"""
    pages = {}
    todo = ["/"]
    while todo:
        url = todo.pop()
        if url in pages:
            continue
        page = pages[url] = client.simulate_get(url)
        if "location" in page.headers:
            todo.append(page.headers["location"])
        elif is_html(page):
            todo += links(url, page.text)
    return pages


def is_html(page):
    return page.status_code == 200 and page.headers["content-type"].startswith("text/html")


def links(url, text):
    urls = {
        urldefrag(urljoin(url, html.unescape(u))).url
        for u in re.findall(r'<a [^>]*?href="(.*?)"', text)
    }
    return {u for u in urls if u.startswith("/")}


def split_menu(text):
    before, rest = text.split('<ul class="versions">')
    menu, after = rest.split("</nav>")
    return before + after, menu


@pytest.fixture(scope="module")
def tree(history_dir):
    """(tag, path) of the files and directories that are shown -> content of
    files, target of symlinks, or None for directories"""
    tree = {}
    for tag in history.TAGS:
        for line in history.git(history_dir / "repo", "ls-tree", "-rtz", tag).split(b"\0")[:-1]:
            meta, path = line.split(b"\t")
            mode, type, hash = meta.decode().split()
            path = path.decode()
            if type == "commit" or path.startswith("."):
                continue
            content = None
            if type == "blob":
                content = history.git(history_dir / "repo", "cat-file", "blob", hash)
            if mode == "120000":
                content = history.Symlink(
                    posixpath.normpath(posixpath.join(posixpath.dirname(path), content.decode()))
                )
            tree[tag, path] = content
    return tree


def source_url(tag, path):
    return f"/linux/{tag}/source/{quote(path)}"


def test_links(pages):
    """Only the menu can link to pages that do not exist: files and identifiers
    that are not in the other versions"""
    for url, page in pages.items():
        if not is_html(page):
            continue
        content, menu = split_menu(page.text)
        for link in links(url, content):
            expected = (404,) if link in LATE_IDENTS else (200, 302)
            assert pages[link].status_code in expected, (url, link)
        for link in links(url, menu):
            assert pages[link].status_code in (200, 404), (url, link)


def test_files(pages, tree):
    for (tag, path), content in tree.items():
        url = source_url(tag, path)
        if isinstance(content, history.Symlink):
            assert url not in pages  # linked as their target
        elif content is not None:
            assert pages[url + "?raw"].content == content
            code = pages[url].text.split('<td class="code">')[1].split("</td>")[0]
            code = html.unescape(re.sub("<.*?>", "", code))
            text = repo.decode(content.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n"))
            text = text.replace("\r", "\n")
            assert code.strip("\n") == text.strip("\n"), url

    found = {url for url, page in pages.items() if "/source/" in url and is_html(page)}
    assert found <= {source_url(tag, path) for tag, path in tree}


def test_directories(pages, tree):
    directories = [key for key, content in tree.items() if content is None]
    for tag, directory in directories + [(tag, "") for tag in history.TAGS]:
        expected = []
        for (other_tag, path), content in tree.items():
            if other_tag != tag or posixpath.dirname(path) != directory:
                continue
            name = posixpath.basename(path)
            if isinstance(content, history.Symlink):
                expected.append(("blob", source_url(tag, content), f"{name} -> /{content}"))
            else:
                icon = "tree" if content is None else "blob"
                expected.append((icon, source_url(tag, path), name))

        page = pages[source_url(tag, directory).rstrip("/")]
        entries = re.findall(
            r'<a class="tree-icon icon-(tree|blob)"\s+href="(.*?)">\s*(.*?)\s*</a>', page.text
        )
        entries = [
            (icon, url, " ".join(html.unescape(text).split())) for icon, url, text in entries
        ]
        assert sorted(entries) == sorted(expected), (tag, directory)


def test_lines_of_identifiers(pages, tree):
    """The lines that a page links to have the identifier, or start its documentation"""
    checked = 0
    for url, page in pages.items():
        if "/ident/" not in url or page.status_code != 200:
            continue
        tag, name = url.split("/")[2], unquote(url.split("/")[-1])
        for path, line in re.findall(r'href="/linux/[^/]+/source/([^"]+)#L(\d+)"', page.text):
            text = repo.decode(tree[tag, unquote(path)]).split("\n")[int(line) - 1]
            assert name.removeprefix("CONFIG_") in text or text == "/**", (url, path, line)
            checked += 1
    assert checked > 100


def test_definitions_are_sorted_by_path(pages):
    page = pages["/linux/v6.1/C/ident/shared"].text
    assert re.findall(r"<strong>(.*?)</strong>,", page) == ["a.c", "copy/lib.c", "lib.c"]


def test_current_version_in_menu(pages):
    for url, page in pages.items():
        if is_html(page):
            active = re.findall(
                r'<li class="li-link level-\d active">\s*<a [^>]*>(.*?)<', page.text
            )
            assert active == [url.split("/")[2]], url


def test_autocomplete(client):
    def complete(prefix, family):
        return client.simulate_get("/acp", params={"p": "linux", "q": prefix, "f": family}).json

    assert complete("led_", "C") == ["led_count", "led_entry", "led_init", "led_match"]
    assert complete("ac", "C") == ["accents"]
    assert complete("ac", "B") == ["acme,led"]
    assert complete("none", "C") == []


def test_error_page_is_escaped(client):
    headers = {"Accept": "text/html", "Referer": 'http://a/"><script>alert(1)</script>'}
    page = client.simulate_get("/linux/v6.0/source/none", headers=headers)
    assert page.status_code == 404
    assert "Go back" in page.text
    assert "<script>alert" not in page.text


def test_unusual_paths(client):
    for path in ("d%C3%A9j%C3%A0.c", "with%20space.c"):
        page = client.simulate_get(f"/linux/latest/source/{path}")
        assert page.headers["location"] == f"/linux/v6.3/source/{path}"
        page = client.simulate_get(f"/linux/v6.0/source/{path}/")
        assert page.headers["location"] == f"/linux/v6.0/source/{path}"
    assert client.simulate_get("/linux/v6.0/source/a%00b").status_code == 400
    assert client.simulate_get("/linux/v6.0/source/%FF").status_code == 404
