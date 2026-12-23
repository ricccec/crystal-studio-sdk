"""The constant that names a map where its label does not."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText

from ...contract.names import MapLabel
from ..parsed_tree import ParsedTree
from ..tables.table import Table


class MapConstants(Protocol):
    def find_constant(self, files: ParsedTree, map: MapLabel) -> SourceText: ...


@dataclass(frozen=True)
class HeadConstants(MapConstants):
    heads: Table                              # head-only
    field: FieldName                          # the head's field that holds the constant

    def find_constant(self, files: ParsedTree, map: MapLabel) -> SourceText:
        raise NotImplementedError
