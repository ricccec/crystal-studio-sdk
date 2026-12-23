"""The entries of several mappings one after the other, each part fixing some fields."""

from __future__ import annotations

from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ..contract.names import MapLabel
from .mapping import EntityFieldMapping, FilePatch, MappedFields
from .parsed_tree import ParsedTree

ConcatPart: TypeAlias = tuple[EntityFieldMapping, FieldValues]    # a mapping and the fields it fixes


class Concat(EntityFieldMapping):
    def __init__(self, *parts: ConcatPart) -> None:
        self._parts: tuple[ConcatPart, ...] = parts

    def list_mapped_fields(self) -> frozenset[FieldName]:
        raise NotImplementedError

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        raise NotImplementedError

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise NotImplementedError
