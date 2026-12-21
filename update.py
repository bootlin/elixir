#!/usr/bin/env python3

#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#                           Maxime Chretien <maxime.chretien@bootlin.com>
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

# Throughout, an "idx" is the sequential number associated with a blob.
# This is different from that blob's Git hash.

import os
import sys
from sys import argv
from threading import Condition, Event, Lock, Thread

from elixir import data, families, lib, parse, projects, repo
from elixir.data import PathList
from elixir.lexers import TokenType
from elixir.project_utils import get_lexer
from find_compatible_dts import FindCompatibleDTS

verbose = False

project = lib.current_project()
repo_dir = lib.get_repo_dir()

if project not in projects.PROJECTS:
    sys.exit(f"{project}: unknown project, add it to elixir/projects.py")

dts_comp_support = int(projects.PROJECTS[project].dts_comp)

compatibles_parser = FindCompatibleDTS()

db = data.DB(lib.get_data_dir(), readonly=False, shared=True, dtscomp=dts_comp_support)

# Number of cpu threads (+2 for version indexing)
cpu = 10
threads_list = []

hash_file_lock = Lock()  # Lock for db.hash and db.file
blobs_lock = Lock()  # Lock for db.blobs
defs_lock = Lock()  # Lock for db.defs
refs_lock = Lock()  # Lock for db.refs
docs_lock = Lock()  # Lock for db.docs
comps_lock = Lock()  # Lock for db.comps
comps_docs_lock = Lock()  # Lock for db.comps_docs
tag_ready = Condition()  # Waiting for new tags

new_idxes = []  # (new idxes, Event idxes ready, Event defs ready, Event comps ready, Event vers ready)
bindings_idxes = []  # DT bindings documentation files
idx_key_mod = 1000000
defs_idxes = {}  # Idents definitions stored with (idx*idx_key_mod + line) as the key.
file_paths = {}

tags_done = False  # True if all tags have been added to new_idxes

# Progress variables [tags, finished threads]
tags_defs = [0, 0]
tags_defs_lock = Lock()
tags_refs = [0, 0]
tags_refs_lock = Lock()
tags_docs = [0, 0]
tags_docs_lock = Lock()
tags_comps = [0, 0]
tags_comps_lock = Lock()
tags_comps_docs = [0, 0]
tags_comps_docs_lock = Lock()


class UpdateIds(Thread):
    def __init__(self, tag_buf):
        Thread.__init__(self, name="UpdateIdsElixir")
        self.tag_buf = tag_buf

    def run(self):
        global new_idxes, tags_done, tag_ready
        self.index = 0

        for tag in self.tag_buf:
            new_idxes.append((self.update_blob_ids(tag), Event(), Event(), Event(), Event()))

            progress(
                "ids: " + tag.decode() + ": " + str(len(new_idxes[self.index][0])) + " new blobs",
                self.index + 1,
            )

            new_idxes[self.index][1].set()  # Tell that the tag is ready

            self.index += 1

            # Wake up waiting threads
            with tag_ready:
                tag_ready.notify_all()

        tags_done = True
        progress("ids: Thread finished", self.index)

    def update_blob_ids(self, tag):

        global hash_file_lock, blobs_lock

        if db.vars.exists("numBlobs"):
            idx = db.vars.get("numBlobs")
        else:
            idx = 0

        # Get blob hashes and associated file names (without path)
        blobs = repo.list_blobs(repo_dir, tag)

        new_idxes = []
        for hash, filename, _ in blobs:
            with blobs_lock:
                blob_exist = db.blob.exists(hash)
                if not blob_exist:
                    db.blob.put(hash, idx)

            if not blob_exist:
                with hash_file_lock:
                    db.hash.put(idx, hash)
                    db.file.put(idx, filename)

                new_idxes.append(idx)
                if verbose:
                    print(f"New blob #{idx} {hash}:{filename}")
                idx += 1
        db.vars.put("numBlobs", idx)
        return new_idxes


