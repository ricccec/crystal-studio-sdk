"""A line with the number of rows, then the rows, as one of several such lists after a label."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree
from ..rows.row_lines import holds_only_local_label
from ..rows.row_reader import RowReader, list_shape_fields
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
        path: AsmPath = AsmPath(self.file.format(label=map))
        asm_file: AsmFile = files.read_file(path)
        label: str = self.after_label.format(label=map)
        block: CountedBlock = find_counted_block(asm_file, label, self.count, self.ordinal,
                                                 self.filler)
        rows: tuple[Line, ...] = tuple(line for line in block.lines
                                       if not holds_only_local_label(line))
        reader: RowReader = RowReader(path, map, self.rows, (), ())
        return reader.read_block(rows)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise NotImplementedError
