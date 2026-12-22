"""The connection and event lists of the three pinned trees, each declared as a `Table`."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from crystal_studio_sdk.mappings.tables.head_values import HeadValue, join_direction_flags  # noqa: E402
from crystal_studio_sdk.mappings.tables.row_order import RowOrder  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402


def _named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


EventList = Literal["warp", "coord", "bg", "object"]


# --------------------------------------------------------------- connections

_DIRECTION: FieldName = FieldName("direction")
_DIRECTIONS: tuple[SourceText, ...] = tuple(SourceText(text) for text in ("north", "south", "west", "east"))
_DIRECTION_ORDER: RowOrder = RowOrder(_DIRECTION, _DIRECTIONS)

_CRYSTAL_HEAD: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
_CRYSTAL_ROW: MacroLine = MacroLine("connection {direction}, {target_label}, {target}, {offset}")

VANILLA_CONNECTIONS: Table = Table(file="data/maps/attributes.asm", head=_CRYSTAL_HEAD,
                                   rows=(_CRYSTAL_ROW,), order=_DIRECTION_ORDER)
POLISHED_CONNECTIONS: Table = Table(file="data/maps/attributes.asm", head=_CRYSTAL_HEAD,
                                    rows=(_CRYSTAL_ROW,), allow=("DEF", "PURGE"), order=_DIRECTION_ORDER)

_PRISM_HEAD: MacroLine = MacroLine("map_header_2 {label}, {const}, {border}, {dirs}")
_PRISM_ROW: MacroLine = MacroLine("connection {direction}, {target}, {target_label}, {a}, {b}, {c}, {self}")

PRISM_CONNECTIONS: Table = Table(file="maps/second_map_headers.asm", head=_PRISM_HEAD,
                                 rows=(_PRISM_ROW,), order=_DIRECTION_ORDER)


def build_prism_connections_with_flags() -> Table:
    """`PRISM_CONNECTIONS` with the flags of its head computed from its rows."""
    flags: HeadValue = join_direction_flags(" | ", upper=True, empty="0")
    derived: dict[FieldName, HeadValue] = {FieldName("dirs"): flags}
    return replace(PRISM_CONNECTIONS, derived_head_args=derived)


# --------------------------------------------------------- polished objects

_ITEMBALL_TYPE: str = "OBJECTTYPE_ITEMBALL"
_COMMAND_TYPE: str = "OBJECTTYPE_COMMAND"
_OBJECT_START: str = "object_event {x}, {y}, {sprite}, {movement}, {ry}, {rx}, {time}, {palette}, {type}"


def _holds_type(values: FieldValues, kind: str) -> bool:
    field_name: FieldName = FieldName("type")
    wanted: SourceText = SourceText(kind)
    return values.get(field_name) == wanted


def _is_item_ball(values: FieldValues) -> bool:
    return _holds_type(values, _ITEMBALL_TYPE)


def _is_command(values: FieldValues) -> bool:
    return _holds_type(values, _COMMAND_TYPE)


def _fix_object_fields(sprite: str, movement: str, palette: str, kind: str, **rest: str) -> FieldValues:
    """The values a shorthand stands for: none of them moves, and each is at time -1."""
    return _named(sprite=sprite, movement=movement, ry="0", rx="0", time="-1", palette=palette,
                  type=kind, **rest)


def _fix_ball_fields(palette: str, event: str) -> FieldValues:
    return _fix_object_fields("SPRITE_BALL_CUT_TREE", "SPRITEMOVEDATA_STANDING_DOWN", palette,
                              _ITEMBALL_TYPE, sight=event)


def _build_defaulted_shorthand(pattern: str, fixed: FieldValues) -> MacroLine:
    """A shorthand whose omitted `flag` its macro assembles as -1."""
    defaults: FieldValues = _named(flag="-1")
    return MacroLine(pattern, fixed=fixed, defaults=defaults)


_RED_BALL: FieldValues = _fix_ball_fields("PAL_NPC_ENV_RED", "PLAYEREVENT_ITEMBALL")
_GREEN_BALL: FieldValues = _fix_ball_fields("PAL_NPC_ENV_GREEN", "PLAYEREVENT_KEYITEMBALL")
_YELLOW_BALL: FieldValues = _fix_ball_fields("PAL_NPC_ENV_YELLOW", "PLAYEREVENT_TMHMBALL")
_CUT_TREE: FieldValues = _fix_object_fields("SPRITE_BALL_CUT_TREE", "SPRITEMOVEDATA_CUTTABLE_TREE", "0",
                                            _COMMAND_TYPE, sight="jumpstd", script="cuttree")
_BOULDER: FieldValues = _fix_object_fields("SPRITE_BOULDER_ROCK", "SPRITEMOVEDATA_STRENGTH_BOULDER", "0",
                                           _COMMAND_TYPE, sight="jumpstd", script="strengthboulder")
_ROCK: FieldValues = _fix_object_fields("SPRITE_BOULDER_ROCK", "SPRITEMOVEDATA_SMASHABLE_ROCK", "0",
                                        _COMMAND_TYPE, command="jumpstd", mart_type="smashrock", mart="0")
_NURSE: FieldValues = _fix_object_fields("SPRITE_BOWING_NURSE", "SPRITEMOVEDATA_STANDING_DOWN", "0",
                                         _COMMAND_TYPE, sight="jumpstd", script="pokecenternurse",
                                         flag="-1")
_CLERK: FieldValues = _fix_object_fields("SPRITE_CLERK", "SPRITEMOVEDATA_STANDING_RIGHT", "0",
                                         _COMMAND_TYPE, command="pokemart", flag="-1")

_POLISHED_OBJECT_ROWS: tuple[MacroLine, ...] = (
    MacroLine("itemball_event {x}, {y}, {item}, {quantity}, {flag}", fixed=_RED_BALL),
    MacroLine("keyitemball_event {x}, {y}, {script}, {flag}", fixed=_GREEN_BALL),
    MacroLine("tmhmball_event {x}, {y}, {script}, {flag}", fixed=_YELLOW_BALL),
    MacroLine("cuttree_event {x}, {y}, {flag}", fixed=_CUT_TREE),
    _build_defaulted_shorthand("strengthboulder_event {x}, {y}, {flag?}", _BOULDER),
    _build_defaulted_shorthand("smashrock_event {x}, {y}, {flag?}", _ROCK),
    MacroLine("pc_nurse_event {x}, {y}", fixed=_NURSE),
    MacroLine("mart_clerk_event {x}, {y}, {mart_type}, {mart}", fixed=_CLERK),
    MacroLine(_OBJECT_START + ", {sight}, {item}, {quantity}, {flag}", when=_is_item_ball),
    MacroLine(_OBJECT_START + ", {command}, {mart_type}, {mart}, {flag}", when=_is_command),
    MacroLine(_OBJECT_START + ", {sight}, {script}, {flag}"),
)


# --------------------------------------------------------------- event lists

_WARP_ROW: MacroLine = MacroLine("warp_event {x}, {y}, {target}, {destination}")
_COORD_ROW: MacroLine = MacroLine("coord_event {x}, {y}, {scene}, {script}")
_VANILLA_BG_ROW: MacroLine = MacroLine("bg_event {x}, {y}, {function}, {script}")
_POLISHED_BG_ROW: MacroLine = MacroLine("bg_event {x}, {y}, {function}, {script}, {extra?}")
_VANILLA_OBJECT_ROW: MacroLine = MacroLine(
    "object_event {x}, {y}, {sprite}, {movement}, {rx}, {ry}, {h}, {m}, {color}, {fn}, {sight}, "
    "{script}, {flag}")


def _declare_event_list(label_suffix: str, head: str, rows: tuple[MacroLine, ...],
                        ends: tuple[str, ...], unreadable_rows: tuple[str, ...] = ()) -> Table:
    """The list under `head`, the first one after the map's own `label_suffix` label."""
    head_line: MacroLine = MacroLine(head)
    return Table(file="maps/{label}.asm", head=head_line, rows=rows,
                 after_label="{label}" + label_suffix, ends=ends, unreadable_rows=unreadable_rows)


