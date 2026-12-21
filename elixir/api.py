#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2019--2020 Carmeli Tamir and contributors.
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

import falcon

from .families import valid_family
from .web_utils import validate_version


# The line is a number for definitions, except those of compatible strings, and
# a string such as "62,73" for everything else
def symbol_to_json(symbol, single_line=False):
    line = symbol.lines[0] if single_line else ",".join(map(str, symbol.lines))
    return {"path": symbol.path, "line": line, "type": symbol.type}


class ApiIdentGetterResource:
    def on_get(self, req, resp, project, ident):
        version = validate_version(req.get_param("version"))
        if version is None:
            raise falcon.HTTPInvalidParam("", "version")

        family = req.get_param("family")
        if not valid_family(family):
            family = "C"

        query = req.context.queries.get(project)
        if not query:
            resp.status = falcon.HTTP_NOT_FOUND
            return

        version = query.get_version_name(version)
        if version is None:
            raise falcon.HTTPNotFound(title="Unknown version")

        definitions = query.get_definitions(version, ident, family)
        references = query.get_references(version, ident, family)
        documentation = query.get_documentation(version, ident, family)

        resp.status = falcon.HTTP_200
        resp.content_type = falcon.MEDIA_JSON
        resp.media = {
            "definitions": [symbol_to_json(sym, family != "B") for sym in definitions],
            "references": [symbol_to_json(sym) for sym in references],
            "documentations": [symbol_to_json(sym) for sym in documentation],
        }
