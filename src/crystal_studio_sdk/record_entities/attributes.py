"""A map's header, its edges and its roof, as entities."""

from __future__ import annotations

from ..contract import (UNSAID, Attributes, Entity, EntityKind, FieldName, FieldValues,
                        Link, Ref, Roof, SourceText)
from .schemas import SECTION_FIELDS
from .values import name_values

_FLOATING_BANK = "floating — not pinned to a bank"


def build_map_entity(attributes: Attributes) -> Entity:
    header: FieldValues = _name_header_values(attributes)
    banks: FieldValues = {
        SECTION_FIELDS[section].name: SourceText(bank or _FLOATING_BANK)
        for section, bank in attributes.banks.items()}
    values: FieldValues = {
        name: SourceText("") if value == UNSAID else value
        for name, value in {**header, **banks}.items()}
    return Entity(EntityKind.MAP, Ref("map"), values)


def _name_header_values(attributes: Attributes) -> FieldValues:
    return name_values(
        label=attributes.label,
        const=attributes.const,
        group=f"{attributes.group}  (map {attributes.map_id} within it)",
        size=f"{attributes.height} × {attributes.width} blocks",
        blocks=attributes.blk,
        tileset=attributes.tileset,
        permission=attributes.permission,
        landmark=attributes.landmark,
        music=attributes.music,
        palette=attributes.palette,
        fishgroup=attributes.fishgroup,
        phone=attributes.phone,
        border_block=attributes.border_block)


def build_connection_entities(links: list[Link]) -> list[Entity]:
    ordered: list[Link] = sorted(links, key=lambda link: link.direction)
    return [Entity(EntityKind.CONNECTION, Ref("connection", key=link.direction),
                   _name_link_values(link))
            for link in ordered]


def _name_link_values(link: Link) -> FieldValues:
    written: FieldValues = name_values(direction=link.direction, to_map=link.target,
                                       offset=str(link.offset))
    computed: dict[str, str] = {}
    if link.coord is not None:
        computed["coord"] = str(link.coord)
    if link.strip is not None:
        computed["strip"] = str(link.strip)
    if link.delta is not None:
        computed["delta"] = f"{link.delta:+d}"
    return {**written, **name_values(**computed)}


def build_roof_entities(roof: Roof | None) -> list[Entity]:
    """None for a map in no roof group, else the one roof its group loads."""
    if roof is None:
        return []
    values: dict[FieldName, SourceText] = {
        **name_values(group=str(roof.group)),
        **_name_roof_tile_values(roof),
        **_name_roof_color_values(roof),
        **_name_mislabel_values(roof),
    }
    return [Entity(EntityKind.ROOF, Ref("roof"), values)]


def _name_roof_tile_values(roof: Roof) -> FieldValues:
    if roof.past_end:
        return name_values(roof=(
            f"group {roof.group} is past the end of MapGroupRoofs, which has "
            f"{roof.entries} entries. The engine still indexes it, so it reads "
            "whatever assembles after the table."))
    if roof.tiles is None:
        return name_values(roof="none — MapGroupRoofs says -1 for this group")
    unfiled: str = f"roof {roof.tiles}, which has no file behind it"
    return name_values(roof_tiles=roof.tile_file or unfiled)


def _name_roof_color_values(roof: Roof) -> FieldValues:
    if not roof.colors:
        return {}
    morn, day, nite1, nite2 = roof.colors
    return name_values(morn_day=f"{morn}   {day}", nite=f"{nite1}   {nite2}")


def _name_mislabel_values(roof: Roof) -> FieldValues:
    if roof.mislabelled is None:
        return {}
    return name_values(source=(
        f"roofs.asm comments this byte '; group {roof.mislabelled}', but the engine "
        f"reads it for group {roof.group} (LoadMapGroupRoof indexes by wMapGroup, "
        "no offset)."))
