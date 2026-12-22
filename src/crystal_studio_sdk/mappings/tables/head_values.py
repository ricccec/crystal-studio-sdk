"""Head arguments that are computed from the rows of a list."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldValues, SourceText

#: A head argument computed from the rows.
HeadValue: TypeAlias = Callable[[Sequence[FieldValues]], SourceText]


def join_direction_flags(separator: str, *, upper: bool, empty: str) -> HeadValue:
    raise NotImplementedError
