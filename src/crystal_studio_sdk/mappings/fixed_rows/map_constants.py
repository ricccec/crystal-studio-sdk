"""The constant that names a map where its label does not."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText

from ...contract.files import ParsedTree
from ...contract.names import MapLabel
from ...contract.reads import Unreadable
from ..tables.table import Table


class MapConstants(Protocol):
    def find_constant(self, files: ParsedTree, map: MapLabel) -> SourceText: ...


@dataclass(frozen=True)
class HeadConstants(MapConstants):
    heads: Table                              # head-only
    field: FieldName                          # the head's field that holds the constant

    def __post_init__(self) -> None:
        if self.heads.rows:
            raise ValueError("the constants of maps are read from a head-only table")
        if self.field not in self.heads.list_mapped_fields():
            raise ValueError(f"`{self.heads.head.pattern}` does not map the field {self.field}")

    def find_constant(self, files: ParsedTree, map: MapLabel) -> SourceText:
        (entry,) = self.heads.read_entries(files, map)
        if entry.problem:
            raise Unreadable(entry.problem)
        return entry.values[self.field]
