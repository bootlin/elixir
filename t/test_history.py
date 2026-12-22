# Index the project of history.py in several ways
#
# This file is part of Elixir, a source code cross-referencer.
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

import dataclasses
import multiprocessing
import os
import signal
from pathlib import Path

import duckdb
import history
import pytest

from elixir import data, projects, update

GOLDEN = Path(__file__).resolve().parent / "goldens" / "history.txt"


@pytest.fixture
def project_dir(tmp_path):
    return tmp_path / history.PROJECT


def test_one_run_per_tag(history_dir, project_dir, capsys):
    for _ in history.build(project_dir):
        update.run(project_dir)
    update.run(project_dir)
    assert "linux: 0 new tags" in capsys.readouterr().out
    assert history.dump(project_dir) == history.dump(history_dir)


def tables(project_dir):
    with data.connect_ro(project_dir / "data" / "data.duckdb") as conn:
        names = ("blobs", "versions", "idents", "version_objects", "defs", "refs", "docs")
        return {name: conn.table(name).fetchall() for name in names}


@pytest.mark.parametrize("batch_tags, chunk_size", [(1, 256), (2, 1), (3, 5), (500, 1)])
def test_batch_sizes(history_dir, project_dir, monkeypatch, batch_tags, chunk_size):
    """All tables are the same, even ids"""
    monkeypatch.setattr(update, "batch_tags", batch_tags)
    monkeypatch.setattr(update, "chunk_size", chunk_size)
    list(history.build(project_dir))
    update.run(project_dir)
    assert tables(project_dir) == tables(history_dir)


class NoEmptyInserts:
    def __init__(self, conn):
        self.conn = conn

    def __getattr__(self, name):
        return getattr(self.conn, name)

    def execute(self, query, *args):
        result = self.conn.execute(query, *args)
        if "INSERT INTO" in query:
            assert result.fetchone()[0], query
        return result


def test_no_empty_inserts(history_dir, project_dir, monkeypatch):
    """They can make DuckDB hide rows, see update.py"""
    index_batch = update.index_batch
    monkeypatch.setattr(
        update,
        "index_batch",
        lambda ctx, tags: index_batch(ctx._replace(conn=NoEmptyInserts(ctx.conn)), tags),
    )
    monkeypatch.setattr(update, "batch_tags", 1)
    list(history.build(project_dir))
    update.run(project_dir)
    assert tables(project_dir) == tables(history_dir)


def test_recorded_index(history_dir, tmp_path):
    result = tmp_path / "history.txt"
    result.write_text(history.dump(history_dir))
    assert result.read_text().splitlines() == GOLDEN.read_text().splitlines(), (
        f"if this change is wanted: cp {result} {GOLDEN}"
    )


def kill(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGKILL)


class KilledWhileSorting:
    """The connection to the new file, when only the names are in it"""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.conn.close()

    def execute(self, query, *args):
        if "INSERT INTO blobs" in query:
            kill()
        return self.conn.execute(query, *args)


def run_and_die(project_dir, point):
    index_batch, connect_rw, replace = update.index_batch, data.connect_rw, os.replace

    def killed_in_batch(ctx, tags):
        if point == f"before {tags[0]}":
            kill()
        blobs = index_batch(ctx, tags)
        if point == f"before the commit of {tags[0]}":
            kill()
        return blobs

    def killed_in_sort(path, *args, **kwargs):
        conn = connect_rw(path, *args, **kwargs)
        return KilledWhileSorting(conn) if str(path).endswith(".new") else conn

    def killed_after_replace(*args):
        replace(*args)
        kill()

    update.batch_tags = 2
    if "v6" in point:
        update.index_batch = killed_in_batch
    elif point == "while sorting":
        data.connect_rw = killed_in_sort
    elif point == "before the check":
        data.check_invariants = kill
    elif point == "before the replacement":
        os.replace = kill
    elif point == "after the replacement":
        os.replace = killed_after_replace
    update.run(project_dir)


