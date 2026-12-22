"""Head arguments that are computed from the rows of a list."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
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


def compute_moved_head_args(derived_head_args: Mapping[FieldName, HeadValue],
                            before: Sequence[FieldValues],
                            after: Sequence[FieldValues]) -> dict[FieldName, SourceText]:
    """The derived head arguments that differ between the rows `before` and `after`."""
    moved: dict[FieldName, SourceText] = {}
    for name, compute_value in derived_head_args.items():
        value: SourceText = compute_value(after)
        previous: SourceText = compute_value(before)
        if value != previous:
            moved[name] = value
    return moved
