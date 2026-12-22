"""Changing and removing one row of a list, with the head arguments computed from the rows.

A head argument is written only when the edit moves its computed value, so a head that was
already wrong stays as it is after an edit that touches nothing it is computed from.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.variants import MacroVariants, VariantRead
from pret_toolkit.asmedit.linemodel.patches import RemoveLine, ReplaceColumns, TextPatch

from ..mapping import FilePatch, MappedFields, MappingRefused
from .head_values import HeadValue
from .list_block import opens_with_label
from .row_order import RowOrder


@dataclass(frozen=True)
class RowList:
    """The list of one map: its head line and the entries under it."""

    head_line: Line
    entries: list[MappedFields]


@dataclass(frozen=True)
class RowEditor:
    """What changing or removing a row of one map's list takes."""

    head: MacroLine
    rows: tuple[MacroLine, ...]
    order: RowOrder | None
    derived_head_args: Mapping[FieldName, HeadValue]
    read_list: Callable[[], RowList]

    def patch_to_change(self, asm_file: AsmFile, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        line: Line = _find_editable_line(asm_file, entry)
        row_patch: ReplaceColumns | None = self._patch_changed_row(line, entry, changed)
        stripped: dict[FieldName, SourceText] = {
            name: SourceText(value.strip()) for name, value in changed.items()}
        new_values: FieldValues = {**entry.values, **stripped}
        self._refuse_reordering(entry, new_values)
        head_patches: list[ReplaceColumns] = self._list_head_patches(entry, new_values)
        row_patches: list[ReplaceColumns] = [] if row_patch is None else [row_patch]
        return _build_file_patches(entry, [*row_patches, *head_patches])

    def patch_to_remove(self, asm_file: AsmFile, entry: MappedFields) -> list[FilePatch]:
        line: Line = _find_editable_line(asm_file, entry)
        if opens_with_label(line.code):
            raise MappingRefused(f"{entry.path}:{line.number}: removing the row would remove "
                                 "its label")
        removal: RemoveLine = RemoveLine(entry.line)
        head_patches: list[ReplaceColumns] = self._list_head_patches(entry, None)
        return _build_file_patches(entry, [removal, *head_patches])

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
        if not _stand_in_order(ordered, order):
            raise MappingRefused(f"{entry.path}: the rows would not stand in the order "
                                 f"{', '.join(order.values)} of {order.field}")

    def _list_head_patches(self, entry: MappedFields,
                           new_values: FieldValues | None) -> list[ReplaceColumns]:
        """The patch of the head, if any, once the row of `entry` holds `new_values`, or is
        gone when there are none."""
        if not self.derived_head_args:
            return []
        current: RowList = self.read_list()
        moved: dict[FieldName, SourceText] = self._compute_moved_head_args(
            current.entries, entry.line, new_values)
        if not moved:
            return []
        if any(row.problem for row in current.entries):
            raise MappingRefused(f"{entry.path}: the head cannot be computed while a row of "
                                 "the list cannot be read")
        patch: ReplaceColumns | None = self.head.patch_changed_args(current.head_line, moved)
        return [] if patch is None else [patch]

    def _compute_moved_head_args(self, entries: Sequence[MappedFields], edited: LineId,
                                 new_values: FieldValues | None) -> dict[FieldName, SourceText]:
        """The derived head arguments that differ between the readable rows as they are and
        as they will be."""
        readable: list[MappedFields] = [row for row in entries if not row.problem]
        before: list[FieldValues] = [row.values for row in readable]
        after: list[FieldValues] = []
        for row in readable:
            if row.line != edited:
                after.append(row.values)
            elif new_values is not None:
                after.append(new_values)
        moved: dict[FieldName, SourceText] = {}
        for name, compute_value in self.derived_head_args.items():
            value: SourceText = compute_value(after)
            previous: SourceText = compute_value(before)
            if value != previous:
                moved[name] = value
        return moved


def _find_editable_line(asm_file: AsmFile, entry: MappedFields) -> Line:
    if entry.problem:
        raise MappingRefused(f"a row that cannot be read is not edited: {entry.problem}")
    try:
        return asm_file.find_line(entry.line)
    except KeyError as gone:
        raise MappingRefused(f"{entry.path}: the line of the row is no longer in the file") from gone


def _stand_in_order(values: Sequence[SourceText | None], order: RowOrder) -> bool:
    """Whether every value is one of the order's and none stands before an earlier one."""
    ranks: list[int] = [order.values.index(value) for value in values
                        if value is not None and value in order.values]
    return len(ranks) == len(values) and ranks == sorted(ranks)


def _build_file_patches(entry: MappedFields, patches: Sequence[TextPatch]) -> list[FilePatch]:
    return [FilePatch(entry.path, patch) for patch in patches]