VANILLA_EVENT_LISTS: dict[EventList, Table] = {
    "warp": _declare_event_list("_MapEvents", "def_warp_events", (_WARP_ROW,), ("def_coord_events",)),
    "coord": _declare_event_list("_MapEvents", "def_coord_events", (_COORD_ROW,), ("def_bg_events",)),
    "bg": _declare_event_list("_MapEvents", "def_bg_events", (_VANILLA_BG_ROW,), ("def_object_events",)),
    "object": _declare_event_list("_MapEvents", "def_object_events", (_VANILLA_OBJECT_ROW,),
                                  ("object_const_def",)),
}
POLISHED_EVENT_LISTS: dict[EventList, Table] = {
    "warp": _declare_event_list("_MapScriptHeader", "def_warp_events", (_WARP_ROW,),
                                ("def_coord_events",)),
    "coord": _declare_event_list("_MapScriptHeader", "def_coord_events", (_COORD_ROW,),
                                 ("def_bg_events",)),
    "bg": _declare_event_list("_MapScriptHeader", "def_bg_events", (_POLISHED_BG_ROW,),
                              ("def_object_events",)),
    "object": _declare_event_list("_MapScriptHeader", "def_object_events", _POLISHED_OBJECT_ROWS,
                                  ("object_const_def", "end"), ("fruittree_event", "pokemon_event")),
}