class UpdateVersions(Thread):
    def __init__(self, tag_buf):
        Thread.__init__(self, name="UpdateVersionsElixir")
        self.tag_buf = tag_buf

    def run(self):
        global new_idxes, tag_ready

        index = 0

        while index < len(self.tag_buf):
            if index >= len(new_idxes):
                # Wait for new tags
                with tag_ready:
                    tag_ready.wait()
                continue

            tag = self.tag_buf[index]

            new_idxes[index][1].wait()  # Make sure the tag is ready

            self.update_versions(tag)

            new_idxes[index][4].set()  # Tell that UpdateVersions processed the tag

            progress("vers: " + tag.decode() + " done", index + 1)

            index += 1

        progress("vers: Thread finished", index)

    def update_versions(self, tag):
        global blobs_lock, file_paths

        # Get blob hashes and associated file paths
        blobs = repo.list_blobs(repo_dir, tag)
        buf = []

        for hash, _, path in blobs:
            with blobs_lock:
                idx = db.blob.get(hash)
            buf.append((idx, path))
            file_paths[idx] = path

        buf = sorted(buf)
        obj = PathList()
        for idx, path in buf:
            obj.append(idx, path)

            # Store DT bindings documentation files to parse them later
            if path[:33] == b"Documentation/devicetree/bindings":
                bindings_idxes.append(idx)

            if verbose:
                print(f"Tag {tag}: adding #{idx} {path}")
        db.vers.put(tag, obj, sync=True)


# Files per ctags run
CHUNK_SIZE = 200


# Yields lists of (idx, blob, filename, family)
def blob_chunks(idxes, name, counters):
    chunk = []
    for idx in idxes:
        if idx % 1000 == 0:
            progress(name + ": " + str(idx), counters[0])

        with hash_file_lock:
            hash = db.hash.get(idx)
            filename = db.file.get(idx)

        family = families.get_file_family(filename)
        if family in [None, "M"]:
            continue

        chunk.append((idx, repo.get_blob(repo_dir, hash), filename, family))
        if len(chunk) == CHUNK_SIZE:
            yield chunk
            chunk = []

    if chunk:
        yield chunk


def update_defs_caches(idents):
    for key in idents:
        value = db.defs.get(key)
        for family in ["C", "K", "D", "M"]:
            if families.compatible_family(
                value.get_families(), family
            ) or families.compatible_macro(value.get_macros(), family):
                db.defs_cache[family].put(key, b"")


class UpdateDefs(Thread):
    def __init__(self, start, inc):
        Thread.__init__(self, name="UpdateDefsElixir")
        self.index = start
        self.inc = inc  # Equivalent to the number of defs threads

    def run(self):
        global new_idxes, tags_done, tag_ready, tags_defs, tags_defs_lock

        while not (tags_done and self.index >= len(new_idxes)):
            if self.index >= len(new_idxes):
                # Wait for new tags
                with tag_ready:
                    tag_ready.wait()
                continue

            new_idxes[self.index][1].wait()  # Make sure the tag is ready

            with tags_defs_lock:
                tags_defs[0] += 1

            self.update_definitions(new_idxes[self.index][0])

            new_idxes[self.index][2].set()  # Tell that UpdateDefs processed the tag

            self.index += self.inc

        with tags_defs_lock:
            tags_defs[1] += 1
            progress(
                "defs: Thread " + str(tags_defs[1]) + "/" + str(self.inc) + " finished",
                tags_defs[0],
            )

    def update_definitions(self, idxes):
        global hash_file_lock, defs_lock, tags_defs

        idents = set()
        for chunk in blob_chunks(idxes, "defs", tags_defs):
            chunk_lines = parse.parse_defs(
                [(blob, filename, family) for _, blob, filename, family in chunk]
            )

            for (idx, _, _, family), lines in zip(chunk, chunk_lines, strict=True):
                idents |= self.store_definitions(idx, family, lines)

        update_defs_caches(idents)

    # Returns the identifiers stored
    def store_definitions(self, idx, family, lines):
        idents = set()
        with defs_lock:
            for ln in lines:
                ident, type, line = ln.split(b" ")
                type = type.decode()
                line = int(line.decode())

                defs_idxes[idx * idx_key_mod + line] = ident

                if db.defs.exists(ident):
                    obj = db.defs.get(ident)
                elif lib.is_ident(ident):
                    obj = data.DefList()
                else:
                    continue

                obj.append(idx, type, line, family)
                if verbose:
                    print(f"def {type} {ident} in #{idx} @ {line}")
                db.defs.put(ident, obj)
                idents.add(ident)

        return idents


