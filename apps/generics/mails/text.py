from __future__ import annotations

import re
from html.parser import HTMLParser

SKIPPED_TAGS = frozenset({'head', 'style', 'script', 'title'})
BLOCK_TAGS = frozenset(
    {
        'address',
        'article',
        'blockquote',
        'body',
        'div',
        'footer',
        'h1',
        'h2',
        'h3',
        'h4',
        'h5',
        'h6',
        'header',
        'hr',
        'li',
        'ol',
        'p',
        'section',
        'table',
        'tbody',
        'td',
        'th',
        'thead',
        'tr',
        'ul',
    }
)
WHITESPACE = re.compile(r'[ \t\r\n\f\v]+')


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self._lines: list[str] = []
        self._current: list[str] = []
        self._skip_depth = 0
        self._link_href: str | None = None
        self._link_text: list[str] = []
        self._in_link = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in BLOCK_TAGS:
            self._close_paragraph()
        elif tag == 'br':
            self._close_line()
        elif tag == 'a':
            self._in_link = True
            self._link_href = dict(attrs).get('href')
            self._link_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_TAGS:
            self._skip_depth = max(self._skip_depth - 1, 0)
            return
        if self._skip_depth:
            return
        if tag == 'a' and self._in_link:
            self._write_link()
        elif tag in BLOCK_TAGS:
            self._close_paragraph()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_link:
            self._link_text.append(data)
        else:
            self._current.append(data)

    def close(self) -> None:
        super().close()
        if self._in_link:
            self._write_link()
        self._close_paragraph()

    def _write_link(self) -> None:
        text = _collapse(''.join(self._link_text))
        href = (self._link_href or '').strip()
        self._in_link = False
        self._link_href = None
        self._link_text = []
        if not href or href.startswith('#'):
            self._current.append(f' {text} ')
        elif not text or text == href:
            self._current.append(f' {href} ')
        else:
            self._current.append(f' {text} ({href}) ')

    def _close_line(self) -> None:
        line = _collapse(''.join(self._current))
        self._current = []
        if line:
            self._lines.append(line)

    def _close_paragraph(self) -> None:
        self._close_line()
        if self._lines:
            self.paragraphs.append('\n'.join(self._lines))
            self._lines = []


def _collapse(text: str) -> str:
    return WHITESPACE.sub(' ', text).strip()


def html_to_text(html: str) -> str:
    """Converts rendered email HTML to readable plain text, keeping each link URL."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return '\n\n'.join(parser.paragraphs)
