"""A head that names a map by its constant, then a fixed number of rows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree
from .map_constants import MapConstants


@dataclass(frozen=True)
class FixedRowTable(EntityFieldMapping):
    files: tuple[str, ...]                    # a map's block is in at most one of them
    head: MacroLine                           # its one field holds the map's constant
    constants: MapConstants
    rows: tuple[MacroLine, ...]
    fixed_rows: int
    fields_from_position: Callable[[int], FieldValues]
    skip: MacroLine | None = None             # the line between the head and the rows
    ends: tuple[str, ...] = ()                # macro names that end the block
    end_line: MacroLine | None = None         # a line that ends it, told by its arguments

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
