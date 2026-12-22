"""One head line and the row lines under it, described by the patterns that read them."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree
from .entries import RowReader
from .list_block import find_head_line, list_block_lines

#: A head argument computed from the rows.
HeadValue: TypeAlias = Callable[[Sequence[FieldValues]], SourceText]


@dataclass(frozen=True)
class RowOrder:
    field: FieldName
    values: tuple[SourceText, ...]            # rows stand in this order of `field`


@dataclass(frozen=True)
class Table(EntityFieldMapping):
    file: str                                 # "{label}" stands for the map's label
    head: MacroLine
    rows: tuple[MacroLine, ...]               # every shape of a row, preferred first
    after_label: str | None = None            # the head is the first one after this label
    ends: tuple[str, ...] = ()                # macro names that end the list
    allow: tuple[str, ...] = ()               # macro names kept inside it and never touched
    unreadable_rows: tuple[str, ...] = ()     # macro names that are rows no shape can read
    order: RowOrder | None = None
    derived_head_args: Mapping[FieldName, HeadValue] = field(
        default_factory=dict[FieldName, HeadValue])

    def list_mapped_fields(self) -> frozenset[FieldName]:
        names: set[FieldName] = set()
        for row in self.rows:
            names.update(placed.name for placed in parse_pattern(row.pattern).fields)
            names.update(row.fixed)
        return frozenset(names)

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        path: AsmPath = AsmPath(self.file.format(label=map))
        asm_file: AsmFile = files.read_file(path)
        head_line: Line = find_head_line(asm_file, self.head, map, self.after_label)
        block: tuple[Line, ...] = list_block_lines(asm_file, head_line, self.head, self.ends)
        reader: RowReader = RowReader(path, map, self.rows, self.allow, self.unreadable_rows)
        return reader.read_block(block)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise NotImplementedError