class UpdateRefs(Thread):
    def __init__(self, start, inc):
        Thread.__init__(self, name="UpdateRefsElixir")
        self.index = start
        self.inc = inc  # Equivalent to the number of refs threads

    def run(self):
        global new_idxes, tags_done, tags_refs, tags_refs_lock

        while not (tags_done and self.index >= len(new_idxes)):
            if self.index >= len(new_idxes):
                # Wait for new tags
                with tag_ready:
                    tag_ready.wait()
                continue

            new_idxes[self.index][1].wait()  # Make sure the tag is ready
            new_idxes[self.index][2].wait()  # Make sure UpdateDefs processed the tag
            new_idxes[self.index][4].wait()  # Tell that UpdateVersions processed the tag

            with tags_refs_lock:
                tags_refs[0] += 1

            self.update_references(new_idxes[self.index][0])

            self.index += self.inc

        with tags_refs_lock:
            tags_refs[1] += 1
            progress(
                "refs: Thread " + str(tags_refs[1]) + "/" + str(self.inc) + " finished",
                tags_refs[0],
            )

    def update_references(self, idxes):
        global hash_file_lock, defs_lock, refs_lock, tags_refs, file_paths

        for idx in idxes:
            if idx % 1000 == 0:
                progress("refs: " + str(idx), tags_refs[0])

            with hash_file_lock:
                hash = db.hash.get(idx)
                filename = file_paths[idx].decode()

            family = families.get_file_family(os.path.basename(filename))
            if family is None:
                continue

            lexer = get_lexer(filename, project)
            if lexer is None:
                continue

            blob = repo.get_blob(repo_dir, hash)
            try:
                code = blob.decode()
            except UnicodeDecodeError:
                code = blob.decode("raw_unicode_escape")

            prefix = b""
            # Kconfig values are saved as CONFIG_<value>
            if family == "K":
                prefix = b"CONFIG_"

            idents = {}
            with defs_lock:
                for token_type, token, _, line in lexer(code).lex():
                    if token_type == TokenType.ERROR:
                        print("error token: ", token, token_type, filename, line, file=sys.stderr)
                        continue

                    token = prefix + token.encode()

                    if token_type != TokenType.IDENTIFIER:
                        continue

                    if (
                        db.defs.exists(token)
                        and not (
                            (idx * idx_key_mod + line) in defs_idxes
                            and defs_idxes[idx * idx_key_mod + line] == token
                        )
                        and (family != "M" or token.startswith(b"CONFIG_"))
                    ):
                        # We only index CONFIG_??? in makefiles
                        if token in idents:
                            idents[token] += "," + str(line)
                        else:
                            idents[token] = str(line)

            with refs_lock:
                for ident, lines in idents.items():
                    if db.refs.exists(ident):
                        obj = db.refs.get(ident)
                    else:
                        obj = data.RefList()

                    obj.append(idx, lines, family)
                    if verbose:
                        print(f"ref: {ident} in #{idx} @ {lines}")
                    db.refs.put(ident, obj)


class UpdateDocs(Thread):
    def __init__(self, start, inc):
        Thread.__init__(self, name="UpdateDocsElixir")
        self.index = start
        self.inc = inc  # Equivalent to the number of docs threads

    def run(self):
        global new_idxes, tags_done, tags_docs, tags_docs_lock

        while not (tags_done and self.index >= len(new_idxes)):
            if self.index >= len(new_idxes):
                # Wait for new tags
                with tag_ready:
                    tag_ready.wait()
                continue

            new_idxes[self.index][1].wait()  # Make sure the tag is ready

            with tags_docs_lock:
                tags_docs[0] += 1

            self.update_doc_comments(new_idxes[self.index][0])

            self.index += self.inc

        with tags_docs_lock:
            tags_docs[1] += 1
            progress(
                "docs: Thread " + str(tags_docs[1]) + "/" + str(self.inc) + " finished",
                tags_docs[0],
            )

    def update_doc_comments(self, idxes):
        global hash_file_lock, docs_lock, tags_docs

        for chunk in blob_chunks(idxes, "docs", tags_docs):
            chunk_lines = parse.parse_docs([blob for _, blob, _, _ in chunk])

            for (idx, _, _, family), lines in zip(chunk, chunk_lines, strict=True):
                self.store_doc_comments(idx, family, lines)

    def store_doc_comments(self, idx, family, lines):
        with docs_lock:
            for ln in lines:
                ident, line = ln.split(b" ")
                line = int(line.decode())

                if db.docs.exists(ident):
                    obj = db.docs.get(ident)
                else:
                    obj = data.RefList()

                obj.append(idx, str(line), family)
                if verbose:
                    print(f"doc: {ident} in #{idx} @ {line}")
                db.docs.put(ident, obj)


