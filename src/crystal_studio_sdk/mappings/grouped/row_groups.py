"""The groups of a list that is split into groups, and what reading them offers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine

from ...contract.files import ParsedTree


@dataclass(frozen=True)
class RowGroup:
    opener: Line                              # the separator line, or the group's label line
    rows: tuple[Line, ...]                    # its row lines, in order, unread
    new_row_follows: Line                     # the line a row added at the end goes after


class RowGroups(Protocol):
    file: str
    row: MacroLine

    def read_groups(self, files: ParsedTree) -> tuple[RowGroup, ...]: ...
