#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#                           Maxime Chretien <maxime.chretien@bootlin.com>
#                           and contributors
#
#  Elixir is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Elixir is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with Elixir.  If not, see <http://www.gnu.org/licenses/>.

# Tags are indexed in batches, the oldest first, each in one transaction: a tag
# that is in the database is complete, and the next run continues from the last
# batch. The steps for a batch:
#   1. list the files of its tags, and give ids to the new blobs
#   2. parse each new blob once: its definitions, documentation, compatible
#      strings and references
#   3. load all that, in SQL
#
# The first version that has a blob decides which references are kept, and
# blobids follow the order of the versions. The size of batches and the timing
# of workers thus do not change the result: two builds of the same versions are
# the same, even their ids.
#
# If a tag moved, it is removed with all versions indexed after it, and they are
# indexed again. Removing only the tag is not enough: later versions share blobs
# with it, whose references it decided. As ids follow the order of the versions,
# the result is the same as if the old tag never existed.
#
# DuckDB allows one writer process. Workers thus write their rows to Parquet
# files, which the parent loads.

import multiprocessing
import os
import shutil
import time
from collections import namedtuple
from datetime import datetime

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from elixir import data, families, parse, projects, repo
from elixir.lexers import get_lexer
from elixir.lexers.utils import TokenType


class UpdateError(Exception):
    """A failure of run(), with a message for the log"""


batch_tags = 500  # An interrupted run loses at most the work on this many tags
chunk_size = 256  # Max blobs per work unit; chunks() caps it further

# A container may have fewer CPUs than the host, which cpu_count() ignores
try:
    num_threads = len(os.sched_getaffinity(0)) or 1
except AttributeError:  # no affinity API on this platform
    num_threads = os.cpu_count() or 1

log_interval = 30  # seconds without a line before a batch reports its progress

bindings_dir = "Documentation/devicetree/bindings"


