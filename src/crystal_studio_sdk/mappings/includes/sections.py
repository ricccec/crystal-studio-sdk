"""The `SECTION` lines of an asm file, and the lines each one holds."""

from __future__ import annotations

from itertools import takewhile
from typing import NamedTuple, NewType

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ..rows.row_lines import find_line_word, list_lines_after
from .quoted import read_quoted_argument

_SECTION_WORD: str = "section"
#: Past one of these, going up, which section is open is not read.
_SEARCH_ENDING_WORDS: frozenset[str] = frozenset({"endsection", "pushs", "pops"})
_SECTION_ENDING_WORDS: frozenset[str] = _SEARCH_ENDING_WORDS | {_SECTION_WORD}
_NAME_FIELD: FieldName = FieldName("name")
_SECTION: MacroLine = MacroLine("SECTION {name}, {type}, {bank?}, {align?}")

SectionName = NewType("SectionName", str)


class SectionLine(NamedTuple):
    line: Line
    name: SectionName
    span: Span                                # the name, inside its quotes


def find_enclosing_section(asm_file: AsmFile, line_id: LineId) -> SectionLine | None:
    """The `SECTION` that holds the line `line_id`: None when there is none, or when the one
    that opens it cannot be read."""
    opener: Line | None = _find_section_opener(asm_file, line_id)
    if opener is None:
        return None
    return _read_section_line(asm_file.path, opener)


def find_named_section(asm_file: AsmFile, name: SectionName) -> SectionLine | None:
    """The first `SECTION` line that can be read and has `name`, macro definitions left out."""
    for line in asm_file.get_lines(LineScope.OUTSIDE_MACROS):
        if find_line_word(line.code).lower() != _SECTION_WORD:
            continue
        section: SectionLine | None = _read_section_line(asm_file.path, line)
        if section is not None and section.name == name:
            return section
    return None


def list_section_lines(asm_file: AsmFile, section: SectionLine) -> tuple[Line, ...]:
    """The lines `section` holds, its `SECTION` line and macro definitions left out."""
    below: tuple[Line, ...] = list_lines_after(asm_file, section.line.id)
    return tuple(takewhile(_keeps_section_open, below))


def find_last_code_line(asm_file: AsmFile, section: SectionLine) -> Line:
    """The last line `section` holds that has code, its `SECTION` line when none does."""
    held: tuple[Line, ...] = list_section_lines(asm_file, section)
    coded: list[Line] = [line for line in held if line.code.strip()]
    return coded[-1] if coded else section.line


def _keeps_section_open(line: Line) -> bool:
    return find_line_word(line.code).lower() not in _SECTION_ENDING_WORDS


def _find_section_opener(asm_file: AsmFile, line_id: LineId) -> Line | None:
    target: Line = asm_file.find_line(line_id)
    lines: tuple[Line, ...] = asm_file.get_lines(LineScope.OUTSIDE_MACROS)
    above: list[Line] = [line for line in lines if line.number < target.number]
    for line in reversed(above):
        word: str = find_line_word(line.code).lower()
        if word in _SEARCH_ENDING_WORDS:
            return None
        if word == _SECTION_WORD:
            return line
    return None


def _read_section_line(path: AsmPath, line: Line) -> SectionLine | None:
    name: Span | None = read_quoted_argument(_SECTION, path, line, _NAME_FIELD)
    if name is None:
        return None
    section_name: SectionName = SectionName(name.text)
    return SectionLine(line, section_name, name)
