#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#  and contributors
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

import codecs
import logging
import os
from typing import NamedTuple

import duckdb

from . import data, projects, repo
from .families import FAMILIES, get_file_family, ident_name
from .lexers import get_lexer
from .lexers.utils import TokenType
from .repo import decode

logger = logging.getLogger(__name__)


# DuckDB does not use the index of idents for a list parameter: there is one ?
# per name
def _placeholders(values):
    return ", ".join("?" * len(values))


# An indexed identifier in the text of a file: text[start:end]
# In Kconfig files, the text does not have all of the name: see families.ident_name()
class IdentToken(NamedTuple):
    start: int
    end: int
    name: str


class SymbolInstance(NamedTuple):
    path: str
    lines: list[int]
    type: str | None = None

    def __str__(self):
        lines = ",".join(map(str, self.lines))
        type_repr = f" , type: {self.type}" if self.type else ""
        return f"Symbol in path: {self.path}, line: {lines}{type_repr}"


# Opens the projects of root that have a database, ex: "/srv/elixir-data/".
# New databases are only used after a restart.
def open_queries(root):
    queries = {}
    for project in sorted(projects.PROJECTS):
        project_dir = os.path.join(root, project)
        db = os.path.join(project_dir, "data", "data.duckdb")
        if os.path.exists(db) and os.path.exists(os.path.join(project_dir, "repo")):
            try:
                queries[project] = Query(project_dir)
            except duckdb.Error:
                # The other projects still work
                logger.exception("cannot open %s", db)
    return queries


