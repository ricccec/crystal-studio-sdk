"""Changing, removing and rewriting one map's entry of a label above an `INCBIN`."""

from __future__ import annotations

from typing import NamedTuple

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span
from pret_toolkit.asmedit.linemodel.patches import RemoveLine, ReplaceColumns

from ...contract.files import DataPath, ParsedTree
from ...contract.names import MapLabel
from ..mapping import (MAP_FIELD, DeleteFile, FilePatch, MappedFields, MappingRefused,
                       WriteFile)
from ..rows.row_edits import build_file_patches, strip_values
from ..rows.row_lines import find_blank_line_above
from .incbins import list_naming_incbins, list_stacked_labels
from .new_labels import fill_map_template, refuse_taken_label, refuse_unwritable_label
from .sections import SectionLine, find_enclosing_section, list_section_lines


class CurrentEntry(NamedTuple):
    """One map's entry as its lines read now, without a problem."""

    asm_file: AsmFile
    reading: MappedFields
    label_line: Line
    included: Line                            # the `INCBIN` line
    written: SourceText                       # the path `included` writes
    source: DataPath                          # the file that path is built from


def patch_entry_change(current: CurrentEntry, label_template: str,
                       changed: FieldValues) -> list[FilePatch]:
    stripped: dict[FieldName, SourceText] = strip_values(changed)
    _refuse_fixed_values(current.reading, stripped)
    new_name: SourceText | None = stripped.get(MAP_FIELD)
    if new_name is None or new_name == current.reading.map:
        return []
    new_map: MapLabel = MapLabel(new_name)
    refuse_unwritable_label(new_map)
    new_label: str = fill_map_template(label_template, new_map)
    refuse_taken_label(current.asm_file, new_label)
    span: Span = current.reading.spans[MAP_FIELD]
    renaming: ReplaceColumns = ReplaceColumns(span.line, span.start, span.end, new_name)
    return build_file_patches(current.asm_file.path, [renaming])


def _refuse_fixed_values(reading: MappedFields, changed: FieldValues) -> None:
    """Refuse a field the entry does not have, and another value for one that is not written."""
    for name, value in changed.items():
        if name not in reading.values:
            raise MappingRefused(f"{name} is no field of the entry of {reading.map}")
        if name != MAP_FIELD and value != reading.values[name]:
            raise MappingRefused(f"{name} of {reading.map} is {reading.values[name]}, and is "
                                 "not changed by editing the entry")


def patch_entry_removal(current: CurrentEntry, new_file: str,
                        new_section: str) -> list[FilePatch]:
    """Take the entry's label, and with the last label its `INCBIN`, its own file and a section
    made for the map."""
    label_removal: RemoveLine = RemoveLine(current.label_line.id)
    if len(list_stacked_labels(current.asm_file, current.included)) > 1:
        return build_file_patches(current.asm_file.path, [label_removal])
    removed: list[Line] = [current.label_line, current.included]
    blank: Line | None = find_blank_line_above(current.asm_file, current.label_line)
    if blank is not None:
        removed.append(blank)
    section_lines: list[Line] = _list_emptied_section_lines(current, new_section, removed)
    removals: list[RemoveLine] = [RemoveLine(line.id) for line in [*removed, *section_lines]]
    patches: list[FilePatch] = build_file_patches(current.asm_file.path, removals)
    if _owns_file(current, new_file):
        deletion: DeleteFile = DeleteFile()
        file_removal: FilePatch = FilePatch(current.source, deletion)
        patches.append(file_removal)
    return patches


def _list_emptied_section_lines(current: CurrentEntry, new_section: str,
                                removed: list[Line]) -> list[Line]:
    """The `SECTION` line, and a blank line above it, of a section made for the map that holds
    no code once `removed` are gone."""
    if not new_section:
        return []
    section: SectionLine | None = find_enclosing_section(current.asm_file, current.label_line.id)
    assert section is not None, "an entry without a problem is held by a section"
    if section.name != fill_map_template(new_section, current.reading.map):
        return []
    removed_ids: set[LineId] = {line.id for line in removed}
    held: tuple[Line, ...] = list_section_lines(current.asm_file, section)
    if any(line.code.strip() for line in held if line.id not in removed_ids):
        return []
    blank: Line | None = find_blank_line_above(current.asm_file, section.line)
    return [section.line] if blank is None else [section.line, blank]


def _owns_file(current: CurrentEntry, new_file: str) -> bool:
    """Whether the file is the one named after the map and no other line includes it."""
    named_after_map: str = fill_map_template(new_file, current.reading.map)
    return current.source == named_after_map and not _list_other_naming_lines(current)


def _list_other_naming_lines(current: CurrentEntry) -> list[Line]:
    """The lines beside the entry's `INCBIN` that include its file, built or not."""
    paths: tuple[SourceText, DataPath] = (current.written, current.source)
    naming: list[Line] = list_naming_incbins(current.asm_file, paths)
    return [line for line in naming if line.id != current.included.id]


def patch_file_rewrite(files: ParsedTree, current: CurrentEntry,
                       content: bytes) -> list[FilePatch]:
    _refuse_shared_file(current)
    if files.read_content(current.source) == content:
        return []
    written: WriteFile = WriteFile(content)
    rewrite: FilePatch = FilePatch(current.source, written)
    return [rewrite]


def _refuse_shared_file(current: CurrentEntry) -> None:
    stacked: list[Line] = list_stacked_labels(current.asm_file, current.included)
    others: list[str] = [line.defined_labels[0] for line in stacked
                         if line.id != current.label_line.id]
    if others:
        raise MappingRefused(f"{current.source} is shared with {', '.join(others)}: rewriting "
                             "it would change them too")
    naming: list[Line] = _list_other_naming_lines(current)
    if naming:
        raise MappingRefused(f"{current.asm_file.path}:{naming[0].number}: this line includes "
                             f"{current.source} too: rewriting it would change both")
