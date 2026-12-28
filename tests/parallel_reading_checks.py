#!/usr/bin/env python3
"""Helpers for reading two-list entries: a list in a temporary directory, the group and row
helpers, and the oracle that reads the groups and maps of the pinned trees.
"""

from __future__ import annotations

import importlib
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.grouped.row_groups import RowGroup, RowGroups  # noqa: E402
from crystal_studio_sdk.mappings.mapping import MappedFields  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402


# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
declarations: ModuleType = importlib.import_module("map_declarations")

Result = TypeVar("Result")

SAMPLE_SIZE: int = 3


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_done(call: Callable[[], Result], action: str) -> Result:
    """What `call` returns. A call that is refused, cannot read or is not implemented fails on
    an assertion that names `action`."""
    try:
        return call()
    except (Unreadable, ValueError, NotImplementedError) as error:
        raise AssertionError(f"{action}: raised {type(error).__name__}: {error}") from error


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

CONSTS_PATH: AsmPath = AsmPath("constants/zone_constants.asm")

ROWS_PATH: AsmPath = AsmPath("data/zones.asm")

NAMED_GROUP: MacroLine = MacroLine("newgroup {group}")

CONST_ROW: MacroLine = MacroLine("zone_const {const}, {width}, {height}")

ZONE_ROW: MacroLine = MacroLine("zone {label}, {tileset}")

POINTER: MacroLine = MacroLine("dw {group_label}")

TABLE_LABEL: str = "Pointers"

WIDTH_LINES: tuple[str, ...] = ("table_width",)

LENGTH_LINES: tuple[str, ...] = ("assert_table_length",)

CONSTS: GroupedList = GroupedList(file=CONSTS_PATH, group=NAMED_GROUP, row=CONST_ROW,
                                  ends=("endgroup", "DEF"))

ROWS: PointerTable = PointerTable(file=ROWS_PATH, table=TABLE_LABEL, pointer=POINTER,
                                  row=ZONE_ROW, before_rows=WIDTH_LINES,
                                  after_rows=LENGTH_LINES)

ZONES: Parallel = Parallel(CONSTS, ROWS)


def read_zone(tree: LoadedTree, map: MapLabel, zones: Parallel = ZONES) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: zones.read_entries(tree, map), "reading")
    need(len(entries) == 1, f"{len(entries)} entries read for {map}, not one")
    return entries[0]


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?P<word>\w+)\s*(?P<rest>.*)")

_GLOBAL_LABEL: re.Pattern[str] = re.compile(r"(?P<label>[A-Za-z_]\w*)::?")

_POINTER_TABLE_LABEL: str = "MapGroupPointers"

_POINTER_WORD: str = "dw"

_GROUP_WORD: str = "newgroup"

RawRow = tuple[SourceText, ...]

RawGroup = list[RawRow]


class PinnedMaps(NamedTuple):
    folder: str
    pairing: Parallel
    consts: GroupedList
    rows: PointerTable
    heads: Table
    const_word: str
    row_word: str
    const_fields: tuple[FieldName, ...]       # the fields of the arguments, in order
    row_fields: tuple[FieldName, ...]
    group_count: int
    map_count: int
    empty_groups: tuple[int, ...]             # numbered from 1
    consts_unlike_head: frozenset[MapLabel]   # maps whose paired const is not their head's

CRYSTAL_CONST_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "const", "width", "height"))


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def list_raw_code_lines(source: Path) -> list[str]:
    """The lines of `source` that hold code, those of macro definitions left out."""
    lines: list[str] = []
    inside_definition: bool = False
    for raw in source.read_text("utf-8").split("\n"):
        code: str = raw.split(";", 1)[0].rstrip()
        words: list[str] = code.split()
        inside_definition = inside_definition or words[:1] == ["MACRO"]
        if words and not inside_definition:
            lines.append(code)
        inside_definition = inside_definition and words[:1] != ["ENDM"]
    return lines


def split_arguments(text: str) -> RawRow:
    return tuple(SourceText(argument.strip()) for argument in text.split(","))


def read_raw_const_groups(source: Path, row_word: str) -> list[RawGroup]:
    groups: list[RawGroup] = []
    for code in list_raw_code_lines(source):
        found: re.Match[str] | None = _CALL.match(code)
        if found is None:
            continue
        if found.group("word") == _GROUP_WORD:
            groups.append([])
        elif found.group("word") == row_word:
            arguments: RawRow = split_arguments(found.group("rest"))
            groups[-1].append(arguments)
    return groups


def read_raw_row_groups(source: Path, row_word: str) -> list[RawGroup]:
    """The rows under each label the pointer table names, in the table's order."""
    pointed: list[str] = []
    blocks: dict[str, RawGroup] = {}
    open_label: str = ""
    for code in list_raw_code_lines(source):
        label: re.Match[str] | None = _GLOBAL_LABEL.match(code)
        found: re.Match[str] | None = _CALL.match(code)
        if label is not None:
            open_label = label.group("label")
            blocks[open_label] = []
        elif found is not None and open_label == _POINTER_TABLE_LABEL:
            if found.group("word") == _POINTER_WORD:
                pointed.append(found.group("rest").strip())
        elif found is not None and found.group("word") == row_word and open_label:
            arguments: RawRow = split_arguments(found.group("rest"))
            blocks[open_label].append(arguments)
    return [blocks[pointed_label] for pointed_label in pointed]


