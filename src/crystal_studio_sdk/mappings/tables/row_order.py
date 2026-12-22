"""The order the rows of a list have to stand in."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText


@dataclass(frozen=True)
class RowOrder:
    field: FieldName
    values: tuple[SourceText, ...]            # rows stand in this order of `field`


def stand_in_order(values: Sequence[SourceText | None], order: RowOrder) -> bool:
    """Whether every value is one of the order's and none stands before an earlier one."""
    ranks: list[int] = [order.values.index(value) for value in values
                        if value is not None and value in order.values]
    return len(ranks) == len(values) and ranks == sorted(ranks)


def find_ordered_position(values: Sequence[SourceText | None], new_value: SourceText | None,
                          order: RowOrder) -> int | None:
    """How many of `values` a row of `new_value` follows: those up to the last that ranks no
    later. None when it or one of them is not of the order."""
    if any(value not in order.values for value in (*values, new_value)):
        return None
    new_rank: int = order.values.index(new_value)
    return max((position for position, value in enumerate(values, start=1)
                if order.values.index(value) <= new_rank), default=0)