def chunks(items):
    """At least one, as loading rows needs a file"""
    # Most runs have few new blobs: share them between all workers
    size = min(chunk_size, max(1, -(-len(items) // num_threads)))
    for i in range(0, max(1, len(items)), size):
        yield items[i : i + size]


last_line = 0.0  # time.monotonic() of the last line of log()


def log(msg):
    global last_line
    last_line = time.monotonic()
    print(datetime.now().strftime("[%H:%M:%S] ") + msg, flush=True)


def fmt_secs(s):
    if s < 60:
        return "%.1fs" % s
    m, sec = divmod(int(round(s)), 60)
    if m >= 60:
        return "%dh%02dm" % divmod(m, 60)
    return "%dm%02ds" % (m, sec)


# Rows of the workers. seq has the number of the version or chunk in its high
# bits, and the row number within it in the low ones.
FILES_SCHEMA = pa.schema(
    [
        ("seq", pa.uint64()),
        ("versionid", pa.uint32()),
        ("blobhash", pa.binary()),
        ("filepath", pa.string()),
    ]
)
DEFS_SCHEMA = pa.schema(
    [
        ("seq", pa.uint64()),
        ("name", pa.string()),
        ("blobid", pa.uint32()),
        ("defline", pa.uint32()),
        ("deftype", pa.string()),
        ("family", pa.string()),
    ]
)
DOCS_SCHEMA = pa.schema(
    [
        ("seq", pa.uint64()),
        ("name", pa.string()),
        ("blobid", pa.uint32()),
        ("line", pa.uint32()),
        ("family", pa.string()),
    ]
)
# Without seq, as they do not give ids and there are billions of them
REFS_SCHEMA = pa.schema(
    [("name", pa.string()), ("blobid", pa.uint32()), ("line", pa.uint32()), ("family", pa.string())]
)

# Definitions that are not indexed: very frequent variable names, and things
# redefined by #define
# TODO: allow to have per project blacklists
IDENT_BLACKLIST = """
    NULL __ adapter addr arg attr base bp buf buffer c card char chip cmd codec const count cpu
    ctx data default define desc dev driver else end endif entry err error event extern failed
    flags h host hw i id idx if index info inline int irq j len length list lock long mask mode
    msg n name net next offset ops out p pdev port priv ptr q r rc rdev reg regs req res result
    ret return retval root s sb size sizeof sk skb spec start state static status struct t tmp
    tp type val value vcpu x
""".split()

# The functions below run in worker processes, that share nothing with the
# parent.


def write_rows(rows_dir, table, schema, number, rows):
    names = [name for name in schema.names if name != "seq"]
    columns = {name: [row[i] for row in rows] for i, name in enumerate(names)}
    if "seq" in schema.names:
        seq = number << 32
        columns["seq"] = range(seq, seq + len(rows))
    path = os.path.join(rows_dir, "%s-%d.parquet" % (table, number))
    pq.write_table(pa.table(columns, schema=schema), path)


def list_files(job):
    versionid, tag, repo_dir, rows_dir = job
    blobs = repo.list_blobs(repo_dir, tag)
    rows = [(versionid, hash, repo.decode(path)) for hash, _, path in blobs]
    write_rows(rows_dir, "files", FILES_SCHEMA, versionid, rows)


def parse_blobs(job):
    number, blobs, project, dts_comp, repo_dir, rows_dir = job
    # A blob can have many names: the first is for all but the references
    files = [
        (idx, families.get_file_family(filename), filename, path, repo.get_blob(repo_dir, hash))
        for idx, filename, path, hash in blobs
    ]
    write_rows(rows_dir, "defs", DEFS_SCHEMA, number, defs_rows(files))
    write_rows(rows_dir, "docs", DOCS_SCHEMA, number, docs_rows(files))
    comps = comps_rows(files) if dts_comp else []
    write_rows(rows_dir, "comps", DOCS_SCHEMA, number, comps)
    write_rows(rows_dir, "refs", REFS_SCHEMA, number, refs_rows(files, project))


def parse_bindings(job):
    number, blobs, repo_dir, rows_dir = job
    rows = []
    for idx, hash in blobs:
        rows.extend(_compatibles(idx, repo.get_blob(repo_dir, hash), "B"))
    write_rows(rows_dir, "bindings", REFS_SCHEMA, number, rows)


def defs_rows(files):
    files = [file for file in files if file[1] in parse.DEFS_FLAGS]
    out = parse.parse_defs([(blob, filename, family) for _, family, filename, _, blob in files])
    rows = []
    for (idx, family, *_), defs in zip(files, out, strict=True):
        rows.extend((name, idx, line, type, family) for name, type, line in defs)
    return rows


def docs_rows(files):
    files = [file for file in files if file[1] in parse.DEFS_FLAGS]
    out = parse.parse_docs([blob for *_, blob in files])
    rows = []
    for (idx, family, *_), docs in zip(files, out, strict=True):
        rows.extend((name, idx, line, family) for name, line in docs)
    return rows


def _compatibles(idx, blob, family):
    for name, line in parse.parse_compatibles(blob, family):
        yield name, idx, line, family


def comps_rows(files):
    rows = []
    for idx, family, _, _, blob in files:
        if family in ("C", "D"):
            rows.extend(_compatibles(idx, blob, family))
    return rows


def refs_rows(files, project):
    """All identifiers of the files. Those without a definition are dropped
    later, in SQL."""
    rows = []
    for idx, _, _, path, blob in files:
        family = families.get_file_family(path)
        if family is None:
            continue

        try:
            code = blob.decode()
        except UnicodeDecodeError:
            code = blob.decode("raw_unicode_escape")

        for token_type, token, _, line in get_lexer(path, project).lex(code):
            if token_type == TokenType.IDENTIFIER:
                name = families.ident_name(token, family)
                # Only options are indexed in Makefiles
                if family != "M" or families.is_config(name):
                    rows.append((name, idx, line, family))
    return rows


# What the steps share. next_ids has the first free id of each table, see
# read_next_ids(), trees is from repo.tag_trees(), and label is the one of the
# batch.
Ctx = namedtuple(
    "Ctx", "conn pool project repo_dir rows_dir trees next_ids label", defaults=(None,)
)


def read_next_ids(conn):
    """Only for the start of a run, then the inserts are counted: DuckDB 1.5.5
    can give an old max() after a commit"""
    ids = conn.execute("""
        SELECT (SELECT coalesce(max(blobid) + 1, 0) FROM blobs),
               (SELECT coalesce(max(versionid) + 1, 0) FROM versions),
               (SELECT coalesce(max(identid) + 1, 0) FROM idents)""").fetchone()
    return dict(zip(("blobs", "versions", "idents"), ids, strict=True))


def find_moved_tags(conn, trees):
    """(versionid, tag) of the tags that have other files than when they were
    indexed, the oldest first"""
    rows = conn.execute("SELECT versionid, tag, tree FROM versions ORDER BY versionid").fetchall()
    return [(id, tag) for id, tag, tree in rows if tag in trees and trees[tag] != tree]


def remove_versions(conn, first_versionid):
    """Remove a version and all those indexed after it. Returns their number.

    The connection has to be opened again after that, see read_next_ids()."""
    first_blobid = conn.execute(
        "SELECT coalesce(max(blobid) + 1, 0) FROM version_objects_all WHERE versionid < ?",
        [first_versionid],
    ).fetchone()[0]
    versions, blobs = [first_versionid], [first_blobid]
    conn.execute("BEGIN TRANSACTION")
    conn.execute("DELETE FROM version_objects WHERE versionid >= ?", versions)
    conn.execute("DELETE FROM version_objects_stage WHERE versionid >= ?", versions)
    conn.execute("DELETE FROM defs WHERE blobid >= ?", blobs)
    conn.execute("DELETE FROM defs_stage WHERE blobid >= ?", blobs)
    conn.execute("DELETE FROM refs WHERE blobid >= ?", blobs)
    conn.execute("DELETE FROM refs_stage WHERE blobid >= ?", blobs)
    conn.execute("DELETE FROM docs WHERE blobid >= ?", blobs)
    conn.execute("DELETE FROM docs_stage WHERE blobid >= ?", blobs)
    # Older blobs are parsed as bindings by the first version that has them there
    conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE bindings AS
        SELECT DISTINCT blobid FROM version_objects_all WHERE starts_with(filepath, ?)""",
        [bindings_dir],
    )
    conn.execute("DELETE FROM docs WHERE family = 'B' AND blobid NOT IN (FROM bindings)")
    conn.execute("DELETE FROM docs_stage WHERE family = 'B' AND blobid NOT IN (FROM bindings)")
    conn.execute("DELETE FROM blobs WHERE blobid >= ?", blobs)
    conn.execute("""
        DELETE FROM idents WHERE identid > (
            SELECT coalesce(max(identid), -1)
            FROM (SELECT identid FROM defs_all UNION ALL SELECT identid FROM docs_all))""")
    removed = conn.execute("DELETE FROM versions WHERE versionid >= ?", versions).fetchone()[0]
    conn.execute("COMMIT")
    return removed


def index_tags(ctx, tags):
    """Adds the tags to the open database of a project. Returns the number of
    new blobs."""
    conn = ctx.conn
    new_blobs = 0
    for i in range(0, len(tags), batch_tags):
        batch = tags[i : i + batch_tags]
        names = batch[0] if len(batch) == 1 else "%s to %s" % (batch[0], batch[-1])
        label = "%s %s (%d/%d)" % (ctx.project, names, i + len(batch), len(tags))
        start = time.monotonic()
        remove_rows(ctx.rows_dir)
        os.mkdir(ctx.rows_dir)
        conn.execute("BEGIN TRANSACTION")
        try:
            blobs = index_batch(ctx._replace(label=label), batch)
            conn.execute("COMMIT")
        except BaseException as e:
            log("%s: stopped, %s; the next run starts from there" % (label, type(e).__name__))
            conn.execute("ROLLBACK")
            raise
        new_blobs += blobs

        log("%s: %d new blobs in %s" % (label, blobs, fmt_secs(time.monotonic() - start)))
    return new_blobs


def index_batch(ctx, tags):
    """Returns the number of new blobs"""
    first_versionid = ctx.next_ids["versions"]
    versions = list(enumerate(tags, first_versionid))
    ctx.next_ids["versions"] += len(versions)
    ctx.conn.executemany(
        "INSERT INTO versions VALUES (?, ?, ?)",
        [(versionid, tag, ctx.trees[tag]) for versionid, tag in versions],
    )
    jobs = [(versionid, tag, ctx.repo_dir, ctx.rows_dir) for versionid, tag in versions]
    run_jobs(ctx, "listing files", list_files, jobs)
    new_blobs = load_files(ctx)

    dts_comp = projects.PROJECTS[ctx.project].dts_comp
    jobs = [
        (i, chunk, ctx.project, dts_comp, ctx.repo_dir, ctx.rows_dir)
        for i, chunk in enumerate(chunks(new_blobs))
    ]
    run_jobs(ctx, "parsing files", parse_blobs, jobs)
    start = time.monotonic()
    load_defs(ctx)
    load_refs(ctx, first_versionid)

    if dts_comp:
        bindings = new_bindings(ctx, first_versionid)
        jobs = [(i, chunk, ctx.repo_dir, ctx.rows_dir) for i, chunk in enumerate(chunks(bindings))]
        run_jobs(ctx, "parsing bindings", parse_bindings, jobs)
        load_bindings(ctx)
    if time.monotonic() - start >= log_interval:
        log("%s: loaded in %s" % (ctx.label, fmt_secs(time.monotonic() - start)))
    return len(new_blobs)


def run_jobs(ctx, name, fn, jobs):
    start = time.monotonic()
    for n, _ in enumerate(ctx.pool.imap_unordered(fn, jobs), 1):
        if time.monotonic() - last_line >= log_interval:
            elapsed = fmt_secs(time.monotonic() - start)
            log("%s: %s, %d%%, %s so far" % (ctx.label, name, 100 * n // len(jobs), elapsed))


def rows_of(ctx, table):
    return [os.path.join(ctx.rows_dir, table + "-*.parquet")]


# Each INSERT below is skipped if it has no rows to add. Otherwise, DuckDB can
# hide rows that the same transaction adds to the table, until a checkpoint:
# https://github.com/duckdb/duckdb/issues/28839


def load_files(ctx):
    """Returns the new blobs, as (blobid, filename, path, hash)"""
    conn = ctx.conn
    # The first and last paths are those in the first version that has the blob
    added = conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE new_blobs AS
        WITH f AS (FROM read_parquet(?) ANTI JOIN blobs USING (blobhash)),
        firsts AS (SELECT blobhash, min(versionid) AS versionid FROM f GROUP BY blobhash)
        SELECT ? + row_number() OVER (ORDER BY min(seq)) - 1 AS blobid, versionid, blobhash,
               arg_min(filepath, seq) AS first_path, arg_max(filepath, seq) AS last_path
        FROM f JOIN firsts USING (blobhash, versionid)
        GROUP BY blobhash, versionid""",
        [*rows_of(ctx, "files"), ctx.next_ids["blobs"]],
    ).fetchone()[0]
    ctx.next_ids["blobs"] += added
    if added:
        conn.execute("INSERT INTO blobs SELECT blobid, blobhash FROM new_blobs")
    if conn.execute("SELECT EXISTS (FROM read_parquet(?))", rows_of(ctx, "files")).fetchone()[0]:
        conn.execute(
            """
            INSERT INTO version_objects_stage
            SELECT f.versionid, b.blobid, f.filepath
            FROM read_parquet(?) f JOIN blobs b USING (blobhash)""",
            rows_of(ctx, "files"),
        )
    return conn.execute("""
        SELECT blobid, split_part(first_path, '/', -1), last_path, blobhash
        FROM new_blobs ORDER BY blobid""").fetchall()


def load_defs(ctx):
    """Definitions, documentation and compatible strings, which give an id to
    their names.

    Definitions of unknown types are kept as well: they are not shown, but their
    names are autocompleted and have references."""
    conn = ctx.conn
    conn.execute(
        "CREATE OR REPLACE TEMP TABLE new_defs AS FROM read_parquet(?)", rows_of(ctx, "defs")
    )
    conn.execute(
        "CREATE OR REPLACE TEMP TABLE new_docs AS FROM read_parquet(?)", rows_of(ctx, "docs")
    )
    conn.execute(
        "CREATE OR REPLACE TEMP TABLE new_comps AS FROM read_parquet(?)", rows_of(ctx, "comps")
    )

    # The name defined on each line, the last one if there are many
    conn.execute("""
        CREATE OR REPLACE TEMP TABLE new_deflines AS
        SELECT blobid, defline, arg_max(name, seq) AS name
        FROM new_defs GROUP BY blobid, defline""")
    conn.execute(
        """
        DELETE FROM new_defs
        WHERE NOT (length(name) >= 2 AND name NOT LIKE '~%'
                   AND name NOT IN (SELECT unnest(?::VARCHAR[])))""",
        [IDENT_BLACKLIST],
    )

    added = conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE new_idents AS
        SELECT ? + row_number() OVER (ORDER BY min((blobid, kind, seq))) - 1 AS identid, name
        FROM (SELECT name, blobid, 1 AS kind, seq FROM new_defs
              UNION ALL SELECT name, blobid, 2, seq FROM new_docs
              UNION ALL SELECT name, blobid, 3, seq FROM new_comps)
        ANTI JOIN idents USING (name)
        GROUP BY name""",
        [ctx.next_ids["idents"]],
    ).fetchone()[0]
    ctx.next_ids["idents"] += added
    if added:
        conn.execute("INSERT INTO idents (identid, name) SELECT identid, name FROM new_idents")

    # All their names have an id
    has_defs, has_comps, has_docs = conn.execute(
        "SELECT EXISTS (FROM new_defs), EXISTS (FROM new_comps), EXISTS (FROM new_docs)"
    ).fetchone()
    if has_defs:
        conn.execute("""
            INSERT INTO defs_stage
            SELECT i.identid, d.blobid, d.defline, d.deftype, d.family::deffam
            FROM new_defs d JOIN idents i USING (name)""")
    if has_comps:
        conn.execute("""
            INSERT INTO defs_stage
            SELECT i.identid, c.blobid, c.line, 'compatible', c.family::deffam
            FROM new_comps c JOIN idents i USING (name)""")
    if has_docs:
        conn.execute("""
            INSERT INTO docs_stage
            SELECT i.identid, d.blobid, d.line, d.family::reffam
            FROM new_docs d JOIN idents i USING (name)""")


def load_refs(ctx, first_versionid):
    """Skip names that are not defined in the first version that has the file,
    and definitions themselves"""
    conn = ctx.conn
    conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE new_refs AS
        SELECT b.versionid, i.identid, r.blobid, r.line, r.family::reffam AS family
        FROM read_parquet(?) r
        JOIN idents i USING (name)
        JOIN new_blobs b USING (blobid)
        WHERE NOT EXISTS (SELECT 1 FROM new_deflines t
                          WHERE t.blobid = r.blobid AND t.defline = r.line
                            AND t.name = r.name)""",
        rows_of(ctx, "refs"),
    )
    kept = conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE kept_refs AS
        FROM (SELECT DISTINCT versionid, identid FROM new_refs) SEMI JOIN (
            SELECT v.versionid, d.identid
            FROM defs_all d JOIN version_objects_stage v USING (blobid)
            WHERE v.versionid >= ? AND d.deftype <> 'compatible')
        USING (versionid, identid)""",
        [first_versionid],
    ).fetchone()[0]
    if kept:
        conn.execute("""
            INSERT INTO refs_stage
            SELECT identid, blobid, line, family
            FROM new_refs SEMI JOIN kept_refs USING (versionid, identid)""")


def new_bindings(ctx, first_versionid):
    """(blobid, hash) of the DT bindings, which may be old blobs: files get moved
    into the directory"""
    conn = ctx.conn
    conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE new_bindings AS
        SELECT blobid, min(versionid) AS versionid
        FROM version_objects_all
        WHERE starts_with(filepath, ?)
        GROUP BY blobid
        HAVING min(versionid) >= ?""",
        [bindings_dir, first_versionid],
    )
    return conn.execute("""
        SELECT blobid, blobhash FROM new_bindings JOIN blobs USING (blobid)
        ORDER BY blobid""").fetchall()


