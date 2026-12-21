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

import logging
import os
import re
import subprocess
import sys

from . import repo

logger = logging.getLogger(__name__)


def run_cmd(*args, env=None):
    p = subprocess.run(args, capture_output=True, env=env)
    if len(p.stderr) != 0:
        logger.error("command %s printed to stderr: \n%s", str(args), p.stderr.decode("utf-8"))
    return p.stdout, p.returncode


tokenize_regex_dts = re.compile(
    rb"""((/\*.*?\*/|//.*?\001|[^']"(\\.|.)*?"|# *include *<.*?>|[^\w-])+)([\w-]+)?"""
)
tokenize_regex = re.compile(
    rb"""((/\*.*?\*/|//.*?\001|[^']"(\\.|.)*?"|# *include *<.*?>|\W)+)(\w+)?"""
)


def tokenize(data, family):
    r = tokenize_regex_dts if family == "D" else tokenize_regex
    pos = 0
    for m in r.finditer(data):
        # A word at the start of the file is returned with the first separator
        yield data[pos : m.start()] + m.group(1)
        yield m.group(4) or b""
        pos = m.end()


def tokenize_file(repo_dir, tag, file, family):
    data = repo.get_file(repo_dir, tag, file).replace(b"\n", b"\001")
    yield from tokenize(data, family)


def unescape(bstr):
    return bstr.replace(b"\1", b"\n")


# List of tokens which we don't want to consider as identifiers
# Typically for very frequent variable names and things redefined by #define
# TODO: allow to have per project blacklists

blacklist = (
    b"NULL",
    b"__",
    b"adapter",
    b"addr",
    b"arg",
    b"attr",
    b"base",
    b"bp",
    b"buf",
    b"buffer",
    b"c",
    b"card",
    b"char",
    b"chip",
    b"cmd",
    b"codec",
    b"const",
    b"count",
    b"cpu",
    b"ctx",
    b"data",
    b"default",
    b"define",
    b"desc",
    b"dev",
    b"driver",
    b"else",
    b"end",
    b"endif",
    b"entry",
    b"err",
    b"error",
    b"event",
    b"extern",
    b"failed",
    b"flags",
    b"h",
    b"host",
    b"hw",
    b"i",
    b"id",
    b"idx",
    b"if",
    b"index",
    b"info",
    b"inline",
    b"int",
    b"irq",
    b"j",
    b"len",
    b"length",
    b"list",
    b"lock",
    b"long",
    b"mask",
    b"mode",
    b"msg",
    b"n",
    b"name",
    b"net",
    b"next",
    b"offset",
    b"ops",
    b"out",
    b"p",
    b"pdev",
    b"port",
    b"priv",
    b"ptr",
    b"q",
    b"r",
    b"rc",
    b"rdev",
    b"reg",
    b"regs",
    b"req",
    b"res",
    b"result",
    b"ret",
    b"return",
    b"retval",
    b"root",
    b"s",
    b"sb",
    b"size",
    b"sizeof",
    b"sk",
    b"skb",
    b"spec",
    b"start",
    b"state",
    b"static",
    b"status",
    b"struct",
    b"t",
    b"tmp",
    b"tp",
    b"type",
    b"val",
    b"value",
    b"vcpu",
    b"x",
)


def is_ident(bstr):
    if len(bstr) < 2 or bstr in blacklist or bstr.startswith(b"~"):
        return False
    else:
        return True


def auto_bytes(arg):
    if type(arg) is str:
        arg = arg.encode()
    elif type(arg) is int:
        arg = str(arg).encode()
    return arg


def get_data_dir():
    try:
        return os.environ["LXR_DATA_DIR"]
    except KeyError:
        print(sys.argv[0] + ": LXR_DATA_DIR needs to be set")
        exit(1)


def get_repo_dir():
    try:
        return os.environ["LXR_REPO_DIR"]
    except KeyError:
        print(sys.argv[0] + ": LXR_REPO_DIR needs to be set")
        exit(1)


def current_project():
    return os.path.basename(os.path.dirname(get_data_dir()))
