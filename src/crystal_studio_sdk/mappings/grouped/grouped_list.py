"""A list in one file, where a line opens each group and the rows under it belong to it."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern

from ...contract.files import ParsedTree
from ...contract.reads import Unreadable
from ..rows.row_lines import find_line_word
from .row_groups import RowGroup, RowGroups

#: The line that opens a group, and the row lines found under it.
_OpenedGroup = tuple[Line, list[Line]]


@dataclass(frozen=True)
class GroupedList(RowGroups):
    file: str
    group: MacroLine                          # the line that opens a group
    row: MacroLine
    ends: tuple[str, ...] = ()                # macro names that close the open group

    def read_groups(self, files: ParsedTree) -> tuple[RowGroup, ...]:
        path: AsmPath = AsmPath(self.file)
        asm_file: AsmFile = files.read_file(path)
        groups: tuple[RowGroup, ...] = self._collect_groups(asm_file)
        if not groups:
            raise Unreadable(f"{path}: no `{self.group.pattern}` line opens a group")
        return groups

    def _collect_groups(self, asm_file: AsmFile) -> tuple[RowGroup, ...]:
        group_word: str = parse_pattern(self.group.pattern).macro_name
        row_word: str = parse_pattern(self.row.pattern).macro_name
        opened: list[_OpenedGroup] = []
        open_rows: list[Line] | None = None
        for line in asm_file.get_lines(LineScope.OUTSIDE_MACROS):
            if not line.code.strip():
                continue
            if line.defined_labels:
                open_rows = None
            word: str = find_line_word(line.code)
            if word == group_word:
                self._refuse_unread_opener(asm_file.path, line)
                open_rows = []
                opened.append((line, open_rows))
            elif word in self.ends:
                open_rows = None
            elif word == row_word:
                if open_rows is None:
                    raise Unreadable(f"{asm_file.path}:{line.number}: a row outside every group")
                open_rows.append(line)
            elif open_rows is not None:
                raise Unreadable(f"{asm_file.path}:{line.number}: not a line of a group: "
                                 f"{line.code.strip()}")
        return tuple(_build_group(opener, rows) for opener, rows in opened)

    def _refuse_unread_opener(self, path: AsmPath, line: Line) -> None:
        if self.group.read_args(path, line) is None:
            raise Unreadable(f"{path}:{line.number}: `{self.group.pattern}` cannot read this line")


def _build_group(opener: Line, rows: list[Line]) -> RowGroup:
    last: Line = rows[-1] if rows else opener
    return RowGroup(opener, tuple(rows), last)
