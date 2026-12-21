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
import os
import threading
from typing import NamedTuple
from urllib import parse

from . import data, projects, repo
from .families import compatible_family, compatible_macro, get_file_family, ident_name
from .lexers import get_lexer
from .lexers.utils import TokenType
from .repo import decode


# An indexed identifier in the text of a file: text[start:end]
# In Kconfig files, the text does not have all of the name: see families.ident_name()
class IdentToken(NamedTuple):
    start: int
    end: int
    name: str


class SymbolInstance:
    def __init__(self, path, line, type=None):
        self.path = path
        self.line = line
        self.type = type

    def __repr__(self):
        type_repr = ""
        if self.type:
            type_repr = f" , type: {self.type}"

        return f"Symbol in path: {self.path}, line: {self.line}" + type_repr

    def __str__(self):
        return self.__repr__()


# Returns a Query class instance or None if the project is not in projects.PROJECTS
# or if its data directory does not exist
# basedir: absolute path to parent directory of all project data directories, ex. "/srv/elixir-data/"
# project: name of the project, directory in basedir, ex. "linux"
def get_query(basedir, project):
    if project not in projects.PROJECTS:
        return None

    datadir = basedir + "/" + project + "/data"
    repodir = basedir + "/" + project + "/repo"

    if not os.path.exists(datadir) or not os.path.exists(repodir):
        return None

    return Query(datadir, repodir)


# The versions of a project that are in its database
class IndexedVersions:
    def __init__(self, project, repo_dir, db):
        tags = [decode(tag) for tag in repo.git_lines(repo_dir, "tag")]
        self.versions = []  # newest first
        self.by_name = {}  # name -> Version
        self.keys = {}  # name -> key in the database
        self.old_names = {}  # tag, former name, latest or latest-rc -> name

        for version in projects.get_versions(project, tags)[0]:
            for key in version.db_keys:
                if db.vers.exists(key):
                    self.versions.append(version)
                    self.by_name[version.name] = version
                    self.keys[version.name] = key
                    for old_name in version.db_keys:
                        self.old_names[old_name] = version.name
                    break

        if self.versions:
            self.old_names["latest"] = projects.latest_version(self.versions).name
            self.old_names["latest-rc"] = projects.latest_version(self.versions, rc=True).name

        self.menu = projects.version_menu(self.by_name)


# repo_dir -> IndexedVersions. Elixir has to be restarted after indexing.
_indexed_versions = {}
_indexed_versions_lock = threading.Lock()


def get_indexed_versions(project, repo_dir, db):
    with _indexed_versions_lock:
        indexed = _indexed_versions.get(repo_dir)
        if indexed is None:
            indexed = IndexedVersions(project, repo_dir, db)
            # A project may be opened before it is first indexed
            if indexed.versions:
                _indexed_versions[repo_dir] = indexed
        return indexed


