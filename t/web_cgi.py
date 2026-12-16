#!/usr/bin/env python3

# Run the Elixir web application as a CGI script, for the test suite.
#
# This file is part of Elixir, a source code cross-referencer.
#
# Elixir is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

import os
import sys
from urllib.parse import unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wsgiref.handlers import CGIHandler

from elixir.web import application

# Falcon needs the standard CGI variables
parts = urlsplit(os.environ.get("REQUEST_URI", "/"))

os.environ["REQUEST_METHOD"] = "GET"
os.environ["PATH_INFO"] = unquote(parts.path)
os.environ["QUERY_STRING"] = parts.query

CGIHandler().run(application)
