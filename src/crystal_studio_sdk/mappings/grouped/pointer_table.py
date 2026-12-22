"""A list whose groups are found through a table of pointers to the label of each."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine

from ..parsed_tree import ParsedTree
from .row_groups import RowGroup, RowGroups


@dataclass(frozen=True)
class PointerTable(RowGroups):
    file: str
    table: str                                # the label of the pointer table
    pointer: MacroLine                        # its field "group_label" names a group's label
    row: MacroLine
    before_rows: tuple[str, ...] = ()         # macro names kept in a block, above its rows
    after_rows: tuple[str, ...] = ()          # macro names kept in a block, below its rows

    def read_groups(self, files: ParsedTree) -> tuple[RowGroup, ...]:
        raise NotImplementedError
