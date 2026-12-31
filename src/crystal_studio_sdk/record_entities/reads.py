"""The reader's questions about maps as entities, answered from its own record reads.

Every record is asked of `self`, so a class that overrides one of those reads
changes the entities with it.
"""

from __future__ import annotations

from typing import Protocol

from ..contract import (Attributes, Blocks, Entity, EntityKind, EntitySchema,
                        FieldName, Link, MapConst, MapLabel, MapTables, Reads, Ref,
                        Roof, SourceText, TextRef)
from .attributes import build_connection_entities, build_map_entity, build_roof_entities
from .events import build_event_entities
from .schemas import SCHEMAS
from .wild import Encounters, build_wild_entities


#: The `what` of the Ref that names a block of dialogue.
TEXT_REF = "text"


class _RecordReads(Protocol):
    """The record reads a class must have to answer with entities."""

    def maps(self) -> dict[str, str]: ...
    def tables(self, label: str) -> MapTables: ...
    def attributes(self, label: str, const: str) -> Attributes: ...
    def connections(self, const: str) -> list[Link]: ...
    def wild(self, const: str) -> Encounters: ...
    def roof(self, const: str) -> Roof | None: ...
    def geometry(self, label: str) -> Blocks: ...
    def texts(self, label: str) -> list[TextRef]: ...


class RecordEntityReads(Reads):
    """A base for a class that answers :class:`_RecordReads`. Such a class must
    define `texts` itself, ahead of this base: it is already a :class:`Reads`, and
    the `texts` it would inherit answers `None`."""

    def list_maps(self: _RecordReads) -> dict[MapLabel, MapConst]:
        return {MapLabel(label): MapConst(const) for label, const in self.maps().items()}

    def list_schemas(self) -> tuple[EntitySchema, ...]:
        return SCHEMAS

    def list_entities(self: _RecordReads, map: MapLabel,
                      kind: EntityKind) -> list[Entity]:
        match kind:
            case EntityKind.MAP:
                return _list_map_entities(self, map)
            case EntityKind.CONNECTION:
                return _list_connection_entities(self, map)
            case EntityKind.ROOF:
                return _list_roof_entities(self, map)
            case EntityKind.WILD_SLOT:
                return _list_wild_entities(self, map)
            case EntityKind.TEXT:
                return _list_text_entities(self, map)
            case _:
                tables: MapTables = self.tables(map)
                return build_event_entities(tables, kind)

    def read_blocks(self: _RecordReads, map: MapLabel) -> Blocks:
        return self.geometry(map)


def _list_map_entities(records: _RecordReads, map: MapLabel) -> list[Entity]:
    const: MapConst = _find_const(records, map)
    attributes: Attributes = records.attributes(map, const)
    return [build_map_entity(attributes)]


def _list_connection_entities(records: _RecordReads, map: MapLabel) -> list[Entity]:
    const: MapConst = _find_const(records, map)
    links: list[Link] = records.connections(const)
    return build_connection_entities(links)


def _list_roof_entities(records: _RecordReads, map: MapLabel) -> list[Entity]:
    const: MapConst = _find_const(records, map)
    roof: Roof | None = records.roof(const)
    return build_roof_entities(roof)


def _list_wild_entities(records: _RecordReads, map: MapLabel) -> list[Entity]:
    const: MapConst = _find_const(records, map)
    encounters: Encounters = records.wild(const)
    return build_wild_entities(encounters)


def _list_text_entities(records: _RecordReads, map: MapLabel) -> list[Entity]:
    blocks: list[TextRef] = records.texts(map)
    return [_build_text_entity(block) for block in blocks]


def _build_text_entity(block: TextRef) -> Entity:
    # A label can hold two boxes, so the line a block opens on is part of its
    # identity.
    ref: Ref = Ref(TEXT_REF, (block.owner, block.label, block.lineno))
    values: dict[FieldName, SourceText] = {FieldName("label"): SourceText(block.label),
                                           FieldName("text"): SourceText(block.prose)}
    return Entity(EntityKind.TEXT, ref, values)


def _find_const(records: _RecordReads, map: MapLabel) -> MapConst:
    const: str = records.maps().get(map, map)
    return MapConst(const)
