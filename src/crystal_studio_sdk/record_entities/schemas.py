"""The fields of each kind of entity that the contract's records can tell.

The kinds, and the fields of each kind, are declared in the order to list them in.
"""

from __future__ import annotations

from ..contract import EntityKind, EntitySchema, FieldName, FieldType
from ..contract.schema import Field


def _build_field(name: str, label: str, field_type: FieldType = FieldType.TEXT, *,
                 required: bool = True) -> Field:
    return Field(FieldName(name), label, field_type, required)


def _build_fixed_field(name: str, label: str, *, required: bool = True) -> Field:
    return _build_field(name, label, FieldType.FIXED, required=required)


_NUMBER: Field = _build_fixed_field("number", "#")
_Y: Field = _build_field("y", "y", FieldType.INT)
_X: Field = _build_field("x", "x", FieldType.INT)
_SPRITE: Field = _build_field("sprite", "sprite")
_KIND: Field = _build_field("kind", "kind")
_FLAG: Field = _build_field("flag", "event flag")

#: A map's section, as its header record names it -> the field that shows its bank.
SECTION_FIELDS: dict[str, Field] = {
    section: _build_fixed_field(name, f"Section: {section}", required=False)
    for section, name in (("block data", "block_data_section"),
                          ("script", "script_section"),
                          ("secondary header", "secondary_header_section"))
}

_MAP: EntitySchema = EntitySchema(EntityKind.MAP, (
    _build_fixed_field("label", "Label"),
    _build_fixed_field("const", "Map id"),
    _build_fixed_field("group", "Group"),
    _build_fixed_field("size", "Size"),
    _build_fixed_field("blocks", "Blocks"),
    _build_fixed_field("tileset", "Tileset"),
    _build_fixed_field("permission", "Permission"),
    _build_fixed_field("landmark", "Landmark"),
    _build_fixed_field("music", "Music"),
    _build_fixed_field("palette", "Palette"),
    _build_fixed_field("fishgroup", "Fish group"),
    _build_fixed_field("phone", "Phone service"),
    _build_fixed_field("border_block", "Border block"),
    *SECTION_FIELDS.values(),
), has_position=False, deletable=False)

_NPC: EntitySchema = EntitySchema(EntityKind.NPC, (
    _NUMBER, _Y, _X, _SPRITE,
    _build_field("movement", "movement"),
    _build_field("says", "says"),
    _FLAG,
), has_position=True)

_TRAINER: EntitySchema = EntitySchema(EntityKind.TRAINER, (
    _NUMBER, _Y, _X, _SPRITE,
    _build_field("trainer_class", "class"),
    _build_field("party", "party"),
    _build_field("sight", "sight", FieldType.INT),
    _FLAG,
), has_position=True)

_PROP: EntitySchema = EntitySchema(EntityKind.PROP, (
    _NUMBER, _Y, _X, _KIND,
    _build_field("what", "what"),
    _build_field("qty", "qty", FieldType.INT),
    _FLAG,
), has_position=True)

_WARP: EntitySchema = EntitySchema(EntityKind.WARP, (
    _NUMBER, _Y, _X,
    _build_field("to_map", "to map"),
    _build_field("their_warp", "their warp #"),
), has_position=True)

_SIGN: EntitySchema = EntitySchema(EntityKind.SIGN, (
    _NUMBER, _Y, _X, _KIND,
    _build_field("points_at", "points at"),
), has_position=True)

_TRIGGER: EntitySchema = EntitySchema(EntityKind.TRIGGER, (
    _NUMBER,
    _build_field("scene", "scene"),
    _Y, _X,
    _build_field("runs", "runs"),
), has_position=True)

_CONNECTION: EntitySchema = EntitySchema(EntityKind.CONNECTION, (
    _build_field("direction", "direction"),
    _build_field("to_map", "to map"),
    _build_field("coord", "coord", FieldType.INT, required=False),
    _build_field("offset", "offset", FieldType.INT),
    _build_field("strip", "strip", FieldType.INT, required=False),
    _build_fixed_field("delta", "delta", required=False),
), has_position=False)

_ROOF: EntitySchema = EntitySchema(EntityKind.ROOF, (
    _build_fixed_field("group", "Group"),
    _build_fixed_field("roof", "Roof", required=False),
    _build_fixed_field("roof_tiles", "Roof tiles", required=False),
    _build_fixed_field("morn_day", "Morn / day", required=False),
    _build_fixed_field("nite", "Nite", required=False),
    _build_fixed_field("source", "⚠ source", required=False),
), has_position=False, editable=False)

_WILD_SLOT: EntitySchema = EntitySchema(EntityKind.WILD_SLOT, (
    _build_fixed_field("table", "table"),
    _build_fixed_field("time", "time"),
    _build_fixed_field("number", "#"),
    _build_fixed_field("level", "level"),
    _build_fixed_field("species", "species"),
    _build_fixed_field("form", "form", required=False),
), has_position=False, editable=False)

_TEXT: EntitySchema = EntitySchema(EntityKind.TEXT, (
    _build_fixed_field("label", "label"),
    _build_field("text", "text", FieldType.LINES),
), has_position=False, deletable=False)

SCHEMAS: tuple[EntitySchema, ...] = (
    _MAP, _NPC, _TRAINER, _PROP, _WARP, _SIGN, _TRIGGER, _CONNECTION, _ROOF, _WILD_SLOT,
    _TEXT)
