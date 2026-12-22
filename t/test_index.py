#  Tests for elixir/index.py, with local repositories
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
# SPDX-License-Identifier: AGPL-3.0-or-later

import dataclasses
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from elixir import cli, data, index, projects, update


def build_source_repo(path):
    """A repository with one commit and one tag"""
    path.mkdir(parents=True)
    git = [
        "git",
        "-C",
        str(path),
        "-c",
        "init.defaultBranch=main",
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
    ]

    def run(*args):
        subprocess.run(git + list(args), check=True)

    run("init", ".")
    (path / "foo.c").write_text("int foo(void) { return 0; }\n")
    run("add", ".")
    run("commit", "-m", "Initial commit")
    run("tag", "v1.0")
    return str(path)


def remotes(project_dir):
    out = subprocess.run(
        ["git", "-C", str(project_dir / "repo"), "remote"],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.split()


def is_bare(project_dir):
    out = subprocess.run(
        ["git", "-C", str(project_dir / "repo"), "rev-parse", "--is-bare-repository"],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip() == "true"


def test_project_init(tmp_path):
    proj = tmp_path / "proj"
    index.project_init(proj)

    assert (proj / "data").is_dir()
    assert is_bare(proj)
    head = (proj / "repo" / "HEAD").read_text().strip()
    assert head == "ref: refs/heads/main"

    # Nothing changes the second time
    (proj / "data" / "marker").touch()
    index.project_init(proj)
    assert is_bare(proj)
    assert (proj / "repo" / "HEAD").read_text().strip() == head
    assert (proj / "data" / "marker").exists()


def test_add_remote_idempotent_and_numbered(tmp_path):
    src1 = build_source_repo(tmp_path / "src1")
    src2 = build_source_repo(tmp_path / "src2")

    proj = tmp_path / "proj"
    index.project_init(proj)

    index.project_add_remote(proj, src1)
    assert remotes(proj) == ["remote0"]

    index.project_add_remote(proj, src1)
    assert remotes(proj) == ["remote0"]

    index.project_add_remote(proj, src2)
    assert remotes(proj) == ["remote0", "remote1"]


def test_index_pipeline(tmp_path, monkeypatch, capsys):
    src = build_source_repo(tmp_path / "src")
    root = tmp_path / "root"
    proj = root / "testproj"
    index.project_init(proj)
    index.project_add_remote(proj, src)

    monkeypatch.setattr(update, "num_threads", 2)

    monkeypatch.chdir(root)
    cli.main(["index", "testproj"])  # no SystemExit on success

    out = capsys.readouterr().out
    assert out.count("testproj: fetching") == 2
    assert (
        len(
            re.findall(
                r"^\[\d\d:\d\d:\d\d\] testproj: done, \d+ tags and \d+ blobs added in \S+, database of \d+ MiB$",
                out,
                re.M,
            )
        )
        == 2
    )

    conn = data.connect_ro(proj / "data" / "data.duckdb")
    try:
        tags = [row[0] for row in conn.execute("SELECT tag FROM versions").fetchall()]
    finally:
        conn.close()
    assert tags == ["v1.0"]


def test_moved_tag(tmp_path, monkeypatch, capsys):
    src = build_source_repo(tmp_path / "src")
    root = tmp_path / "root"
    proj = root / "testproj"
    index.project_init(proj)
    index.project_add_remote(proj, src)
    monkeypatch.setattr(update, "num_threads", 2)
    assert index.run(root, ["testproj"]) == []

    (Path(src) / "bar.c").write_text("int bar;\n")
    git = ["git", "-C", src, "-c", "user.name=t", "-c", "user.email=t"]
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "bar"], check=True)
    subprocess.run([*git, "tag", "-f", "v1.0"], check=True)
    assert index.run(root, ["testproj"]) == ["testproj"]

    project = dataclasses.replace(projects.PROJECTS["testproj"], accept_moving_git_tags=True)
    monkeypatch.setitem(projects.PROJECTS, "testproj", project)
    capsys.readouterr()
    assert index.run(root, ["testproj"]) == []
    assert "testproj: tags moved: v1.0;" in capsys.readouterr().out
    with data.connect_ro(proj / "data" / "data.duckdb") as conn:
        files = conn.execute("SELECT filepath FROM version_objects ORDER BY ALL").fetchall()
    assert files == [("bar.c",), ("foo.c",)]


