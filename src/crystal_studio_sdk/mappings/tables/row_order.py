"""The order the rows of a list have to stand in."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText


@dataclass(frozen=True)
class RowOrder:
    field: FieldName
    values: tuple[SourceText, ...]            # rows stand in this order of `field`
