"""One asm file per map, built by the `INCLUDE` line that names it."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree


@dataclass(frozen=True)
class FileSet(EntityFieldMapping):
    file: str                                 # "{label}" stands for the map: its file
    listing: str                              # the file whose INCLUDE lines build them
    template: str                             # a new file's text; "{label}" stands for the map
    section_field: FieldName                  # the name of the SECTION the INCLUDE is in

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
