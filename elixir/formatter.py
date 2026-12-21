import html

from pygments.formatters import HtmlFormatter


# HtmlFormatter that also adds links
# links: list of filters.Link, sorted and without overlaps. Positions are those in
# the text of the tokens: the code must not be changed by the preprocessing of the lexer.
class LinkFormatter(HtmlFormatter):
    def __init__(self, links, **options):
        super().__init__(**options)
        self.links = links

    # Yields (token type, text, link or None). The text of a link is never split, it has
    # the type of its first token.
    def _split_links(self, tokensource):
        links = iter(self.links)
        link = next(links, None)
        link_type, link_text = None, ""
        token_start = 0

        for ttype, value in tokensource:
            token_end = token_start + len(value)
            pos = token_start

            while link is not None and link.start < token_end:
                if pos < link.start:
                    yield ttype, value[pos - token_start : link.start - token_start], None
                    pos = link.start
                if pos == link.start:
                    link_type, link_text = ttype, ""

                end = min(link.end, token_end)
                link_text += value[pos - token_start : end - token_start]
                pos = end
                if end < link.end:
                    break
                yield link_type, link_text, link
                link = next(links, None)

            if pos < token_end:
                yield ttype, value[pos - token_start :], None
            token_start = token_end

    # Replaces a private method of HtmlFormatter, there is no public one to change how
    # tokens are formatted. test_formatter.py checks that the output is the same.
    def _format_lines(self, tokensource):
        line = []
        line_class = ""

        for ttype, value, link in self._split_links(tokensource):
            css_class = self._get_css_classes(ttype)

            for i, part in enumerate(self._translate_parts(value)):
                if i > 0:
                    if line_class:
                        line.append("</span>")
                    yield 1, "".join(line) + self.lineseparator
                    line = []
                    line_class = ""
                if not part:
                    continue
                if css_class != line_class:
                    if line_class:
                        line.append("</span>")
                    if css_class:
                        line.append(f'<span class="{css_class}">')
                    line_class = css_class
                line.append(part if link is None else format_link(link, part))

        if line:
            if line_class:
                line.append("</span>")
            yield 1, "".join(line) + self.lineseparator


def format_link(link, text):
    css_class = 'class="ident" ' if link.is_ident else ""
    return f'<a {css_class}href="{html.escape(link.url)}">{text}</a>'
