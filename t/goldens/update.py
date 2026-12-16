#!/usr/bin/env python3
"""Update the goldens that t/test_projects.py checks.

Usage: t/goldens/update.py [--fetch] [project...]

Writes the versions of the tags in git-tags.in to versions.out. --fetch
updates git-tags.in from the remotes first.
"""

import argparse
import subprocess
import sys
from pathlib import Path

GOLDEN_DIR = Path(__file__).resolve().parent
ROOT = GOLDEN_DIR.parents[1]
sys.path.insert(0, str(ROOT))

from elixir.projects import PROJECTS, get_versions  # noqa: E402


def fetch_tags(urls):
    """The tags of all the remotes, in `git tag` order"""
    tags = set()
    for url in urls:
        out = subprocess.run(
            ["git", "ls-remote", "--tags", "--refs", url],
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
        tags.update(line.split(b"refs/tags/", 1)[1] for line in out.splitlines())
    return sorted(tags)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("projects", nargs="*", metavar="project")
    args = parser.parse_args()

    # Without remotes, there is nothing to record
    known = sorted(name for name, config in PROJECTS.items() if config.remotes)
    for project in args.projects or known:
        directory = GOLDEN_DIR / project
        tags_path = directory / "git-tags.in"
        if args.fetch:
            print("fetching", project, flush=True)
            tags = fetch_tags(PROJECTS[project].remotes)
            directory.mkdir(exist_ok=True)
            tags_path.write_bytes(b"".join(tag + b"\n" for tag in tags))

        versions, unknown = get_versions(project, tags_path.read_text().splitlines())
        (directory / "versions.out").write_text(
            "".join(f"{v.name} {v.tag}{' rc' if v.is_rc else ''}\n" for v in versions)
        )
        for tag in unknown:
            print(f"{project}: unknown tag {tag}", file=sys.stderr)


if __name__ == "__main__":
    main()
