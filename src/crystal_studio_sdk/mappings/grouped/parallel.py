"""Two grouped lists paired by position: a row of one and the row standing at the same place in the
other are one map's entry.
"""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree
from .row_groups import RowGroups


@dataclass(frozen=True)
class Parallel(EntityFieldMapping):
    by_position: RowGroups                    # row n of group g stands for the map of the same row
    by_label: RowGroups                       # of this list, whose rows name the map in "label"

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