def load_bindings(ctx):
    """Skip strings that are not in a C or DTS file of the same version or
    before"""
    # Without MATERIALIZED, DuckDB can join new_bindings and defs_all by version
    # only, which takes minutes for Linux
    added = ctx.conn.execute(
        """
        CREATE OR REPLACE TEMP TABLE new_binding_docs AS
        WITH r AS MATERIALIZED (FROM read_parquet(?) JOIN new_bindings USING (blobid)),
        c AS MATERIALIZED (
            SELECT identid, i.name, min(coalesce(n.versionid, 0)) AS versionid
            FROM defs_all JOIN idents i USING (identid) LEFT JOIN new_blobs n USING (blobid)
            WHERE deftype = 'compatible'
            GROUP BY identid, i.name)
        SELECT c.identid, r.blobid, r.line, r.family::reffam
        FROM r JOIN c ON c.name = r.name AND c.versionid <= r.versionid""",
        rows_of(ctx, "bindings"),
    ).fetchone()[0]
    if added:
        ctx.conn.execute("INSERT INTO docs_stage FROM new_binding_docs")


def remove_rows(rows_dir):
    if os.path.isdir(rows_dir):
        shutil.rmtree(rows_dir)


def remove_new_file(data_dir):
    """Removes the new file of an interrupted run"""
    for name in os.listdir(data_dir):
        if name.startswith("data.duckdb.new"):  # with its .wal and .tmp
            path = os.path.join(data_dir, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)


