# Tests of versions on the web site, on small projects made by each test.
#
# This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#                           and contributors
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

import re
import subprocess

import pytest

pytest.importorskip("bsddb3")

from falcon import testing

from elixir import data, repo
from elixir.web import get_application


def git(repo_dir, *args, **kwargs):
    subprocess.run(["git", "-C", repo_dir, *args], check=True, **kwargs)


class Site:
    def __init__(self, root):
        self.root = root
        self.client = testing.TestClient(get_application())

    def add_project(self, name, tags, indexed=None):
        """indexed: the keys in the database, by default the tags"""
        repo_dir = self.root / name / "repo"
        data_dir = self.root / name / "data"
        repo_dir.mkdir(parents=True, exist_ok=True)
        data_dir.mkdir()
        git(repo_dir, "init", "-q")
        (repo_dir / "Makefile").write_text("all:\n")
        git(repo_dir, "add", ".")
        git(repo_dir, "-c", "user.name=t", "-c", "user.email=t", "commit", "-qm", "t")
        refs = "".join(f"create refs/tags/{tag} HEAD\n" for tag in tags)
        git(repo_dir, "update-ref", "--stdin", input=refs.encode())

        dts_comp = name in ("arm-trusted-firmware", "barebox", "linux", "u-boot", "zephyr")
        db = data.DB(str(data_dir), readonly=False, dtscomp=dts_comp)
        files = data.PathList()
        files.append(0, b"Makefile")
        for key in tags if indexed is None else indexed:
            db.vers.put(key.encode(), files)
        db.close()

    def get(self, path, **kwargs):
        return self.client.simulate_get(path, **kwargs)

    def location(self, path):
        response = self.get(path)
        assert response.status_code in (301, 302), response.status
        return response.headers["location"]

    def sidebar(self, path):
        """The version menu, as indented text"""
        response = self.get(path)
        assert response.status_code == 200, response.status
        menu = response.text.split('<ul class="versions">')[1].split("</nav>")[0]
        lines = []
        depth = 0
        for close, tag, text in re.findall(r"<(/?)(\w+)[^>]*>([^<]*)", menu):
            if tag == "ul":
                depth += -1 if close else 1
            elif text.strip():
                lines.append("  " * depth + text.strip())
        return lines


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("LXR_PROJ_DIR", str(tmp_path))
    return Site(tmp_path)


@pytest.mark.parametrize(
    "project, tags, latest, latest_rc",
    [
        ("musl", ["v1.2.9", "v1.2.10", "v1.1.24"], "v1.2.10", "v1.2.10"),
        ("linux", ["v7.3", "v7.3.9", "v7.4-rc2", "v7.4-rc10"], "v7.3.9", "v7.4-rc10"),
        ("linux", ["v7.3-rc7", "v7.3"], "v7.3", "v7.3"),
        (
            "linux",
            ["v7.3", "v7.4-rc1", "assoc-array-fixes", "assoc-array-fixes-v2"],
            "v7.3",
            "v7.4-rc1",
        ),
        ("linux", ["v7.3", "pre2.0.14", "lia64-v2.5.67"], "v7.3", "v7.3"),
        ("vpp", ["v1.9", "v1.10", "v2.0-rc1"], "v1.10", "v2.0-rc1"),
        (
            "arm-trusted-firmware",
            ["v2.14.0", "lts-v2.13.15", "sandbox/v2.99"],
            "v2.14.0",
            "v2.14.0",
        ),
        (
            "llvm",
            ["llvmorg-1.0.0", "llvmorg-23.1.8", "llvmorg-24.1.0-rc1", "llvmorg-25-init"],
            "23.1.8",
            "24.1.0-rc1",
        ),
        (
            "mesa",
            ["mesa-6.4.1", "mesa-26.3.2", "mesa-27.0.0-rc1", "useful"],
            "26.3.2",
            "27.0.0-rc1",
        ),
        (
            "glibc",
            ["glibc-2.44", "glibc-2.44.9000", "cvs/start", "changelog-ends-here"],
            "2.44",
            "2.44",
        ),
        (
            "amazon-freertos",
            ["v1.4.9", "202012.01", "202203.00", "20210526_Archive"],
            "202203.00",
            "202203.00",
        ),
        (
            "grub",
            ["grub-2.12", "grub-2.14-rc1", "grub-2.13-beta1"],
            "2.12",
            "2.14-rc1",
        ),
        (
            "op-tee",
            ["9.0.0", "10.0.0", "10.1.0-rc1"],
            "10.0.0",
            "10.1.0-rc1",
        ),
    ],
)
def test_latest(site, project, tags, latest, latest_rc):
    site.add_project(project, tags)
    assert site.location(f"/{project}/latest/source") == f"/{project}/{latest}/source"
    assert site.location(f"/{project}") == f"/{project}/{latest}/source"
    assert (
        site.location(f"/{project}/latest-rc/source/Makefile")
        == f"/{project}/{latest_rc}/source/Makefile"
    )
    assert (
        site.location(f"/{project}/latest-rc/C/ident/main")
        == f"/{project}/{latest_rc}/C/ident/main"
    )


