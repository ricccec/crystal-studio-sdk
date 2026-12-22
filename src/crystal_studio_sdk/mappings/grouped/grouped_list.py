"""A list in one file, where a line opens each group and the rows under it belong to it."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine

from ..parsed_tree import ParsedTree
from .row_groups import RowGroup, RowGroups


@dataclass(frozen=True)
class GroupedList(RowGroups):
    file: str
    group: MacroLine                          # the line that opens a group
    row: MacroLine
    ends: tuple[str, ...] = ()                # macro names that close the open group

    def read_groups(self, files: ParsedTree) -> tuple[RowGroup, ...]:
        raise NotImplementedError
