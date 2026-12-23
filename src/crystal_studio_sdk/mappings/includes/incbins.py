"""The `INCBIN` lines of an asm file, the paths they name and the labels above them."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ..rows.row_lines import find_line_word, holds_only_label, opens_with_label
from .quoted import find_quoted_content

_INCBIN_WORD: str = "incbin"
#: An `INCBIN` naming a file, whatever stands before the word or follows the path.
_NAMING_INCBIN: re.Pattern[str] = re.compile(rf'\b{_INCBIN_WORD}\s*"(?P<path>[^"]*)"',
                                             re.IGNORECASE)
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


def list_naming_lines(asm_file: AsmFile, paths: Collection[str]) -> list[Line]:
    """The lines that include one of `paths`, in whole or in part, those of macro definitions
    among them."""
    naming: list[Line] = []
    for line in asm_file.lines:
        found: re.Match[str] | None = _NAMING_INCBIN.search(line.code)
        if found is not None and found.group("path") in paths:
            naming.append(line)
    return naming


def list_incbin_lines(lines: Sequence[Line]) -> list[Line]:
    """Those of `lines` that open with `INCBIN`."""
    return [line for line in lines
            if find_line_word(line.code).lower() == _INCBIN_WORD
            and not opens_with_label(line.code)]


def list_stacked_labels(asm_file: AsmFile, included: Line) -> list[Line]:
    """The lines of the labels standing above the `INCBIN` line `included`, top first. Blank and
    comment lines may stand between them; any other line ends them."""
    lines: tuple[Line, ...] = asm_file.get_lines(LineScope.OUTSIDE_MACROS)
    above: list[Line] = [line for line in lines if line.number < included.number]
    labels: list[Line] = []
    for line in reversed(above):
        if holds_only_label(line):
            labels.append(line)
        elif line.code.strip():
            break
    labels.reverse()
    return labels