def test_index_all_and_names_exclusive(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        cli.main(["index"])  # neither names nor --all
    with pytest.raises(SystemExit):
        cli.main(["index", "--all", "foo"])  # both


def test_remote_add_cli(tmp_path, monkeypatch):
    src = build_source_repo(tmp_path / "src")
    monkeypatch.chdir(tmp_path)

    cli.main(["remote", "add", "testproj", src])

    assert remotes(tmp_path / "testproj") == ["remote0"]
    assert (tmp_path / "testproj" / "data").is_dir()  # init ran too


def test_index_continues_past_failed_projects(tmp_path, capsys):
    # The second project is fetched after the first one failed
    root = tmp_path / "root"
    for name in ("bad1", "bad2"):
        proj = root / name
        index.project_init(proj)
        index.project_add_remote(proj, str(tmp_path / "no-such-repo"))

    failed = index.run(root, ["bad1", "bad2"])
    assert failed == ["bad1", "bad2"]
    assert capsys.readouterr().err.count("elixir: index") == 2


def test_index_continues_past_crash(tmp_path, monkeypatch, capsys):
    def crash_once(project_dir):
        if project_dir.endswith("custom1"):
            raise ZeroDivisionError

    monkeypatch.setattr(index, "project_fetch", lambda project_dir: None)
    monkeypatch.setattr(update, "run", crash_once)
    assert index.run(tmp_path, ["custom1", "custom2"]) == ["custom1"]
    assert "ZeroDivisionError" in capsys.readouterr().err
    assert (tmp_path / "custom1" / "incomplete").exists()
    assert not (tmp_path / "custom2" / "incomplete").exists()

    monkeypatch.setattr(update, "run", lambda project_dir: None)
    assert index.run(tmp_path, ["custom1"]) == []
    assert not (tmp_path / "custom1" / "incomplete").exists()


def test_index_continues_past_locked_database(tmp_path, monkeypatch, capfd):
    # A database that a web server has open fails, and the next one is indexed
    src = build_source_repo(tmp_path / "src")
    root = tmp_path / "root"
    proj = root / "testproj"
    index.project_init(proj)
    index.project_add_remote(proj, src)
    db = proj / "data" / "data.duckdb"
    data.connect_rw(db).close()
    monkeypatch.setattr(update, "num_threads", 2)

    code = (
        "import sys; from elixir import data; c = data.connect_ro(sys.argv[1]);"
        " print('open', flush=True); sys.stdin.read()"
    )
    reader = subprocess.Popen(
        [sys.executable, "-c", code, str(db)],
        cwd=Path(__file__).parents[1],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert reader.stdout.readline() == "open\n"
        assert index.run(root, ["testproj", "missing"]) == ["testproj", "missing"]
    finally:
        reader.communicate()
    err = capfd.readouterr().err
    assert "elixir: index testproj: testproj: cannot open the database for writing" in err
    assert "elixir: index missing" in err

    assert index.run(root, ["testproj"]) == []


def test_default_remotes_table():
    assert "testproj" not in index.DEFAULT_REMOTES
    assert all(urls for urls in index.DEFAULT_REMOTES.values())
    assert len(index.DEFAULT_REMOTES["dpdk"]) == 2
    assert len(index.DEFAULT_REMOTES["linux"]) == 3
    # Their tags could differ, and move at each run
    for project in projects.PROJECTS.values():
        assert not project.accept_moving_git_tags or len(project.remotes) == 1


def remote_urls(project_dir):
    """The project's remotes as a {name: url} dict"""
    out = subprocess.run(
        ["git", "-C", str(project_dir / "repo"), "remote", "-v"],
        check=True,
        capture_output=True,
        text=True,
    )
    urls = {}
    for line in out.stdout.splitlines():
        name, url, kind = line.split()
        if kind == "(fetch)":
            urls[name] = url
    return urls


def test_index_all_bootstraps_and_indexes_custom_projects(tmp_path, monkeypatch, capsys):
    # --all also indexes the projects that are not known
    (tmp_path / "custom").mkdir()
    monkeypatch.setattr(index, "project_fetch", lambda project_dir: None)
    monkeypatch.setattr(update, "run", lambda project_dir: None)

    assert index.run(tmp_path, None) == []

    assert {e.name for e in os.scandir(tmp_path)} == set(index.DEFAULT_REMOTES) | {"custom"}
    out = capsys.readouterr().out
    for name in set(index.DEFAULT_REMOTES) | {"custom"}:
        assert ("%s: fetched in" % name) in out
    for name, urls in index.DEFAULT_REMOTES.items():
        proj = tmp_path / name
        assert (proj / "data").is_dir()
        assert is_bare(proj)
        assert remote_urls(proj) == {"remote%d" % i: u for i, u in enumerate(urls)}

    # The remotes are only added once
    assert index.run(tmp_path, None) == []
    for name, urls in index.DEFAULT_REMOTES.items():
        assert remote_urls(tmp_path / name) == {"remote%d" % i: u for i, u in enumerate(urls)}
