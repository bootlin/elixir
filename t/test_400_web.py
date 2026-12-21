# The web pages, on t/tree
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

from urllib.parse import quote


def get(client, path):
    return client.simulate_get(path)


def test_latest_redirects_to_newest_tag(client):
    result = get(client, "/testproj/latest/source")
    assert result.status_code == 302
    assert result.headers["location"] == "/testproj/v5.4/source"


def test_index_query(client):
    result = get(client, "/testproj/v5.4/source")
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("text/html")
    assert 'href="/testproj/v5.4/source/issue102.c"' in result.text
    assert 'href="/testproj/v5.4/source/arch"' in result.text


def test_identifier_query(client):
    result = get(client, "/testproj/v5.4/ident/gsb_buffer")
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("text/html")
    assert "gsb_buffer" in result.text
    assert "<h2>Defined in 1 files as a struct" in result.text
    assert 'href="/testproj/v5.4/source/drivers/i2c/i2c-core-acpi.c#L23"' in result.text
    assert "<strong>drivers/i2c/i2c-core-acpi.c</strong>" in result.text
    assert "line 23" in result.text


def test_popup(client):
    url = "/testproj/v5.4/C/ident/"
    popup = get(client, url + "gsb_buffer?popup")
    assert popup.status_code == 200
    assert popup.text.startswith('<div class="lxrident">')
    assert popup.text in get(client, url + "gsb_buffer").text
    popup = get(client, url + "none?popup")
    assert popup.status_code == 200
    assert "Unknown identifier" in popup.text


def test_search_form(client):
    url = "/testproj/v5.4/ident"
    result = client.simulate_get(url, params={"i": " gsb_buffer ", "f": "C"})
    assert result.status_code == 301
    assert result.headers["location"] == "/testproj/v5.4/C/ident/gsb_buffer"
    result = client.simulate_get(url, params={"f": "C"})
    assert result.headers["location"] == "/testproj/v5.4/source"
    assert client.simulate_get(url, params={"i": " "}).status_code == 400


def test_post(client):
    for url in ("ident", "ident/gsb_buffer", "C/ident/gsb_buffer"):
        assert client.simulate_post(f"/testproj/v5.4/{url}").status_code == 405


def test_doc_comment_query_nonexistent(client):
    result = get(client, "/testproj/v5.4/ident/SOME_NONEXISTENT_IDENTIFIER_XYZZY_PLUGH")
    assert result.headers["content-type"].startswith("text/html")
    assert "<h2>Unknown identifier" in result.text


def test_doc_comment_query_not_documented(client):
    # gsb_buffer is in drivers/i2c/i2c-core-acpi.c, but not documented
    result = get(client, "/testproj/v5.4/ident/gsb_buffer")
    assert result.headers["content-type"].startswith("text/html")
    assert "Documented in" not in result.text


def test_ident_query_documented_function(client):
    result = get(client, "/testproj/v5.4/ident/i2c_acpi_get_i2c_resource")
    assert result.headers["content-type"].startswith("text/html")
    assert "Documented in 1" in result.text
    assert "drivers/i2c/i2c-core-acpi.c#L45" in result.text


def test_ident_query_documented_function_102(client):
    result = get(client, "/testproj/v5.4/ident/documented_function_XYZZY")
    assert result.headers["content-type"].startswith("text/html")
    assert "Documented in 1" in result.text
    assert "issue102.c#L6" in result.text


def test_dts_identifier_page(client):
    result = get(client, "/testproj/v5.4/D/ident/led0")
    assert result.status_code == 200
    assert 'href="/testproj/v5.4/source/arch/arm/boot/dts/testproj-board.dts#L12"' in result.text


def test_compatible_string_page(client):
    result = get(client, "/testproj/v5.4/B/ident/vendor,thing")
    assert result.status_code == 200
    assert 'href="/testproj/v5.4/source/drivers/i2c/i2c-boardinfo.c#L107"' in result.text
    assert (
        'href="/testproj/v5.4/source/Documentation/devicetree/bindings/vendor,thing.yaml#L4"'
        in result.text
    )
    assert (
        'href="/testproj/v5.4/source/Documentation/devicetree/bindings/vendor,thing.yaml#L19"'
        in result.text
    )


# Compatible strings in bindings link to their page, if a driver or a
# devicetree has them
def test_bindings_document_links_compatibles(client):
    url = "/testproj/v5.4/source/Documentation/devicetree/bindings/mfd/retu.txt"
    result = get(client, url)
    assert result.status_code == 200

    def link(compatible):
        return f'<a class="ident" href="/testproj/v5.4/B/ident/{quote(compatible, safe="")}">'

    # One per occurrence
    assert result.text.count(link("nokia,retu") + "nokia,retu</a>") == 2
    assert result.text.count(link("i2c-cbus-gpio") + "i2c-cbus-gpio</a>") == 1
    assert "/B/ident/Required" not in result.text
    assert "KEEPDTSCOMPB" not in result.text


# Such as a project whose first indexing has not started
def test_project_without_database(tmp_path):
    from falcon import testing

    from elixir.web import get_application

    (tmp_path / "musl" / "data").mkdir(parents=True)
    (tmp_path / "musl" / "repo").mkdir()
    client = testing.TestClient(get_application(str(tmp_path)))

    assert get(client, "/musl/latest/source").status_code == 404
    assert get(client, "/musl/v1.0/ident/foo").status_code == 404
    assert get(client, "/api/ident/musl/foo?version=latest").status_code == 404
    assert get(client, "/acp?p=musl&q=foo&f=C").status_code == 404
