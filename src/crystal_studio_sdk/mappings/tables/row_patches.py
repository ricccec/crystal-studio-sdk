"""Adding, changing and removing one row of a list, with the head arguments computed from the rows.

A head argument is written only when the edit moves its computed value, so a head that was
already wrong stays as it is after an edit that touches nothing it is computed from.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.variants import MacroVariants, VariantRead
from pret_toolkit.asmedit.linemodel.patches import (
    InsertLinesAfter,
    RemoveLine,
    ReplaceColumns,
    TextPatch,
)

from ..mapping import FilePatch, MappedFields, MappingRefused
from .head_values import HeadValue, compute_moved_head_args
from .list_block import opens_with_label
from .row_order import RowOrder, find_ordered_position, stand_in_order

#: The values the readable rows of a list will hold once an edit is made.
_ListValuesAfterEdit: TypeAlias = Callable[[Sequence[MappedFields]], list[FieldValues]]


@dataclass(frozen=True)
class RowList:
    """The list of one map: its file, its head line and the entries under it."""

    path: AsmPath
    head_line: Line
    entries: list[MappedFields]


@dataclass(frozen=True)
class RowEditor:
    """What adding, changing or removing a row of one map's list takes."""

    head: MacroLine
    rows: tuple[MacroLine, ...]
    order: RowOrder | None
    derived_head_args: Mapping[FieldName, HeadValue]
    read_list: Callable[[], RowList]

    def patch_to_add(self, values: FieldValues) -> list[FilePatch]:
        current: RowList = self.read_list()
        row: RawLine = self._render_new_row(current.head_line, values)
        new_values: dict[FieldName, SourceText] = _strip_values(values)
        position: int = self._find_new_row_position(current, new_values)
        preceding: list[MappedFields] = current.entries[:position]
        anchor: LineId = preceding[-1].line if preceding else current.head_line.id
        insertion: InsertLinesAfter = InsertLinesAfter(anchor, (row,))
        readable_preceding: int = sum(1 for entry in preceding if not entry.problem)
        list_values_after: _ListValuesAfterEdit = partial(
            _list_values_after_addition, position=readable_preceding, new_values=new_values)
        head_patches: list[ReplaceColumns] = self._list_head_patches(list_values_after)
        return _build_file_patches(current.path, [insertion, *head_patches])

    def patch_to_change(self, asm_file: AsmFile, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        line: Line = _find_editable_line(asm_file, entry)
        row_patch: ReplaceColumns | None = self._patch_changed_row(line, entry, changed)
        stripped: dict[FieldName, SourceText] = _strip_values(changed)
        new_values: FieldValues = {**entry.values, **stripped}
        self._refuse_reordering(entry, new_values)
        list_values_after: _ListValuesAfterEdit = partial(
            _list_values_after_edit, edited=entry.line, new_values=new_values)
        head_patches: list[ReplaceColumns] = self._list_head_patches(list_values_after)
        row_patches: list[ReplaceColumns] = [] if row_patch is None else [row_patch]
        return _build_file_patches(entry.path, [*row_patches, *head_patches])

    def patch_to_remove(self, asm_file: AsmFile, entry: MappedFields) -> list[FilePatch]:
        line: Line = _find_editable_line(asm_file, entry)
        if opens_with_label(line.code):
            raise MappingRefused(f"{entry.path}:{line.number}: removing the row would remove "
                                 "its label")
        removal: RemoveLine = RemoveLine(entry.line)
        list_values_after: _ListValuesAfterEdit = partial(
            _list_values_after_edit, edited=entry.line, new_values=None)
        head_patches: list[ReplaceColumns] = self._list_head_patches(list_values_after)
        return _build_file_patches(entry.path, [removal, *head_patches])

    def _render_new_row(self, head_line: Line, values: FieldValues) -> RawLine:
        """The line of a new row, indented as the head is."""
        indent: str = head_line.code[:len(head_line.code) - len(head_line.code.lstrip())]
        variants: MacroVariants = MacroVariants(*self.rows)
        call: str = variants.render_line(values)
        return RawLine(indent + call)

    def _find_new_row_position(self, current: RowList, new_values: FieldValues) -> int:
        """How many entries of the list a new row of `new_values` follows."""
        order: RowOrder | None = self.order
        if order is None:
            return len(current.entries)
        standing: list[SourceText | None] = [row.values.get(order.field) for row in current.entries]
        position: int | None = find_ordered_position(standing, new_values.get(order.field), order)
        if position is None:
            raise MappingRefused(f"{current.path}: a row is placed by {order.field} only when it and "
                                 f"every row hold one of {', '.join(order.values)}")
        return position

    def _patch_changed_row(self, line: Line, entry: MappedFields,
                           changed: FieldValues) -> ReplaceColumns | None:
        assert entry.variant is not None, "an entry without a problem was read by a shape"
        variants: MacroVariants = MacroVariants(*self.rows)
        current: VariantRead = VariantRead(entry.variant, entry.spans, entry.values)
        return variants.patch_changed_args(line, current, changed)

    def _refuse_reordering(self, entry: MappedFields, new_values: FieldValues) -> None:
        """Refuse new values that move the ordered field and leave the rows out of order."""
        order: RowOrder | None = self.order
        if order is None or new_values.get(order.field) == entry.values.get(order.field):
            return
        ordered: list[SourceText | None] = [
            (new_values if row.line == entry.line else row.values).get(order.field)
            for row in self.read_list().entries]
        if not stand_in_order(ordered, order):
            raise MappingRefused(f"{entry.path}: the rows would not stand in the order "
                                 f"{', '.join(order.values)} of {order.field}")

    def _list_head_patches(self,
                           list_values_after: _ListValuesAfterEdit) -> list[ReplaceColumns]:
        """The patch of the head, if any, once the readable rows hold what `list_values_after`
        gives for them."""
        if not self.derived_head_args:
            return []
        current: RowList = self.read_list()
        readable: list[MappedFields] = [row for row in current.entries if not row.problem]
        before: list[FieldValues] = [row.values for row in readable]
        after: list[FieldValues] = list_values_after(readable)
        moved: dict[FieldName, SourceText] = compute_moved_head_args(
            self.derived_head_args, before, after)
        if not moved:
            return []
        if any(row.problem for row in current.entries):
            raise MappingRefused(f"{current.path}: the head cannot be computed while a row of "
                                 "the list cannot be read")
        patch: ReplaceColumns | None = self.head.patch_changed_args(current.head_line, moved)
        return [] if patch is None else [patch]


def _find_editable_line(asm_file: AsmFile, entry: MappedFields) -> Line:
    if entry.problem:
        raise MappingRefused(f"a row that cannot be read is not edited: {entry.problem}")
    try:
        return asm_file.find_line(entry.line)
    except KeyError as gone:
        raise MappingRefused(f"{entry.path}: the line of the row is no longer in the file") from gone


def _strip_values(values: FieldValues) -> dict[FieldName, SourceText]:
    return {name: SourceText(value.strip()) for name, value in values.items()}


def _list_values_after_addition(rows: Sequence[MappedFields], position: int,
                                new_values: FieldValues) -> list[FieldValues]:
    """The values of `rows` once a row of `new_values` stands after `position` of them."""
    after: list[FieldValues] = [row.values for row in rows]
    after.insert(position, new_values)
    return after


def _list_values_after_edit(rows: Sequence[MappedFields], edited: LineId,
                            new_values: FieldValues | None) -> list[FieldValues]:
    """The values of `rows` once the row on line `edited` holds `new_values`, or is gone when
    there are none."""
    after: list[FieldValues] = []
    for row in rows:
        if row.line != edited:
            after.append(row.values)
        elif new_values is not None:
            after.append(new_values)
    return after


def _build_file_patches(path: AsmPath, patches: Sequence[TextPatch]) -> list[FilePatch]:
    return [FilePatch(path, patch) for patch in patches]