# Versions are passed to the methods of this class by name, such as 23.1.8.
# The database has their tags.
class Query:
    # project_dir has repo/ and data/, and is named after the project
    def __init__(self, project_dir):
        self.repo_dir = os.path.join(project_dir, "repo")
        self.project = os.path.basename(os.path.normpath(project_dir))
        self.db = data.connect_ro(os.path.join(project_dir, "data", "data.duckdb"))

        rows = self.db.execute("SELECT tag, versionid FROM versions ORDER BY tag").fetchall()
        self._versionids = dict(rows)
        versions, _ = projects.get_versions(self.project, self._versionids)
        self.versions = {version.name: version for version in versions}  # newest first
        self.version_menu = projects.version_menu(self.versions)
        # Name, tag, former name, latest or latest-rc -> name
        self._url_names = {url: v.name for v in versions for url in v.url_names}
        self._url_names.update((name, name) for name in self.versions)
        if versions:
            self._url_names["latest"] = projects.latest_version(versions).name
            self._url_names["latest-rc"] = projects.latest_version(versions, rc=True).name

    def close(self):
        self.db.close()

    # Returns the name of a version given by name, tag or former name, or as
    # latest or latest-rc. None if it is not indexed
    def get_version_name(self, version):
        return self._url_names.get(version)

    def _tag(self, name):
        version = self.versions.get(name)
        return version.tag if version else name

    def _versionid(self, name):
        return self._versionids.get(self._tag(name))

    # Which of these names are compatible strings
    def dts_comp_exists_many(self, idents):
        names = sorted(set(idents))
        if not names:
            return set()
        # In one step, DuckDB would filter on has_comp instead of using the index
        rows = self.db.execute(
            "WITH found AS MATERIALIZED (SELECT name, has_comp FROM idents WHERE name IN ("
            + _placeholders(names)
            + ")) SELECT name FROM found WHERE has_comp",
            names,
        ).fetchall()
        return {name for (name,) in rows}

    # Which of these paths are files, or directories that have files
    def files_exist(self, version, paths):
        if not paths:
            return set()
        rows = self.db.execute(
            """
            WITH files AS (SELECT filepath FROM version_objects WHERE versionid = ?)
            SELECT path FROM (SELECT unnest(?::VARCHAR[]) AS path)
            WHERE trim(path, '/') IN (
                FROM files UNION ALL SELECT parse_dirpath(filepath, 'forward_slash') FROM files)""",
            [self._versionid(version), list(paths)],
        ).fetchall()
        return {path for (path,) in rows}

    # Which of these words are links in a file of this family
    def _linked_words(self, family, words):
        if not words:
            return set()
        family = FAMILIES[family]
        def_mask = sum(FAMILIES[f].bit for f in family.links)
        macro_mask = FAMILIES["C"].bit if family.c_macros else 0
        rows = self.db.execute(
            "SELECT name FROM idents WHERE name IN ("
            + _placeholders(words)
            + ") AND (def_fams & ? <> 0 OR macro_fams & ? <> 0)",
            [*sorted(words), def_mask, macro_mask],
        ).fetchall()
        return {name for (name,) in rows}

    # Returns the text of a file, and the identifiers in it that have a page.
    # They are found like when indexing references.
    # The text is normalized like Pygments does, for positions to stay valid
    # Example: v3.1-rc10 /Makefile
    def get_file_with_idents(self, version, path):
        content = repo.get_file(self.repo_dir, self._tag(version), path)
        content = content.removeprefix(codecs.BOM_UTF8)
        content = content.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        text = decode(content)

        family = get_file_family(path)
        if family is None:
            return text, []

        idents = [
            IdentToken(*token.span, ident_name(token.token, family))
            for token in get_lexer(path, self.project).lex(text)
            if token.token_type == TokenType.IDENTIFIER
        ]
        linked = self._linked_words(family, {ident.name for ident in idents})
        return text, [ident for ident in idents if ident.name in linked]

    # Returns the contents (trees or blobs) of the specified directory
    # as (type, name, size, permissions) lists
    # Example: v3.1-rc10 /arch
    def get_dir_contents(self, version, path):
        entries = repo.get_dir(self.repo_dir, self._tag(version), path)
        return [[decode(field) for field in entry] for entry in entries]

    # Returns the type (blob or tree) of the given path
    def get_file_type(self, version, path):
        return repo.get_type(self.repo_dir, self._tag(version), path)

    # Returns the bytes of a file
    def get_file_raw(self, version, path):
        return repo.get_file(self.repo_dir, self._tag(version), path)

    def autocomplete_keys(self, ident_prefix, family):
        # At most 10 names, in byte order
        if family == "B":
            query = """
                SELECT name FROM idents
                WHERE name >= ? AND name < ? AND has_comp
                ORDER BY name LIMIT 10"""
        else:
            query = """
                SELECT name FROM idents
                WHERE name >= ? AND name < ? AND has_def
                ORDER BY name LIMIT 10"""

        # A range is faster than starts_with(), as idents is sorted by name
        last = ident_prefix[-1:]
        upper = ident_prefix[:-1] + chr(ord(last) + 1) if last else chr(0x10FFFF)
        rows = self.db.execute(query, [ident_prefix, upper]).fetchall()
        return [name for (name,) in rows]

    # Returns the id of a name that has a definition, in any version, or None
    def _identid(self, ident, family):
        row = self.db.execute(
            "SELECT identid, has_def, has_comp FROM idents WHERE name = ?", [ident]
        ).fetchone()
        if row is None:
            return None
        identid, has_def, has_comp = row
        return identid if (has_comp if family == "B" else has_def) else None

    # Whether a name is defined in any version
    def ident_exists(self, ident, family):
        return self._identid(ident, family) is not None

    # Runs a query of (path, lines) rows
    def _symbols(self, query, params, type=None):
        rows = self.db.execute(query, params).fetchall()
        return [SymbolInstance(path, lines, type) for path, lines in rows]

    # The files of this family that have a compatible string
    def _compatibles(self, version, ident, family, type=None):
        return self._symbols(
            """
            SELECT vo.filepath, list(d.defline ORDER BY d.defline)
            FROM defs d JOIN version_objects vo ON vo.versionid = ? AND vo.blobid = d.blobid
            WHERE d.identid = ? AND d.deftype = 'compatible' AND d.family = ?
            GROUP BY vo.filepath ORDER BY vo.filepath""",
            [self._versionid(version), self._identid(ident, "B"), family],
            type,
        )

    # One symbol per definition, or per file for compatible strings
    def get_definitions(self, version, ident, family):
        if family == "B":
            return self._compatibles(version, ident, "C", "compatible")
        rows = self.db.execute(
            """
            SELECT vo.filepath, [d.defline], d.deftype
            FROM defs d JOIN version_objects vo ON vo.versionid = ? AND vo.blobid = d.blobid
            WHERE d.identid = ? AND list_contains(?::VARCHAR[], d.deftype)
              AND (list_contains(?::VARCHAR[], d.family::VARCHAR)
                   OR ? AND d.family = 'C' AND d.deftype = 'macro')
            ORDER BY d.deftype DESC, vo.filepath, d.defline""",
            [
                self._versionid(version),
                self._identid(ident, family),
                list(data.VALID_DEFTYPES),
                list(FAMILIES[family].defs),
                FAMILIES[family].c_macros,
            ],
        ).fetchall()
        return [SymbolInstance(*row) for row in rows]

    # One symbol per file
    def get_references(self, version, ident, family):
        if family == "B":
            return self._compatibles(version, ident, "D")
        return self._symbols(
            """
            SELECT vo.filepath, list(r.refline ORDER BY r.refline)
            FROM refs r JOIN version_objects vo ON vo.versionid = ? AND vo.blobid = r.blobid
            WHERE r.identid = ? AND list_contains(?::VARCHAR[], r.family::VARCHAR)
            GROUP BY vo.filepath ORDER BY vo.filepath""",
            [
                self._versionid(version),
                self._identid(ident, family),
                list(FAMILIES[family].refs),
            ],
        )

    # One symbol per file
    def get_documentation(self, version, ident, family):
        return self._symbols(
            """
            SELECT vo.filepath, list(d.line ORDER BY d.line)
            FROM docs d JOIN version_objects vo ON vo.versionid = ? AND vo.blobid = d.blobid
            WHERE d.identid = ? AND (d.family = 'B') = ?
            GROUP BY vo.filepath ORDER BY vo.filepath""",
            [self._versionid(version), self._identid(ident, family), family == "B"],
        )