class UpdateComps(Thread):
    def __init__(self, start, inc):
        Thread.__init__(self, name="UpdateCompsElixir")
        self.index = start
        self.inc = inc  # Equivalent to the number of comps threads

    def run(self):
        global new_idxes, tags_done, tags_comps, tags_comps_lock

        while not (tags_done and self.index >= len(new_idxes)):
            if self.index >= len(new_idxes):
                # Wait for new tags
                with tag_ready:
                    tag_ready.wait()
                continue

            new_idxes[self.index][1].wait()  # Make sure the tag is ready

            with tags_comps_lock:
                tags_comps[0] += 1

            self.update_compatibles(new_idxes[self.index][0])

            new_idxes[self.index][3].set()  # Tell that UpdateComps processed the tag

            self.index += self.inc

        with tags_comps_lock:
            tags_comps[1] += 1
            progress(
                "comps: Thread " + str(tags_comps[1]) + "/" + str(self.inc) + " finished",
                tags_comps[0],
            )

    def update_compatibles(self, idxes):
        global hash_file_lock, comps_lock, tags_comps

        for idx in idxes:
            if idx % 1000 == 0:
                progress("comps: " + str(idx), tags_comps[0])

            with hash_file_lock:
                hash = db.hash.get(idx)
                filename = db.file.get(idx)

            family = families.get_file_family(filename)
            if family in [None, "K", "M"]:
                continue

            lines = compatibles_parser.run(repo.get_blob_lines(repo_dir, hash), family)
            comps = {}
            for ln in lines:
                ident, line = ln.split(" ")

                if ident in comps:
                    comps[ident] += "," + str(line)
                else:
                    comps[ident] = str(line)

            with comps_lock:
                for ident, lines in comps.items():
                    if db.comps.exists(ident):
                        obj = db.comps.get(ident)
                    else:
                        obj = data.RefList()

                    obj.append(idx, lines, family)
                    if verbose:
                        print(f"comps: {ident} in #{idx} @ {line}")
                    db.comps.put(ident, obj)


class UpdateCompsDocs(Thread):
    def __init__(self, start, inc):
        Thread.__init__(self, name="UpdateCompsDocsElixir")
        self.index = start
        self.inc = inc  # Equivalent to the number of comps_docs threads

    def run(self):
        global new_idxes, tags_done, tags_comps_docs, tags_comps_docs_lock

        while not (tags_done and self.index >= len(new_idxes)):
            if self.index >= len(new_idxes):
                # Wait for new tags
                with tag_ready:
                    tag_ready.wait()
                continue

            new_idxes[self.index][1].wait()  # Make sure the tag is ready
            new_idxes[self.index][3].wait()  # Make sure UpdateComps processed the tag
            new_idxes[self.index][4].wait()  # Make sure UpdateVersions processed the tag

            with tags_comps_docs_lock:
                tags_comps_docs[0] += 1

            self.update_compatibles_bindings(new_idxes[self.index][0])

            self.index += self.inc

        with tags_comps_docs_lock:
            tags_comps_docs[1] += 1
            progress(
                "comps_docs: Thread " + str(tags_comps_docs[1]) + "/" + str(self.inc) + " finished",
                tags_comps_docs[0],
            )

    def update_compatibles_bindings(self, idxes):
        global hash_file_lock, comps_lock, comps_docs_lock, tags_comps_docs, bindings_idxes

        for idx in idxes:
            if idx % 1000 == 0:
                progress("comps_docs: " + str(idx), tags_comps_docs[0])

            if idx not in bindings_idxes:  # Parse only bindings doc files
                continue

            with hash_file_lock:
                hash = db.hash.get(idx)

            family = "B"
            lines = compatibles_parser.run(repo.get_blob_lines(repo_dir, hash), family)
            comps_docs = {}
            with comps_lock:
                for ln in lines:
                    ident, line = ln.split(" ")

                    if db.comps.exists(ident):
                        if ident in comps_docs:
                            comps_docs[ident] += "," + str(line)
                        else:
                            comps_docs[ident] = str(line)

            with comps_docs_lock:
                for ident, lines in comps_docs.items():
                    if db.comps_docs.exists(ident):
                        obj = db.comps_docs.get(ident)
                    else:
                        obj = data.RefList()

                    obj.append(idx, lines, family)
                    if verbose:
                        print(f"comps_docs: {ident} in #{idx} @ {line}")
                    db.comps_docs.put(ident, obj)


