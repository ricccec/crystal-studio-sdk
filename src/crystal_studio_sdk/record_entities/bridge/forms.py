"""The contract's form, over one record action class or one action already built."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ...contract import (Action, Field, FieldName, FieldType, FieldValues, Form,
                         MapConst, MapLabel, Ref, SourceText)
from ..action import RecordAction, RecordField
from .action import BridgedAction

if TYPE_CHECKING:
    from .writes import BridgedWrites

#: The record field kinds that keep their own box even when they offer choices.
_TYPES_OVER_CHOICES: dict[str, FieldType] = {"fixed": FieldType.FIXED,
                                             "lines": FieldType.LINES}
_NUMBER_KIND = "int"
_SPRITE_FIELD = "sprite"
_CLASS_FIELD = "cls"


class BridgedForm(Form):
    """The form of one record action class on one map."""

    def __init__(self, action_class: type[RecordAction], map_const: MapConst,
                 writer: BridgedWrites, *, initial_values: dict[str, str] | None = None,
                 boxes: dict[str, str] | None = None, target: Ref | None = None) -> None:
        self.action_class = action_class
        self.title = action_class.title
        self.sketches = action_class.sketches
        self.initial_values: FieldValues = _convert_to_field_values(initial_values or {})
        self._map_const = map_const
        self._writer = writer
        #: The dialogue box of a field, where the edited row's isn't the one the
        #: field declares.
        self._boxes = boxes or {}
        self._target = target

    def list_fields(self, current_values: FieldValues) -> tuple[Field, ...]:
        values: dict[str, str] = _copy_values(current_values)
        shown: tuple[RecordField, ...] = self.action_class.fields_for(values)
        names: set[str] = {record.name for record in shown}
        return tuple(self._build_field(record, values, names) for record in shown)

    def list_choices(self, field: FieldName, typed: str,
                     current_values: FieldValues) -> list[SourceText]:
        """Every choice of the field, whatever has been typed."""
        values: dict[str, str] = _copy_values(current_values)
        shown: tuple[RecordField, ...] = self.action_class.fields_for(values)
        record: RecordField = next(record for record in shown if record.name == field)
        offered: list[str] = list(record.options)
        if not offered and record.choices:
            map_consts: tuple[str, ...] = self._list_map_consts()
            offered = self._writer.choices(record.choices, map_consts, values)
        return [SourceText(choice) for choice in offered]

    def suggest_values(self, changed_field: FieldName,
                       current_values: FieldValues) -> dict[FieldName, SourceText]:
        values: dict[str, str] = _copy_values(current_values)
        suggested: dict[str, str] = self._writer.follows(self.action_class,
                                                         changed_field, values)
        return _convert_to_field_values(suggested)

    def submit(self, current_values: FieldValues) -> Action:
        values: dict[str, str] = _copy_values(current_values)
        # Every concrete action takes the map's id first, which the base does not.
        build: Callable[..., RecordAction] = cast("Callable[..., RecordAction]",
                                                  self.action_class)
        action: RecordAction = build(self._map_const, **values)
        action.target = self._target
        return BridgedAction(action, self._writer.root)

    def _build_field(self, record: RecordField, values: dict[str, str],
                     shown: set[str]) -> Field:
        field_type: FieldType = _choose_field_type(record)
        note: str = self._find_sprite_note(record.name, values, shown)
        box: str = self._boxes.get(record.name, record.box)
        return Field(FieldName(record.name), record.label, field_type, required=False,
                     default=record.default, help=record.help, note=note, box=box)

    def _find_sprite_note(self, name: str, values: dict[str, str],
                          shown: set[str]) -> str:
        """The writer's line about the sprite, for a sprite that stands beside a
        class: it is a suggestion about that class."""
        sprite: str = values.get(_SPRITE_FIELD, "").strip()
        if name != _SPRITE_FIELD or _CLASS_FIELD not in shown or not sprite:
            return ""
        return self._writer.sprite_hint(self._map_const, sprite)

    def _list_map_consts(self) -> tuple[str, ...]:
        maps: dict[MapLabel, MapConst] = self._writer.list_maps()
        return tuple(const for _, const in sorted(maps.items()))


class BridgedDeletion(Form):
    """A deletion: a form with nothing to fill in, over an action already built."""

    def __init__(self, action: RecordAction, root: Path) -> None:
        self.title = action.title
        self.sketches = False
        self.initial_values: FieldValues = {}
        self._action = BridgedAction(action, root)

    def list_fields(self, current_values: FieldValues) -> tuple[Field, ...]:
        return ()

    def list_choices(self, field: FieldName, typed: str,
                     current_values: FieldValues) -> list[SourceText]:
        return []

    def suggest_values(self, changed_field: FieldName,
                       current_values: FieldValues) -> dict[FieldName, SourceText]:
        return {}

    def submit(self, current_values: FieldValues) -> Action:
        return self._action


def _choose_field_type(record: RecordField) -> FieldType:
    if record.kind in _TYPES_OVER_CHOICES:
        return _TYPES_OVER_CHOICES[record.kind]
    if record.options or record.choices:
        return FieldType.CHOICE
    return FieldType.INT if record.kind == _NUMBER_KIND else FieldType.TEXT


def _copy_values(values: FieldValues) -> dict[str, str]:
    """A plain dictionary of the values, as record actions take them."""
    return {name: value for name, value in values.items()}


def _convert_to_field_values(values: dict[str, str]) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(value) for name, value in values.items()}
