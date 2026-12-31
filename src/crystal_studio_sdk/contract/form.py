"""One thing to fill in: the fields, what each offers, and what submitting does.

The adapter decides everything that depends on an answer: which fields there
are, what a box offers, what follows from a change. Whoever draws the form asks
again each time, so it holds no rule of any tree.
"""

from __future__ import annotations

from typing import Protocol

from .action import Action
from .names import FieldName, FieldValues, SourceText
from .schema import Field


class Form(Protocol):
    title: str
    #: What the form opens with, shown or not; carried through to `submit`.
    initial_values: FieldValues
    #: It can draw the map before it exists.
    sketches: bool

    def list_fields(self, current_values: FieldValues) -> tuple[Field, ...]:
        """The fields there are for what has been filled in so far."""
        ...

    def list_choices(self, field: FieldName, typed: str,
                     current_values: FieldValues) -> list[SourceText]:
        """What the field offers. `typed` is what is in its box."""
        ...

    def suggest_values(self, changed_field: FieldName,
                       current_values: FieldValues) -> dict[FieldName, SourceText]:
        """What other fields should say now that one has changed. A suggestion
        only fills boxes you have not typed in."""
        ...

    def submit(self, current_values: FieldValues) -> Action:
        """The change these values describe. Raises `ActionError`."""
        ...
