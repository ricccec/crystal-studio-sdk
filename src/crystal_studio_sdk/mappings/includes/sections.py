"""The `SECTION` lines of an asm file, and the lines each one holds."""

from __future__ import annotations

from typing import NamedTuple, NewType

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

SectionName = NewType("SectionName", str)


class SectionLine(NamedTuple):
    line: Line
    name: SectionName
    span: Span                                # the name, inside its quotes


def find_enclosing_section(asm_file: AsmFile, line_id: LineId) -> SectionLine | None:
    raise NotImplementedError