@pytest.mark.parametrize(
    "point, tags",
    [
        ("before v6.0", 0),
        ("before the commit of v6.0", 0),
        ("before the commit of v6.2", 2),
        ("before v6.4-rc1", 4),
        ("while sorting", 5),
        ("before the check", 5),
        ("before the replacement", 5),
        ("after the replacement", 5),
    ],
)
def test_killed_run(history_dir, project_dir, point, tags):
    list(history.build(project_dir))
    process = multiprocessing.get_context("spawn").Process(
        target=run_and_die, args=(project_dir, point)
    )
    process.start()
    process.join()
    assert process.exitcode == -signal.SIGKILL

    # Only complete batches are there, and the next run does the others
    with data.connect_ro(project_dir / "data" / "data.duckdb") as conn:
        assert conn.execute("SELECT count(*) FROM versions").fetchone() == (tags,)
    update.run(project_dir)
    assert history.dump(project_dir) == history.dump(history_dir)
    assert os.listdir(project_dir / "data") == ["data.duckdb"]


@pytest.fixture
def moving_tags(monkeypatch):
    project = projects.PROJECTS[history.PROJECT]
    project = dataclasses.replace(project, accept_moving_git_tags=True)
    monkeypatch.setitem(projects.PROJECTS, history.PROJECT, project)


@pytest.mark.parametrize("target", ["v6.0", "v6.4-rc1"])
@pytest.mark.parametrize("tag", history.TAGS)
def test_moved_tag(history_dir, project_dir, moving_tags, capsys, tag, target):
    """All tables are as if the tag had always been there, even ids"""
    list(history.build(project_dir))
    repo_dir = project_dir / "repo"
    commit = history.git(repo_dir, "rev-parse", tag).decode().strip()
    history.git(repo_dir, "tag", "-f", tag, target)
    update.run(project_dir)
    assert (tables(project_dir) == tables(history_dir)) == (tag == target)

    capsys.readouterr()
    history.git(repo_dir, "tag", "-f", tag, commit)
    update.run(project_dir)
    assert tables(project_dir) == tables(history_dir)
    assert ("tags moved: %s;" % tag in capsys.readouterr().out) == (tag != target)


def test_moved_tag_same_files(project_dir, moving_tags, capsys):
    """Nothing to index, and the database is not modified"""
    list(history.build(project_dir))
    update.run(project_dir)
    db = project_dir / "data" / "data.duckdb"
    before = db.stat()
    capsys.readouterr()

    repo_dir = project_dir / "repo"
    history.git(repo_dir, "commit", "-q", "--allow-empty", "-m", "same files")
    history.git(repo_dir, "tag", "-f", "-a", "-m", "signed", "v6.4-rc1")
    update.run(project_dir)
    assert "linux: 0 new tags, 5 already indexed" in capsys.readouterr().out
    assert (db.stat().st_mtime_ns, db.stat().st_size) == (before.st_mtime_ns, before.st_size)


def test_database_without_trees(history_dir, project_dir, monkeypatch, capsys):
    """Made before versions had them: they count as moved"""
    list(history.build(project_dir))
    update.run(project_dir)
    db = project_dir / "data" / "data.duckdb"
    with duckdb.connect(db) as conn:
        conn.execute("ALTER TABLE versions DROP COLUMN tree")
    capsys.readouterr()

    update.run(project_dir)
    assert "linux: 0 new tags, 5 already indexed" in capsys.readouterr().out

    project = projects.PROJECTS[history.PROJECT]
    project = dataclasses.replace(project, accept_moving_git_tags=True)
    monkeypatch.setitem(projects.PROJECTS, history.PROJECT, project)
    update.run(project_dir)
    assert "linux: 5 new tags, 0 already indexed" in capsys.readouterr().out
    assert tables(project_dir) == tables(history_dir)
