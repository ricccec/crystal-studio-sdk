"""A head that names a map by its constant, then a fixed number of rows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.patches import ReplaceColumns

from ...contract.files import ParsedTree
from ...contract.names import MapLabel
from ...contract.reads import Unreadable
from ..mapping import EntityFieldMapping, FilePatch, MappedFields, MappingRefused
from ..rows.row_edits import (
    build_file_patches,
    find_editable_line,
    patch_row_args,
    strip_values,
)
from ..rows.row_reader import RowReader, list_shape_fields
from .map_constants import MapConstants
from .row_blocks import BlockHead, find_block_head, list_row_lines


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

    def __post_init__(self) -> None:
        head_fields: frozenset[FieldName] = list_shape_fields(self.head)
        if len(head_fields) != 1:
            raise ValueError(f"the head `{self.head.pattern}` needs exactly one field")
        if not self.files or not self.rows or self.fixed_rows < 1:
            raise ValueError("a fixed list needs a file, a row shape and at least one row")
        held: frozenset[FieldName] = self._list_row_fields() & self._list_position_fields()
        if held:
            raise ValueError(f"a position cannot say a field that a row holds: "
                             f"{', '.join(sorted(held))}")

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self._list_row_fields() | self._list_position_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        constant: SourceText = self.constants.find_constant(files, map)
        block_head: BlockHead | None = find_block_head(files, self.files, self.head, constant)
        if block_head is None:
            return []
        rows: list[MappedFields] = self._read_rows(block_head, map)
        return [self._add_position_values(row, index) for index, row in enumerate(rows)]

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise MappingRefused(f"{', '.join(self.files)}: a list of {self.fixed_rows} rows takes "
                             f"no other for {map}")

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        asm_file: AsmFile = files.read_file(entry.path)
        line: Line = find_editable_line(asm_file, entry)
        row_changes: FieldValues = self._drop_restated_positions(entry, changed)
        row_entry: MappedFields = self._drop_position_values(entry)
        patch: ReplaceColumns | None = patch_row_args(self.rows, line, row_entry, row_changes)
        patches: list[ReplaceColumns] = [] if patch is None else [patch]
        return build_file_patches(entry.path, patches)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise MappingRefused(f"{entry.path}: a list of {self.fixed_rows} rows loses none, in any "
                             f"of {', '.join(self.files)}")

    def _list_row_fields(self) -> frozenset[FieldName]:
        names: set[FieldName] = set()
        for shape in self.rows:
            names.update(list_shape_fields(shape))
        return frozenset(names)

    def _list_position_fields(self) -> frozenset[FieldName]:
        names: set[FieldName] = set()
        for index in range(self.fixed_rows):
            position: FieldValues = self.fields_from_position(index)
            names.update(position)
        return frozenset(names)

    def _read_rows(self, block_head: BlockHead, map: MapLabel) -> list[MappedFields]:
        """The entries of the block's rows, refused unless there are `fixed_rows` of them."""
        lines: tuple[Line, ...] = list_row_lines(block_head, self.head, self.ends,
                                                 self.end_line, self.skip)
        path: AsmPath = block_head.asm_file.path
        reader: RowReader = RowReader(path, map, self.rows, (), ())
        entries: list[MappedFields] = reader.read_block(lines)
        if len(entries) != self.fixed_rows:
            raise Unreadable(f"{path}:{block_head.line.number}: the block holds {len(entries)} "
                             f"rows, not {self.fixed_rows}")
        return entries

    def _add_position_values(self, row: MappedFields, index: int) -> MappedFields:
        if row.problem:
            return row
        position: FieldValues = self.fields_from_position(index)
        values: FieldValues = {**row.values, **position}
        return replace(row, values=values)

    def _drop_restated_positions(self, entry: MappedFields, changed: FieldValues) -> FieldValues:
        """`changed` less the position fields, refused if one is not what the entry holds."""
        positions: frozenset[FieldName] = self._list_position_fields()
        given: dict[FieldName, SourceText] = strip_values(changed)
        held: dict[FieldName, SourceText] = strip_values(entry.values)
        moved: list[FieldName] = sorted(name for name in positions & given.keys()
                                        if given[name] != held.get(name))
        if moved:
            raise MappingRefused(f"{entry.path}: {', '.join(moved)}: told by where a row stands, "
                                 f"which no change moves")
        return {name: value for name, value in given.items() if name not in positions}

    def _drop_position_values(self, entry: MappedFields) -> MappedFields:
        positions: frozenset[FieldName] = self._list_position_fields()
        values: FieldValues = {name: value for name, value in entry.values.items()
                               if name not in positions}
        return replace(entry, values=values)
