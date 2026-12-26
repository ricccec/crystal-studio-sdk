"""Two grouped lists paired by position: a row of one and the row standing at the same place in the
other are one map's entry.
"""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern

from ...contract.files import ParsedTree
from ...contract.names import MapLabel
from ..mapping import MAP_FIELD, EntityFieldMapping, FilePatch, MappedFields
from ..rows.row_reader import RowReader, list_shape_fields
from .paired_edits import PairEditor
from .paired_rows import (GROUP_FIELD, GroupPair, NamedRow, build_pair_entry, build_row_reader,
                          find_named_row, pair_groups)
from .row_groups import RowGroups


@dataclass(frozen=True)
class Parallel(EntityFieldMapping):
    by_position: RowGroups                    # row n of group g stands for the map of the same row
    by_label: RowGroups                       # of this list, whose rows name the map in "label"

    def __post_init__(self) -> None:
        pattern: str = self.by_label.row.pattern
        if MAP_FIELD not in {placed.name for placed in parse_pattern(pattern).fields}:
            raise ValueError(f"`{pattern}` has no field {MAP_FIELD} to name a row's map")
        position_fields: frozenset[FieldName] = list_shape_fields(self.by_position.row)
        label_fields: frozenset[FieldName] = list_shape_fields(self.by_label.row)
        shared: frozenset[FieldName] = position_fields & label_fields
        if shared:
            raise ValueError(f"the two rows share the fields {', '.join(sorted(shared))}")
        if GROUP_FIELD in position_fields | label_fields:
            raise ValueError(f"a row cannot have the field {GROUP_FIELD}: "
                             "it is the number of the row's group")

    def list_mapped_fields(self) -> frozenset[FieldName]:
        position_fields: frozenset[FieldName] = list_shape_fields(self.by_position.row)
        label_fields: frozenset[FieldName] = list_shape_fields(self.by_label.row)
        return position_fields | label_fields | {GROUP_FIELD}

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        pairs: tuple[GroupPair, ...] = pair_groups(files, self.by_position, self.by_label)
        label_reader: RowReader = build_row_reader(self.by_label, map)
        named: NamedRow = find_named_row(label_reader, pairs)
        position_reader: RowReader = build_row_reader(self.by_position, map)
        entry: MappedFields = build_pair_entry(position_reader, named)
        return [entry]

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        editor: PairEditor = PairEditor(self.by_position, self.by_label)
        return editor.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        editor: PairEditor = PairEditor(self.by_position, self.by_label)
        return editor.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        editor: PairEditor = PairEditor(self.by_position, self.by_label)
        return editor.patch_to_remove(files, entry)
