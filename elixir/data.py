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

"""DuckDB storage layer for Elixir, one file per project.

defs, refs, docs and version_objects have no index, they are fast to look up
because they are sorted. New rows go to <table>_stage, then compact() writes
everything, sorted, to a new file. <table>_all has both.

One process can have a database open for writing, or many for reading. The
others get a duckdb.IOException.
"""

import sys

import duckdb

from .families import FAMILIES

# DuckDB tries to import pandas for each parameter value, and a failed import
# searches sys.path again: 50 µs per value
sys.modules.setdefault("pandas", None)

# The ctags types that are shown. Others are stored too, for autocompletion and
# references.
VALID_DEFTYPES = (
    "config",
    "define",
    "enum",
    "enumerator",
    "function",
    "label",
    "macro",
    "member",
    "prototype",
    "struct",
    "typedef",
    "union",
    "variable",
    "externvar",
)

# Per database and per process, see connect_ro()
READER_MEMORY_LIMIT = "2GB"


def connect_rw(path, threads=2, memory_limit="512MB"):
    """Open a database for writing, and create it if needed"""
    conn = duckdb.connect(str(path))
    conn.execute("SET threads = ?", [threads])
    conn.execute("SET memory_limit = ?", [memory_limit])
    conn.execute("""
        CREATE TYPE IF NOT EXISTS deffam AS ENUM ('C', 'D', 'K', 'M');
        CREATE TYPE IF NOT EXISTS reffam AS ENUM ('C', 'D', 'K', 'M', 'B');

        CREATE TABLE IF NOT EXISTS blobs (
            blobid   INTEGER PRIMARY KEY,
            blobhash BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS versions (
            versionid INTEGER PRIMARY KEY,
            tag       VARCHAR NOT NULL
        );
        -- The Git tree, to detect tags that moved. NULL if indexed before this
        -- column was added.
        ALTER TABLE versions ADD COLUMN IF NOT EXISTS tree VARCHAR;
        -- The columns after name are set by compact()
        CREATE TABLE IF NOT EXISTS idents (
            identid    INTEGER PRIMARY KEY,
            name       VARCHAR NOT NULL,
            def_fams   SMALLINT,
            macro_fams SMALLINT,
            has_def    BOOLEAN NOT NULL DEFAULT false,
            has_comp   BOOLEAN NOT NULL DEFAULT false
        );

        CREATE TABLE IF NOT EXISTS version_objects (
            versionid INTEGER NOT NULL,
            blobid    INTEGER NOT NULL,
            filepath  VARCHAR NOT NULL
        );
        CREATE TABLE IF NOT EXISTS defs (
            identid INTEGER NOT NULL,
            blobid  INTEGER NOT NULL,
            defline INTEGER NOT NULL,
            deftype VARCHAR,
            family  deffam NOT NULL
        );
        CREATE TABLE IF NOT EXISTS refs (
            identid INTEGER NOT NULL,
            blobid  INTEGER NOT NULL,
            refline INTEGER NOT NULL,
            family  reffam NOT NULL
        );
        CREATE TABLE IF NOT EXISTS docs (
            identid INTEGER NOT NULL,
            blobid  INTEGER NOT NULL,
            line    INTEGER NOT NULL,
            family  reffam NOT NULL
        );

        CREATE TABLE IF NOT EXISTS version_objects_stage AS FROM version_objects WITH NO DATA;
        CREATE TABLE IF NOT EXISTS defs_stage AS FROM defs WITH NO DATA;
        CREATE TABLE IF NOT EXISTS refs_stage AS FROM refs WITH NO DATA;
        CREATE TABLE IF NOT EXISTS docs_stage AS FROM docs WITH NO DATA;

        CREATE VIEW IF NOT EXISTS version_objects_all AS FROM version_objects UNION ALL FROM version_objects_stage;
        CREATE VIEW IF NOT EXISTS defs_all AS FROM defs UNION ALL FROM defs_stage;
        CREATE VIEW IF NOT EXISTS refs_all AS FROM refs UNION ALL FROM refs_stage;
        CREATE VIEW IF NOT EXISTS docs_all AS FROM docs UNION ALL FROM docs_stage;
    """)
    return conn


def connect_ro(path, threads=1):
    """Open a database for reading.

    A web server has many processes that each open several databases: the
    defaults of DuckDB, 80% of the RAM and all CPUs, are too much."""
    conn = duckdb.connect(str(path), read_only=True)
    conn.execute("SET memory_limit = ?", [READER_MEMORY_LIMIT])
    conn.execute("SET threads = ?", [threads])
    # Or the index is not used for source pages with many words
    conn.execute("SET index_scan_max_count = 1000000")
    conn.execute("SET index_scan_percentage = 1.0")
    return conn