def run(project_dir):
    """Index the new tags of a project, given its directory that has repo/ and
    data/, and is named after it.

    Workers are spawned: the __main__ of the caller has to be importable."""
    project_dir = os.path.abspath(project_dir)
    project = os.path.basename(project_dir)
    repo_dir = os.path.join(project_dir, "repo")
    data_dir = os.path.join(project_dir, "data")

    if not os.path.isdir(data_dir):
        raise UpdateError("%s: data directory %s does not exist" % (project, data_dir))
    if not os.path.isdir(repo_dir):
        raise UpdateError("%s: repository %s does not exist" % (project, repo_dir))

    if project not in projects.PROJECTS:
        raise UpdateError("unknown project, add it to elixir/projects.py")

    # They are still there if the previous run was killed
    remove_new_file(data_dir)
    rows_dir = os.path.join(data_dir, "rows")
    remove_rows(rows_dir)

    run_start = time.monotonic()
    pool = None
    conn = None
    try:
        # A process that has DuckDB threads cannot be forked
        pool = multiprocessing.get_context("spawn").Pool(num_threads)

        db_path = os.path.join(data_dir, "data.duckdb")
        new_path = db_path + ".new"
        # The references of a Linux tag need gigabytes. Leave RAM for the workers
        ram_gb = (os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) >> 30
        memory_limit = os.environ.get("ELIXIR_DDB_MEM", "%dGB" % max(1, ram_gb // 4))
        try:
            conn = data.connect_rw(db_path, threads=num_threads, memory_limit=memory_limit)
        except duckdb.IOException as e:
            # Most likely a web server that has the database open
            raise UpdateError("%s: cannot open the database for writing: %s" % (project, e)) from e

        versions, unknown_tags = projects.get_versions(
            project, [repo.decode(tag) for tag in repo.git_lines(repo_dir, "tag")]
        )
        for tag in unknown_tags:
            log("%s: skipping unknown tag %s, see elixir/projects.py" % (project, tag))

        trees = repo.tag_trees(repo_dir, [v.tag for v in versions])
        if projects.PROJECTS[project].accept_moving_git_tags:
            moved = find_moved_tags(conn, trees)
            if moved:
                removed = remove_versions(conn, moved[0][0])
                log(
                    "%s: tags moved: %s; indexing again the %d versions from %s"
                    % (project, " ".join(tag for _, tag in moved), removed, moved[0][1])
                )
                conn.close()
                conn = data.connect_rw(db_path, threads=num_threads, memory_limit=memory_limit)

        # Oldest first
        done = {row[0] for row in conn.execute("SELECT tag FROM versions").fetchall()}
        tags = [v.tag for v in reversed(versions) if v.tag not in done]
        log(
            "%s: %d new tags, %d already indexed (repo %s, data %s)"
            % (project, len(tags), len(done), repo_dir, data_dir)
        )

        ctx = Ctx(conn, pool, project, repo_dir, rows_dir, trees, read_next_ids(conn))
        new_blobs = index_tags(ctx, tags)
        remove_rows(rows_dir)  # leave the space to the sort

        # The sorted tables go to a new file, that replaces the old one once it
        # is checked. Until then, the next run can start from the old one.
        staged = data.has_staged_rows(conn)
        if staged:
            conn.close()  # all its data is in the file after that
            conn = None
            size = os.path.getsize(db_path)
            log("%s: sorting the tables into a new file" % project)
            start = time.monotonic()
            try:
                data.compact(db_path, new_path, num_threads, memory_limit)
            except duckdb.Error as e:
                remove_new_file(data_dir)  # the disk may be full
                raise UpdateError("%s: cannot sort the tables: %s" % (project, e)) from e
            conn = data.connect_rw(new_path, num_threads, memory_limit)
            log(
                "%s: sorted in %s, from %d to %d MiB"
                % (
                    project,
                    fmt_secs(time.monotonic() - start),
                    size >> 20,
                    os.path.getsize(new_path) >> 20,
                )
            )
        log("%s: checking the database" % project)
        start = time.monotonic()
        violations = data.check_invariants(conn)
        log("%s: checked in %s" % (project, fmt_secs(time.monotonic() - start)))
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
        if conn is not None:
            conn.close()
        remove_rows(rows_dir)

    for v in violations:
        log("%s: INVARIANT VIOLATION: %s" % (project, v))
    if violations:
        remove_new_file(data_dir)
        raise UpdateError("%s: %d invariant violations" % (project, len(violations)))

    if staged:
        os.replace(new_path, db_path)
    remove_new_file(data_dir)

    wall = time.monotonic() - run_start

    log(
        "%s: done, %d tags and %d blobs added in %s, database of %d MiB"
        % (project, len(tags), new_blobs, fmt_secs(wall), os.path.getsize(db_path) >> 20)
    )