# Versions are passed to the methods of this class by name, such as 23.1.8
class Query:
    def __init__(self, data_dir, repo_dir):
        self.repo_dir = repo_dir
        self.data_dir = data_dir
        # The project is named after the directory holding repo/ and data/
        self.project = os.path.basename(os.path.dirname(repo_dir))
        self.dts_comp_support = int(projects.PROJECTS[self.project].dts_comp)
        self.db = data.DB(data_dir, readonly=True, dtscomp=self.dts_comp_support)
        self.file_cache = {}
        self._indexed = None

    @property
    def indexed(self):
        if self._indexed is None:
            self._indexed = get_indexed_versions(self.project, self.repo_dir, self.db)
        return self._indexed

    # Returns the name of a version given by name, tag or former name, or as
    # latest or latest-rc. None if it is not indexed. Tags that are no version are their own name.
    def get_version_name(self, version):
        if version in self.indexed.by_name:
            return version
        if version in self.indexed.old_names:
            return self.indexed.old_names[version]
        if self.db.vers.exists(version):
            return version
        return None

    def _tag(self, name):
        version = self.indexed.by_name.get(name)
        return version.tag if version else name

    # Key of a version in the database
    def _key(self, name):
        return self.indexed.keys.get(name, name)

    def close(self):
        self.db.close()

    # Which of these names are compatible strings
    def dts_comp_exists_many(self, idents):
        return {ident for ident in idents if self.db.comps.exists(parse.quote(ident))}

    # Which of these paths are files or directories
    def files_exist(self, version, paths):
        if version not in self.file_cache:
            version_cache = set()
            last_dir = None
            for _, file_path in self.db.vers.get(self._key(version)).iter():
                dirname, filename = os.path.split(file_path)
                if dirname != last_dir:
                    last_dir = dirname
                    version_cache.add(dirname)
                version_cache.add(file_path)

            self.file_cache[version] = version_cache

        return {path for path in paths if path.strip("/") in self.file_cache[version]}

    # Which of these words are links in the files of a family
    def _linked_words(self, family, words):
        defs_cache = self.db.defs_cache[family]
        return {word for word in words if defs_cache.exists(word.encode())}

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

    # Returns the type (blob or tree) associated to
    # the given path. Example:
    # > ./query.py type v3.1-rc10 /Makefile
    # blob
    # > ./query.py type v3.1-rc10 /arch
    # tree
    def get_file_type(self, version, path):
        return repo.get_type(self.repo_dir, self._tag(version), path)

    # Returns identifier search results
    def search_ident(self, version, ident, family):
        # DT bindings compatible strings are handled differently
        if family == "B":
            return self.get_idents_comps(version, ident)
        else:
            return self.get_idents_defs(version, ident, family)

    # Returns the bytes of a file
    def get_file_raw(self, version, path):
        return repo.get_file(self.repo_dir, self._tag(version), path)

    def get_idents_comps(self, version, ident):

        # DT bindings compatible strings are handled differently
        # They are defined in C files
        # Used in DT files
        # Documented in documentation files
        symbol_c = []
        symbol_dts = []
        symbol_docs = []

        # DT compatible strings are quoted in the database
        ident = parse.quote(ident)

        if not self.dts_comp_support or not self.db.comps.exists(ident):
            return symbol_c, symbol_dts, symbol_docs, False

        files_this_version = self.db.vers.get(self._key(version)).iter()
        comps = self.db.comps.get(ident).iter(dummy=True)

        if self.db.comps_docs.exists(ident):
            comps_docs = self.db.comps_docs.get(ident).iter(dummy=True)
        else:
            comps_docs = data.RefList().iter(dummy=True)

        comps_idx, comps_lines, comps_family = next(comps)
        comps_docs_idx, comps_docs_lines, comps_docs_family = next(comps_docs)
        comps_c_buf = []  # C/CPP/ASM files
        comps_d_buf = []  # DT files
        comps_b_buf = []  # DT bindings docs files

        for file_idx, file_path in files_this_version:
            while comps_idx < file_idx:
                comps_idx, comps_lines, comps_family = next(comps)

            while comps_docs_idx < file_idx:
                comps_docs_idx, comps_docs_lines, comps_docs_family = next(comps_docs)

            if comps_idx == file_idx:
                if comps_family == "C":
                    comps_c_buf.append((file_path, comps_lines))
                elif comps_family == "D":
                    comps_d_buf.append((file_path, comps_lines))

            if comps_docs_idx == file_idx:
                comps_b_buf.append((file_path, comps_docs_lines))

        for path, cline in sorted(comps_c_buf):
            symbol_c.append(SymbolInstance(path, cline, "compatible"))

        for path, dlines in sorted(comps_d_buf):
            symbol_dts.append(SymbolInstance(path, dlines))

        for path, blines in sorted(comps_b_buf):
            symbol_docs.append(SymbolInstance(path, blines))

        return symbol_c, symbol_dts, symbol_docs, True

    def get_idents_defs(self, version, ident, family):

        symbol_definitions = []
        symbol_references = []
        symbol_doccomments = []

        if not self.db.defs.exists(ident):
            return symbol_definitions, symbol_references, symbol_doccomments, False

        if not self.db.vers.exists(self._key(version)):
            return symbol_definitions, symbol_references, symbol_doccomments, True

        files_this_version = self.db.vers.get(self._key(version)).iter()
        this_ident = self.db.defs.get(ident)
        defs_this_ident = this_ident.iter(dummy=True)
        macros_this_ident = this_ident.get_macros()
        # FIXME: see why we can have a discrepancy between defs_this_ident and refs
        if self.db.refs.exists(ident):
            refs = self.db.refs.get(ident).iter(dummy=True)
        else:
            refs = data.RefList().iter(dummy=True)

        if self.db.docs.exists(ident):
            docs = self.db.docs.get(ident).iter(dummy=True)
        else:
            docs = data.RefList().iter(dummy=True)

        # vers, defs, refs, and docs are all populated by update.py in order of
        # idx, and there is a one-to-one mapping between blob hashes and idx
        # values.  Therefore, we can sequentially step through the defs, refs,
        # and docs for each file in a version.

        def_idx, def_type, def_line, def_family = next(defs_this_ident)
        ref_idx, ref_lines, ref_family = next(refs)
        doc_idx, doc_line, doc_family = next(docs)

        defs_buf = []
        refs_buf = []
        docs_buf = []

        for file_idx, file_path in files_this_version:
            # Advance defs, refs, and docs to the current file
            while def_idx < file_idx:
                def_idx, def_type, def_line, def_family = next(defs_this_ident)
            while ref_idx < file_idx:
                ref_idx, ref_lines, ref_family = next(refs)
            while doc_idx < file_idx:
                doc_idx, doc_line, doc_family = next(docs)

            # Copy information about this identifier into defs_buf, refs_buf, and docs_buf.
            while def_idx == file_idx:
                if (
                    def_family == family
                    or family == "A"
                    or compatible_macro(macros_this_ident, family)
                ):
                    defs_buf.append((file_path, def_type, def_line))
                def_idx, def_type, def_line, def_family = next(defs_this_ident)

            if ref_idx == file_idx:
                if compatible_family(family, ref_family) or family == "A":
                    refs_buf.append((file_path, ref_lines))

            if doc_idx == file_idx:  # TODO should this be a `while`?
                docs_buf.append((file_path, doc_line))

        # Sort defs_buf by path name before sorting by type in the loop
        defs_buf.sort()

        for path, type, dline in sorted(defs_buf, key=lambda d: d[1], reverse=True):
            symbol_definitions.append(SymbolInstance(path, dline, type))

        for path, rlines in sorted(refs_buf):
            symbol_references.append(SymbolInstance(path, rlines))

        for path, docline in sorted(docs_buf):
            symbol_doccomments.append(SymbolInstance(path, docline))

        return symbol_definitions, symbol_references, symbol_doccomments, True
