import os

from elixir.web import get_application

application = get_application(os.environ["LXR_PROJ_DIR"])
