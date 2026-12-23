"""A table of labels above the `INCBIN` of each file, where several labels can share one file."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues

from ...contract.names import MapLabel
from ..mapping import EntityFieldMapping, FilePatch, MappedFields
from ..parsed_tree import ParsedTree


@dataclass(frozen=True)
class IncludeTable(EntityFieldMapping):
    file: str                                 # the file the labels and INCBINs are in
    label: str                                # "{label}" stands for the map: the entry's label
    provides: FieldName                       # the included file's size in bytes
    section_field: FieldName                  # the name of the entry's SECTION
    new_file: str                             # "{label}" stands for the map: a new map's file
    built_suffix: str = ""                    # what the INCBIN adds to that file's path
    new_section: str = ""                     # a section that may be made; "": never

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
