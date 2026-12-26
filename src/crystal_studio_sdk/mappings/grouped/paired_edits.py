"""Adding, changing and removing the two rows that stand for one map.

The rows are read again from their lines before an edit, so a patch is built from what the files
hold now.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.patches import InsertLinesAfter, RemoveLine, ReplaceColumns

from ...contract.files import ParsedTree
from ...contract.names import MapLabel
from ..mapping import MAP_FIELD, FilePatch, MappedFields, MappingRefused
from ..rows.row_edits import (
    build_file_patches,
    find_editable_line,
    find_indent,
    patch_row_args,
    refuse_labelled_removal,
    strip_values,
)
from ..rows.row_reader import RowReader, list_shape_fields
from .paired_rows import (
    GROUP_FIELD,
    GroupCountsDiffer,
    GroupPair,
    RowsNamingMap,
    build_row_reader,
    describe_length_mismatch,
    pair_groups,
    search_rows_naming_map,
)
from .row_groups import RowGroup, RowGroups


class _SideReading(NamedTuple):
    """One of a map's two rows, as its line reads now."""

    path: AsmPath
    row: MacroLine                            # the shape of its list's rows
    line: Line
    reading: MappedFields


class _PairReading(NamedTuple):
    group_number: int                         # of the group the two rows are in, from 1
    by_position: _SideReading
    by_label: _SideReading


class _SidedValues(NamedTuple):
    """The values of a map, parted by the row that holds them."""

    by_position: dict[FieldName, SourceText]
    by_label: dict[FieldName, SourceText]


@dataclass(frozen=True)
class PairEditor:
    """What adding, changing or removing the pair of rows of one map takes."""

    by_position: RowGroups
    by_label: RowGroups

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        stripped: dict[FieldName, SourceText] = strip_values(values)
        if stripped.get(MAP_FIELD) != map:
            raise MappingRefused(f"the rows of the map {map} are added with {MAP_FIELD} {map}")
        pairs: tuple[GroupPair, ...] = self._pair_groups_for_addition(files)
        self._refuse_taken_label(pairs, map)
        pair: GroupPair = self._find_group_for_addition(pairs, stripped)
        sided: _SidedValues = _split_values(self.by_position.row, stripped)
        position_groups: list[RowGroup] = [each.by_position for each in pairs]
        label_groups: list[RowGroup] = [each.by_label for each in pairs]
        position_patch: FilePatch = _patch_new_row(
            self.by_position, position_groups, pair.by_position, sided.by_position)
        label_patch: FilePatch = _patch_new_row(
            self.by_label, label_groups, pair.by_label, sided.by_label)
        return [position_patch, label_patch]

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        pair: _PairReading = self._read_pair_again(files, entry)
        stripped: dict[FieldName, SourceText] = strip_values(changed)
        if GROUP_FIELD in stripped and stripped[GROUP_FIELD] != str(pair.group_number):
            raise MappingRefused(f"the map {entry.map} is in group {pair.group_number}: "
                                 "a change does not move it to another")
        label: SourceText | None = stripped.get(MAP_FIELD)
        if label is not None and label != entry.map:
            pairs: tuple[GroupPair, ...] = pair_groups(files, self.by_position, self.by_label)
            new_map: MapLabel = MapLabel(label)
            self._refuse_taken_label(pairs, new_map)
        sided: _SidedValues = _split_values(self.by_position.row, stripped)
        position_patches: list[FilePatch] = _patch_side(pair.by_position, sided.by_position)
        label_patches: list[FilePatch] = _patch_side(pair.by_label, sided.by_label)
        return [*position_patches, *label_patches]

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        pair: _PairReading = self._read_pair_again(files, entry)
        patches: list[FilePatch] = []
        for side in (pair.by_position, pair.by_label):
            refuse_labelled_removal(side.path, side.line)
            removal: RemoveLine = RemoveLine(side.line.id)
            side_patches: list[FilePatch] = build_file_patches(side.path, [removal])
            patches.extend(side_patches)
        return patches

    def _read_pair_again(self, files: ParsedTree, entry: MappedFields) -> _PairReading:
        """The two rows of `entry`, found from the line it stands on and read from their lines."""
        label_file: AsmFile = files.read_file(entry.path)
        label_line: Line = find_editable_line(label_file, entry)
        pairs: tuple[GroupPair, ...] = pair_groups(files, self.by_position, self.by_label)
        for pair in pairs:
            if label_line in pair.by_label.rows:
                self._refuse_uneven_group(pair)
                row_index: int = pair.by_label.rows.index(label_line)
                position_line: Line = pair.by_position.rows[row_index]
                position: _SideReading = _read_side(self.by_position, position_line, entry.map)
                label: _SideReading = _read_side(self.by_label, label_line, entry.map)
                _refuse_row_of_another_map(label, entry.map)
                return _PairReading(pair.number, position, label)
        raise MappingRefused(f"{entry.path}:{label_line.number}: the line is no longer a row "
                             "of a group")

    def _pair_groups_for_addition(self, files: ParsedTree) -> tuple[GroupPair, ...]:
        try:
            return pair_groups(files, self.by_position, self.by_label)
        except GroupCountsDiffer as differ:
            raise MappingRefused(str(differ)) from differ

    def _refuse_taken_label(self, pairs: tuple[GroupPair, ...], label: MapLabel) -> None:
        reader: RowReader = build_row_reader(self.by_label, label)
        naming: RowsNamingMap = search_rows_naming_map(reader, pairs)
        if naming.found:
            raise MappingRefused(f"{reader.path}:{naming.found[0].line.number}: "
                                 f"a row already names the map {label}")

    def _find_group_for_addition(self, pairs: tuple[GroupPair, ...],
                                 values: FieldValues) -> GroupPair:
        """The groups a new map of `values` goes into."""
        text: SourceText = values.get(GROUP_FIELD) or SourceText("")
        number: int = int(text) if text.isdecimal() else 0
        if not 1 <= number <= len(pairs):
            raise MappingRefused(f"a map is added with a {GROUP_FIELD} from 1 to {len(pairs)}, "
                                 f"not `{text}`")
        pair: GroupPair = pairs[number - 1]
        self._refuse_uneven_group(pair)
        return pair

    def _refuse_uneven_group(self, pair: GroupPair) -> None:
        mismatch: str = describe_length_mismatch(pair, self.by_position.row, self.by_label.row)
        if mismatch:
            raise MappingRefused(mismatch)


