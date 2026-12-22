#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Mikaël Bouillot <mikael.bouillot@bootlin.com>
#                           Maxime Chretien <maxime.chretien@bootlin.com>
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

import os
import re
import subprocess
import sys
import time
import traceback

from elixir import repo, update
from elixir.projects import PROJECTS

DEFAULT_REMOTES = {name: project.remotes for name, project in PROJECTS.items() if project.remotes}

_remote_re = re.compile(r"remote(\d+)$")


def project_init(project_dir):
    """Create the directories and the repository, if needed"""
    os.makedirs(os.path.join(project_dir, "data"), exist_ok=True)
    repo_dir = os.path.join(project_dir, "repo")
    if repo.try_git(repo_dir, "rev-parse", "--git-dir"):
        return
    os.makedirs(repo_dir, exist_ok=True)
    repo.git(repo_dir, "-c", "init.defaultBranch=main", "init", "--bare")


def project_add_remote(project_dir, url):
    """Add a remote, named remote<N>, unless there is one with this URL"""
    repo_dir = os.path.join(project_dir, "repo")
    highest = -1
    for remote in repo.git(repo_dir, "remote").decode().split():
        urls = repo.try_git(repo_dir, "remote", "get-url", remote).decode().split()
        if url in urls:
            return
        m = _remote_re.match(remote)
        if m:
            highest = max(highest, int(m.group(1)))
    repo.git(repo_dir, "remote", "add", "remote%d" % (highest + 1), url)


def project_fetch(project_dir):
    """Fetch all remotes, then gc: an aggressive one with ELIXIR_GC set, or if
    the previous one failed"""
    repo_dir = os.path.join(project_dir, "repo")
    project = PROJECTS.get(os.path.basename(project_dir))
    force = ["--force"] if project and project.accept_moving_git_tags else []
    repo.git(repo_dir, "fetch", "--all", "--tags", "-j4", *force)
    if os.path.exists(os.path.join(repo_dir, "gc.log")) or os.environ.get("ELIXIR_GC"):
        repo.git(repo_dir, "gc", "--aggressive")
    else:
        repo.git(repo_dir, "gc", "--auto")


def project_index(project_dir):
    """Fetch and index a project, twice if it is new: the first time takes so
    long that there may be new tags"""
    name = os.path.basename(project_dir)
    # Stays there after a failure, even if the process is killed: utils/lxr then
    # goes back to the previous data
    marker = os.path.join(project_dir, "incomplete")
    os.makedirs(project_dir, exist_ok=True)
    open(marker, "w").close()

    project_init(project_dir)
    for url in DEFAULT_REMOTES.get(name, ()):
        project_add_remote(project_dir, url)

    data_dir = os.path.join(project_dir, "data")
    from_scratch = not any(files for _, _, files in os.walk(data_dir))
    for _ in range(2 if from_scratch else 1):
        update.log("%s: fetching" % name)
        start = time.monotonic()
        project_fetch(project_dir)
        update.log("%s: fetched in %s" % (name, update.fmt_secs(time.monotonic() - start)))
        update.run(project_dir)
    os.remove(marker)


def run(root, names):
    """Index the given projects, or all known and existing ones if names is None.
    Returns those that failed."""
    if names is None:
        names = sorted(set(DEFAULT_REMOTES) | {e.name for e in os.scandir(root) if e.is_dir()})
    failed = []
    for name in names:
        try:
            project_index(os.path.join(root, name))
        except (update.UpdateError, subprocess.CalledProcessError) as e:
            print("elixir: index %s: %s" % (name, e), file=sys.stderr, flush=True)
            failed.append(name)
        except Exception:  # a bug, which may not concern the other projects
            print("elixir: index %s:" % name, file=sys.stderr)
            traceback.print_exc()
            failed.append(name)
    update.log(
        "%d projects indexed, %d failed%s"
        % (len(names) - len(failed), len(failed), ": " + " ".join(failed) if failed else "")
    )
    return failed
