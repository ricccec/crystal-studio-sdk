"""The `INCBIN` lines of an asm file."""

from __future__ import annotations

from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from .quoted import find_quoted_content

_PATH_FIELD: FieldName = FieldName("path")
_INCBIN: MacroLine = MacroLine("INCBIN {path}")


def read_included_path(path: AsmPath, line: Line) -> SourceText | None:
    """The path `line` includes, without its quotes, a label before the word read past;
    None when the rest of the line is not `INCBIN "path"`."""
    arguments: dict[FieldName, Span] | None = _INCBIN.read_args(path, line)
    if arguments is None:
        return None
    quoted: Span | None = find_quoted_content(arguments[_PATH_FIELD])
    return None if quoted is None else quoted.text
