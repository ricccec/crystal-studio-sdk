"""What the entries of a kind hold: their fields, and what may be done with them."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .names import EntityKind, FieldName


class FieldType(StrEnum):
    """Which box a form draws for a field."""
    INT = "int"
    TEXT = "text"
    CHOICE = "choice"
    LINES = "lines"
    #: Shown, never edited.
    FIXED = "fixed"


@dataclass(frozen=True)
class Field:
    """What it takes to draw one field. When the field shows and where its
    choices come from are not part of it."""
    name: FieldName
    label: str
    type: FieldType
    required: bool = True
    default: str = ""
    #: A fixed line that goes with the box.
    help: str = ""
    #: A line under the box that can change as the form is filled in.
    note: str = ""
    #: For `LINES`: the dialogue box the text is measured against.
    box: str = "speech"


@dataclass(frozen=True)
class EntitySchema:
    kind: EntityKind
    fields: tuple[Field, ...]
    #: The entries stand on a tile of the map grid.
    has_position: bool
    #: False for a kind that can be read and not written.
    editable: bool = True
    #: False for a kind whose entries are never removed.
    deletable: bool = True