def progress(msg, current):
    print(f"{project} - {msg} ({current / num_tags:.1%})")


# Main

# Check number of threads arg
if len(argv) >= 2 and argv[1].isdigit():
    cpu = int(argv[1])

    if cpu < 5:
        cpu = 5

# Distribute threads among functions using the following rules :
# There are more (or equal) refs threads than others
# There are more (or equal) defs threads than docs or comps threads
# Example : if cpu=6 : defs=1, refs=2, docs=1, comps=1, comps_docs=1
#           if cpu=7 : defs=2, refs=2, docs=1, comps=1, comps_docs=1
#           if cpu=8 : defs=2, refs=3, docs=1, comps=1, comps_docs=1
#           if cpu=11: defs=2, refs=3, docs=2, comps=2, comps_docs=2
quo, rem = divmod(cpu, 5)
num_th_refs = quo
num_th_defs = quo
num_th_docs = quo

# If DT bindings support is enabled, use $quo threads for each of the 2 threads
# Otherwise add them to the remaining threads
if dts_comp_support:
    num_th_comps = quo
    num_th_comps_docs = quo
else:
    num_th_comps = 0
    num_th_comps_docs = 0
    rem += 2 * quo

quo, rem = divmod(rem, 2)
num_th_defs += quo
num_th_refs += quo + rem

versions, unknown_tags = projects.get_versions(
    project, [repo.decode(tag) for tag in repo.git_lines(repo_dir, "tag")]
)

for tag in unknown_tags:
    print(f"{project} - warning: skipping unknown tag {tag}, see elixir/projects.py")

# Oldest first
tag_buf = []
for version in reversed(versions):
    if not any(db.vers.exists(key) for key in version.db_keys):
        tag_buf.append(version.tag.encode())

num_tags = len(tag_buf)

print(project + " - found " + str(num_tags) + " new tags")

# Backward-compatibility: generate defs caches if they are empty.
if db.defs_cache["C"].db.stat()["nkeys"] == 0:
    update_defs_caches(db.defs.get_keys())

if not num_tags:
    exit(0)

# References are only recorded for identifiers already in db.defs: index one
# tag at a time, for the result not to depend on thread timing.
for tag in tag_buf:
    new_idxes.clear()
    bindings_idxes.clear()
    defs_idxes.clear()
    file_paths.clear()
    tags_done = False
    threads_list.clear()
    for counters in (tags_defs, tags_refs, tags_docs, tags_comps, tags_comps_docs):
        counters[0] = counters[1] = 0

    threads_list.append(UpdateIds([tag]))
    threads_list.append(UpdateVersions([tag]))

    # Define defs threads
    for i in range(num_th_defs):
        threads_list.append(UpdateDefs(i, num_th_defs))
    # Define refs threads
    for i in range(num_th_refs):
        threads_list.append(UpdateRefs(i, num_th_refs))
    # Define docs threads
    for i in range(num_th_docs):
        threads_list.append(UpdateDocs(i, num_th_docs))
    # Define comps threads
    for i in range(num_th_comps):
        threads_list.append(UpdateComps(i, num_th_comps))
    # Define comps_docs threads
    for i in range(num_th_comps_docs):
        threads_list.append(UpdateCompsDocs(i, num_th_comps_docs))

    # Start to process tags
    threads_list[0].start()

    # Wait until the first tag is ready
    with tag_ready:
        tag_ready.wait()

    # Start remaining threads
    for i in range(1, len(threads_list)):
        threads_list[i].start()

    # Make sure all threads finished
    for i in range(len(threads_list)):
        threads_list[i].join()
