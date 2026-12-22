"""One head line and the row lines under it, described by the patterns that read them.

A list declared with no rows is its head line alone, and that line is its one entry.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree
from ..rows.row_reader import RowReader
from .head_edits import HeadEditor
from .head_values import HeadValue
from .list_block import find_head_line, list_block_lines
from .row_order import RowOrder
from .row_patches import RowList, RowEditor


@dataclass(frozen=True)
class Table(EntityFieldMapping):
    file: str                                 # "{label}" stands for the map's label
    head: MacroLine
    rows: tuple[MacroLine, ...]               # the shapes of a row, preferred first; or none
    after_label: str | None = None            # the head is the first one after this label
    ends: tuple[str, ...] = ()                # macro names that end the list
    allow: tuple[str, ...] = ()               # macro names kept inside it and never touched
    unreadable_rows: tuple[str, ...] = ()     # macro names that are rows no shape can read
    order: RowOrder | None = None
    derived_head_args: Mapping[FieldName, HeadValue] = field(
        default_factory=dict[FieldName, HeadValue])

    def __post_init__(self) -> None:
        if self.rows:
            return
        row_settings: dict[str, object] = {
            "order": self.order, "derived_head_args": self.derived_head_args,
            "allow": self.allow, "unreadable_rows": self.unreadable_rows}
        given: list[str] = [name for name, setting in row_settings.items() if setting]
        if given:
            raise ValueError(f"a list with no rows does not take {', '.join(given)}")

    def list_mapped_fields(self) -> frozenset[FieldName]:
        names: set[FieldName] = set()
        for shape in self.rows or (self.head,):
            names.update(placed.name for placed in parse_pattern(shape.pattern).fields)
            names.update(shape.fixed)
        return frozenset(names)

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        if self.rows:
            return self._read_list(files, map).entries
        entry: MappedFields = self._read_head_entry(files, map)
        return [entry]

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        editor: RowEditor | HeadEditor = self._build_editor(files, map)
        return editor.patch_to_add(values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        asm_file: AsmFile = files.read_file(entry.path)
        editor: RowEditor | HeadEditor = self._build_editor(files, entry.map)
        return editor.patch_to_change(asm_file, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        asm_file: AsmFile = files.read_file(entry.path)
        editor: RowEditor | HeadEditor = self._build_editor(files, entry.map)
        return editor.patch_to_remove(asm_file, entry)

    def _build_editor(self, files: ParsedTree, map: MapLabel) -> RowEditor | HeadEditor:
        if not self.rows:
            read_list_file: Callable[[], AsmFile] = partial(self._read_list_file, files, map)
            return HeadEditor(self.head, self.after_label, self.ends, map, read_list_file)
        read_list: Callable[[], RowList] = partial(self._read_list, files, map)
        return RowEditor(self.head, self.rows, self.order, self.derived_head_args, read_list)

    def _read_list_file(self, files: ParsedTree, map: MapLabel) -> AsmFile:
        path: AsmPath = AsmPath(self.file.format(label=map))
        return files.read_file(path)

    def _read_head_entry(self, files: ParsedTree, map: MapLabel) -> MappedFields:
        asm_file: AsmFile = self._read_list_file(files, map)
        head_line: Line = find_head_line(asm_file, self.head, map, self.after_label)
        reader: RowReader = RowReader(asm_file.path, map, (self.head,), (), ())
        return reader.read_row(head_line)

    def _read_list(self, files: ParsedTree, map: MapLabel) -> RowList:
        asm_file: AsmFile = self._read_list_file(files, map)
        head_line: Line = find_head_line(asm_file, self.head, map, self.after_label)
        block: tuple[Line, ...] = list_block_lines(asm_file, head_line, self.head, self.ends)
        reader: RowReader = RowReader(asm_file.path, map, self.rows, self.allow,
                                      self.unreadable_rows)
        entries: list[MappedFields] = reader.read_block(block)
        return RowList(asm_file.path, head_line, entries)
