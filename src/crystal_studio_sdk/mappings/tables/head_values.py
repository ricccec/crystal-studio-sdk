"""Head arguments that are computed from the rows of a list."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText

#: A head argument computed from the rows.
HeadValue: TypeAlias = Callable[[Sequence[FieldValues]], SourceText]

#: The row field whose values the flags of a head are made of.
_DIRECTION_FIELD: FieldName = FieldName("direction")


def join_direction_flags(separator: str, *, upper: bool, empty: str) -> HeadValue:
    """The directions of the rows in their order, joined; `empty` when there is no row."""
    def join_rows(rows: Sequence[FieldValues]) -> SourceText:
        directions: list[SourceText] = [row[_DIRECTION_FIELD] for row in rows]
        flags: list[str] = [flag.upper() if upper else flag for flag in directions]
        joined: str = separator.join(flags) or empty
        return SourceText(joined)

    return join_rows
