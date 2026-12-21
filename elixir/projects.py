#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#                           and contributors
#
#  Elixir is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Elixir is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with Elixir.  If not, see <http://www.gnu.org/licenses/>.

"""What is specific to each project.

Projects only turn Git tags into version names, such as llvmorg-23.1.8 into
23.1.8. Names are those that the project uses for its releases. The order, the
menu and the latest version come from the names."""

import re
import sys
from dataclasses import dataclass, field

from . import filters


@dataclass(frozen=True)
class Version:
    tag: str  # in Git
    name: str  # in URLs and pages
    is_rc: bool

    @property
    def db_keys(self):
        """Keys this version may have in the databases. It is the tag, but
        older databases have 1.38.0, v15.1 and v4.22.0 for busybox, freebsd
        and xen."""
        return (self.tag, self.name, "v" + self.name)


@dataclass(frozen=True)
class Project:
    """All regular expressions have to match a whole tag"""

    # (regular expression, name) pairs, the first that matches is used
    names: tuple
    # Matches the tags of release candidates and other pre-releases
    rc: str | None
    # Matches the tags that are no version, or a duplicate. Other tags that
    # are not in names are reported.
    skip: str | None = None
    remotes: tuple = ()
    # Devicetree compatible strings
    dts_comp: bool = False
    # Links that only make sense in some projects, see filters.py
    filters: tuple = ()
    # The comment character of assembly files depends on the architecture:
    # directory of arch/ -> syntax in GasLexer.gasm_comment_chars_map
    gas_archs: dict = field(default_factory=dict)


# The name is the tag
TAG = r"\g<0>"

