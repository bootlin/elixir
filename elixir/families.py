#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017  Mikaël Bouillot
#  <mikael.bouillot@bootlin.com>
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

"""The families of files, and how identifiers are named in them"""

import os
from typing import NamedTuple


class Family(NamedTuple):
    label: str | None  # in the search menu, None if it is not there
    bit: int = 0  # in the columns def_fams and macro_fams of idents
    # Families whose definitions are links in the files of this one
    links: tuple[str, ...] = ()
    # Families of the definitions and references that a search shows
    defs: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()
    # C macros are links and are shown too
    c_macros: bool = False


# Of files and searches. A and B are only for searches: compatible strings (B)
# are defined in C files, used in devicetrees and documented in the bindings.
FAMILIES = {
    "A": Family("All symbols", defs=("C", "D", "K", "M"), refs=("C", "D", "K", "M")),
    "C": Family("C/CPP/ASM", bit=1, links=("C", "K"), defs=("C",), refs=("C",)),
    "K": Family("Kconfig", bit=4, links=("K",), defs=("K",), refs=("C", "K", "M")),
    "D": Family("Devicetree", bit=2, links=("D",), defs=("D",), refs=("D",), c_macros=True),
    "B": Family("DT compatible"),
    "M": Family(None, bit=8, links=("K",), defs=("M",)),
}


# Kconfig files have FOO, and other files CONFIG_FOO: both are named CONFIG_FOO
def ident_name(word, family):
    return "CONFIG_" + word if family == "K" else word


def is_config(name):
    return name.startswith("CONFIG_")


def valid_family(family):
    return family in FAMILIES


# The only place that knows which files are parsed, and as what
def get_file_family(path):
    name, ext = os.path.splitext(os.path.basename(path).lower())

    if ext in [".c", ".cc", ".cpp", ".c++", ".cxx", ".h", ".hpp", ".s"]:
        return "C"  # C file family and ASM
    elif ext in [".dts", ".dtsi"]:
        return "D"  # Devicetree files
    elif name[:7] == "kconfig" and ext != ".rst":
        # Some files are named like Kconfig-nommu so we only check the first 7 letters
        # We also exclude documentation files that can be named kconfig
        return "K"  # Kconfig files
    elif name[:8] == "makefile" and ext != ".rst" or ext == ".mk":
        return "M"  # Makefiles
    else:
        return None
