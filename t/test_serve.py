# `elixir serve`, in a real server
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

import subprocess
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_serve(history_dir):
    server = subprocess.Popen(
        [sys.executable, "-m", "elixir", "-C", str(history_dir.parent), "serve", "--port", "0"],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        url = server.stdout.readline().split()[1]
        for path in ("", "/d%C3%A9j%C3%A0.c", "/odd/%2541%20%3Ci%3E%26%22%3F%23.c"):
            with urllib.request.urlopen(f"{url}/linux/v6.0/source{path}") as response:
                assert response.status == 200
    finally:
        server.kill()
        server.wait()
