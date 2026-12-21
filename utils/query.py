#!/usr/bin/env python3
import os
import pathlib
import sys

sys.path.append(str(pathlib.Path(__file__).resolve().parents[1]))
from elixir import lib
from elixir.query import Query


def cmd_stats(q, **kwargs):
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


def cmd_versions(q, **kwargs):
    for version in q.versions:
        print(version)


def get_version_name(q, version):
    name = q.get_version_name(version)
    if name is None:
        sys.exit(f"unknown version {version}")
    return name


def cmd_ident(q, version, ident, family, **kwargs):
    version = get_version_name(q, version)
    print("Symbol Definitions:")
    for symbol in q.get_definitions(version, ident, family):
        print(symbol)

    print("\nSymbol References:")
    for symbol in q.get_references(version, ident, family):
        print(symbol)

    print("\nDocumented in:")
    for symbol in q.get_documentation(version, ident, family):
        print(symbol)


def cmd_file(q, version, path, **kwargs):
    version = get_version_name(q, version)
    code, _ = q.get_file_with_idents(version, path)
    print(code)


if __name__ == "__main__":
    import argparse

    query = Query(os.path.dirname(os.path.abspath(lib.get_data_dir())))

    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(required=True)

    ident_subparser = subparsers.add_parser("stats", help="Get basic database stats")
    ident_subparser.set_defaults(func=cmd_stats, q=query)

    ident_subparser = subparsers.add_parser("versions", help="Get list of versions in the project")
    ident_subparser.set_defaults(func=cmd_versions, q=query)

    ident_subparser = subparsers.add_parser(
        "ident", help="Get definitions and references of an identifier"
    )
    ident_subparser.add_argument(
        "version", help="The version of the project", type=str, default="latest"
    )
    ident_subparser.add_argument("ident", type=str, help="The name of the identifier")
    ident_subparser.add_argument("family", type=str, help="The file family requested")
    ident_subparser.set_defaults(func=cmd_ident, q=query)

    file_subparser = subparsers.add_parser("file", help="Get a source file")
    file_subparser.add_argument(
        "version", help="The version of the project", type=str, default="latest"
    )
    file_subparser.add_argument("path", type=str, help="The path of the source file")
    file_subparser.set_defaults(func=cmd_file, q=query)

    args = parser.parse_args()
    args.func(**vars(args))
