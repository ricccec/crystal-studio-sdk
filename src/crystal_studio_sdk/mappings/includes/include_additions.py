"""Adding one map's entry: its label, its `INCBIN` and the file that names, in a section."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.patches import InsertLinesAfter

from ...contract.names import MapLabel
from ..mapping import MAP_FIELD, FilePatch, MappingRefused, WriteFile
from ..parsed_tree import DataPath, ParsedTree
from ..rows.row_edits import find_indent, strip_values
from ..rows.row_lines import find_blank_line_above, find_line_word
from .incbins import list_incbin_lines, list_naming_lines, list_stacked_labels
from .new_labels import fill_map_template, refuse_taken_label, refuse_unwritable_label
from .sections import SectionLine, SectionName, find_named_section, list_section_lines

_WHOLE_NUMBER: re.Pattern[str] = re.compile(r"[0-9]+")
_NEW_SECTION_TYPE: str = "ROMX"
_END_SECTION_WORD: str = "endsection"
_BLANK_LINE: RawLine = RawLine("")


@dataclass(frozen=True)
class EntryAdder:
    """What adding the entry of one map takes."""

    file: AsmPath
    label: str
    provides: FieldName
    section_field: FieldName
    new_file: str
    built_suffix: str
    new_section: str

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        stripped: dict[FieldName, SourceText] = strip_values(values)
        if stripped.get(MAP_FIELD) != map:
            raise MappingRefused(f"the entry of the map {map} is added with {MAP_FIELD} {map}")
        refuse_unwritable_label(map)
        asm_file: AsmFile = files.read_file(self.file)
        source: DataPath = DataPath(fill_map_template(self.new_file, map))
        written: SourceText = SourceText(source + self.built_suffix)
        _refuse_included_file(asm_file, (written, source), map)
        self._refuse_unknown_fields(stripped)
        size: int = self._read_size(stripped)
        label: str = fill_map_template(self.label, map)
        refuse_taken_label(asm_file, label)
        entry_texts: tuple[RawLine, ...] = _build_entry_lines(asm_file, label, written)
        insertion: InsertLinesAfter = self._build_entry_insertion(asm_file, map, stripped,
                                                            entry_texts)
        file_patches: list[FilePatch] = _patch_new_file(files, source, size)
        table_patch: FilePatch = FilePatch(self.file, insertion)
        return [table_patch, *file_patches]

    def _refuse_unknown_fields(self, values: FieldValues) -> None:
        fields: tuple[FieldName, ...] = (MAP_FIELD, self.provides, self.section_field)
        unknown: list[FieldName] = [name for name in values if name not in fields]
        if unknown:
            raise MappingRefused(f"{', '.join(unknown)}: no field of an entry of {self.file}")

    def _read_size(self, values: FieldValues) -> int:
        text: SourceText = values.get(self.provides, SourceText(""))
        if _WHOLE_NUMBER.fullmatch(text) is None or int(text) == 0:
            raise MappingRefused(f"{self.provides} is the size of the new file, a whole number "
                                 f"above 0, not `{text}`")
        return int(text)

    def _build_entry_insertion(self, asm_file: AsmFile, map: MapLabel, values: FieldValues,
                               entry_texts: tuple[RawLine, ...]) -> InsertLinesAfter:
        """Into the section `values` names, or into one made for the map."""
        own_name: SectionName | None = None
        if self.new_section:
            own_name = SectionName(fill_map_template(self.new_section, map))
        asked: SourceText | None = values.get(self.section_field)
        name: SectionName | None = own_name if asked is None else SectionName(asked)
        if name is None:
            raise MappingRefused(f"{self.section_field} is needed: the name of a section of "
                                 f"{self.file}")
        section: SectionLine | None = find_named_section(asm_file, name)
        if section is not None:
            return _build_insertion_in_section(asm_file, section, entry_texts)
        if name != own_name:
            raise MappingRefused(f"{self.file} has no SECTION \"{name}\"")
        return _build_insertion_in_new_section(asm_file, name, entry_texts)


def _refuse_included_file(asm_file: AsmFile, paths: tuple[SourceText, DataPath],
                          map: MapLabel) -> None:
    naming: list[Line] = list_naming_lines(asm_file, paths)
    if naming:
        raise MappingRefused(f"{asm_file.path}:{naming[0].number}: this line already includes "
                             f"the file a new map {map} would get")


def _build_entry_lines(asm_file: AsmFile, label: str,
                       written: SourceText) -> tuple[RawLine, ...]:
    """The label and `INCBIN` lines, indented as the file's last `INCBIN`."""
    lines: tuple[Line, ...] = asm_file.get_lines(LineScope.OUTSIDE_MACROS)
    included: list[Line] = list_incbin_lines(lines)
    if not included:
        raise MappingRefused(f"{asm_file.path}: there is no INCBIN to take an indent from")
    indent: str = find_indent(included[-1])
    return RawLine(f"{label}:"), RawLine(f'{indent}INCBIN "{written}"')


def _build_insertion_in_section(asm_file: AsmFile, section: SectionLine,
                                entry_texts: tuple[RawLine, ...]) -> InsertLinesAfter:
    """After the section's last code, apart from the entry above when its entries are."""
    held: tuple[Line, ...] = list_section_lines(asm_file, section)
    coded: list[Line] = [line for line in held if line.code.strip()]
    last: Line = coded[-1] if coded else section.line
    added: tuple[RawLine, ...] = entry_texts
    if _sets_entries_apart(asm_file, held):
        added = (_BLANK_LINE, *entry_texts)
    insertion: InsertLinesAfter = InsertLinesAfter(last.id, added)
    return insertion


def _sets_entries_apart(asm_file: AsmFile, held: tuple[Line, ...]) -> bool:
    """Whether a blank line stands above the first label of the last `INCBIN` of `held`."""
    included: list[Line] = list_incbin_lines(held)
    if not included:
        return False
    labels: list[Line] = list_stacked_labels(asm_file, included[-1])
    return bool(labels) and find_blank_line_above(asm_file, labels[0]) is not None


def _build_insertion_in_new_section(asm_file: AsmFile, name: SectionName,
                                    entry_texts: tuple[RawLine, ...]) -> InsertLinesAfter:
    """After the file's last code, so before an `ENDSECTION` that closes the file."""
    coded: list[Line] = [line for line in asm_file.lines
                         if line.code.strip()
                         and find_line_word(line.code).lower() != _END_SECTION_WORD]
    section_text: RawLine = RawLine(f'SECTION "{name}", {_NEW_SECTION_TYPE}')
    added: tuple[RawLine, ...] = (_BLANK_LINE, section_text, *entry_texts)
    insertion: InsertLinesAfter = InsertLinesAfter(coded[-1].id, added)
    return insertion


def _patch_new_file(files: ParsedTree, source: DataPath, size: int) -> list[FilePatch]:
    """A file of `size` zero bytes; none when a file of that size is there already."""
    if not files.has_file(source):
        zeros: WriteFile = WriteFile(bytes(size))
        new_file_patch: FilePatch = FilePatch(source, zeros)
        return [new_file_patch]
    found: int = files.measure_file(source)
    if found != size:
        raise MappingRefused(f"{source} is there already and holds {found} bytes, not {size}")
    return []
