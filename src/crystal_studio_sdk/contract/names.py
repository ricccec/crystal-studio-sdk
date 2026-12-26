"""Distinct types for the strings that name things in a game tree.

The names of an entry's field and of its value as written in the asm are the
toolkit's own types, re-exported.
"""

from __future__ import annotations

from enum import StrEnum
from typing import NewType

from pret_toolkit.asmedit.linemodel.macro_calls.names import (FieldName,
                                                             FieldValues,
                                                             SourceText)

__all__ = ["EntityKind", "FieldName", "FieldValues", "MapConst", "MapLabel",
           "SourceText"]

#: A map's file name, which is also the prefix of its asm labels.
MapLabel = NewType("MapLabel", str)

#: The constant a map goes by in scripts.
MapConst = NewType("MapConst", str)


class EntityKind(StrEnum):
    """The sorts of thing a map is made of. The list is fixed: what differs from
    one tree to another is the fields of a kind, never which kinds there are."""
    MAP = "map"
    NPC = "npc"
    TRAINER = "trainer"
    PROP = "prop"
    SIGN = "sign"
    WARP = "warp"
    TRIGGER = "trigger"
    CONNECTION = "connection"
    WILD_SLOT = "wild_slot"
    ROOF = "roof"
    TEXT = "text"
