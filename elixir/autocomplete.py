#  This file is part of Elixir, a source code cross-referencer.
#
#  Copyright (C) 2017--2020 Maxime Chretien <maxime.chretien@bootlin.com>
#                           and contributors.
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

from urllib import parse

import falcon
from bsddb3.db import DB_SET_RANGE

from .families import valid_family
from .lib import auto_bytes
from .query import get_query
from .web_utils import validate_ident, validate_project


class AutocompleteResource:
    def on_get(self, req, resp):
        ident_prefix = req.get_param("q")
        family = req.get_param("f")
        project = req.get_param("p")

        ident_prefix = validate_ident(ident_prefix)
        if ident_prefix is None:
            raise falcon.HTTPInvalidParam("", "ident")

        project = validate_project(project)
        if project is None:
            raise falcon.HTTPInvalidParam("", "project")

        if not valid_family(family):
            family = "C"

        query = get_query(req.context.config.project_dir, project)
        if not query:
            resp.status = falcon.HTTP_NOT_FOUND
            return

        if family == "B":
            # DTS identifiers are stored quoted
            process = lambda x: parse.unquote(x)
            db = query.db.comps
        else:
            process = lambda x: x
            db = query.db.defs

        response = []

        i = 0
        cur = db.db.cursor()
        query_bytes = auto_bytes(parse.quote(ident_prefix))
        # Find "the smallest key greater than or equal to the specified key"
        # https://docs.oracle.com/cd/E17276_01/html/api_reference/C/dbcget.html
        # In practice this should mean "the key that starts with provided prefix"
        # See docs about the default comparison function for B-Tree databases:
        # https://docs.oracle.com/cd/E17276_01/html/api_reference/C/dbset_bt_compare.html
        result = cur.get(query_bytes, DB_SET_RANGE)
        while result is not None and i < 10:
            key, _ = result
            if key.startswith(query_bytes):
                # If found key starts with the prefix, add to response
                # and move to the next key
                i += 1
                response.append(process(key.decode("utf-8")))
                result = cur.next()
            else:
                # If found key does not start with the prefix, stop
                break

        resp.status = falcon.HTTP_200
        resp.content_type = falcon.MEDIA_JSON
        resp.media = response

        query.close()