PROJECTS = {
    "amazon-freertos": Project(
        remotes=("https://github.com/aws/amazon-freertos.git",),
        names=(
            (r"v\d+\.\d+\.\d+", TAG),
            (r"\d{6}\.\d+(_Major)?", TAG),
        ),
        rc=None,
        skip=r"20210526_Archive",
        filters=(filters.make_subdirs,),
    ),
    "arm-trusted-firmware": Project(
        remotes=("https://github.com/ARM-software/arm-trusted-firmware",),
        names=(
            (r"(lts-)?v\d+\.\d+(\.\d+)?([-_]rc\d+)?", TAG),
            (r"v\d+\.\d+-Juno(-\d+\.\d+(-rc\d+)?)?", TAG),
            (r"for-(v0\.4-rc0)", r"\1"),
        ),
        rc=r".*[-_]rc\d+",
        skip=r"sandbox/.*|arm_cca_.*|lts-test|for-v0\.4/.*",
        dts_comp=True,
        filters=(filters.system_includes("include"),),
    ),
    "barebox": Project(
        remotes=("https://git.pengutronix.de/git/barebox",),
        names=((r"v\d+\.\d+\.\d+", TAG),),
        rc=None,
        skip=r"v2\.0\.0-rc.*|v2011\.04\.0-phytec-.*|freescale-.*",
        dts_comp=True,
        filters=(
            filters.dts_includes,
            *filters.KCONFIG,
            filters.system_includes("include"),
            *filters.MAKEFILE,
        ),
    ),
    "bluez": Project(
        remotes=("https://git.kernel.org/pub/scm/bluetooth/bluez.git",),
        names=((r"\d+\.\d+", TAG),),
        rc=None,
        skip=r"(libs|utils)-.*",
    ),
    "busybox": Project(
        remotes=("https://git.busybox.net/busybox",),
        names=(
            (r"(\d+)_(\d+)", r"\1.\2"),
            (r"(\d+)_(\d+)_((pre|rc)?\d+)", r"\1.\2.\3"),
            (r"(\d+)_(\d+(alpha|pre)\d+)", r"\1.\2"),
        ),
        rc=r".*(alpha|pre|rc)\d+",
    ),
    "coreboot": Project(
        remotes=("https://review.coreboot.org/coreboot.git",),
        names=((r"\d+\.\d+(\.\d+)?", TAG),),
        rc=None,
        filters=(filters.dts_includes, *filters.KCONFIG, *filters.MAKEFILE),
    ),
    "dpdk": Project(
        remotes=(
            "https://dpdk.org/git/dpdk",
            "https://dpdk.org/git/dpdk-stable",
        ),
        names=(
            (r"v\d+\.\d+(\.\d+)?(-rc\d+)?", TAG),
            (r"v1\.\d+\.\d+r\d+", TAG),
        ),
        rc=r".*-rc\d+",
        # There is a v23.11.5-rc1 too, on another commit
        skip=r"23\.11\.5-rc1",
    ),
    "freebsd": Project(
        remotes=("https://git.freebsd.org/src.git",),
        names=(
            # Releases are called 15.1, not 15.1.0
            (r"release/(\d+\.\d+)\.0", r"\1"),
            (r"release/(\d+\.\d+\.\d+)", r"\1"),
        ),
        rc=None,
        skip=r"(bc|upstream|vendors?|verndor)/.*|(llvmorg|zfs)-.*"
        r"|release/.*(_cvs|-p\d+)|release/\d+\.\d+(\.\d+\.\d+)?"
        r"|2023\.08\.19-.*|here",
    ),
    "glibc": Project(
        remotes=("https://sourceware.org/git/glibc.git",),
        names=((r"glibc-(\d+\.\d+(\.\d+)?b?)", r"\1"),),
        rc=None,
        # glibc-2.44.9000 opens the development of 2.45
        skip=r"(cvs|fedora)/.*|changelog-ends-here|glibc-2\..*\.90(00)?"
        r"|glibc-2\.16-(tps|ports-.*)",
    ),
    "grub": Project(
        remotes=("https://git.savannah.gnu.org/git/grub.git",),
        names=(
            (r"grub-(\d+\.\d+(-(beta|rc)\d+a?)?)", r"\1"),
            (r"\d+\.\d+(\.\d+)?", TAG),
        ),
        rc=r".*-(beta|rc)\d+a?",
        # Duplicates of grub-2.02
        skip=r"2\.02(-.*)?",
    ),
    "iproute2": Project(
        remotes=("https://git.kernel.org/pub/scm/network/iproute2/iproute2.git",),
        names=(
            (r"v\d+\.\d+\.\d+(\.\d+)?(-rc\d+)?", TAG),
            (r"v2\.\d+\.\d+-\d+", TAG),
        ),
        rc=r".*-rc\d+",
        skip=r"ss-?\d+|v2_6_.*",
        filters=filters.MAKEFILE,
    ),
    "linux": Project(
        remotes=(
            "https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git",
            "https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git",
            "https://github.com/bootlin/linux-history.git",
        ),
        names=(
            (r"v\d+\.\d+(\.\d+)*(-rc\d+)?", TAG),
            # Old versions have all kinds of suffixes, and most have no v
            (r"v?([012]\.\d+.*)", r"v\1"),
        ),
        rc=r".*(-rc|-test|alpha|pre).*",
        skip=r"pre2\.0\..*|lia64-.*|assoc-array-fixes.*|.*-dontuse"
        # Duplicate of v2.6.11
        r"|v2\.6\.11-tree",
        dts_comp=True,
        filters=(
            filters.dts_includes,
            *filters.KCONFIG,
            *filters.MAKEFILE,
            # include/uapi contains includes to user headers under #ifndef __KERNEL__
            filters.system_includes("include", skip="/include/uapi/"),
        ),
        gas_archs={
            "alpha": "alpha",
            "arc": "arc",
            "arm": "arm32",
            "csky": "csky",
            "m68k": "m68k",
            "microblaze": "microblaze",
            "mips": "mips",
            "openrisc": "openrisc",
            "parisc": "parisc",
            "s390": "s390",
            "sh": "sh",
            "sparc": "sparc",
            "um": "x86",
            "x86": "x86",
            "xtensa": "xtensa",
        },
    ),
    "llvm": Project(
        remotes=("https://github.com/llvm/llvm-project.git",),
        names=((r"llvmorg-(\d+\.\d+\.\d+(-rc\d+)?)", r"\1"),),
        rc=r".*-rc\d+",
        skip=r"llvmorg-\d+-init",
    ),
    "mesa": Project(
        remotes=("https://gitlab.freedesktop.org/mesa/mesa.git",),
        names=((r"mesa-(\d+\.\d+(\.\d+)?(-rc\d+|-devel)?)", r"\1"),),
        rc=r".*(-rc\d+|-devel)",
        # Many personal tags, so skip all that do not start with a version.
        # This includes mesa_7_7_1 and older ones.
        skip=r"(?!(mesa-|v)?\d).*|.*-branchpoint|7\.8-rc\d|mesa-6_5-.*"
        # Debian packages, and a duplicate of mesa-18.0.0-rc1
        r"|mesa-[67]\.[\d.]+(-rc\d+)?-[\d.]+|mesa-18\.0-0-rc1",
    ),
    "musl": Project(
        remotes=("https://git.musl-libc.org/git/musl",),
        names=((r"v\d+\.\d+\.\d+", TAG),),
        rc=None,
    ),
    "ofono": Project(
        remotes=("https://git.kernel.org/pub/scm/network/ofono/ofono.git",),
        names=((r"\d+\.\d+", TAG),),
        rc=None,
    ),
    "op-tee": Project(
        remotes=("https://github.com/OP-TEE/optee_os.git",),
        names=((r"\d+\.\d+\.\d+(-rc\d+)?", TAG),),
        rc=r".*-rc\d+",
        skip=r"20160825-for-lmg",
    ),
    "opensbi": Project(
        remotes=("https://github.com/riscv-software-src/opensbi",),
        names=((r"v\d+\.\d+(\.\d+)?", TAG),),
        rc=None,
        filters=filters.KCONFIG,
    ),
    "qemu": Project(
        remotes=("https://gitlab.com/qemu-project/qemu.git",),
        names=((r"v\d+\.\d+(\.\d+)*(-rc\d+)?", TAG),),
        rc=r".*-rc\d+",
        # release_0_5_1 to release_0_10_2 are duplicates
        skip=r"release_.*|initial",
        filters=filters.KCONFIG,
    ),
    "toybox": Project(
        remotes=("https://github.com/landley/toybox.git",),
        names=((r"\d+\.\d+\.\d+(\.\d+)?", TAG),),
        rc=None,
    ),
    "u-boot": Project(
        remotes=("https://source.denx.de/u-boot/u-boot.git",),
        names=(
            (r"v\d+\.\d+(\.\d+)?(-rc\d+)?", TAG),
            (r"U(?:-Boot-|_BOOT_)(\d+)_(\d+)_(\d+)", r"v\1.\2.\3"),
        ),
        rc=r".*-rc\d+",
        skip=r"(LABEL_|DENX-).*|.*-dont-use",
        dts_comp=True,
        filters=(
            filters.dts_includes,
            *filters.KCONFIG,
            filters.system_includes("include"),
            *filters.MAKEFILE,
        ),
        gas_archs={
            "arc": "arc",
            "arm": "arm32",
            "m68k": "m68k",
            "microblaze": "microblaze",
            "mips": "mips",
            "riscv": "riscv",
            "sandbox": "x86",
            "sh": "sh",
            "x86": "x86",
            "xtensa": "xtensa",
        },
    ),
    "uclibc-ng": Project(
        remotes=("https://git.uclibc-ng.org/git/uclibc-ng.git",),
        names=((r"v\d+\.\d+\.\d+", TAG),),
        rc=None,
        filters=(filters.config_in_sources,),
    ),
    "vpp": Project(
        remotes=("https://gerrit.fd.io/r/vpp",),
        names=((r"v\d+\.\d+(\.\d+)?(-rc\d+)?", TAG),),
        rc=r".*-rc\d+",
        filters=(
            filters.system_includes("src", "src/plugins", "src/vpp-api", "src/vpp-api/vapi"),
            filters.make_files,
        ),
    ),
    "xen": Project(
        remotes=("https://xenbits.xen.org/git-http/xen.git",),
        names=((r"RELEASE-(\d+\.\d+\.\d+(\.\d+)?)", r"\1"),),
        rc=None,
        # Release candidates are tagged 4.9.0-rc1
        skip=r"\d.*|(xen|split|latest)-.*|beta1|ia64-stable|semistable"
        r"|sparse-tree-deprecated",
    ),
    "zephyr": Project(
        remotes=("https://github.com/zephyrproject-rtos/zephyr",),
        names=((r"v\d+\.\d+\.\d+(-rc\d*)?", TAG),),
        rc=r".*-rc\d*",
        # zephyr-v1.0.0 duplicates v1.0.0
        skip=r"zephyr-v.*",
        dts_comp=True,
        filters=(filters.dts_includes, *filters.KCONFIG, filters.system_includes("include")),
    ),
    # The project of the test suite
    "testproj": Project(
        names=((r"v\d+\.\d+", TAG),),
        rc=None,
        dts_comp=True,
    ),
}


