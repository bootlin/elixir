import os
import re
from typing import NamedTuple
from urllib import parse

import falcon
import jinja2

from . import repo
from .query import Query

CURRENT_DIR = os.path.abspath(os.path.dirname(os.path.abspath(__file__)) + "/../")

ELIXIR_REPO_LINK = "https://github.com/bootlin/elixir/"


def get_elixir_version_string():
    version = os.environ.get("ELIXIR_VERSION")
    if version is not None and len(version) != 0:
        return version

    # The Docker image has no .git
    if not os.path.exists(os.path.join(CURRENT_DIR, ".git")):
        return ""

    return repo.try_git(CURRENT_DIR, "rev-parse", "--short", "HEAD").decode().strip()


def get_elixir_repo_url(version):
    if re.match("^[0-9a-f]{5,12}$", version) or version.startswith("v"):
        return ELIXIR_REPO_LINK + f"tree/{version}"
    else:
        return ELIXIR_REPO_LINK


# Elixir config, currently contains only path to directory with projects
class Config(NamedTuple):
    version_string: str
    repo_url: str


# Basic information about handled request - current Elixir configuration and configured Jinja environment
class RequestContext(NamedTuple):
    config: Config
    queries: dict[str, Query]
    jinja_env: jinja2.Environment


def validate_project(project: str) -> str | None:
    if project is not None and re.match(r"^[a-zA-Z0-9_.,:/-]+$", project):
        return project.strip()


# Validates and unquotes project parameter
class ProjectConverter(falcon.routing.BaseConverter):
    def convert(self, value: str) -> str:
        value = parse.unquote(value)
        project = validate_project(value)
        if project is None:
            raise falcon.HTTPBadRequest("Error", "Invalid project name")
        return project


def validate_version(version) -> str | None:
    if version is not None and re.match(r"^[a-zA-Z0-9_.,:/+-]+$", version):
        return version.strip()


def validate_ident(ident: str) -> str | None:
    if ident is not None and re.match(r"^[A-Za-z0-9_,.+?#-]+$", ident):
        return ident.strip()


# Validates and unquotes identifier parameter
class IdentConverter(falcon.routing.BaseConverter):
    def convert(self, value: str) -> str | None:
        value = parse.unquote(value)
        return validate_ident(value)
