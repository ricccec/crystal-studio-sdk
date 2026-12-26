"""A map's wild encounters, one entity for each slot."""

from __future__ import annotations

from ..contract import Entity, EntityKind, FieldValues, Ref, WildMon
from .values import name_values

#: One table's mons by time of day.
_MonsByTime = dict[str, list[WildMon]]
#: A map's encounters, by table.
Encounters = dict[str, _MonsByTime]


def build_wild_entities(encounters: Encounters) -> list[Entity]:
    """The slots are numbered from 1 within each table's time of day."""
    return [Entity(EntityKind.WILD_SLOT, Ref("wild_slot"),
                   _name_slot_values(table, time, number, mon))
            for table, times in encounters.items()
            for time, mons in times.items()
            for number, mon in enumerate(mons, start=1)]


def _name_slot_values(table: str, time: str, number: int, mon: WildMon) -> FieldValues:
    values: FieldValues = name_values(table=table, time=time, number=str(number),
                                      level=str(mon.level), species=mon.species)
    form: FieldValues = name_values(form=mon.form) if mon.form else {}
    return {**values, **form}
