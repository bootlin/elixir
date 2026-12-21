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

# List all families supported by Elixir
families = ["A", "B", "C", "D", "K", "M"]

# Those families have databases that cache the content of definitions.db.
# This allows faster lookup.
CACHED_DEFINITIONS_FAMILIES = ["C", "K", "D", "M"]


# Kconfig files have FOO, and other files CONFIG_FOO: both are named CONFIG_FOO
def ident_name(word, family):
    return "CONFIG_" + word if family == "K" else word


def is_config(name):
    return name.startswith("CONFIG_")


def valid_family(family):
    return family in families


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


# 1 char values are file families
# 2 chars values with a M are macros families
compatibility_list = {"C": ["C", "K"], "K": ["K"], "D": ["D", "CM"], "M": ["K"]}


# Check if families are compatible
# First argument can be a list of different families
# Second argument is the key for choosing the right array in the compatibility list
def compatible_family(file_family, requested_family):
    return any(item in file_family for item in compatibility_list[requested_family])


# Check if a macro is compatible with the requested family
# First argument can be a list of different families
# Second argument is the key for choosing the right array in the compatibility list
def compatible_macro(macro_family, requested_family):
    result = False
    for item in macro_family:
        item += "M"
        result = result or item in compatibility_list[requested_family]
    return result
