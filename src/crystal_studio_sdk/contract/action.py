"""One change to a tree, and what computing it gives.

A change is an *intent*, not a set of edits. An
:class:`~pret_toolkit.shared.edits.Edit` carries the whole file text plus the
text it was derived from, so two edits built against the same starting file and
applied in turn do not merge: the second overwrites the first. An intent can be
computed again against the tree as the previous change left it, which also means
the diff you approve comes out of the code that will run for real.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from pret_toolkit.shared.edits import Edit

from .files import ParsedTree
from .names import MapLabel


class ActionError(RuntimeError):
    """The change can't be built from what the form was given. Carries a message
    meant for a human — the asm editors' errors already read that way."""


class Action(Protocol):
    def describe_change(self) -> str: ...

    def compute_edits(self, tree: ParsedTree) -> Result:
        """The edits that make the change. Nothing is written."""
        ...


@dataclass
class Result:
    """What a change amounts to. `notes` are things the asm editor decided the
    human must know — an orphaned party, a flag left allocated."""
    summary: str
    edits: list[Edit] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: The map to be looking at once this has landed, when it isn't the one the
    #: change was made on.
    select_map: MapLabel | None = None
