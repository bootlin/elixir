#  Tests for elixir/data.py
#
#  This file is part of Elixir, a source code cross-referencer.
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
#
#  SPDX-License-Identifier: AGPL-3.0-or-later

import os

from elixir import data
from elixir.families import FAMILIES

# Like update.py: the tables of facts are filled through their staging table
FACT_TABLES = ("version_objects", "defs", "refs", "docs")


def insert(conn, table, rows):
    target = conn.table(table + "_stage" if table in FACT_TABLES else table)
    for row in rows:
        target.insert(row)


def compact(conn, path):
    """What an indexing run ends with"""
    conn.close()
    data.compact(path, f"{path}.new")
    os.replace(f"{path}.new", path)
    return data.connect_rw(path)


def test_invariants(tmp_path):
    """Rows are checked wherever they are, sorted or staged"""
    db = tmp_path / "data.duckdb"
    conn = data.connect_rw(db)
    insert(conn, "blobs", [(0, b"a" * 20)])
    insert(conn, "versions", [(0, "v1.0", None)])
    insert(conn, "idents", [(0, "used", None, None, False, False)])
    insert(conn, "version_objects", [(0, 0, "a.c")])
    insert(conn, "defs", [(0, 0, 1, "function", "C")])
    insert(conn, "refs", [(0, 0, 2, "C")])
    insert(conn, "docs", [(0, 0, 3, "C")])
    assert data.check_invariants(conn) == []
    conn = compact(conn, db)
    assert data.check_invariants(conn) == []

    insert(conn, "blobs", [(2, b"a" * 20)])
    insert(conn, "versions", [(3, "v2.0", None)])
    insert(conn, "idents", [(4, "used", None, None, False, False)])
    insert(conn, "version_objects", [(9, 0, "a.c"), (0, 9, "a.c")])
    insert(conn, "defs", [(4, 0, 1, "compatible", "C"), (9, 0, 1, "function", "C")])
    insert(conn, "defs", [(0, 9, 1, "function", "C")] * 2)
    insert(conn, "refs", [(4, 0, 1, "C"), (8, 0, 1, "C"), (0, 9, 1, "C")])
    insert(conn, "docs", [(9, 0, 1, "C"), (0, 9, 1, "C")])
    problems = [
        "blobs: missing ids: 1",
        "versions: missing ids: 2",
        "idents: missing ids: 3",
        "blobs: duplicate hashes: 1",
        "idents: duplicate names: 1",
        "version_objects: unknown versionid: 1",
        "version_objects: unknown blobid: 1",
        "defs: unknown identid: 1",
        "defs: unknown blobid: 2",
        "refs: unknown identid: 1",
        "refs: unknown blobid: 1",
        "docs: unknown identid: 1",
        "docs: unknown blobid: 1",
        "refs: ident with no defs: 2",
    ]
    assert data.check_invariants(conn) == problems
    conn = compact(conn, db)
    assert data.check_invariants(conn) == problems
    conn.close()


def test_compact_derives_ident_columns(tmp_path):
    db = tmp_path / "data.duckdb"
    conn = data.connect_rw(db)
    insert(conn, "blobs", [(0, b"a" * 20)])
    insert(
        conn,
        "idents",
        [
            (0, "u32", 15, 15, False, True),
            (1, "FOO", None, None, False, False),
            (2, "compat_only", 1, 0, True, False),
            (3, "unknown_type", None, None, False, False),
            (4, "no_defs", 1, 1, True, True),
        ],
    )
    insert(
        conn,
        "defs",
        [
            (0, 0, 1, "function", "C"),
            (0, 0, 2, "struct", "D"),
            (1, 0, 3, "macro", "K"),
            (1, 0, 4, "function", "C"),
            (2, 0, 5, "compatible", "D"),
            (3, 0, 6, "namespace", "C"),
        ],
    )
    conn = compact(conn, db)
    rows = conn.execute("FROM idents ORDER BY identid").fetchall()
    conn.close()
    c, d, k = FAMILIES["C"].bit, FAMILIES["D"].bit, FAMILIES["K"].bit
    assert rows == [
        (0, "u32", c | d, 0, True, False),
        (1, "FOO", c | k, k, True, False),
        (2, "compat_only", None, None, False, True),
        (3, "unknown_type", None, None, True, False),
        (4, "no_defs", None, None, False, False),
    ]


