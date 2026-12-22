# A repository made from t/tree, and its index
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

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

# Indexing starts one process per CPU, which costs more than indexing t/tree
if hasattr(os, "sched_setaffinity"):
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:4])

PROJECT = "testproj"
TAG = "v5.4"
TREE = Path(__file__).resolve().parent / "tree"


class TestEnv:
    """<root>/testproj/{repo,data}"""

    def __init__(self, root):
        self.root = str(root)
        self.project_dir = str(root / PROJECT)
        self.repo_dir = str(root / PROJECT / "repo")
        self.data_dir = str(root / PROJECT / "data")


def build_repo(env: TestEnv):
    repo_dir = Path(env.repo_dir)
    repo_dir.mkdir(parents=True, exist_ok=True)

    git = [
        "git",
        "-C",
        str(repo_dir),
        "-c",
        "init.defaultBranch=main",
        "-c",
        "user.name=test@example.com",
        "-c",
        "user.email=test",
    ]

    def run(*args):
        subprocess.run(git + list(args), check=True)

    run("init", ".")
    shutil.copytree(TREE, repo_dir, dirs_exist_ok=True)
    run("add", ".")
    run("commit", "-m", "Initial commit")
    run("tag", TAG)


def build_db(env: TestEnv):
    data_dir = Path(env.data_dir)
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True)

    result = subprocess.run(
        [sys.executable, "-m", "elixir", "-C", env.root, "update", PROJECT],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    assert result.returncode == 0, result.stdout
    assert any(data_dir.iterdir()), "update left the data directory empty"


@pytest.fixture(scope="session")
def build_env():
    """For tests that change the database"""

    def _build(base_dir: Path) -> TestEnv:
        env = TestEnv(base_dir)
        build_repo(env)
        build_db(env)
        return env

    return _build


@pytest.fixture(scope="session")
def testenv(tmp_path_factory):
    env = TestEnv(tmp_path_factory.mktemp("elixir"))
    build_repo(env)
    build_db(env)
    return env


@pytest.fixture(scope="session")
def query(testenv):
    from elixir.query import Query

    q = Query(testenv.project_dir)
    yield q
    q.close()


@pytest.fixture(scope="session")
def client(testenv):
    from falcon import testing

    from elixir.web import get_application

    return testing.TestClient(get_application(testenv.root))


@pytest.fixture(scope="session")
def history_dir(tmp_path_factory):
    """The project of history.py, indexed in one run"""
    import history

    from elixir import update

    project_dir = tmp_path_factory.mktemp("history") / history.PROJECT
    list(history.build(project_dir))
    update.run(project_dir)
    return project_dir
