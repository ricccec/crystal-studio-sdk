"""What someone means to do on a map, said without saying how.

An intent is one thing to add, edit, delete or resize, and it names no field, no
file and no rule of any tree. It names the map, and what on it: a kind for a new
entry, a :class:`~.ref.Ref` for one that is already there.
"""

from __future__ import annotations

from dataclasses import dataclass

from .names import EntityKind, MapLabel
from .ref import Ref


@dataclass(frozen=True)
class AddEntity:
    """A new entry of a kind. A new map is one of kind `MAP`."""
    map: MapLabel
    kind: EntityKind


@dataclass(frozen=True)
class EditEntity:
    map: MapLabel
    ref: Ref


@dataclass(frozen=True)
class DeleteEntity:
    map: MapLabel
    ref: Ref


@dataclass(frozen=True)
class ResizeMap:
    """A change of the map's shape, which is a form apart from editing its
    header."""
    map: MapLabel


Intent = AddEntity | EditEntity | DeleteEntity | ResizeMap
