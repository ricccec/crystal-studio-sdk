"""What the studio may ask a mounted tree, and the one way it may be told no.

The read half of the contract, and all of it hangs off `Hack.reads`: five
questions every adapter answers, plus two an adapter may simply not have —
:class:`Measures` when the tree cannot be read for a charmap, :class:`Sketches`
when no form of it draws. An absent one is absent above the seam; it is never
an error and never an `if <hack name>`.

The protocols are structural, so an adapter need not inherit from one: they
describe the surface it answers, and tell the author of one what it owes before
it is mounted rather than after.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .blocks import Blocks
from .dialogue import TextPreview, TextRef
from .entity import Entity
from .names import EntityKind, MapConst, MapLabel
from .schema import EntitySchema


class Unreadable(RuntimeError):
    """An adapter's answer when a map's source cannot be read — the event block
    doesn't fit its shape, the blocks file is missing. The message is the
    interesting part: it is what the view shows in place of the tables, so it
    should name the file and the way it disappointed."""


@runtime_checkable
class Reads(Protocol):
    """What the studio may ask any mounted tree: which maps there are, which
    kinds of entity, one map's entries of a kind, its shape and its text. Five
    questions, no options.

    `runtime_checkable` buys presence, not signatures — `isinstance` here says
    "has these names", which is the cheap half. The other half is
    `tests/test_seam.py`, which checks the shapes against every adapter at once.
    """

    def list_maps(self) -> dict[MapLabel, MapConst]:
        """The catalog: file label -> map constant. The only question that says
        which names exist at all."""
        ...

    def list_schemas(self) -> tuple[EntitySchema, ...]:
        """One schema for each kind the tree lists."""
        ...

    def list_entities(self, map: MapLabel, kind: EntityKind) -> list[Entity]:
        """The map's entries of one kind. Raises `Unreadable`, with the reason,
        rather than answering an empty list for entries it cannot read: that
        would claim the map has nothing of the kind, which is a different and
        much worse claim."""
        ...

    def read_blocks(self, map: MapLabel) -> Blocks:
        """The map's shape, for drawing. Raises `Unreadable`. Independent of
        `list_entities` on purpose: a map whose entries cannot be read still has
        a shape, and hiding it from the person looking for the break helps
        nobody."""
        ...

    def texts(self, label: str) -> list[TextRef]:
        """Every string in the map's file, in source order."""
        ...


@runtime_checkable
class Measures(Protocol):
    """`measures=True` only. Text measured in tiles is engine physics — a
    charmap, control-code expansions, buffer tokens — so a tree the studio cannot
    read those out of cannot answer, and the session refuses with that sentence
    rather than guessing in characters. Tiles, not pixels: what a proportional
    font would need is a per-glyph width, and the trees that have one keep it off
    the dialogue path."""

    def measure(self, text: str, box: str) -> TextPreview: ...


@runtime_checkable
class Sketches(Protocol):
    """Reachable only from an action whose `sketches` is True. Draws what a form
    would create before it exists, which is how a `.blk` of the wrong size stops
    being an arithmetic complaint and becomes a map of the wrong shape."""

    def sketch(self, action) -> Blocks | None: ...