def test_latest_is_indexed(site):
    site.add_project("linux", ["v7.2", "v7.3", "v7.4-rc1"], indexed=["v7.2"])
    assert site.location("/linux/latest/source") == "/linux/v7.2/source"
    assert site.location("/linux/latest-rc/source") == "/linux/v7.2/source"


@pytest.mark.parametrize(
    "project, tag, key, name",
    [
        ("llvm", "llvmorg-23.1.8", "llvmorg-23.1.8", "23.1.8"),
        ("mesa", "mesa-26.3.0-rc2", "mesa-26.3.0-rc2", "26.3.0-rc2"),
        ("glibc", "glibc-2.44", "glibc-2.44", "2.44"),
        ("linux", "2.4.31", "2.4.31", "v2.4.31"),
        ("u-boot", "U-Boot-1_2_0", "U-Boot-1_2_0", "v1.2.0"),
        ("arm-trusted-firmware", "for-v0.4-rc0", "for-v0.4-rc0", "v0.4-rc0"),
        ("busybox", "1_38_0", "1_38_0", "1.38.0"),
        ("freebsd", "release/15.1.0", "release/15.1.0", "15.1"),
        # Older databases do not have the tag
        ("freebsd", "release/15.1.0", "v15.1", "15.1"),
        ("freebsd", "release/4.6.2", "v4.6.2", "4.6.2"),
        ("xen", "RELEASE-4.22.0", "v4.22.0", "4.22.0"),
    ],
)
def test_old_urls_redirect_to_the_name(site, project, tag, key, name):
    site.add_project(project, [tag], indexed=[key])
    url = f"/{project}/{name}"
    for old in {tag, key}:
        old_url = f"/{project}/{old.replace('/', '%2F')}"
        assert site.location(f"{old_url}/source") == f"{url}/source"
        assert site.location(f"{old_url}/source/Makefile?raw=1") == (f"{url}/source/Makefile?raw=1")
        assert site.location(f"{old_url}/C/ident/main") == f"{url}/C/ident/main"

    page = site.get(f"{url}/source")
    assert page.status_code == 200
    assert "Makefile" in page.text
    # The tag may be the name without its v
    assert not re.search(rf"(?<!v){re.escape(tag)}", page.text)
    assert site.get(f"{url}/source/Makefile").status_code == 200


@pytest.mark.parametrize(
    "project, tag, key",
    [
        ("amazon-freertos", "202012.01", "202012.01"),
        ("arm-trusted-firmware", "lts-v2.14.15", "lts-v2.14.15"),
        ("bluez", "5.88", "5.88"),
        # Older databases do not have the tag
        ("busybox", "1_38_0", "1.38.0"),
        ("busybox", "1_00_pre10", "1.00.pre10"),
    ],
)
def test_names_that_did_not_change(site, project, tag, key):
    site.add_project(project, [tag], indexed=[key])
    page = site.get(f"/{project}/{key}/source")
    assert page.status_code == 200
    assert "Makefile" in page.text


@pytest.mark.parametrize(
    "project, tag",
    [
        ("u-boot", "LABEL_2006_06_30_2020"),
        ("linux", "assoc-array-fixes-v2"),
        ("mesa", "mesa-7.7-1"),
    ],
)
def test_indexed_tags_that_are_not_versions_keep_their_url(site, project, tag):
    site.add_project(project, [tag])
    assert site.get(f"/{project}/{tag}/source").status_code == 200


def test_raw_file(site):
    content = bytes(range(256))
    (site.root / "musl" / "repo").mkdir(parents=True)
    (site.root / "musl" / "repo" / "binary").write_bytes(content)
    site.add_project("musl", ["v1.2.6"])
    response = site.get("/musl/v1.2.6/source/binary?raw")
    assert response.status_code == 200
    assert response.content == content
    assert site.get("/musl/v1.2.6/source/none?raw").status_code == 404


