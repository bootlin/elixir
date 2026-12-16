# Unit tests for elixir/repo.py, on a small repository.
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

import subprocess

import pytest

from elixir import repo

FILES = {
    "b.c": b"int b;\n",
    "a.c": b"int a;\n",
    "with space.c": b"int s;\n",
    "d\xe9j\xe0.c": b"int u;\n",
    ".hidden": b"x\n",
    "z/Makefile": b"all:\n",
    "k/.keep": b"",
    "partial": b"one\ntwo",
}


@pytest.fixture(scope="module")
def repo_dir(tmp_path_factory):
    root = tmp_path_factory.mktemp("repo")

    def git(*args):
        config = ("-c", "user.name=t", "-c", "user.email=t")
        subprocess.run(("git",) + config + args, cwd=root, check=True)

    git("init", "-q")
    for path, content in FILES.items():
        (root / path).parent.mkdir(exist_ok=True)
        (root / path).write_bytes(content)
    git("add", ".")
    # A submodule
    git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    git("commit", "-qm", "t")
    git("tag", "v1.0")
    yield root

    # The next repository has to get its own process
    repo._batch_tls.__dict__.clear()


def test_git_lines(repo_dir):
    assert repo.git_lines(repo_dir, "tag") == [b"v1.0"]
    assert repo.git_lines(repo_dir, "tag", "-l", "none") == []


def test_list_blobs(repo_dir):
    blobs = repo.list_blobs(repo_dir, b"v1.0")
    assert [(filename, path) for _, filename, path in blobs] == [
        (b".hidden", b".hidden"),
        (b"a.c", b"a.c"),
        (b"b.c", b"b.c"),
        (rb'"d\303\251j\303\240.c"', rb'"d\303\251j\303\240.c"'),
        (b".keep", b"k/.keep"),
        (b"partial", b"partial"),
        (b"with space.c", b"with space.c"),
        (b"Makefile", b"z/Makefile"),
    ]


def test_get_blob(repo_dir):
    for hash, _, path in repo.list_blobs(repo_dir, b"v1.0"):
        content = FILES.get(path.decode())
        if content is not None:
            assert repo.get_blob(repo_dir, hash) == content


def test_get_blob_lines(repo_dir):
    blobs = {path: hash for hash, _, path in repo.list_blobs(repo_dir, b"v1.0")}
    assert repo.get_blob_lines(repo_dir, blobs[b"a.c"]) == [b"int a;"]
    assert repo.get_blob_lines(repo_dir, blobs[b"partial"]) == [b"one"]
    assert repo.get_blob_lines(repo_dir, blobs[b"k/.keep"]) == []


def test_get_file(repo_dir):
    for path, content in FILES.items():
        assert repo.get_file(repo_dir, "v1.0", "/" + path) == content
    assert repo.get_file(repo_dir, "v1.0", "/none") == b""
    assert repo.get_file(repo_dir, "v2.0", "/a.c") == b""


def test_get_type(repo_dir):
    assert repo.get_type(repo_dir, "v1.0", "") == b"tree\n"
    assert repo.get_type(repo_dir, "v1.0", "/") == b"tree\n"
    assert repo.get_type(repo_dir, "v1.0", "/z") == b"tree\n"
    assert repo.get_type(repo_dir, "v1.0", "/z/Makefile") == b"blob\n"
    assert repo.get_type(repo_dir, "v1.0", "/none") == b""


def test_get_dir(repo_dir):
    entries = repo.get_dir(repo_dir, "v1.0", "/")
    assert entries == [
        (b"tree", b"k", b"-", b"040000"),
        (b"tree", b"z", b"-", b"040000"),
        (b"commit", b"sub", b"-", b"160000"),
        (b"blob", b"a.c", b"7", b"100644"),
        (b"blob", b"b.c", b"7", b"100644"),
        (b"blob", "d\xe9j\xe0.c".encode(), b"7", b"100644"),
        (b"blob", b"partial", b"7", b"100644"),
        (b"blob", b"with space.c", b"7", b"100644"),
    ]
    assert repo.get_dir(repo_dir, "v1.0", "/k") == []
    assert repo.get_dir(repo_dir, "v1.0", "/none") == []
