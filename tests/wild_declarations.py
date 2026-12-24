"""The wild grass, water and swarm tables of the three pinned trees, each a `FixedRowTable`."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Literal, TypeAlias

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from crystal_studio_sdk.mappings.fixed_rows.fixed_row_table import FixedRowTable  # noqa: E402
from crystal_studio_sdk.mappings.fixed_rows.map_constants import HeadConstants  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

TreeName = Literal["vanilla", "polished", "prism"]
WildArea = Literal["grass", "water", "swarm"]
TreeWildTables: TypeAlias = dict[WildArea, FixedRowTable]

_TIMES_OF_DAY: tuple[SourceText, ...] = (SourceText("morn"), SourceText("day"), SourceText("nite"))
_SLOTS_PER_TIME: int = 7
_TIMED_ROW_COUNT: int = len(_TIMES_OF_DAY) * _SLOTS_PER_TIME
_WATER_ROW_COUNT: int = 3
_TIME: FieldName = FieldName("time")
_SLOT: FieldName = FieldName("slot")
_CONSTANT: FieldName = FieldName("const")
_END_MARK: FieldName = FieldName("mark")
_END_OF_LIST: SourceText = SourceText("-1")


def _find_timed_slot(index: int) -> FieldValues:
    time: SourceText = _TIMES_OF_DAY[index // _SLOTS_PER_TIME]
    slot: SourceText = SourceText(str(index % _SLOTS_PER_TIME))
    return {_TIME: time, _SLOT: slot}


def _find_water_slot(index: int) -> FieldValues:
    slot: SourceText = SourceText(str(index))
    return {_SLOT: slot}


def _marks_end_of_list(values: FieldValues) -> bool:
    return values[_END_MARK] == _END_OF_LIST


def _declare_head_constants(file: str, head: str) -> HeadConstants:
    head_line: MacroLine = MacroLine(head)
    heads: Table = Table(file=file, head=head_line, rows=())
    return HeadConstants(heads, _CONSTANT)


_CRYSTAL_CONSTANTS: HeadConstants = _declare_head_constants(
    "data/maps/attributes.asm", "map_attributes {label}, {const}, {border}")
_PRISM_CONSTANTS: HeadConstants = _declare_head_constants(
    "maps/second_map_headers.asm", "map_header_2 {label}, {const}, {border}, {dirs}")

_GRASS_HEAD: MacroLine = MacroLine("def_grass_wildmons {const}")
_WATER_HEAD: MacroLine = MacroLine("def_water_wildmons {const}")
_VANILLA_SWARM_HEAD: MacroLine = MacroLine("map_id {const}")
_PRISM_HEAD: MacroLine = MacroLine("wildmap {const}")
_THREE_RATES: MacroLine = MacroLine("db {morn_rate}, {day_rate}, {nite_rate}")
_ONE_RATE: MacroLine = MacroLine("db {rate}")
_BYTE_ROW: MacroLine = MacroLine("db {level}, {species}")
_POLISHED_ROW: MacroLine = MacroLine("wildmon {level}, {species}, {form?}")


def _name_wild_files(area: WildArea, *regions: str) -> tuple[str, ...]:
    return tuple(f"data/wild/{region}_{area}.asm" for region in regions)


def _declare_timed_table(files: tuple[str, ...], head: MacroLine, constants: HeadConstants,
                         row: MacroLine, rates: MacroLine) -> FixedRowTable:
    position: Callable[[int], FieldValues] = _find_timed_slot
    return FixedRowTable(files=files, head=head, constants=constants, rows=(row,),
                         fixed_rows=_TIMED_ROW_COUNT, fields_from_position=position, skip=rates)


def _declare_water_table(files: tuple[str, ...], head: MacroLine, constants: HeadConstants,
                         row: MacroLine) -> FixedRowTable:
    position: Callable[[int], FieldValues] = _find_water_slot
    return FixedRowTable(files=files, head=head, constants=constants, rows=(row,),
                         fixed_rows=_WATER_ROW_COUNT, fields_from_position=position, skip=_ONE_RATE)


def _declare_vanilla_tables() -> TreeWildTables:
    grass_files: tuple[str, ...] = _name_wild_files("grass", "johto", "kanto")
    water_files: tuple[str, ...] = _name_wild_files("water", "johto", "kanto")
    grass: FixedRowTable = _declare_timed_table(
        grass_files, _GRASS_HEAD, _CRYSTAL_CONSTANTS,
        _BYTE_ROW, _THREE_RATES)
    water: FixedRowTable = _declare_water_table(
        water_files, _WATER_HEAD, _CRYSTAL_CONSTANTS, _BYTE_ROW)
    swarm: FixedRowTable = _declare_timed_table(
        ("data/wild/swarm_grass.asm",), _VANILLA_SWARM_HEAD, _CRYSTAL_CONSTANTS,
        _BYTE_ROW, _THREE_RATES)
    end_line: MacroLine = MacroLine("db {mark}", when=_marks_end_of_list)
    ended_swarm: FixedRowTable = replace(swarm, end_line=end_line)
    ended_grass: FixedRowTable = _end_at(grass, "end_grass_wildmons")
    ended_water: FixedRowTable = _end_at(water, "end_water_wildmons")
    return {"grass": ended_grass, "water": ended_water, "swarm": ended_swarm}


def _declare_polished_tables() -> TreeWildTables:
    grass_files: tuple[str, ...] = _name_wild_files("grass", "johto", "kanto", "orange")
    water_files: tuple[str, ...] = _name_wild_files("water", "johto", "kanto", "orange")
    grass: FixedRowTable = _declare_timed_table(
        grass_files, _GRASS_HEAD, _CRYSTAL_CONSTANTS,
        _POLISHED_ROW, _ONE_RATE)
    water: FixedRowTable = _declare_water_table(
        water_files, _WATER_HEAD, _CRYSTAL_CONSTANTS,
        _POLISHED_ROW)
    swarm: FixedRowTable = _declare_timed_table(
        ("data/wild/swarm_grass.asm",), _GRASS_HEAD, _CRYSTAL_CONSTANTS, _POLISHED_ROW, _ONE_RATE)
    ended_grass: FixedRowTable = _end_at(grass, "end_grass_wildmons")
    ended_water: FixedRowTable = _end_at(water, "end_water_wildmons")
    ended_swarm: FixedRowTable = _end_at(swarm, "end_grass_wildmons")
    return {"grass": ended_grass, "water": ended_water, "swarm": ended_swarm}


def _declare_prism_tables() -> TreeWildTables:
    regions: tuple[str, ...] = ("naljo", "rijon", "johto", "kanto", "sevii", "tunod", "mystery")
    grass_files: tuple[str, ...] = _name_wild_files("grass", *regions)
    water_files: tuple[str, ...] = _name_wild_files("water", *regions)
    grass: FixedRowTable = _declare_timed_table(
        grass_files, _PRISM_HEAD, _PRISM_CONSTANTS, _BYTE_ROW,
        _THREE_RATES)
    water: FixedRowTable = _declare_water_table(
        water_files, _PRISM_HEAD, _PRISM_CONSTANTS, _BYTE_ROW)
    ended_grass: FixedRowTable = _end_at(grass, "endwildmap")
    ended_water: FixedRowTable = _end_at(water, "endwildmap")
    return {"grass": ended_grass, "water": ended_water}


def _end_at(table: FixedRowTable, end_name: str) -> FixedRowTable:
    """`table` with blocks that the macro `end_name` ends."""
    return replace(table, ends=(end_name,))


WILD_TABLES: dict[TreeName, TreeWildTables] = {
    "vanilla": _declare_vanilla_tables(),
    "polished": _declare_polished_tables(),
    "prism": _declare_prism_tables(),
}
