"""Adding, changing and removing the head line of a list that has no rows."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import RawLine
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldValues
from pret_toolkit.asmedit.linemodel.patches import InsertLinesAfter, RemoveLine, ReplaceColumns

from ...contract.names import MapLabel
from ..mapping import MAP_FIELD, FilePatch, MappedFields, MappingRefused
from ..rows.row_edits import (
    build_file_patches,
    find_editable_line,
    find_indent,
    patch_row_args,
    refuse_labelled_removal,
)
from .list_block import HeadLine, list_block_lines, read_head_lines, select_lines_naming_map


@dataclass(frozen=True)
class HeadEditor:
    """What adding, changing or removing one map's head line takes."""

    head: MacroLine
    after_label: str | None
    ends: tuple[str, ...]
    map: MapLabel
    read_list_file: Callable[[], AsmFile]

    def patch_to_add(self, values: FieldValues) -> list[FilePatch]:
        self._refuse_head_for_another_map(values)
        asm_file: AsmFile = self.read_list_file()
        heads: list[HeadLine] = read_head_lines(asm_file, self.head)
        naming: list[Line] = select_lines_naming_map(heads, self.map)
        if naming:
            raise MappingRefused(f"{asm_file.path}: a head already names the map {self.map}")
        if not heads:
            raise MappingRefused(f"{asm_file.path}: there is no `{self.head.pattern}` line "
                                 "to add a head after")
        last_head: Line = heads[-1].line
        indent: str = find_indent(last_head)
        call: str = self.head.render_line(values)
        row: RawLine = RawLine(indent + call)
        code_below: list[Line] = self._list_code_lines_below(asm_file, last_head)
        anchor: Line = code_below[-1] if code_below else last_head
        insertion: InsertLinesAfter = InsertLinesAfter(anchor.id, (row,))
        return build_file_patches(asm_file.path, [insertion])

    def patch_to_change(self, asm_file: AsmFile, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        line: Line = find_editable_line(asm_file, entry)
        head_patch: ReplaceColumns | None = patch_row_args((self.head,), line, entry, changed)
        self._refuse_taken_label(asm_file, entry, changed)
        head_patches: list[ReplaceColumns] = [] if head_patch is None else [head_patch]
        return build_file_patches(entry.path, head_patches)

    def patch_to_remove(self, asm_file: AsmFile, entry: MappedFields) -> list[FilePatch]:
        line: Line = find_editable_line(asm_file, entry)
        refuse_labelled_removal(entry.path, line)
        code_below: list[Line] = self._list_code_lines_below(asm_file, line)
        if code_below:
            raise MappingRefused(f"{entry.path}:{code_below[0].number}: removing the head would "
                                 "pass this line to the head above")
        removal: RemoveLine = RemoveLine(entry.line)
        return build_file_patches(entry.path, [removal])

    def _refuse_head_for_another_map(self, values: FieldValues) -> None:
        """Refuse an addition to a list found after a label, or one not naming the map."""
        if self.after_label is not None:
            raise MappingRefused(f"no head is added to the list that follows {self.after_label}")
        if MAP_FIELD not in values or values[MAP_FIELD].strip() != self.map:
            raise MappingRefused(f"the head of the map {self.map} is added with "
                                 f"{MAP_FIELD} {self.map}")

    def _refuse_taken_label(self, asm_file: AsmFile, entry: MappedFields,
                            changed: FieldValues) -> None:
        if MAP_FIELD not in changed:
            return
        label: MapLabel = MapLabel(changed[MAP_FIELD].strip())
        heads: list[HeadLine] = read_head_lines(asm_file, self.head)
        naming: list[Line] = select_lines_naming_map(heads, label)
        if any(line.id != entry.line for line in naming):
            raise MappingRefused(f"{asm_file.path}: a head already names the map {label}")

    def _list_code_lines_below(self, asm_file: AsmFile, head_line: Line) -> list[Line]:
        block: tuple[Line, ...] = list_block_lines(asm_file, head_line, self.head, self.ends)
        return [line for line in block if line.code.strip()]
