"""One asm file per map, built by the `INCLUDE` line that names it."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span
from pret_toolkit.asmedit.linemodel.patches import InsertLinesAfter, RemoveLine

from ...contract.files import DataPath, ParsedTree
from ...contract.names import MapLabel
from ...contract.reads import Unreadable
from ..mapping import (MAP_FIELD, DeleteFile, EntityFieldMapping, FilePatch, MappedFields,
                       MappingRefused, WriteFile, build_problem_entry)
from ..rows.row_edits import (build_file_patches, find_editable_line, find_indent,
                              refuse_unknown_fields, strip_values)
from ..rows.row_lines import find_line_word, opens_with_label
from .new_labels import (LABEL_PLACEHOLDER, build_map_name_span, fill_map_template,
                         refuse_unwritable_label)
from .quoted import list_naming_lines, read_quoted_argument
from .sections import (SectionLine, SectionName, find_enclosing_section, find_last_code_line,
                       find_named_section)

_INCLUDE_WORD: str = "INCLUDE"
_PATH_FIELD: FieldName = FieldName("path")
_INCLUDE: MacroLine = MacroLine(f"{_INCLUDE_WORD} {{path}}")


@dataclass(frozen=True)
class FileSet(EntityFieldMapping):
    file: str                                 # "{label}" stands for the map: its file
    listing: str                              # the file whose INCLUDE lines build them
    template: str                             # a new file's text; "{label}" stands for the map
    section_field: FieldName                  # the name of the SECTION the INCLUDE is in

    def __post_init__(self) -> None:
        if LABEL_PLACEHOLDER not in self.file:
            raise ValueError(f"`{self.file}` does not name a map with {LABEL_PLACEHOLDER}")
        if self.section_field == MAP_FIELD:
            raise ValueError(f"the section needs a name other than {MAP_FIELD}")

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return frozenset({MAP_FIELD, self.section_field})

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        path: AsmPath = AsmPath(self.listing)
        asm_file: AsmFile = files.read_file(path)
        map_file: DataPath = self._name_map_file(map)
        included: Span = _find_entry_path(asm_file, map_file, map)
        line: Line = asm_file.find_line(included.line)
        if not files.has_file(map_file):
            missing: MappedFields = build_problem_entry(map, path, line,
                                                        f"there is no file {map_file}")
            return [missing]
        section: SectionLine | None = find_enclosing_section(asm_file, line.id)
        if section is None:
            outside: MappedFields = build_problem_entry(
                map, path, line, "no SECTION that can be read holds the line")
            return [outside]
        map_span: Span = build_map_name_span(path, line.id, self.file, included.start, map)
        values: dict[FieldName, SourceText] = {MAP_FIELD: map_span.text,
                                               self.section_field: section.span.text}
        spans: dict[FieldName, Span] = {MAP_FIELD: map_span, self.section_field: section.span}
        entry: MappedFields = MappedFields(map, path, line.id, values, spans, None)
        return [entry]

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        stripped: dict[FieldName, SourceText] = strip_values(values)
        if stripped.get(MAP_FIELD) != map:
            raise MappingRefused(f"the file of the map {map} is added with {MAP_FIELD} {map}")
        refuse_unwritable_label(map)
        path: AsmPath = AsmPath(self.listing)
        refuse_unknown_fields(stripped, self.list_mapped_fields(), path)
        asm_file: AsmFile = files.read_file(path)
        section: SectionLine = self._find_asked_section(asm_file, stripped)
        map_file: DataPath = self._name_map_file(map)
        _refuse_taken_file(files, asm_file, map_file)
        insertion: InsertLinesAfter = _build_include_insertion(asm_file, section, map_file)
        text: str = fill_map_template(self.template, map)
        new_file: WriteFile = WriteFile(text.encode("utf-8"))
        listing_patch: FilePatch = FilePatch(path, insertion)
        file_patch: FilePatch = FilePatch(map_file, new_file)
        return [listing_patch, file_patch]

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        reading: MappedFields = self._read_current_entry(files, entry)
        stripped: dict[FieldName, SourceText] = strip_values(changed)
        refuse_unknown_fields(stripped, self.list_mapped_fields(), reading.path)
        for name, value in stripped.items():
            if value != reading.values[name]:
                raise MappingRefused(f"{name} of {reading.map} is {reading.values[name]}, and "
                                     "is not changed by editing the entry")
        return []

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        reading: MappedFields = self._read_current_entry(files, entry)
        asm_file: AsmFile = files.read_file(reading.path)
        map_file: DataPath = self._name_map_file(reading.map)
        _refuse_other_naming_line(asm_file, reading, map_file)
        line_removal: RemoveLine = RemoveLine(reading.line)
        deletion: DeleteFile = DeleteFile()
        file_removal: FilePatch = FilePatch(map_file, deletion)
        listing_patches: list[FilePatch] = build_file_patches(reading.path, [line_removal])
        return [*listing_patches, file_removal]

    def _name_map_file(self, map: MapLabel) -> DataPath:
        return DataPath(fill_map_template(self.file, map))

    def _find_asked_section(self, asm_file: AsmFile, values: FieldValues) -> SectionLine:
        asked: SourceText | None = values.get(self.section_field)
        if asked is None:
            raise MappingRefused(f"{self.section_field} is needed: the name of a section of "
                                 f"{asm_file.path}")
        name: SectionName = SectionName(asked)
        section: SectionLine | None = find_named_section(asm_file, name)
        if section is None:
            raise MappingRefused(f"{asm_file.path} has no SECTION \"{name}\"")
        return section

    def _read_current_entry(self, files: ParsedTree, entry: MappedFields) -> MappedFields:
        """Read `entry` again from its line. Raise `MappingRefused` when it has a problem, when
        its line is gone or includes another file, or when it now reads with a problem."""
        asm_file: AsmFile = files.read_file(entry.path)
        line: Line = find_editable_line(asm_file, entry)
        map_file: DataPath = self._name_map_file(entry.map)
        included: Span | None = _read_plain_include(entry.path, line)
        if included is None or included.text != map_file:
            raise MappingRefused(f"{entry.path}:{line.number}: the line no longer includes "
                                 f"{map_file}")
        reading: MappedFields = self.read_entries(files, entry.map)[0]
        if reading.problem:
            raise MappingRefused(f"an entry that cannot be read is not edited: {reading.problem}")
        return reading


def _opens_with_include(line: Line) -> bool:
    """Whether `line` is an `INCLUDE` in capitals with no label before it."""
    return find_line_word(line.code) == _INCLUDE_WORD and not opens_with_label(line.code)


def _read_plain_include(path: AsmPath, line: Line) -> Span | None:
    """The span of the path `line` includes, None when it is no plain `INCLUDE "path"`."""
    if not _opens_with_include(line):
        return None
    return read_quoted_argument(_INCLUDE, path, line, _PATH_FIELD)


def _find_entry_path(asm_file: AsmFile, map_file: DataPath, map: MapLabel) -> Span:
    """The path of the one plain `INCLUDE` line of `map_file`, macro definitions left out."""
    found: list[Span] = []
    for line in asm_file.get_lines(LineScope.OUTSIDE_MACROS):
        included: Span | None = _read_plain_include(asm_file.path, line)
        if included is not None and included.text == map_file:
            found.append(included)
    if not found:
        raise Unreadable(f"{asm_file.path}: no INCLUDE line builds {map_file} of the map {map}")
    if len(found) > 1:
        places: list[str] = [f"{asm_file.path}:{asm_file.find_line(span.line).number}"
                             for span in found]
        raise Unreadable(f"{' and '.join(places)} both include {map_file} of the map {map}")
    return found[0]


def _refuse_taken_file(files: ParsedTree, asm_file: AsmFile, map_file: DataPath) -> None:
    if files.has_file(map_file):
        raise MappingRefused(f"{map_file} is there already")
    naming: list[Line] = list_naming_lines(asm_file, _INCLUDE_WORD, (map_file,))
    if naming:
        raise MappingRefused(f"{asm_file.path}:{naming[0].number}: this line already includes "
                             f"{map_file}")


def _refuse_other_naming_line(asm_file: AsmFile, reading: MappedFields,
                              map_file: DataPath) -> None:
    naming: list[Line] = list_naming_lines(asm_file, _INCLUDE_WORD, (map_file,))
    others: list[Line] = [line for line in naming if line.id != reading.line]
    if others:
        raise MappingRefused(f"{asm_file.path}:{others[0].number}: this line includes "
                             f"{map_file} too: deleting the file would break it")


def _build_include_insertion(asm_file: AsmFile, section: SectionLine,
                             map_file: DataPath) -> InsertLinesAfter:
    """After the section's last code, indented as the file's last plain `INCLUDE`."""
    lines: tuple[Line, ...] = asm_file.get_lines(LineScope.OUTSIDE_MACROS)
    included: list[Line] = [line for line in lines if _opens_with_include(line)]
    if not included:
        raise MappingRefused(f"{asm_file.path}: there is no INCLUDE to take an indent from")
    indent: str = find_indent(included[-1])
    added: RawLine = RawLine(f'{indent}{_INCLUDE_WORD} "{map_file}"')
    last: Line = find_last_code_line(asm_file, section)
    insertion: InsertLinesAfter = InsertLinesAfter(last.id, (added,))
    return insertion
