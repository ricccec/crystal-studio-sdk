"""The map catalog of the three pinned trees, declared as mappings."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402


# --------------------------------------------------------------- map headers

_CRYSTAL_HEAD: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
_PRISM_HEAD: MacroLine = MacroLine("map_header_2 {label}, {const}, {border}, {dirs}")

VANILLA_HEADS: Table = Table(file="data/maps/attributes.asm", head=_CRYSTAL_HEAD, rows=())
POLISHED_HEADS: Table = Table(file="data/maps/attributes.asm", head=_CRYSTAL_HEAD, rows=())
PRISM_HEADS: Table = Table(file="maps/second_map_headers.asm", head=_PRISM_HEAD, rows=())


# ----------------------------------------------- map constants and map rows

_CRYSTAL_CONSTS_PATH: str = "constants/map_constants.asm"
_CRYSTAL_ROWS_PATH: str = "data/maps/maps.asm"
_PRISM_CONSTS_PATH: str = "constants/map_dimension_constants.asm"
_PRISM_ROWS_PATH: str = "maps/map_headers.asm"

_POINTER_TABLE: str = "MapGroupPointers"
_POINTER: MacroLine = MacroLine("dw {group_label}")
_NAMED_GROUP: MacroLine = MacroLine("newgroup {group}")
_BARE_GROUP: MacroLine = MacroLine("newgroup")

_CRYSTAL_CONST_ROW: MacroLine = MacroLine("map_const {const}, {width}, {height}")
_PRISM_CONST_ROW: MacroLine = MacroLine("mapgroup {const}, {height}, {width}")
_VANILLA_MAP_ROW: MacroLine = MacroLine(
    "map {label}, {tileset}, {environment}, {landmark}, {music}, {phone}, {palette}, {fish_group}")
_POLISHED_MAP_ROW: MacroLine = MacroLine(
    "map {label}, {tileset}, {environment}, {sign}, {location}, {music}, {phone}, {palette}")
_PRISM_MAP_ROW: MacroLine = MacroLine(
    "map_header {label}, {tileset}, {permission}, {location}, {music}, {phone}, {palette}, "
    "{fish_group}")

_WIDTH_LINES: tuple[str, ...] = ("table_width",)
_LENGTH_LINES: tuple[str, ...] = ("assert_table_length",)

VANILLA_MAP_CONSTS: GroupedList = GroupedList(
    file=_CRYSTAL_CONSTS_PATH, group=_NAMED_GROUP, row=_CRYSTAL_CONST_ROW, ends=("endgroup",))
POLISHED_MAP_CONSTS: GroupedList = GroupedList(
    file=_CRYSTAL_CONSTS_PATH, group=_BARE_GROUP, row=_CRYSTAL_CONST_ROW, ends=("DEF",))
PRISM_MAP_CONSTS: GroupedList = GroupedList(
    file=_PRISM_CONSTS_PATH, group=_BARE_GROUP, row=_PRISM_CONST_ROW)

VANILLA_MAP_ROWS: PointerTable = PointerTable(
    file=_CRYSTAL_ROWS_PATH, table=_POINTER_TABLE, pointer=_POINTER, row=_VANILLA_MAP_ROW,
    before_rows=_WIDTH_LINES, after_rows=_LENGTH_LINES)
POLISHED_MAP_ROWS: PointerTable = PointerTable(
    file=_CRYSTAL_ROWS_PATH, table=_POINTER_TABLE, pointer=_POINTER, row=_POLISHED_MAP_ROW,
    before_rows=_WIDTH_LINES, after_rows=_LENGTH_LINES)
PRISM_MAP_ROWS: PointerTable = PointerTable(
    file=_PRISM_ROWS_PATH, table=_POINTER_TABLE, pointer=_POINTER, row=_PRISM_MAP_ROW)

VANILLA_MAP_HEADERS: Parallel = Parallel(VANILLA_MAP_CONSTS, VANILLA_MAP_ROWS)
POLISHED_MAP_HEADERS: Parallel = Parallel(POLISHED_MAP_CONSTS, POLISHED_MAP_ROWS)
PRISM_MAP_HEADERS: Parallel = Parallel(PRISM_MAP_CONSTS, PRISM_MAP_ROWS)
