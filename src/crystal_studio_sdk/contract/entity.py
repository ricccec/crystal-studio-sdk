"""One thing of one kind on one map, as field values."""

from __future__ import annotations

from dataclasses import dataclass

from .names import EntityKind, FieldValues
from .ref import Ref


@dataclass(frozen=True)
class Entity:
    kind: EntityKind
    #: Opaque: only what minted it reads it.
    ref: Ref
    values: FieldValues
    #: Non-empty: the entry is unreadable, and is never edited.
    problems: tuple[str, ...] = ()
    #: Non-empty: something is wrong with an entry that can still be edited.
    warning: str = ""
