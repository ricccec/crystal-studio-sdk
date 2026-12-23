"""A line with the number of rows, then the rows, as one of several such lists after a label."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree


@dataclass(frozen=True)
class CountedTable(EntityFieldMapping):
    file: str                                 # "{label}" stands for the map's label
    after_label: str                          # the lists follow this label; "{label}" too
    count: MacroLine                          # opens a list; its one field is the number of rows
    ordinal: int                              # which of the lists after the label, from 0
    rows: tuple[MacroLine, ...]               # the shapes of a row, preferred first
    filler: MacroLine | None = None           # a line that may stand before the first count line
    row_indent: str = "\t"                    # the indent of an added row

    def list_mapped_fields(self) -> frozenset[FieldName]:
        raise NotImplementedError

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        raise NotImplementedError

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise NotImplementedError