def has_staged_rows(conn):
    return conn.execute("""
        SELECT EXISTS (FROM version_objects_stage) OR EXISTS (FROM defs_stage)
            OR EXISTS (FROM refs_stage) OR EXISTS (FROM docs_stage)
    """).fetchone()[0]


def compact(src, dst, threads=2, memory_limit="512MB"):
    """Copy the database src, which has to be closed, to the new file dst, with
    its tables sorted.

    Sorting in place would leave more free blocks than data, as DuckDB never
    gives them back."""
    with connect_rw(dst, threads, memory_limit) as conn:
        # ATTACH takes no parameter
        conn.execute("ATTACH '" + str(src).replace("'", "''") + "' AS src (READ_ONLY)")
        # Only VALID_DEFTYPES set def_fams and macro_fams
        conn.execute(
            """
            WITH d AS (
                SELECT identid,
                       (?::MAP(VARCHAR, SMALLINT))[family::VARCHAR] AS bit,
                       list_contains(?::VARCHAR[], deftype) AS shown,
                       deftype = 'macro' AS macro,
                       deftype = 'compatible' AS comp
                FROM src.defs_all),
            f AS (
                SELECT identid,
                       bit_or(bit) FILTER (shown) AS def_fams,
                       CASE WHEN bool_or(shown)
                            THEN coalesce(bit_or(bit) FILTER (macro), 0) END AS macro_fams,
                       bool_or(NOT comp) AS has_def,
                       bool_or(comp) AS has_comp
                FROM d GROUP BY identid)
            INSERT INTO idents
            SELECT i.identid, i.name, f.def_fams, f.macro_fams,
                   coalesce(f.has_def, false), coalesce(f.has_comp, false)
            FROM src.idents i LEFT JOIN f USING (identid)
            ORDER BY name
            """,
            [{f: family.bit for f, family in FAMILIES.items() if family.bit}, list(VALID_DEFTYPES)],
        )
        conn.execute("""
            INSERT INTO blobs           FROM src.blobs               ORDER BY blobid;
            INSERT INTO versions        FROM src.versions            ORDER BY versionid;
            INSERT INTO version_objects FROM src.version_objects_all ORDER BY versionid, blobid, filepath;
            INSERT INTO defs            FROM src.defs_all            ORDER BY identid, blobid, defline, family, deftype;
            INSERT INTO refs            FROM src.refs_all            ORDER BY identid, blobid, refline, family;
            INSERT INTO docs            FROM src.docs_all            ORDER BY identid, blobid, line, family;
            CREATE INDEX idx_idents_name ON idents(name);
            DETACH src;
            CHECKPOINT;
        """)


def check_invariants(conn):
    """Returns a list of problems"""
    # Each query returns the number of rows that break the rule
    invariants = {
        "blobs: missing ids": "SELECT coalesce(max(blobid) + 1, 0) - count(*) FROM blobs",
        "versions: missing ids": "SELECT coalesce(max(versionid) + 1, 0) - count(*) FROM versions",
        "idents: missing ids": "SELECT coalesce(max(identid) + 1, 0) - count(*) FROM idents",
        "blobs: duplicate hashes": "SELECT count(*) - count(DISTINCT blobhash) FROM blobs",
        "idents: duplicate names": "SELECT count(*) - count(DISTINCT name) FROM idents",
        "version_objects: unknown versionid": (
            "SELECT count(*) FROM version_objects_all ANTI JOIN versions USING (versionid)"
        ),
        "version_objects: unknown blobid": (
            "SELECT count(*) FROM version_objects_all ANTI JOIN blobs USING (blobid)"
        ),
        "defs: unknown identid": "SELECT count(*) FROM defs_all ANTI JOIN idents USING (identid)",
        "defs: unknown blobid": "SELECT count(*) FROM defs_all ANTI JOIN blobs USING (blobid)",
        "refs: unknown identid": "SELECT count(*) FROM refs_all ANTI JOIN idents USING (identid)",
        "refs: unknown blobid": "SELECT count(*) FROM refs_all ANTI JOIN blobs USING (blobid)",
        "docs: unknown identid": "SELECT count(*) FROM docs_all ANTI JOIN idents USING (identid)",
        "docs: unknown blobid": "SELECT count(*) FROM docs_all ANTI JOIN blobs USING (blobid)",
        "refs: ident with no defs": """
            SELECT count(*) FROM refs_all
            ANTI JOIN (FROM defs_all WHERE deftype <> 'compatible') USING (identid)""",
    }
    problems = []
    for msg, query in invariants.items():
        n = conn.execute(query).fetchone()[0]
        if n:
            problems.append("%s: %d" % (msg, n))
    return problems
