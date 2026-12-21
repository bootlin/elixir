"""Links to add to the code of a file: identifiers, and files that it names.

A filter finds one kind of link. get_links() runs those of the project."""

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from .families import is_config

if TYPE_CHECKING:  # projects.py imports this file
    from .projects import Project
    from .query import IdentToken, Query


# Context data used by Filters
# version: name of the browsed version
# family: family of file
# path: path of file
# idents: indexed identifiers of the file, see Query.get_file_with_idents()
# get_ident_url: function that returns URL to identifier passed as argument
# get_absolute_source_url: function that returns a URL to file with absolute path passed as an argument
# get_relative_source_url: function that returns a URL to file in directory of current file
@dataclass
class FilterContext:
    query: "Query"
    version: str
    family: str
    filepath: str
    idents: list["IdentToken"]
    get_ident_url: Callable[..., str]
    get_absolute_source_url: Callable[[str], str]
    get_relative_source_url: Callable[[str], str]


# A link on code[start:end]
# is_ident: whether it goes to the page of an identifier
class Link(NamedTuple):
    start: int
    end: int
    url: str
    is_ident: bool = False


# find(ctx, code) returns links, that can overlap those of other filters
class Filter(NamedTuple):
    families: tuple[str, ...]  # of the files it is for, all if empty
    find: Callable[[FilterContext, str], Iterable[Link]]


def for_families(*families):
    return lambda find: Filter(families, find)


# Returns the absolute path of a path relative to the directory of the current file
def path_in_same_dir(ctx: FilterContext, path: str) -> str:
    return f"{os.path.dirname(ctx.filepath).rstrip('/')}/{path}"


# paths: (start, end) in the code -> absolute path. Only one query for all of them
def links_to_existing_files(
    ctx: FilterContext, paths: dict[tuple[int, int], str]
) -> Iterable[Link]:
    existing = ctx.query.files_exist(ctx.version, set(paths.values()))
    for (start, end), path in paths.items():
        if path in existing:
            yield Link(start, end, ctx.get_absolute_source_url(path))


@for_families()
def idents(ctx, code):
    for start, end, name in ctx.idents:
        family = "K" if is_config(name) else ctx.family
        yield Link(start, end, ctx.get_ident_url(name, family), is_ident=True)


# DT compatible strings


# .compatible = "device"
# Example: u-boot/v2023.10/source/drivers/phy/nop-phy.c#L84
@for_families("C")
def compatibles_c(ctx, code):
    for m in re.finditer(r'\.compatible\s*=\s*"(.+?)"', code):
        yield Link(*m.span(1), ctx.get_ident_url(m.group(1), "B"), is_ident=True)


# compatible = "device"
# Example: u-boot/v2023.10/source/arch/arm/dts/ac5-98dx35xx-rd.dts#L37
@for_families("D")
def compatibles_dts(ctx, code):
    for prop in re.finditer(r"compatible.*$", code, flags=re.MULTILINE):
        for m in re.finditer(r'"(.+?)"', prop.group()):
            start, end = m.span(1)
            url = ctx.get_ident_url(m.group(1), "B")
            yield Link(prop.start() + start, prop.start() + end, url, is_ident=True)


# syscon
# Example: linux/v6.9.4/source/Documentation/devicetree/bindings/thermal/brcm,avs-ro-thermal.yaml#L17
# Note that this also finds strings in comments, descriptions and other potentially unrelated properties
@for_families()
def compatibles_bindings(ctx, code):
    if not ctx.filepath.startswith("/Documentation/devicetree/bindings"):
        return
    matches = list(re.finditer(r"[\w-]+,?[\w-]+", code))
    existing = ctx.query.dts_comp_exists_many(m.group() for m in matches)

    for m in matches:
        if m.group() in existing:
            yield Link(*m.span(), ctx.get_ident_url(m.group(), "B"), is_ident=True)


# C files and devicetrees


# #include "file"
# Example: musl/v1.2.5/source/src/dirent/dirfd.c#L2
@for_families("C", "D")
def includes(ctx, code):
    for m in re.finditer(r'^\s*#include\s*"(.*?)"', code, flags=re.MULTILINE):
        yield Link(*m.span(1), ctx.get_relative_source_url(m.group(1)))


# #include <file>
# This works for standalone projects, like kernels and bootloaders. In others,
# we could link headers that are outside the project.
# Example: u-boot/v2023.10/source/env/embedded.c#L16
# directories: where included files are searched
# skip: directory of files whose includes are not links
def system_includes(*directories, skip=None):
    @for_families("C", "D")
    def find(ctx, code):
        if skip and ctx.filepath.startswith(skip):
            return
        matches = list(re.finditer(r"^\s*#include\s*<(.*?)>", code, flags=re.MULTILINE))
        paths = {f"/{d}/{m.group(1)}" for m in matches for d in directories}
        existing = ctx.query.files_exist(ctx.version, paths)

        for m in matches:
            # There are several possible files for asm/, one per architecture
            if m.group(1).startswith("asm/"):
                continue
            for directory in directories:
                path = f"/{directory}/{m.group(1)}"
                if path in existing:
                    yield Link(*m.span(1), ctx.get_absolute_source_url(path))
                    break

    return find