class RawMaps(NamedTuple):
    """The two lists as the raw lines of the tree hold them."""

    const_groups: list[RawGroup]
    row_groups: list[RawGroup]


def read_raw_maps(pinned: PinnedMaps, root: Path) -> RawMaps:
    consts: list[RawGroup] = read_raw_const_groups(root / pinned.consts.file, pinned.const_word)
    rows: list[RawGroup] = read_raw_row_groups(root / pinned.rows.file, pinned.row_word)
    for groups in (consts, rows):
        maps: int = sum(len(group) for group in groups)
        need((len(groups), maps) == (pinned.group_count, pinned.map_count),
             f"{pinned.folder}: the oracle finds {maps} maps in {len(groups)} groups")
    return RawMaps(consts, rows)


def build_raw_values(pinned: PinnedMaps,
                     raw: RawMaps) -> dict[MapLabel, dict[FieldName, SourceText]]:
    """What each map's entry stands for, by the raw lines of the tree."""
    wanted: dict[MapLabel, dict[FieldName, SourceText]] = {}
    paired: zip[tuple[RawGroup, RawGroup]] = zip(raw.const_groups, raw.row_groups)
    for number, (consts, rows) in enumerate(paired, start=1):
        for const, row in zip(consts, rows, strict=True):
            of_const: dict[FieldName, SourceText] = dict(
                zip(pinned.const_fields, const, strict=True))
            of_row: dict[FieldName, SourceText] = dict(zip(pinned.row_fields, row, strict=True))
            of_group: dict[FieldName, SourceText] = named(group=str(number))
            wanted[MapLabel(row[0])] = {**of_const, **of_row, **of_group}
    need(len(wanted) == pinned.map_count, f"{pinned.folder}: {len(wanted)} labels in the rows")
    return wanted


def need_every_group_read(pinned: PinnedMaps, listing: RowGroups,
                          raw_groups: list[RawGroup], root: Path) -> None:
    tree: LoadedTree = LoadedTree(root)
    groups: tuple[RowGroup, ...] = need_done(lambda: listing.read_groups(tree), "reading")
    path: AsmPath = AsmPath(listing.file)
    held: AsmFile = tree.read_file(path)
    need(len(groups) == pinned.group_count, f"{pinned.folder}: {len(groups)} groups read")
    found: list[list[str]] = [[re.split(r"[\s,]+", row.code.strip())[1] for row in group.rows]
                              for group in groups]
    wanted: list[list[str]] = [[str(row[0]) for row in group] for group in raw_groups]
    wrong: list[int] = [number for number, (read, raw) in enumerate(zip(found, wanted), start=1)
                        if read != raw]
    need(not wrong, f"{pinned.folder}: {held.path} groups {wrong[:SAMPLE_SIZE]} read wrong")
    empty: tuple[int, ...] = tuple(number for number, group in enumerate(groups, start=1)
                                   if not group.rows)
    need(empty == pinned.empty_groups, f"{pinned.folder}: {held.path} empty groups {empty}")


def need_both_lists_read(pinned: PinnedMaps) -> None:
    root: Path = require_tree_root(pinned.folder)
    raw: RawMaps = read_raw_maps(pinned, root)
    need_every_group_read(pinned, pinned.consts, raw.const_groups, root)
    need_every_group_read(pinned, pinned.rows, raw.row_groups, root)


def need_every_map_read(pinned: PinnedMaps) -> None:
    root: Path = require_tree_root(pinned.folder)
    raw: RawMaps = read_raw_maps(pinned, root)
    wanted: dict[MapLabel, dict[FieldName, SourceText]] = build_raw_values(pinned, raw)
    tree: LoadedTree = LoadedTree(root)
    wrong: list[str] = []
    started: float = time.perf_counter()
    for map, values in wanted.items():
        entry: MappedFields = read_zone(tree, map, pinned.pairing)
        if entry.problem or entry.values != values:
            wrong.append(f"{map}: {dict(entry.values)} {entry.problem}")
    print(f"  {pinned.folder}: {len(wanted)} read_entries calls took "
          f"{time.perf_counter() - started:.1f}s")
    need(not wrong, f"{pinned.folder}: {len(wrong)} maps read wrong, first {wrong[:SAMPLE_SIZE]}")


def need_paired_consts_of_heads(pinned: PinnedMaps) -> None:
    root: Path = require_tree_root(pinned.folder)
    raw: RawMaps = read_raw_maps(pinned, root)
    maps: dict[MapLabel, dict[FieldName, SourceText]] = build_raw_values(pinned, raw)
    tree: LoadedTree = LoadedTree(root)
    const: FieldName = FieldName("const")
    unlike: set[MapLabel] = set()
    for map in maps:
        entry: MappedFields = read_zone(tree, map, pinned.pairing)
        head: MappedFields = read_zone_head(pinned.heads, tree, map)
        need(const in entry.values, f"{map}: no const, {entry.problem}")
        if entry.values[const] != head.values[const]:
            unlike.add(map)
    need(frozenset(unlike) == pinned.consts_unlike_head,
         f"{pinned.folder}: {len(unlike)} consts unlike their head's: "
         f"{sorted(unlike)[:SAMPLE_SIZE]}")


def read_zone_head(heads: Table, tree: LoadedTree, map: MapLabel) -> MappedFields:
    entries: list[MappedFields] = heads.read_entries(tree, map)
    need(len(entries) == 1, f"{len(entries)} heads read for {map}, not one")
    return entries[0]
