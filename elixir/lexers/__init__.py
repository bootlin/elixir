import functools
import re

from ..families import get_file_family
from ..projects import PROJECTS
from .lexers import CLexer, DTSLexer, GasLexer, KconfigLexer, MakefileLexer

LEXERS = {"C": CLexer(), "D": DTSLexer(), "K": KconfigLexer(), "M": MakefileLexer()}

_gas_lexer = functools.cache(GasLexer)


def get_lexer(path, project):
    """None if files like this are not parsed"""
    if path.lower().endswith(".s"):
        match = re.match(r"/?arch/([^/]+)/", path.lower())
        arch = PROJECTS[project].gas_archs.get(match.group(1)) if match else None
        return _gas_lexer(arch or "generic")
    return LEXERS.get(get_file_family(path))