# /include/ "file"
# Example: u-boot/v2023.10/source/arch/powerpc/dts/t1023si-post.dtsi#L12
@for_families("D")
def dts_includes(ctx, code):
    for m in re.finditer(r'^\s*/include/\s*"(.*?)"', code, flags=re.MULTILINE):
        yield Link(*m.span(1), ctx.get_relative_source_url(m.group(1)))


# Kconfig


# source "path/file"
# Example: u-boot/v2023.10/source/Kconfig#L10
@for_families("K")
def kconfig_sources(ctx, code):
    for m in re.finditer(r'^\s*source\s*"([\w/_\.-]+)"', code, flags=re.MULTILINE):
        yield Link(*m.span(1), ctx.get_absolute_source_url(m.group(1)))


# CONFIG_OPTION=y
# Example: u-boot/v2023.10/source/configs/A13-OLinuXino_defconfig#L1
@for_families()
def defconfig_options(ctx, code):
    if ctx.filepath.endswith("defconfig"):
        for m in re.finditer(r"CONFIG_\w+", code):
            yield Link(*m.span(), ctx.get_ident_url(m.group(), "K"), is_ident=True)


# source "path/file"
# Example: uclibc-ng/v1.0.47/source/extra/Configs/Config.in#L176
@for_families()
def config_in_sources(ctx, code):
    name, _ = os.path.splitext(os.path.basename(ctx.filepath))
    if name == "Config":
        for m in re.finditer(r'^\s*source\s*"(.*)"', code, flags=re.MULTILINE):
            yield Link(*m.span(1), ctx.get_absolute_source_url(m.group(1)))


# Makefiles


# file.o
# Example: u-boot/v2023.10/source/Makefile#L1767
@for_families("M")
def make_objects(ctx, code):
    for m in re.finditer(r"(?<=\s)([-\w/]+)\.o(?!\w)(?! :?=)", code):
        path = path_in_same_dir(ctx, f"{m.group(1)}.c")
        yield Link(*m.span(0), ctx.get_absolute_source_url(path))


# dtb-y += file.dtb
# Example: u-boot/v2023.10/source/Makefile#L992
@for_families("M")
def make_dtbs(ctx, code):
    for m in re.finditer(r"(?<=\s)([-\w/+\.]+)\.dtb", code):
        path = path_in_same_dir(ctx, f"{m.group(1)}.dts")
        yield Link(*m.span(0), ctx.get_absolute_source_url(path))


# obj-$(VALUE) += dir/
# Example: u-boot/v2023.10/source/Makefile#L867
@for_families("M")
def make_directories(ctx, code):
    paths = {
        m.span(1): path_in_same_dir(ctx, f"{m.group(2)}/Makefile")
        for m in re.finditer(r"(?<=\s)(([-\w/]+)/)(\s+|$)", code, flags=re.MULTILINE)
    }
    yield from links_to_existing_files(ctx, paths)


# path/file
# Example: u-boot/v2023.10/source/Makefile#L1509
@for_families("M")
def make_files(ctx, code):
    paths = {
        m.span(1): path_in_same_dir(ctx, m.group(1))
        for m in re.finditer(
            r"(?:(?<=\s|=)|(?<=-I))(?!/)([-\w/]+/[-\w\.]+)(\s+|\)|$)", code, flags=re.MULTILINE
        )
    }
    yield from links_to_existing_files(ctx, paths)


# subdir-y += dir
# Example: u-boot/v2023.10/source/examples/Makefile#L9
@for_families("M")
def make_subdirs(ctx, code):
    for m in re.finditer(r"subdir-y\s+(?:\+=|:=)\s+([-\w]+)", code):
        path = path_in_same_dir(ctx, f"{m.group(1)}/Makefile")
        yield Link(*m.span(1), ctx.get_absolute_source_url(path))


# $(srctree)/Makefile
# Example: u-boot/v2023.10/source/Makefile#L1983
@for_families("M")
def make_srctree_files(ctx, code):
    paths = {
        m.span(1): "/" + m.group(2)
        for m in re.finditer(
            r"(?:(?<=\s|=)|(?<=-I))(\$\(srctree\)/((?:[-\w/]+/)?[-\w\.]+))(\s+|\)|$)",
            code,
            flags=re.MULTILINE,
        )
    }
    yield from links_to_existing_files(ctx, paths)


# For all projects, the first ones if they have dts_comp. Others are in projects.py
COMPATIBLES = (compatibles_c, compatibles_dts, compatibles_bindings)
DEFAULT = (idents, includes)

KCONFIG = (kconfig_sources, defconfig_options)
MAKEFILE = (
    make_objects,
    make_dtbs,
    make_directories,
    make_files,
    make_subdirs,
    make_srctree_files,
)


# Returns the links to add to the code of a file, sorted and without overlaps.
# Of links that overlap, the first one is kept, then the longest one.
def get_links(ctx: FilterContext, project: "Project", code: str) -> list[Link]:
    filters = (
        *(COMPATIBLES if project.dts_comp else ()),
        *DEFAULT,
        *project.filters,
    )
    links = [
        link
        for families, find in filters
        if not families or ctx.family in families
        for link in find(ctx, code)
    ]
    links.sort(key=lambda link: (link.start, -link.end))

    result = []
    end = 0
    for link in links:
        if end <= link.start < link.end:
            result.append(link)
            end = link.end
    return result
