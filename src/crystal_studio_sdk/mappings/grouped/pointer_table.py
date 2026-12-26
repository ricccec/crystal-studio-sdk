"""A list whose groups are found through a table of pointers to the label of each."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import takewhile
from typing import NamedTuple, NewType

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.files import ParsedTree
from ...contract.reads import Unreadable
from ..rows.row_lines import (find_label_id, find_line_word, holds_only_label,
                              list_lines_after)
from .row_groups import RowGroup, RowGroups

_GroupLabel = NewType("_GroupLabel", str)

#: The field of a pointer that names the label of its group.
_GROUP_LABEL_FIELD: FieldName = FieldName("group_label")


class _LabelledBlock(NamedTuple):
    """A global label's line and the lines of code under it, up to the next global label."""

    opener: Line
    lines: tuple[Line, ...]


@dataclass(frozen=True)
class PointerTable(RowGroups):
    file: str
    table: str                                # the label of the pointer table
    pointer: MacroLine                        # its field "group_label" names a group's label
    row: MacroLine
    before_rows: tuple[str, ...] = ()         # macro names kept in a block, above its rows
    after_rows: tuple[str, ...] = ()          # macro names kept in a block, below its rows

    def read_groups(self, files: ParsedTree) -> tuple[RowGroup, ...]:
        path: AsmPath = AsmPath(self.file)
        asm_file: AsmFile = files.read_file(path)
        labels: list[_GroupLabel] = self._read_group_labels(asm_file)
        return tuple(self._read_group(asm_file, label) for label in labels)

    def _read_group_labels(self, asm_file: AsmFile) -> list[_GroupLabel]:
        """The labels the pointers name, in the order of the pointers."""
        table: _LabelledBlock = _read_labelled_block(asm_file, self.table)
        pointer_word: str = parse_pattern(self.pointer.pattern).macro_name
        labels: list[_GroupLabel] = []
        pointers: list[Line] = self._select_macro_lines(asm_file.path, table.lines, pointer_word)
        for line in pointers:
            label: _GroupLabel = self._read_pointed_label(asm_file.path, line)
            if label in labels:
                raise Unreadable(f"{asm_file.path}:{line.number}: a second pointer to {label}")
            labels.append(label)
        if not labels:
            raise Unreadable(f"{asm_file.path}: no pointer follows the label {self.table}")
        return labels

    def _read_pointed_label(self, path: AsmPath, line: Line) -> _GroupLabel:
        args: dict[FieldName, Span] | None = self.pointer.read_args(path, line)
        if args is None:
            raise Unreadable(f"{path}:{line.number}: `{self.pointer.pattern}` cannot read "
                             "this pointer")
        return _GroupLabel(args[_GROUP_LABEL_FIELD].text)

    def _read_group(self, asm_file: AsmFile, label: _GroupLabel) -> RowGroup:
        block: _LabelledBlock = _read_labelled_block(asm_file, label)
        row_word: str = parse_pattern(self.row.pattern).macro_name
        rows: list[Line] = self._select_macro_lines(asm_file.path, block.lines, row_word)
        above_rows: list[Line] = [line for line in block.lines
                                  if find_line_word(line.code) in self.before_rows]
        last: Line = (rows or above_rows or [block.opener])[-1]
        return RowGroup(block.opener, tuple(rows), last)

    def _select_macro_lines(self, path: AsmPath, block: tuple[Line, ...],
                            wanted_word: str) -> list[Line]:
        """The lines of `block` whose macro is `wanted_word`; the others must be kept ones."""
        kept_words: tuple[str, ...] = (*self.before_rows, *self.after_rows)
        selected: list[Line] = []
        for line in block:
            word: str = find_line_word(line.code)
            if word == wanted_word:
                selected.append(line)
            elif word not in kept_words:
                raise Unreadable(f"{path}:{line.number}: not a line of the block: "
                                 f"{line.code.strip()}")
        return selected


def _read_labelled_block(asm_file: AsmFile, label: str) -> _LabelledBlock:
    label_id: LineId = find_label_id(asm_file, label)
    opener: Line = asm_file.find_line(label_id)
    if not holds_only_label(opener):
        raise Unreadable(f"{asm_file.path}:{opener.number}: code beside the label {label} "
                         "would be passed over")
    below: tuple[Line, ...] = list_lines_after(asm_file, label_id)
    block: takewhile[Line] = takewhile(lambda line: not line.defined_labels, below)
    code_lines: tuple[Line, ...] = tuple(line for line in block if line.code.strip())
    return _LabelledBlock(opener, code_lines)
