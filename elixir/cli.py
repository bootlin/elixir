#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#  and contributors.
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

import argparse
import os
import sys

from elixir.projects import PROJECTS, get_versions
from elixir.query import Query

# --- query ---


def q_stats(q, args):
    db = q.db
    print("Versions: ", db.execute("SELECT count(*) FROM versions").fetchone()[0])
    print("Blobs: ", db.execute("SELECT count(*) FROM blobs").fetchone()[0])
    print(
        "Definitions: ",
        db.execute(
            "SELECT count(DISTINCT identid) FROM defs WHERE deftype <> 'compatible'"
        ).fetchone()[0],
    )
    print("References: ", db.execute("SELECT count(DISTINCT identid) FROM refs").fetchone()[0])


def q_versions(q, args):
    for version in q.versions:
        print(version)


def q_ident(q, args):
    search = (args.version, args.ident, args.family)
    print("Symbol Definitions:")
    for symbol in q.get_definitions(*search):
        print(symbol)

    print("\nSymbol References:")
    for symbol in q.get_references(*search):
        print(symbol)

    print("\nDocumented in:")
    for symbol in q.get_documentation(*search):
        print(symbol)


def q_file(q, args):
    code, _ = q.get_file_with_idents(args.version, args.path)
    print(code)


def run_query(args):
    q = Query(os.path.join(os.getcwd(), args.project))
    if "version" in args:
        version = q.get_version_name(args.version)
        if version is None:
            raise SystemExit("elixir query: unknown version %s" % args.version)
        args.version = version
    args.query_cmd(q, args)


def register_query(subparsers):
    parser = subparsers.add_parser("query", help="Query an indexed project")
    parser.add_argument("project", help="The project name, under the current root")
    parser.set_defaults(handler=run_query)

    query = parser.add_subparsers(dest="query_cmd", required=True)

    subparser = query.add_parser("stats", help="Get basic database stats")
    subparser.set_defaults(query_cmd=q_stats)

    subparser = query.add_parser("versions", help="Get list of versions in the project")
    subparser.set_defaults(query_cmd=q_versions)

    subparser = query.add_parser("ident", help="Get definitions and references of an identifier")
    subparser.add_argument("version", help="The version of the project, or latest")
    subparser.add_argument("ident", type=str, help="The name of the identifier")
    subparser.add_argument("family", type=str, help="The file family requested")
    subparser.set_defaults(query_cmd=q_ident)

    subparser = query.add_parser("file", help="Get a source file")
    subparser.add_argument("version", help="The version of the project, or latest")
    subparser.add_argument("path", type=str, help="The path of the source file")
    subparser.set_defaults(query_cmd=q_file)


# --- update ---


def run_update(args):
    # Imported here as it is slow, and the other commands do not need it
    from elixir import update

    failed = []
    for name in args.projects:
        try:
            update.run(os.path.join(os.getcwd(), name))
        except update.UpdateError as e:
            print("elixir: update %s: %s" % (name, e), file=sys.stderr)
            failed.append(name)
    if failed:
        raise SystemExit(1)


def register_update(subparsers):
    parser = subparsers.add_parser("update", help="Index the new tags of projects")
    parser.add_argument(
        "projects", nargs="+", metavar="project", help="Project name(s), under the current root"
    )
    parser.set_defaults(handler=run_update)


# --- index ---


def run_index(args):
    from elixir import index

    if index.run(os.getcwd(), None if args.all else args.projects):
        raise SystemExit(1)


def register_index(subparsers):
    parser = subparsers.add_parser("index", help="Create and index projects")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "projects", nargs="*", metavar="project", help="Project name(s), under the current root"
    )
    group.add_argument(
        "--all",
        action="store_true",
        help="Bootstrap the known projects, then index every project under the current root",
    )
    parser.set_defaults(handler=run_index)


# --- remote ---


def run_remote_add(args):
    from elixir import index

    project_dir = os.path.join(os.getcwd(), args.project)
    index.project_init(project_dir)
    index.project_add_remote(project_dir, args.url)


def register_remote(subparsers):
    parser = subparsers.add_parser("remote", help="Manage project remotes")
    sub = parser.add_subparsers(required=True)

    subparser = sub.add_parser("add", help="Add a remote to a project's repository")
    subparser.add_argument("project", help="Project name, under the current root")
    subparser.add_argument("url", help="The remote's fetch URL")
    subparser.set_defaults(handler=run_remote_add)


# --- tags ---


def run_tags(args):
    versions, unknown = get_versions(args.project, sys.stdin.read().splitlines())
    for v in versions:
        print(v.name, v.tag, *(["rc"] if v.is_rc else []))
    for tag in unknown:
        print("unknown tag", tag, file=sys.stderr)


def register_tags(subparsers):
    parser = subparsers.add_parser(
        "tags", help="Show the versions that Elixir makes of the Git tags on its input"
    )
    parser.add_argument("project", choices=PROJECTS, metavar="project", help="Project name")
    parser.set_defaults(handler=run_tags)


# --- serve ---


def run_serve(args):
    from wsgiref.simple_server import make_server

    from elixir.web import get_application

    root = os.getcwd()
    httpd = make_server(args.host, args.port, get_application(root))
    print(f"Serving http://{args.host}:{httpd.server_port} (projects under {root})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()  # newline after the terminal's ^C
    finally:
        httpd.server_close()


def register_serve(subparsers):
    parser = subparsers.add_parser("serve", help="Serve the web interface (development server)")
    parser.add_argument(
        "--host", default="127.0.0.1", help="Interface to bind (default: %(default)s)"
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="Port to bind (default: %(default)s)"
    )
    parser.set_defaults(handler=run_serve)


subcommands = [
    register_query,
    register_update,
    register_index,
    register_remote,
    register_tags,
    register_serve,
]


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="elixir", description="Elixir, the source code cross-referencer"
    )
    parser.add_argument(
        "-C", "--cwd", metavar="DIR", help="Change to DIR before doing anything else"
    )
    subparsers = parser.add_subparsers(required=True)

    for register in subcommands:
        register(subparsers)

    args = parser.parse_args(argv)

    if args.cwd:
        try:
            os.chdir(args.cwd)
        except OSError as e:
            parser.error(f"cannot change to '{args.cwd}': {e.strerror}")

    args.handler(args)