@pytest.mark.parametrize("version", ["v9.9", "nonsense", "v1.2.7"])
def test_unknown_version(site, version):
    site.add_project("musl", ["v1.2.6", "v1.2.7"], indexed=["v1.2.6"])
    response = site.get(f"/musl/{version}/source", headers={"Accept": "text/html"})
    assert response.status_code == 404
    assert "Unknown version" in response.text
    assert site.get(f"/musl/{version}/C/ident/main").status_code == 404


def test_api_accepts_names_and_tags(site):
    site.add_project("llvm", ["llvmorg-23.1.8"])
    for version in ("23.1.8", "llvmorg-23.1.8", "latest", "latest-rc"):
        response = site.get("/api/ident/llvm/main", params={"version": version})
        assert response.status_code == 200, version


def test_menu(site):
    site.add_project(
        "zephyr",
        ["v4.5.0", "v4.5.0-rc1", "v4.10.0", "v4.10.0-rc1", "v3.7.0", "v3.7.1", "v9.0.0"],
        indexed=["v4.5.0", "v4.5.0-rc1", "v4.10.0", "v4.10.0-rc1", "v3.7.0", "v3.7.1"],
    )
    assert site.sidebar("/zephyr/v4.5.0/source") == [
        "v4",
        "  v4.10",
        "    v4.10.0",
        "    v4.10.0-rc1",
        "  v4.5",
        "    v4.5.0",
        "    v4.5.0-rc1",
        "v3",
        "  v3.7",
        "    v3.7.1",
        "    v3.7.0",
    ]


def test_menu_groups_by_name(site):
    site.add_project(
        "arm-trusted-firmware",
        [
            "v2.14.0",
            "v2.14-rc0",
            "lts-v2.14.9",
            "lts-v2.14.10",
            "lts-test",
            "sandbox/lts-v2.14.1-20260204T1552",
            "arm_cca_v0.1",
        ],
    )
    assert site.sidebar("/arm-trusted-firmware/v2.14.0/source") == [
        "v2",
        "  v2.14",
        "    lts-v2.14.10",
        "    lts-v2.14.9",
        "    v2.14.0",
        "    v2.14-rc0",
    ]


def test_menu_hides_duplicates(site):
    site.add_project("qemu", ["v0.10.1", "v0.10.2", "release_0_10_2", "initial"])
    assert site.sidebar("/qemu/v0.10.2/source") == [
        "v0",
        "  v0.10",
        "    v0.10.2",
        "    v0.10.1",
    ]


def test_menu_single_version_is_a_link(site):
    site.add_project("ofono", ["2.19", "2.18", "1.34"])
    assert site.sidebar("/ofono/2.18/source") == [
        "2",
        "  2.19",
        "  2.18",
        "1",
        "  1.34",
    ]


def test_menu_linux_2_6_has_one_more_level(site):
    tags = [f"v2.6.{i}" for i in range(40)]
    tags += [f"v2.6.{i}.{j}" for i in (32, 35) for j in range(1, 40)]
    site.add_project("linux", tags + ["v4.4", "v4.4.302"])
    menu = site.sidebar("/linux/v4.4/source")
    assert menu[:6] == [
        "v4",
        "  v4.4",
        "    v4.4.302",
        "    v4.4",
        "v2",
        "  v2.6",
    ]
    assert "    v2.6.39" in menu  # alone, so a link
    i = menu.index("    v2.6.32")
    assert menu[i + 1 : i + 3] == ["      v2.6.32.39", "      v2.6.32.38"]
    assert menu[i + 40 : i + 42] == ["      v2.6.32", "    v2.6.31"]


def test_versions_are_computed_once(site, monkeypatch):
    site.add_project("musl", ["v1.2.6", "v1.2.5"])
    site.sidebar("/musl/v1.2.6/source")

    def fail(*args):
        raise AssertionError(f"git {args}")

    monkeypatch.setattr(repo, "git_lines", fail)
    site.sidebar("/musl/v1.2.5/source")
    assert site.location("/musl/latest/source") == "/musl/v1.2.6/source"


def test_project_missing_from_the_table(site):
    site.add_project("musl", ["v1.2.6"])
    site.add_project("other", ["v1.0.0"])
    assert site.get("/other/latest/source").status_code == 404
    assert "/other/" not in site.get("/musl/v1.2.6/source").text
