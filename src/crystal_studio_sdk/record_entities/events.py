"""The entries of a map's six event lists, as entities."""

from __future__ import annotations

from ..contract import (Entity, EntityKind, FieldValues, MapTables, Npc, Prop, Ref,
                        Signpost, Trainer, Trigger, Warp)
from .values import name_values

_PAST_COUNT = "past the count byte"

_EventRecord = Npc | Trainer | Prop | Signpost | Warp | Trigger


def build_event_entities(tables: MapTables, kind: EntityKind) -> list[Entity]:
    match kind:
        case EntityKind.NPC:
            return [_build_entry(kind, "npc", n, _name_npc_values(n)) for n in tables.npcs]
        case EntityKind.TRAINER:
            return [_build_entry(kind, "trainer", t, _name_trainer_values(t))
                    for t in tables.trainers]
        case EntityKind.PROP:
            return [_build_entry(kind, "prop", p, _name_prop_values(p)) for p in tables.props]
        case EntityKind.WARP:
            return [_build_entry(kind, "warp", w, _name_warp_values(w)) for w in tables.warps]
        case EntityKind.SIGN:
            return [_build_entry(kind, "signpost", s, _name_sign_values(s))
                    for s in tables.signposts]
        case EntityKind.TRIGGER:
            return [_build_entry(kind, "trigger", t, _name_trigger_values(t))
                    for t in tables.triggers]
        case _:
            raise ValueError(f"no event list holds {kind} entries")


def _build_entry(kind: EntityKind, what: str, record: _EventRecord,
                 values: FieldValues) -> Entity:
    ref: Ref = Ref(what, record.handle)
    warning: str = _PAST_COUNT if record.undeclared else ""
    return Entity(kind, ref, values, warning=warning)


def _name_place_values(record: _EventRecord, number: int) -> FieldValues:
    return name_values(number=str(number),
                       y="" if record.y is None else str(record.y),
                       x="" if record.x is None else str(record.x))


def _name_npc_values(npc: Npc) -> FieldValues:
    own: FieldValues = name_values(sprite=npc.sprite, movement=npc.movement,
                                   says=npc.says, flag=npc.flag)
    place: FieldValues = _name_place_values(npc, npc.index)
    return {**place, **own}


def _name_trainer_values(trainer: Trainer) -> FieldValues:
    own: FieldValues = name_values(sprite=trainer.sprite, trainer_class=trainer.cls,
                                   party=trainer.party, sight=trainer.sight,
                                   flag=trainer.flag)
    place: FieldValues = _name_place_values(trainer, trainer.index)
    return {**place, **own}


def _name_prop_values(prop: Prop) -> FieldValues:
    own: FieldValues = name_values(kind=prop.kind, what=prop.what, qty=prop.qty,
                                   flag=prop.flag)
    place: FieldValues = _name_place_values(prop, prop.index)
    return {**place, **own}


def _name_warp_values(warp: Warp) -> FieldValues:
    own: FieldValues = name_values(to_map=warp.to_map, their_warp=warp.their_warp)
    # Warps are numbered from 1, as the destination's `their warp #` counts them.
    place: FieldValues = _name_place_values(warp, warp.index + 1)
    return {**place, **own}


def _name_sign_values(sign: Signpost) -> FieldValues:
    own: FieldValues = name_values(kind=sign.kind, points_at=sign.points_at)
    place: FieldValues = _name_place_values(sign, sign.index)
    return {**place, **own}


def _name_trigger_values(trigger: Trigger) -> FieldValues:
    own: FieldValues = name_values(scene=trigger.scene, runs=trigger.runs)
    place: FieldValues = _name_place_values(trigger, trigger.index)
    return {**place, **own}
