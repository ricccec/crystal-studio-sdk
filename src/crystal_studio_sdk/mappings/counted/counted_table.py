"""A line with the number of rows, then the rows, as one of several such lists after a label."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.files import ParsedTree
from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields, MappingRefused
from ..rows.row_lines import holds_only_local_label
from ..rows.row_reader import RowReader, list_shape_fields
from ..tables.head_values import HeadValue
from ..tables.row_patches import RowEditor, RowList
from .count_lines import CountedBlock, find_counted_block


@dataclass(frozen=True)
class CountedTable(EntityFieldMapping):
    file: str                                 # "{label}" stands for the map's label
    after_label: str                          # the lists follow this label; "{label}" too
    count: MacroLine                          # opens a list; its one field is the number of rows
    ordinal: int                              # which of the lists after the label, from 0
    rows: tuple[MacroLine, ...]               # the shapes of a row, preferred first
    filler: MacroLine | None = None           # a line that may stand before the first count line
    row_indent: str = "\t"                    # the indent of an added row

    def __post_init__(self) -> None:
        counted: frozenset[FieldName] = list_shape_fields(self.count)
        if len(counted) != 1:
            raise ValueError(f"the count line `{self.count.pattern}` needs exactly one field")
        if not self.rows:
            raise ValueError("a counted list needs at least one row shape")

    def list_mapped_fields(self) -> frozenset[FieldName]:
        names: set[FieldName] = set()
        for shape in self.rows:
            names.update(list_shape_fields(shape))
        return frozenset(names)

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        return self._read_list(files, map).entries

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        self._refuse_non_decimal_count(files, map)
        editor: RowEditor = self._build_editor(files, map)
        return editor.patch_to_add(values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        asm_file: AsmFile = files.read_file(entry.path)
        editor: RowEditor = self._build_editor(files, entry.map)
        return editor.patch_to_change(asm_file, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        self._refuse_non_decimal_count(files, entry.map)
        asm_file: AsmFile = files.read_file(entry.path)
        editor: RowEditor = self._build_editor(files, entry.map)
        return editor.patch_to_remove(asm_file, entry)

    def _read_list(self, files: ParsedTree, map: MapLabel) -> RowList:
        path: AsmPath = AsmPath(self.file.format(label=map))
        asm_file: AsmFile = files.read_file(path)
        label: str = self.after_label.format(label=map)
        block: CountedBlock = find_counted_block(asm_file, label, self.count, self.ordinal,
                                                 self.filler)
        rows: tuple[Line, ...] = tuple(line for line in block.lines
                                       if not holds_only_local_label(line))
        reader: RowReader = RowReader(path, map, self.rows, (), ())
        entries: list[MappedFields] = reader.read_block(rows)
        return RowList(path, block.count_line, entries, self.row_indent)

    def _build_editor(self, files: ParsedTree, map: MapLabel) -> RowEditor:
        count_field: FieldName = self._find_count_field()
        derived_head_args: dict[FieldName, HeadValue] = {count_field: _render_row_count}
        read_list: Callable[[], RowList] = partial(self._read_list, files, map)
        return RowEditor(self.count, self.rows, None, derived_head_args, read_list)

    def _find_count_field(self) -> FieldName:
        (count_field,) = list_shape_fields(self.count)
        return count_field

    def _refuse_non_decimal_count(self, files: ParsedTree, map: MapLabel) -> None:
        """Refuse a count that writing the number of rows over would lose."""
        current: RowList = self._read_list(files, map)
        count_line: Line = current.head_line
        spans: dict[FieldName, Span] | None = self.count.read_args(current.path, count_line)
        assert spans is not None, "the count line was found by reading it"
        written: SourceText = spans[self._find_count_field()].text
        if not written.isdecimal():
            raise MappingRefused(f"{current.path}:{count_line.number}: no row is added or removed "
                                 f"under a count that is not a decimal number: {written}")


def _render_row_count(rows: Sequence[FieldValues]) -> SourceText:
    count: str = str(len(rows))
    return SourceText(count)