def _sort_key(name):
    """Orders names like v1.2-rc1 < v1.2 < v1.2.1 < v1.2a < v1.10"""
    prefix = re.match(r"\D*", name).group()
    key = []
    for part in re.findall(r"\d+|\D+", name[len(prefix) :]):
        if part.isdigit():
            key.append((int(part), ""))
        elif re.match(r"-|_rc|\.?(alpha|beta|pre|rc)", part):
            key.append((0, part))
        else:
            key.append((2 if part == "." else 3, part))
    # v2.16.0 is above lts-v2.16.0
    return key + [(1, "")], -len(prefix)


def get_versions(project, tags):
    """The versions, newest first, and the unknown tags"""
    config = PROJECTS[project]
    versions = {}
    unknown = []
    for tag in tags:
        if config.skip and re.fullmatch(config.skip, tag):
            continue
        for pattern, replacement in config.names:
            match = re.fullmatch(pattern, tag)
            if match:
                name = match.expand(replacement)
                is_rc = bool(config.rc and re.fullmatch(config.rc, tag))
                versions[name] = Version(tag, name, is_rc)
                break
        else:
            unknown.append(tag)

    return [versions[n] for n in sorted(versions, key=_sort_key, reverse=True)], unknown


def latest_version(versions, rc=False):
    """Versions have to be sorted, newest first"""
    for version in versions:
        if rc or not version.is_rc:
            return version
    return versions[0] if versions else None


