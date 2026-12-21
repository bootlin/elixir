# Tests of elixir/projects.py, on the upstream tags of all projects. Those
# are recorded by t/goldens/update.py.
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

import functools
import io
import re
from pathlib import Path

import pytest

from elixir import cli, projects
from elixir.projects import get_versions, latest_version, version_menu

GOLDEN_DIR = Path(__file__).resolve().parent / "goldens"
PROJECTS = sorted(p.name for p in GOLDEN_DIR.iterdir() if p.is_dir())


def recorded_tags(project):
    return (GOLDEN_DIR / project / "git-tags.in").read_text().splitlines()


@functools.cache
def recorded_versions(project):
    return get_versions(project, recorded_tags(project))


def names(versions):
    return [version.name for version in versions]


def test_tags_command(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("release/15.1.0\nunexpected\n"))
    cli.main(["tags", "freebsd"])
    out, err = capsys.readouterr()
    assert out == "15.1 release/15.1.0\n"
    assert err == "unknown tag unexpected\n"


def test_all_projects_are_recorded():
    assert PROJECTS == sorted(p for p in projects.PROJECTS if p != "testproj")


@pytest.mark.parametrize("project", PROJECTS)
def test_golden_versions(project):
    versions, _ = recorded_versions(project)
    lines = [f"{v.name} {v.tag}{' rc' if v.is_rc else ''}" for v in versions]
    golden = GOLDEN_DIR / project / "versions.out"
    assert lines == golden.read_text().splitlines()


@pytest.mark.parametrize("project", PROJECTS)
def test_no_unknown_tag(project):
    _, unknown = recorded_versions(project)
    assert unknown == []


@pytest.mark.parametrize("project", PROJECTS)
def test_names_start_with_a_number(project):
    versions, _ = recorded_versions(project)
    for name in names(versions):
        assert re.fullmatch(r"(lts-)?v?\d+\.\d[\w.+-]*", name), name


@pytest.mark.parametrize("project", PROJECTS)
def test_tags_do_not_share_a_name(project):
    """Duplicates have to be skipped explicitly"""
    tags = recorded_tags(project)
    versions, unknown = recorded_versions(project)
    skip = projects.PROJECTS[project].skip
    skipped = [tag for tag in tags if skip and re.fullmatch(skip, tag)]
    assert len(versions) + len(unknown) + len(skipped) == len(tags)


@pytest.mark.parametrize("project", PROJECTS)
def test_url_names_are_not_ambiguous(project):
    owner = {}
    for version in recorded_versions(project)[0]:
        for key in set(version.url_names):
            assert owner.setdefault(key, version) is version, key


@pytest.mark.parametrize("project", PROJECTS)
def test_latest_is_the_highest_release(project):
    versions, _ = recorded_versions(project)

    def number(version):
        return [int(n) for n in re.findall(r"\d+", version.name)]

    releases = [v for v in versions if not v.is_rc]
    assert latest_version(versions) == max(releases, key=number)
    latest_rc = latest_version(versions, rc=True)
    assert latest_rc == versions[0]


@pytest.mark.parametrize(
    "project, tag, name, is_rc",
    [
        ("musl", "v1.2.6", "v1.2.6", False),
        ("amazon-freertos", "202012.01", "202012.01", False),
        ("amazon-freertos", "202203.00", "202203.00", False),
        ("amazon-freertos", "201906.00_Major", "201906.00_Major", False),
        ("arm-trusted-firmware", "lts-v2.14.15", "lts-v2.14.15", False),
        ("arm-trusted-firmware", "lts-v2.8-rc0", "lts-v2.8-rc0", True),
        ("arm-trusted-firmware", "v1.3_rc1", "v1.3_rc1", True),
        ("arm-trusted-firmware", "for-v0.4-rc0", "v0.4-rc0", True),
        ("busybox", "1_36_1", "1.36.1", False),
        ("busybox", "0_52", "0.52", False),
        ("busybox", "1_00_rc3", "1.00.rc3", True),
        ("busybox", "0_29alpha2", "0.29alpha2", True),
        ("dpdk", "v1.6.0r2", "v1.6.0r2", False),
        ("freebsd", "release/15.1.0", "15.1", False),
        ("freebsd", "release/4.6.2", "4.6.2", False),
        ("glibc", "glibc-2.44", "2.44", False),
        ("glibc", "glibc-1.90", "1.90", False),
        ("grub", "grub-2.02-beta3", "2.02-beta3", True),
        ("grub", "1.99", "1.99", False),
        ("linux", "v2.6.32.71", "v2.6.32.71", False),
        ("linux", "2.4.0-test9pre7", "v2.4.0-test9pre7", True),
        ("linux", "0.95c+", "v0.95c+", False),
        ("llvm", "llvmorg-23.1.0-rc3", "23.1.0-rc3", True),
        ("mesa", "mesa-10.1-devel", "10.1-devel", True),
        ("op-tee", "10.0.0", "10.0.0", False),
        ("u-boot", "U_BOOT_0_1_0", "v0.1.0", False),
        ("u-boot", "U-Boot-1_2_0", "v1.2.0", False),
        ("xen", "RELEASE-4.22.0", "4.22.0", False),
        ("zephyr", "v1.7.1-rc", "v1.7.1-rc", True),
    ],
)
def test_name(project, tag, name, is_rc):
    assert get_versions(project, [tag]) == ([projects.Version(tag, name, is_rc)], [])


