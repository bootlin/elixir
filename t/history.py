# A project with a few versions, that has what is hard to index and to show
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

import subprocess

from elixir import data

PROJECT = "linux"  # for its filters and its DT bindings

LED_C = """\
#include <linux/led.h>
#include "led.h"

/**
 * led_init() - start the LED
 */
int led_init(void)
{
	return LED_MAX + led_count;
}

static const struct of_device_id led_match[] = {
	{ .compatible = "acme,led" },
};
"""
LIB_C = "int led_count;\nint shared;\n"
OLD_C = "int removed_later(void)\n{\n\treturn 0;\n}\n"
LED_TXT = "Required properties:\n- compatible: acme,led\n"


class Symlink(str):
    pass


# What each tag changes: path -> content, or None to remove it
TAGS = {
    "v6.0": {
        "Makefile": "obj-y += drivers/\nobj-$(CONFIG_LED) += lib.o\n",
        "Kconfig": 'source "drivers/Kconfig"\n',
        "drivers/Makefile": "obj-$(CONFIG_LED) += led.o\n",
        "drivers/Kconfig": 'config LED\n\tbool "LED <support>"\n',
        "drivers/led.c": LED_C,
        "drivers/led.h": "struct led {\n\tint on;\n};\n",
        "include/linux/led.h": "#define LED_MAX 3\nint led_init(void);\n",
        "lib.c": LIB_C,
        "old.c": OLD_C,
        # As devicetrees include headers
        "arch/arm/boot/dts/board.dts": (
            '/include/ "soc.dtsi"\n#include <linux/led.h>\n'
            '&uart0 {\n\tled0: led {\n\t\tcompatible = "acme,led";\n\t\tmax = <LED_MAX>;\n\t};\n};\n'
        ),
        "arch/arm/boot/dts/soc.dtsi": "/ {\n\tuart0: serial {\n\t};\n};\n",
        "arch/arm/entry.S": "ENTRY(led_entry)\n\tbl led_init\n",
        "Documentation/led.txt": LED_TXT,
        "latin1.c": b"/* caf\xe9 */\nint latin1(void)\n{\n\treturn led_init();\n}\n",
        "windows.c": "\ufeffint windows;\r\nint *p = &windows;\r\n",
        "d\xe9j\xe0.c": "int accents;\n",
        "with space.c": "int space = LED_MAX;\n",
        'odd/%41 <i>&"?#.c': "int odd;\n",
        "empty.c": "",
        "logo.bin": bytes(range(256)),
        ".hidden": "hidden\n",
        "link.c": Symlink("lib.c"),
        "drivers/headers": Symlink("../include"),
    },
    # Names of older versions, and one that is only defined later
    "v6.1": {
        "a.c": "\nint shared;\nint a = led_count + removed_later() + late_name;\n",
        "copy/lib.c": LIB_C,
    },
    # Documents are parsed as bindings once they are in this directory
    "v6.2": {
        "old.c": None,
        "lib.c": None,
        "lib/lib.c": LIB_C,
        "link.c": Symlink("lib/lib.c"),
        "Makefile": "obj-y += drivers/\nobj-$(CONFIG_LED) += lib/lib.o\n",
        "Documentation/led.txt": None,
        "Documentation/devicetree/bindings/led.txt": LED_TXT,
    },
    # Uses a name that only older versions define
    "v6.3": {
        "late.c": "int late_name;\n",
        "late_user.c": "int b = late_name + removed_later();\n",
        "drivers/led.c": LED_C.replace("LED_MAX + led_count", "LED_MAX"),
    },
    # Only has content of older versions
    "v6.4-rc1": {
        "old.c": OLD_C,
        "a.c": None,
    },
}


def git(repo_dir, *args):
    config = ("-c", "user.name=t", "-c", "user.email=t")
    return subprocess.run(
        ("git", "-C", str(repo_dir), *config, *args), check=True, stdout=subprocess.PIPE
    ).stdout


def build(project_dir):
    """Creates the repository, one tag at a time, and yields after each"""
    repo_dir = project_dir / "repo"
    repo_dir.mkdir(parents=True)
    (project_dir / "data").mkdir()
    git(repo_dir, "init", "-q")
    git(repo_dir, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},submodule")
    (repo_dir / "submodule").mkdir()
    for tag, changes in TAGS.items():
        for path, content in changes.items():
            file = repo_dir / path
            file.unlink(missing_ok=True)
            if content is None:
                continue
            file.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Symlink):
                file.symlink_to(content)
            else:
                file.write_bytes(content if isinstance(content, bytes) else content.encode())
        git(repo_dir, "add", ".")
        git(repo_dir, "commit", "-qm", tag)
        git(repo_dir, "tag", tag)
        yield tag


def dump(project_dir):
    """All that is indexed, as text. Files with the same content are listed under
    the first one, and ids are left out."""
    with data.connect_ro(project_dir / "data" / "data.duckdb") as conn:
        conn.execute("""
            CREATE TEMP TABLE contents AS
            SELECT blobid, arg_min(tag || ' ' || filepath, (versionid, filepath)) AS content
            FROM version_objects_all JOIN versions USING (versionid) GROUP BY blobid""")
        sections = {
            "files": """
                SELECT tag, filepath, '=', content
                FROM version_objects_all JOIN versions USING (versionid) JOIN contents USING (blobid)
                ORDER BY ALL""",
            "definitions, references and documentation": """
                SELECT content, line, kind, family, name, type FROM (
                    SELECT blobid, identid, defline AS line, 'def' AS kind, family::VARCHAR AS family, deftype AS type FROM defs_all
                    UNION ALL
                    SELECT blobid, identid, refline, 'ref', family::VARCHAR, '' FROM refs_all
                    UNION ALL
                    SELECT blobid, identid, line, 'doc', family::VARCHAR, '' FROM docs_all)
                JOIN idents USING (identid) JOIN contents USING (blobid)
                ORDER BY ALL""",
            "names: families of definitions, of macros, has_def, has_comp": """
                SELECT name, def_fams, macro_fams, has_def, has_comp FROM idents ORDER BY ALL""",
        }
        lines = []
        for title, query in sections.items():
            lines.append(f"# {title}")
            for row in conn.execute(query).fetchall():
                lines.append(" ".join(map(str, row)).rstrip())
    return "\n".join(lines) + "\n"