# Larger submenus get one more level if versions have four numbers: linux 2.6
_LARGE_SUBMENU = 100


def _group(names, pattern):
    groups = {}
    for name in names:
        match = re.match(pattern, name.removeprefix("lts-"))
        groups.setdefault(match.group() if match else name, []).append(name)
    return groups.items()


def _submenu(names, pattern):
    return [
        group[0] if len(group) == 1 else (label, group) for label, group in _group(names, pattern)
    ]


def version_menu(names):
    """A list of names and (label, list) submenus"""
    menu = []
    # 202012.01 goes into 2020
    for major, major_names in _group(names, r"\d{4}(?=\d\d\.)|v?\d+"):
        submenu = []
        for entry in _submenu(major_names, r"v?\d+\.\d+"):
            if isinstance(entry, tuple) and len(entry[1]) > _LARGE_SUBMENU:
                label, group = entry
                if any(re.match(r"v?\d+(\.\d+){3}", name) for name in group):
                    entry = (label, _submenu(group, r"v?\d+\.\d+\.\d+"))
            submenu.append(entry)
        menu.append((major, submenu))
    return menu


def main():
    usage = "usage: python3 -m elixir.projects {list | remotes PROJECT | versions PROJECT}"
    if len(sys.argv) == 3 and sys.argv[2] not in PROJECTS:
        sys.exit(f"{sys.argv[2]}: unknown project, add it to elixir/projects.py")
    match sys.argv[1:]:
        case ["list"]:
            print(*(p for p, config in PROJECTS.items() if config.remotes), sep="\n")
        case ["remotes", project]:
            print(*PROJECTS[project].remotes, sep="\n")
        case ["versions", project]:
            # Reads tags, one per line
            versions, unknown = get_versions(project, sys.stdin.read().splitlines())
            for v in versions:
                print(v.name, v.tag, *(["rc"] if v.is_rc else []))
            for tag in unknown:
                print("unknown tag", tag, file=sys.stderr)
        case _:
            sys.exit(usage)


if __name__ == "__main__":
    main()
