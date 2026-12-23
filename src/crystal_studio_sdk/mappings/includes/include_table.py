"""A table of labels above the `INCBIN` of each file, where several labels can share one file."""

from __future__ import annotations

from dataclasses import dataclass, replace

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.names import MapLabel
from ..mapping import (MAP_FIELD, EntityFieldMapping, FilePatch, MappedFields,
                       MappingRefused, build_problem_entry)
from ..parsed_tree import DataPath, ParsedTree
from ..rows.row_edits import find_editable_line
from ..rows.row_lines import (find_label_id, holds_only_label, list_lines_after,
                              opens_with_label)
from .incbins import read_included_path
from .include_additions import EntryAdder
from .include_edits import (CurrentEntry, patch_entry_change, patch_entry_removal,
                            patch_file_rewrite)
from .new_labels import LABEL_PLACEHOLDER, fill_map_template
from .sections import SectionLine, find_enclosing_section


class _UnreadEntry(Exception):
    """Why the entry under a label cannot be read, and the line that shows it."""

    def __init__(self, line: Line, reason: str) -> None:
        super().__init__(reason)
        self.line: Line = line
        self.reason: str = reason


@dataclass(frozen=True)
class IncludeTable(EntityFieldMapping):
    file: str                                 # the file the labels and INCBINs are in
    label: str                                # "{label}" stands for the map: the entry's label
    provides: FieldName                       # the included file's size in bytes
    section_field: FieldName                  # the name of the entry's SECTION
    new_file: str                             # "{label}" stands for the map: a new map's file
    built_suffix: str = ""                    # what the INCBIN adds to that file's path
    new_section: str = ""                     # a section that may be made; "": never

    def __post_init__(self) -> None:
        for template in (self.label, self.new_file):
            if LABEL_PLACEHOLDER not in template:
                raise ValueError(f"`{template}` does not name a map with {LABEL_PLACEHOLDER}")
        names: tuple[FieldName, ...] = (MAP_FIELD, self.provides, self.section_field)
        if len(set(names)) < len(names):
            raise ValueError(f"the size, the section and {MAP_FIELD} need three different names, "
                             f"not {self.provides} and {self.section_field}")

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return frozenset({MAP_FIELD, self.provides, self.section_field})

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        path: AsmPath = AsmPath(self.file)
        asm_file: AsmFile = files.read_file(path)
        label: str = fill_map_template(self.label, map)
        label_id: LineId = find_label_id(asm_file, label)
        label_line: Line = asm_file.find_line(label_id)
        try:
            size: int = self._measure_included_file(files, asm_file, label_line)
            section: SectionLine = _require_section(asm_file, label_line)
        except _UnreadEntry as unread:
            problem: MappedFields = build_problem_entry(map, path, unread.line, unread.reason)
            unread_entry: MappedFields = replace(problem, line=label_id)
            return [unread_entry]
        map_span: Span = self._build_map_name_span(path, label_line, label, map)
        size_text: SourceText = SourceText(str(size))
        values: dict[FieldName, SourceText] = {MAP_FIELD: map_span.text,
                                               self.provides: size_text,
                                               self.section_field: section.span.text}
        spans: dict[FieldName, Span] = {MAP_FIELD: map_span, self.section_field: section.span}
        entry: MappedFields = MappedFields(map, path, label_id, values, spans, None)
        return [entry]

    def _measure_included_file(self, files: ParsedTree, asm_file: AsmFile,
                               label_line: Line) -> int:
        """The size of the source file of the `INCBIN` under `label_line`."""
        if not holds_only_label(label_line):
            raise _UnreadEntry(label_line, "the label's line holds more than the label")
        included: Line = _find_included_line(asm_file, label_line)
        written: SourceText = _require_included_path(asm_file.path, included)
        if not written.endswith(self.built_suffix):
            raise _UnreadEntry(included, f"{written} does not end in {self.built_suffix}")
        source: DataPath = self._name_source_file(written)
        if not files.has_file(source):
            raise _UnreadEntry(included, f"there is no file {source}")
        return files.measure_file(source)

    def _name_source_file(self, written: SourceText) -> DataPath:
        """The file that the included path `written` is built from."""
        return DataPath(written.removesuffix(self.built_suffix))

    def _build_map_name_span(self, path: AsmPath, label_line: Line, label: str,
                             map: MapLabel) -> Span:
        """The span of the map's name within `label`."""
        start: int = label_line.code.index(label) + self.label.index(LABEL_PLACEHOLDER)
        name_text: SourceText = SourceText(map)
        return Span(path, label_line.id, start, start + len(map), name_text)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        path: AsmPath = AsmPath(self.file)
        adder: EntryAdder = EntryAdder(path, self.label, self.provides, self.section_field,
                                       self.new_file, self.built_suffix, self.new_section)
        return adder.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        current: CurrentEntry = self._read_current_entry(files, entry)
        return patch_entry_change(current, self.label, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        current: CurrentEntry = self._read_current_entry(files, entry)
        return patch_entry_removal(current, self.new_file, self.new_section)

    def patch_to_rewrite_file(self, files: ParsedTree, entry: MappedFields,
                              content: bytes) -> list[FilePatch]:
        current: CurrentEntry = self._read_current_entry(files, entry)
        return patch_file_rewrite(files, current, content)

    def _read_current_entry(self, files: ParsedTree, entry: MappedFields) -> CurrentEntry:
        """Read `entry` again from its line. Raise `MappingRefused` when it has a problem, when
        its line is gone or names another map, or when it now reads with a problem."""
        asm_file: AsmFile = files.read_file(entry.path)
        label_line: Line = find_editable_line(asm_file, entry)
        label: str = fill_map_template(self.label, entry.map)
        if label not in label_line.defined_labels:
            raise MappingRefused(f"{entry.path}:{label_line.number}: the line no longer holds "
                                 f"the label {label}")
        reading: MappedFields = self.read_entries(files, entry.map)[0]
        if reading.problem:
            raise MappingRefused(f"an entry that cannot be read is not edited: {reading.problem}")
        included: Line = _find_included_line(asm_file, label_line)
        written: SourceText = _require_included_path(asm_file.path, included)
        source: DataPath = self._name_source_file(written)
        return CurrentEntry(asm_file, reading, label_line, included, written, source)


def _find_included_line(asm_file: AsmFile, label_line: Line) -> Line:
    """The first line under `label_line` that is neither blank nor a label alone."""
    for line in list_lines_after(asm_file, label_line.id):
        if line.code.strip() and not holds_only_label(line):
            return line
    raise _UnreadEntry(label_line, "no INCBIN follows the label")


def _require_included_path(path: AsmPath, line: Line) -> SourceText:
    """The path `line` includes, without its quotes."""
    if not opens_with_label(line.code):
        written: SourceText | None = read_included_path(path, line)
        if written is not None:
            return written
    raise _UnreadEntry(line, f'not an `INCBIN "path"` line: {line.code.strip()}')


def _require_section(asm_file: AsmFile, label_line: Line) -> SectionLine:
    section: SectionLine | None = find_enclosing_section(asm_file, label_line.id)
    if section is None:
        raise _UnreadEntry(label_line, "no SECTION that can be read holds the label")
    return section
