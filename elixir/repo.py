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

"""Access to the Git repositories"""

import subprocess
from threading import local


def decode(byte_object):
    # git gives bytes: some files, paths and tags are not in UTF-8
    try:
        return byte_object.decode("utf-8")
    except UnicodeDecodeError:
        return byte_object.decode("iso-8859-1")


def _command(repo_dir, *args):
    # safe.directory is for repositories that are owned by another user
    return ["git", "-C", repo_dir, "-c", f"safe.directory={repo_dir}", *args]


def git(repo_dir, *args):
    """The output of a command that has to succeed"""
    return subprocess.run(_command(repo_dir, *args), stdout=subprocess.PIPE, check=True).stdout


def try_git(repo_dir, *args):
    """The output of a command that can fail, it is then empty"""
    return subprocess.run(
        _command(repo_dir, *args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ).stdout


def git_lines(repo_dir, *args):
    lines = git(repo_dir, *args).split(b"\n")
    del lines[-1]
    return lines


def tag_trees(repo_dir, tags):
    """The hash of the tree of each tag, which only depends on its files"""
    names = "".join("refs/tags/%s^{tree}\n" % tag for tag in tags)
    out = subprocess.run(
        _command(repo_dir, "cat-file", "--batch-check=%(objectname) %(objecttype)"),
        input=names.encode(),
        stdout=subprocess.PIPE,
        check=True,
    ).stdout.decode()
    trees = {}
    for tag, line in zip(tags, out.splitlines(), strict=True):
        hash, type = line.split()
        assert type == "tree", line
        trees[tag] = hash
    return trees


def list_blobs(repo_dir, tag):
    """(hash, filename, path) of all files of a tag"""
    blobs = []
    # Without -z, Git quotes the paths that have special characters
    for line in git(repo_dir, "ls-tree", "-r", "-z", tag).split(b"\0")[:-1]:
        meta, path = line.split(b"\t", 1)
        _, type, hash = meta.split()
        if type == b"blob":
            blobs.append((hash, path.rsplit(b"/", 1)[-1], path))
    return blobs


_batch_tls = local()


def _batch_proc(repo_dir):
    """The `git cat-file --batch` process of this thread"""
    p = getattr(_batch_tls, "proc", None)
    if p is not None and _batch_tls.repo_dir == repo_dir and p.poll() is None:
        return p
    if p is not None and p.poll() is None:
        p.stdin.close()  # makes it exit
        p.wait()
    p = subprocess.Popen(
        _command(repo_dir, "cat-file", "--batch"),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    _batch_tls.proc = p
    _batch_tls.repo_dir = repo_dir
    return p


def get_blob(repo_dir, hash):
    p = _batch_proc(repo_dir)
    p.stdin.write(hash + b"\n")
    p.stdin.flush()

    header = p.stdout.readline().split()
    assert header[1] == b"blob", header
    size = int(header[2])
    data = p.stdout.read(size)
    p.stdout.read(1)  # newline after the content
    return data


def _git_at(repo_dir, tag, path, *args):
    """Empty if the path, which starts with a slash, does not exist"""
    return try_git(repo_dir, *args, f"{tag}:{path[1:]}".encode())


def get_file(repo_dir, tag, path):
    return _git_at(repo_dir, tag, path, "cat-file", "blob")


def get_type(repo_dir, tag, path):
    """blob, tree, or empty if there is no such path"""
    return _git_at(repo_dir, tag, path, "cat-file", "-t").decode().strip()


def get_dir(repo_dir, tag, path):
    """(type, name, size, mode) of the files that are not hidden:
    directories, then submodules, then files"""
    entries = []
    for line in _git_at(repo_dir, tag, path, "ls-tree", "-l", "-z").split(b"\0")[:-1]:
        meta, name = line.split(b"\t", 1)
        mode, type, _, size = meta.split()
        if not name.startswith(b"."):
            entries.append((type, name, size, mode))
    entries.sort(key=lambda entry: entry[1])
    entries.sort(key=lambda entry: entry[0], reverse=True)
    return entries
