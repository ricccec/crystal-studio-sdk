"""The entries of several mappings one after the other, each part fixing some fields."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText

from ..contract.files import ParsedTree
from ..contract.names import MapLabel
from .mapping import EntityFieldMapping, FilePatch, MappedFields, MappingRefused
from .rows.row_edits import strip_values

ConcatPart: TypeAlias = tuple[EntityFieldMapping, FieldValues]    # a mapping and the fields it fixes

#: The fixed values of one part, in a form that can be counted.
_FixedItems: TypeAlias = frozenset[tuple[FieldName, SourceText]]


class Concat(EntityFieldMapping):
    def __init__(self, *parts: ConcatPart) -> None:
        stripped: list[ConcatPart] = [(mapping, strip_values(fixed)) for mapping, fixed in parts]
        _refuse_unfit_parts(stripped)
        self._parts: tuple[ConcatPart, ...] = tuple(stripped)

    def list_mapped_fields(self) -> frozenset[FieldName]:
        names: set[FieldName] = set()
        for mapping, fixed in self._parts:
            names.update(mapping.list_mapped_fields(), fixed)
        return frozenset(names)

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        entries: list[MappedFields] = []
        for mapping, fixed in self._parts:
            of_part: list[MappedFields] = mapping.read_entries(files, map)
            entries.extend(_add_fixed_values(entry, fixed) for entry in of_part)
        return entries

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        mapping, fixed = self._find_part(values)
        part_values: FieldValues = _drop_fields(values, fixed)
        return mapping.patch_to_add(files, map, part_values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        mapping, fixed = self._find_part_of_entry(entry)
        _refuse_moved_fields(entry, changed, fixed)
        part_entry: MappedFields = _drop_fixed_values(entry, fixed)
        part_changes: FieldValues = _drop_fields(changed, fixed)
        return mapping.patch_to_change(files, part_entry, part_changes)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        mapping, fixed = self._find_part_of_entry(entry)
        part_entry: MappedFields = _drop_fixed_values(entry, fixed)
        return mapping.patch_to_remove(files, part_entry)

    def _find_part_of_entry(self, entry: MappedFields) -> ConcatPart:
        if entry.problem:
            raise MappingRefused(f"no part can be told for a row that cannot be read: "
                                 f"{entry.problem}")
        return self._find_part(entry.values)

    def _find_part(self, values: FieldValues) -> ConcatPart:
        """The part whose fixed values `values` holds."""
        given: dict[FieldName, SourceText] = strip_values(values)
        for part in self._parts:
            _, fixed = part
            if all(given.get(name) == text for name, text in fixed.items()):
                return part
        known: list[str] = [str(dict(fixed)) for _, fixed in self._parts]
        raise MappingRefused(f"the values name no part; the parts fix {', '.join(known)}")


def _refuse_unfit_parts(parts: Sequence[ConcatPart]) -> None:
    """Raise `ValueError` unless each part can be told from the others by its fixed values."""
    name_sets: set[frozenset[FieldName]] = {frozenset(fixed) for _, fixed in parts}
    if len(name_sets) != 1 or frozenset() in name_sets:
        raise ValueError("a concat needs parts that all fix the same fields, at least one")
    distinct: set[_FixedItems] = {frozenset(fixed.items()) for _, fixed in parts}
    if len(distinct) != len(parts):
        raise ValueError("two parts of a concat fix the same values")
    (fixed_names,) = name_sets
    for mapping, _ in parts:
        mapped: frozenset[FieldName] = mapping.list_mapped_fields() & fixed_names
        if mapped:
            raise ValueError(f"a part maps a field that the parts fix: {', '.join(sorted(mapped))}")


def _add_fixed_values(entry: MappedFields, fixed: FieldValues) -> MappedFields:
    if entry.problem:
        return entry
    values: FieldValues = {**entry.values, **fixed}
    return replace(entry, values=values)


def _drop_fields(values: FieldValues, fixed: FieldValues) -> FieldValues:
    return {name: value for name, value in values.items() if name not in fixed}


def _drop_fixed_values(entry: MappedFields, fixed: FieldValues) -> MappedFields:
    values: FieldValues = _drop_fields(entry.values, fixed)
    return replace(entry, values=values)


def _refuse_moved_fields(entry: MappedFields, changed: FieldValues, fixed: FieldValues) -> None:
    """Refuse a change that gives a fixed field another value: it would belong to another part."""
    given: dict[FieldName, SourceText] = strip_values(changed)
    moved: list[FieldName] = sorted(name for name in given.keys() & fixed.keys()
                                    if given[name] != fixed[name])
    if moved:
        raise MappingRefused(f"{entry.path}: {', '.join(moved)}: fixed by the part that holds the "
                             f"row, which no change moves")