def test_query_hot_paths_use_idents_flags(tmp_path):
    from elixir.query import Query

    project_dir = tmp_path / "linux"
    data_dir = project_dir / "data"
    repo_dir = project_dir / "repo"
    data_dir.mkdir(parents=True)
    repo_dir.mkdir(parents=True)
    db = data_dir / "data.duckdb"
    conn = data.connect_rw(db)
    insert(
        conn,
        "idents",
        [
            # (identid, name, def_fams, macro_fams, has_def, has_comp)
            (0, "real_c", FAMILIES["C"].bit, 0, True, False),
            (1, "real_k", FAMILIES["K"].bit, 0, True, False),
            (2, "macro_c", FAMILIES["C"].bit, FAMILIES["C"].bit, True, False),
            (3, "vendor,thing", None, None, False, True),
            (4, "ghost_only", None, None, True, False),
            (5, "both", FAMILIES["C"].bit, 0, True, True),
        ],
    )
    conn.close()

    q = Query(str(project_dir))
    try:
        # Compatible strings are no definitions
        words = {"real_c", "real_k", "macro_c", "vendor,thing", "ghost_only", "both"}
        assert q._linked_words("C", words) == {"real_c", "real_k", "macro_c", "both"}
        assert q._linked_words("K", words) == {"real_k"}
        assert q._linked_words("M", words) == {"real_k"}
        assert q._linked_words("D", words) == {"macro_c"}

        assert q.autocomplete_keys("", "C") == [
            "both",
            "ghost_only",
            "macro_c",
            "real_c",
            "real_k",
        ]
        assert q.autocomplete_keys("real_", "C") == ["real_c", "real_k"]
        assert q.autocomplete_keys("zzz", "C") == []
        assert q.autocomplete_keys("", "B") == ["both", "vendor,thing"]
        assert q.autocomplete_keys("é", "C") == []

        assert q.dts_comp_exists_many(["vendor,thing", "real_c", "both"]) == {
            "vendor,thing",
            "both",
        }
    finally:
        q.close()


def test_compact_sorts_idents_by_name_and_recreates_index(tmp_path):
    db = tmp_path / "data.duckdb"
    conn = data.connect_rw(db)
    insert(
        conn,
        "idents",
        [
            (i, name, None, None, i % 2 == 0, i % 2 == 1)
            for i, name in enumerate(["zz", "aa", "mm"])
        ],
    )
    insert(conn, "blobs", [(0, b"a" * 20)])
    insert(conn, "refs", [(0, 0, 1, "C")])
    conn = compact(conn, db)
    assert conn.execute("SELECT count(*) FROM refs").fetchone()[0] == 1
    descents = conn.execute("""
        SELECT count(*) FROM (
            SELECT name, lag(name) OVER (ORDER BY rowid) AS prev FROM idents)
        WHERE prev IS NOT NULL AND name < prev""").fetchone()[0]
    assert descents == 0
    assert conn.execute("SELECT name FROM idents ORDER BY rowid").fetchall() == [
        ("aa",),
        ("mm",),
        ("zz",),
    ]
    indexes = conn.execute(
        "SELECT index_name FROM duckdb_indexes() WHERE table_name = 'idents'"
    ).fetchall()
    assert ("idx_idents_name",) in indexes
    conn.close()


# Without a limit, each web process could use 80% of the RAM per project
def test_ro_memory_is_bounded(tmp_path):
    db = tmp_path / "data.duckdb"
    data.connect_rw(db).close()
    with data.connect_ro(db) as conn:
        limit = conn.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    assert limit == "1.8 GiB"  # 2GB


def test_compact_merges_and_clusters(tmp_path):
    db = tmp_path / "data.duckdb"
    conn = data.connect_rw(db)
    insert(conn, "blobs", [(i, bytes([i]) * 20) for i in range(4)])
    insert(
        conn,
        "idents",
        [(i, f"i{i}", None, None, False, False) for i in range(4)],
    )
    rows = [(3 - i, i % 4, i, "C") for i in range(40)]  # identid descending
    insert(conn, "refs", rows)
    n_all = conn.execute("SELECT count(*) FROM refs_all").fetchone()[0]
    conn = compact(conn, db)
    assert conn.execute("SELECT count(*) FROM refs_stage").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM refs").fetchone()[0] == 40
    assert conn.execute("SELECT count(*) FROM refs_all").fetchone()[0] == n_all
    # physical clustering: storage order (rowid) is non-decreasing identid
    n = conn.execute("""
        SELECT count(*) FROM (
            SELECT identid, lag(identid) OVER (ORDER BY rowid) AS prev FROM refs)
        WHERE prev IS NOT NULL AND identid < prev""").fetchone()[0]
    assert n == 0
    conn.close()