def _read_side(listing: RowGroups, line: Line, map: MapLabel) -> _SideReading:
    reader: RowReader = build_row_reader(listing, map)
    reading: MappedFields = reader.read_row(line)
    if reading.problem:
        raise MappingRefused(f"a row that cannot be read is not edited: {reading.problem}")
    return _SideReading(reader.path, listing.row, line, reading)


def _refuse_row_of_another_map(side: _SideReading, map: MapLabel) -> None:
    named: SourceText = side.reading.values[MAP_FIELD]
    if named != map:
        raise MappingRefused(f"{side.path}:{side.line.number}: the row names the map {named} "
                             f"now, not {map}")


def _split_values(position_row: MacroLine, values: FieldValues) -> _SidedValues:
    """A field `position_row` does not hold goes to the other row, the group's number to none."""
    position_fields: frozenset[FieldName] = list_shape_fields(position_row)
    by_position: dict[FieldName, SourceText] = {}
    by_label: dict[FieldName, SourceText] = {}
    for name, value in values.items():
        if name in position_fields:
            by_position[name] = value
        elif name != GROUP_FIELD:
            by_label[name] = value
    return _SidedValues(by_position, by_label)


def _patch_side(side: _SideReading, changed: FieldValues) -> list[FilePatch]:
    patch: ReplaceColumns | None = patch_row_args((side.row,), side.line, side.reading, changed)
    patches: list[ReplaceColumns] = [] if patch is None else [patch]
    return build_file_patches(side.path, patches)


def _patch_new_row(listing: RowGroups, groups: Sequence[RowGroup], target: RowGroup,
                   values: FieldValues) -> FilePatch:
    """The patch that adds a row of `values` at the end of `target`, indented as its last row
    is, or as the last row of `groups` when it has none."""
    indented_like: Sequence[Line] = target.rows or [line for each in groups for line in each.rows]
    if not indented_like:
        raise MappingRefused(f"{listing.file}: there is no row to take an indent from")
    indent: str = find_indent(indented_like[-1])
    call: str = listing.row.render_line(values)
    row: RawLine = RawLine(indent + call)
    insertion: InsertLinesAfter = InsertLinesAfter(target.new_row_follows.id, (row,))
    path: AsmPath = AsmPath(listing.file)
    return FilePatch(path, insertion)