@pytest.mark.parametrize(
    "project, tag",
    [
        ("amazon-freertos", "20210526_Archive"),
        ("arm-trusted-firmware", "sandbox/lts-v2.14.1-20260204T1552"),
        ("arm-trusted-firmware", "for-v0.4/05.20"),
        ("bluez", "libs-3.9"),
        ("dpdk", "23.11.5-rc1"),
        ("freebsd", "release/15.1.0-p8"),
        ("freebsd", "vendor/openssh/9.9p2"),
        ("glibc", "glibc-2.44.9000"),
        ("glibc", "glibc-2.25.90"),
        ("glibc", "changelog-ends-here"),
        ("glibc", "glibc-2.16-ports-merge"),
        ("linux", "assoc-array-fixes"),
        ("linux", "assoc-array-fixes-v2"),
        ("linux", "v5.12-rc1-dontuse"),
        ("linux", "v2.6.11-tree"),
        ("llvm", "llvmorg-24-init"),
        ("mesa", "mesa_7_7_1"),
        ("mesa", "26.3-branchpoint"),
        ("mesa", "mesa-7.7-rc2-1"),
        ("mesa", "mesa-6.5.1-0.1"),
        ("mesa", "mesa-18.0-0-rc1"),
        ("qemu", "release_0_10_2"),
        ("u-boot", "LABEL_2006_06_30_2020"),
        ("xen", "4.9.0-rc9"),
    ],
)
def test_skipped(project, tag):
    assert get_versions(project, [tag]) == ([], [])


@pytest.mark.parametrize(
    "project, tag",
    [
        ("linux", "some-fixes"),
        ("llvm", "llvm-25.1.0"),
        ("mesa", "v27.0.0"),
        ("musl", "here"),
        ("musl", "v1.2.7-rc1"),
        ("llvm", "llvmorg-25.1.0-beta1"),
    ],
)
def test_unknown_tags_are_reported(project, tag):
    assert get_versions(project, [tag]) == ([], [tag])


@pytest.mark.parametrize(
    "ordered",
    [
        "v10.0 v9.10.0 v9.9.1 v9.9 v9.9-rc10 v9.9-rc9 v9.8.12 v9.8.2",
        "v2.4.0 v2.4.0-test12 v2.4.0-test9 v2.4.0-test9pre7 v2.4.0-test1",
        "v2.0.40 v2.0.40pre3 v2.0.40pre2 v2.0.39",
        "v1.0 v0.99.15j v0.99.15a v0.99.15 v0.99.14z v0.95c+ v0.95",
    ],
)
def test_order(ordered):
    ordered = ordered.split()
    assert names(get_versions("linux", sorted(ordered))[0]) == ordered


def test_order_of_lts_releases():
    ordered = ["v2.16.0", "lts-v2.16.0", "v2.16-rc0", "lts-v2.14.2", "v2.14.0"]
    assert names(get_versions("arm-trusted-firmware", sorted(ordered))[0]) == ordered


def test_order_does_not_depend_on_tag_names():
    tags = ["v1.3.4", "U-Boot-1_2_0", "U_BOOT_0_1_0", "v2008.10"]
    assert names(get_versions("u-boot", tags)[0]) == [
        "v2008.10",
        "v1.3.4",
        "v1.2.0",
        "v0.1.0",
    ]


@pytest.mark.parametrize(
    "tags, latest, latest_rc",
    [
        (["v7.3", "v7.4-rc1"], "v7.3", "v7.4-rc1"),
        (["v7.3-rc7", "v7.3"], "v7.3", "v7.3"),
        (["v7.4-rc1"], "v7.4-rc1", "v7.4-rc1"),  # nothing better
    ],
)
def test_latest(tags, latest, latest_rc):
    versions, _ = get_versions("linux", tags)
    assert latest_version(versions).name == latest
    assert latest_version(versions, rc=True).name == latest_rc


def test_latest_without_versions():
    assert latest_version([]) is None


def flat(menu):
    for entry in menu:
        if isinstance(entry, str):
            yield entry
        else:
            yield from flat(entry[1])


def depth(menu):
    return 1 + max((depth(e[1]) for e in menu if isinstance(e, tuple)), default=0)


@pytest.mark.parametrize("project", PROJECTS)
def test_menu_has_all_versions(project):
    all_names = names(recorded_versions(project)[0])
    menu = version_menu(all_names)
    assert list(flat(menu)) == all_names
    assert depth(menu) <= (4 if project == "linux" else 3)


def test_menu_large_submenus():
    menu = dict(version_menu(names(recorded_versions("linux")[0])))
    four_levels = [
        entry[0]
        for entries in menu.values()
        for entry in entries
        if isinstance(entry, tuple) and depth(entry[1]) > 1
    ]
    assert four_levels == ["v2.6", "v2.4"]


def test_menu():
    assert version_menu(["v2.1", "v2.0.1", "v2.0", "v2.0-rc1", "v1.0-a"]) == [
        ("v2", ["v2.1", ("v2.0", ["v2.0.1", "v2.0", "v2.0-rc1"])]),
        ("v1", ["v1.0-a"]),
    ]


def test_menu_without_v():
    assert version_menu(["2.1.1", "2.1.0", "1.0"]) == [
        ("2", [("2.1", ["2.1.1", "2.1.0"])]),
        ("1", ["1.0"]),
    ]


def test_menu_lts():
    assert version_menu(["lts-v2.14.2", "v2.14.0", "lts-v2.12.0"]) == [
        ("v2", [("v2.14", ["lts-v2.14.2", "v2.14.0"]), "lts-v2.12.0"]),
    ]


def test_menu_dates():
    assert version_menu(["202203.00", "202012.01", "202012.00", "v1.4.9"]) == [
        ("2022", ["202203.00"]),
        ("2020", ["202012.01", "202012.00"]),
        ("v1", ["v1.4.9"]),
    ]
