"""An argument that is a quoted string."""

from __future__ import annotations

import re

from pret_toolkit.asmedit.linemodel.macro_calls.names import SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

_QUOTED_STRING: re.Pattern[str] = re.compile(r'"(?P<content>[^"]*)"')


def find_quoted_content(argument: Span) -> Span | None:
    """The span inside the quotes of `argument`, None when it is not one quoted string."""
    quoted: re.Match[str] | None = _QUOTED_STRING.fullmatch(argument.text)
    if quoted is None:
        return None
    start, end = quoted.span("content")
    content: SourceText = SourceText(quoted.group("content"))
    return Span(argument.path, argument.line, argument.start + start, argument.start + end, content)
