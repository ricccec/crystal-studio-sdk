"""An argument that is a quoted string."""

from __future__ import annotations

import re

from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

_QUOTED_STRING: re.Pattern[str] = re.compile(r'"(?P<content>[^"]*)"')


def read_quoted_argument(macro: MacroLine, path: AsmPath, line: Line,
                         field: FieldName) -> Span | None:
    """The span inside the quotes of the argument `field` of `line`, None when `macro` does not
    read the line or the argument is not one quoted string."""
    arguments: dict[FieldName, Span] | None = macro.read_args(path, line)
    if arguments is None:
        return None
    return _find_quoted_content(arguments[field])


def _find_quoted_content(argument: Span) -> Span | None:
    """The span inside the quotes of `argument`, None when it is not one quoted string."""
    quoted: re.Match[str] | None = _QUOTED_STRING.fullmatch(argument.text)
    if quoted is None:
        return None
    start, end = quoted.span("content")
    content: SourceText = SourceText(quoted.group("content"))
    return Span(argument.path, argument.line, argument.start + start, argument.start + end, content)
