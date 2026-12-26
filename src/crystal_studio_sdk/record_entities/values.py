"""The field values of an entity, from strings named after their fields."""

from __future__ import annotations

from ..contract import FieldName, FieldValues, SourceText


def name_values(**cells: str) -> FieldValues:
    return {FieldName(name): SourceText(cell) for name, cell in cells.items()}
