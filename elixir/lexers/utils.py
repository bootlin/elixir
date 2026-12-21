import enum
import re
from collections import namedtuple


# Supported token types
class TokenType(enum.Enum):
    WHITESPACE = ("whitespace",)
    COMMENT = "comment"
    STRING = "string"
    NUMBER = "number"
    IDENTIFIER = "identifier"
    # may require extra parsing or context information
    SPECIAL = "special"
    PUNCTUATION = "punctuation"
    # lexing failure - should be logged, at least until update jobs are preemptible
    ERROR = "error"


Token = namedtuple("Token", "token_type, token, span, line")


def match_regex(regex):
    rule = re.compile(regex, flags=re.MULTILINE)
    return lambda code, pos, _: rule.match(code, pos)


def match_token(ctx, pattern, token_type):
    match = re.compile(pattern).match(ctx.code, ctx.pos)
    if match is None:
        return None, ctx
    else:
        span = match.span()
        result = Token(token_type, ctx.code[span[0] : span[1]], span, ctx.line)
        ctx.pos = span[1]
        ctx.line += result.token.count("\n")
        return result, ctx


def split_by_groups(*token_types):
    def split(ctx, match):
        pos = ctx.pos
        line = ctx.line
        for gi in range(len(match.groups())):
            token = match.group(gi + 1)
            if len(token) != 0:
                action = token_types[gi]
                yield Token(action, token, (pos, pos + len(token)), line)
                line += token.count("\n")
                pos += len(token)

    return split


def token_from_match(ctx, match, token_type):
    span = match.span()
    result = Token(token_type, ctx.code[span[0] : span[1]], span, ctx.line)
    ctx.pos = span[1]
    ctx.line = ctx.line + result.token.count("\n")
    return result, ctx


def token_from_string(ctx, match, token_type):
    span = (ctx.pos, ctx.pos + len(match))
    result = Token(token_type, ctx.code[span[0] : span[1]], span, ctx.line)
    ctx.pos = span[1]
    ctx.line = ctx.line + result.token.count("\n")
    return result, ctx


# Matches a token only if it's the first token in line (skipping whitespace)
class FirstInLine:
    whitespace = re.compile(r"\s*")

    def __init__(self, regex):
        self.rule = re.compile(regex, flags=re.MULTILINE)

    def match(self, code: str, pos: int, line: int) -> None | re.Match:
        # Keep this stateless, lexer rules are shared between threads
        newline_pos = code.rfind("\n", 0, pos)
        if self.whitespace.fullmatch(code, newline_pos + 1, pos):
            return self.rule.match(code, pos)


class LexerContext:
    def __init__(self, code, pos, line):
        self.code = code
        self.pos = pos
        self.line = line


# Has no state: a lexer can be used for many files, by many threads
class Lexer:
    rules: list = []

    def __init__(self):
        self._compiled = []
        for rule, action in self.rules:
            # string rules are actually match regex rules
            if type(rule) is str:
                self._compiled.append((match_regex(rule), action))
            # rules can also be callables
            elif callable(rule):
                self._compiled.append((rule, action))
            # rules can also be matchers - matchers get more information during parsing
            elif isinstance(rule, FirstInLine):
                self._compiled.append((rule.match, action))

    # Yields the tokens of code
    def lex(self, code):
        if len(code) == 0:
            return

        # to avoid dealing with files without trailing newlines
        if code[-1] != "\n":
            code += "\n"

        pos = 0
        line = 1
        while pos < len(code):
            rule_matched = False
            for rule, action in self._compiled:
                match = rule(code, pos, line)

                if match is not None:
                    span = match.span()
                    # if match is empty - continue
                    if span[0] == span[1]:
                        continue

                    rule_matched = True

                    if isinstance(action, TokenType):
                        token_obj = Token(action, code[span[0] : span[1]], span, line)
                        yield token_obj
                        line += code.count("\n", span[0], span[1])
                        pos = span[1]
                        break
                    elif callable(action):
                        last_token = None
                        for token in action(LexerContext(code, pos, line), match):
                            last_token = token
                            yield token

                        if last_token is not None:
                            pos = last_token.span[1]
                            line = last_token.line + last_token.token.count("\n")

                        break
                    else:
                        raise Exception(f"invalid action {action}")

            # if no rules match, an error token with a single character is produced.
            # this isn't always a big problem, hence it's the decision of the caller
            # to decide whether to quit or continue
            if not rule_matched:
                token = Token(TokenType.ERROR, code[pos], (pos, pos + 1), line)
                yield token
                if code[pos] == "\n":
                    line += 1
                pos += 1


# Combines regexes passed as arguments with pipe operator
def regex_or(*regexes):
    result = "("
    for r in regexes:
        result += f"({r})|"
    return result[:-1] + ")"


# Concatenates regexes, putting each in a separate group
def regex_concat(*regexes):
    result = ""
    for r in regexes:
        result += f"({r})"
    return result
