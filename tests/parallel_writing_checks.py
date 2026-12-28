#!/usr/bin/env python3
"""Helpers for changing the two-list map entries: a tree in a temporary directory, the zone
helpers, and the oracle that reads the maps of the three pinned trees.
"""

from __future__ import annotations

import importlib
import re
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_map_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.mapping import EntityFieldMapping, FilePatch, MappedFields  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree, ParsedTree  # noqa: E402


# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
declarations: ModuleType = importlib.import_module("map_declarations")

Result = TypeVar("Result")

SAMPLE_SIZE: int = 3


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_done(call: Callable[[], Result], action: str) -> Result:
    """What `call` returns. A call that is refused or cannot read fails on an assertion that
    names `action`."""
    try:
        return call()
    except (Unreadable, ValueError) as error:
        raise AssertionError(f"{action}: raised {type(error).__name__}: {error}") from error


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

CONSTS_PATH: AsmPath = AsmPath("constants/zone_constants.asm")

ROWS_PATH: AsmPath = AsmPath("data/zones.asm")

NAMED_GROUP: MacroLine = MacroLine("newgroup {group}")

CONST_ROW: MacroLine = MacroLine("zone_const {const}, {width}, {height}")

ZONE_ROW: MacroLine = MacroLine("zone {label}, {tileset}")


def build_consts(row: MacroLine = CONST_ROW) -> GroupedList:
    return GroupedList(file=CONSTS_PATH, group=NAMED_GROUP, row=row, ends=("endgroup",))


def build_rows(row: MacroLine = ZONE_ROW) -> PointerTable:
    pointer: MacroLine = MacroLine("dw {group_label}")
    return PointerTable(file=ROWS_PATH, table="Pointers", pointer=pointer, row=row,
                        before_rows=("table_width",), after_rows=("assert_table_length",))

_CONSTS: GroupedList = build_consts()

ROWS: PointerTable = build_rows()

ZONES: Parallel = Parallel(_CONSTS, ROWS)


def list_file_lines(tree: LoadedTree, path: AsmPath) -> list[str]:
    text: str = tree.read_file(path).render_text()
    return text.removesuffix("\n").split("\n")


def need_file(tree: LoadedTree, path: AsmPath, expected: Sequence[str]) -> None:
    found: list[str] = list_file_lines(tree, path)
    need(found == list(expected), f"{path} holds {found}, expected {list(expected)}")


def read_zone(tree: LoadedTree, map: MapLabel, zones: Parallel = ZONES) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: zones.read_entries(tree, map), "reading")
    need(len(entries) == 1, f"{len(entries)} entries read for {map}, not one")
    need(not entries[0].problem, f"{map} has the problem {entries[0].problem!r}")
    return entries[0]


def apply_patches_of(tree: LoadedTree, patch: Callable[[], list[FilePatch]], action: str) -> None:
    patches: list[FilePatch] = need_done(patch, action)
    need_done(lambda: apply_file_patches(tree, patches), f"applying the patches of {action}")


def change_zone(tree: LoadedTree, entry: MappedFields, changed: FieldValues,
                zones: Parallel = ZONES) -> None:
    apply_patches_of(tree, lambda: zones.patch_to_change(tree, entry, changed), "changing")


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?P<word>\w+)\s*(?P<rest>.*)")

_GLOBAL_LABEL: re.Pattern[str] = re.compile(r"(?P<label>[A-Za-z_]\w*)::?")

_POINTER_TABLE_LABEL: str = "MapGroupPointers"

_POINTER_WORD: str = "dw"

_GROUP_WORD: str = "newgroup"

_COMMENT_MARK: str = ";"

_MACRO_OPENER: str = "MACRO"

_MACRO_CLOSER: str = "ENDM"

_CHANGED_GROUP: int = 2

_CHANGED_VALUES: dict[FieldName, SourceText] = named(width="99", tileset="TILESET_CHANGED")


class RawRow(NamedTuple):
    number: int                               # its line, from 1
    name: SourceText                          # its first argument

RawGroup = list[RawRow]


class PinnedMaps(NamedTuple):
    folder: str
    pairing: Parallel
    const_word: str
    row_word: str
    map_count: int


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


class RawCode(NamedTuple):
    number: int
    code: str


def list_raw_code_lines(source: Path) -> list[RawCode]:
    """The lines of `source` that hold code, those of macro definitions left out."""
    lines: list[RawCode] = []
    inside_definition: bool = False
    for number, raw in enumerate(source.read_text("utf-8").split("\n"), start=1):
        code: str = raw.split(_COMMENT_MARK, 1)[0].rstrip()
        words: list[str] = code.split()
        inside_definition = inside_definition or words[:1] == [_MACRO_OPENER]
        if words and not inside_definition:
            line: RawCode = RawCode(number, code)
            lines.append(line)
        inside_definition = inside_definition and words[:1] != [_MACRO_CLOSER]
    return lines


def read_raw_row(number: int, arguments: str) -> RawRow:
    name: SourceText = SourceText(arguments.split(",")[0].strip())
    return RawRow(number, name)


def read_raw_const_groups(source: Path, row_word: str) -> list[RawGroup]:
    groups: list[RawGroup] = []
    for number, code in list_raw_code_lines(source):
        found: re.Match[str] | None = _CALL.match(code)
        if found is None:
            continue
        if found.group("word") == _GROUP_WORD:
            groups.append([])
        elif found.group("word") == row_word:
            row: RawRow = read_raw_row(number, found.group("rest"))
            groups[-1].append(row)
    return groups


def read_raw_row_groups(source: Path, row_word: str) -> list[RawGroup]:
    """The rows under each label the pointer table names, in the table's order."""
    pointed: list[str] = []
    blocks: dict[str, RawGroup] = {}
    open_label: str = ""
    for number, code in list_raw_code_lines(source):
        label: re.Match[str] | None = _GLOBAL_LABEL.match(code)
        found: re.Match[str] | None = _CALL.match(code)
        if label is not None:
            open_label = label.group("label")
            blocks[open_label] = []
        elif found is not None and open_label == _POINTER_TABLE_LABEL:
            if found.group("word") == _POINTER_WORD:
                pointed.append(found.group("rest").strip())
        elif found is not None and found.group("word") == row_word and open_label:
            row: RawRow = read_raw_row(number, found.group("rest"))
            blocks[open_label].append(row)
    return [blocks[pointed_label] for pointed_label in pointed]


def list_raw_maps(pinned: PinnedMaps, root: Path) -> list[MapLabel]:
    source: Path = root / pinned.pairing.by_label.file
    groups: list[RawGroup] = read_raw_row_groups(source, pinned.row_word)
    maps: list[MapLabel] = [MapLabel(row.name) for group in groups for row in group]
    need(len(maps) == pinned.map_count,
         f"{pinned.folder}: the oracle finds {len(maps)} maps, {pinned.map_count} expected")
    return maps


class RecordingMapping(EntityFieldMapping):
    """`pairing`, counting the additions and removals it is asked for."""

    def __init__(self, pairing: Parallel) -> None:
        self.pairing: Parallel = pairing
        self.additions: int = 0
        self.removals: int = 0

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self.pairing.list_mapped_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        return self.pairing.read_entries(files, map)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        self.additions += 1
        return self.pairing.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        return self.pairing.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        self.removals += 1
        return self.pairing.patch_to_remove(files, entry)


def need_every_map_round_tripped(pinned: PinnedMaps) -> None:
    root: Path = require_tree_root(pinned.folder)
    maps: list[MapLabel] = list_raw_maps(pinned, root)
    tree: LoadedTree = LoadedTree(root)
    mapping: RecordingMapping = RecordingMapping(pinned.pairing)
    started: float = time.perf_counter()
    failures: list[str] = need_done(
        lambda: check_map_round_trip(mapping, tree, maps), "checking")
    print(f"  {pinned.folder}: {len(maps)} maps round-tripped in "
          f"{time.perf_counter() - started:.1f}s")
    need(not failures,
         f"{pinned.folder}: {len(failures)} failures, first {failures[:SAMPLE_SIZE]}")
    done: tuple[int, int] = (mapping.additions, mapping.removals)
    need(done == (len(maps), len(maps)), f"{pinned.folder}: added and removed {done} times")


class ChangedMap(NamedTuple):
    """One map and the line of each file that holds its row, by the raw lines of the tree."""

    map: MapLabel
    const_line: int
    row_line: int


def find_raw_map(pinned: PinnedMaps, root: Path) -> ChangedMap:
    """The first map of the second group."""
    consts_source: Path = root / pinned.pairing.by_position.file
    rows_source: Path = root / pinned.pairing.by_label.file
    const_groups: list[RawGroup] = read_raw_const_groups(consts_source, pinned.const_word)
    row_groups: list[RawGroup] = read_raw_row_groups(rows_source, pinned.row_word)
    const: RawRow = const_groups[_CHANGED_GROUP - 1][0]
    row: RawRow = row_groups[_CHANGED_GROUP - 1][0]
    map: MapLabel = MapLabel(row.name)
    return ChangedMap(map, const.number, row.number)


def list_changed_numbers(before: list[str], after: list[str]) -> list[int]:
    need(len(before) == len(after), f"{len(before)} lines became {len(after)}")
    return [number for number, (old, new) in enumerate(zip(before, after), start=1)
            if old != new]


def need_one_map_changed_and_back(pinned: PinnedMaps) -> None:
    root: Path = require_tree_root(pinned.folder)
    chosen: ChangedMap = find_raw_map(pinned, root)
    tree: LoadedTree = LoadedTree(root)
    consts_path: AsmPath = AsmPath(pinned.pairing.by_position.file)
    rows_path: AsmPath = AsmPath(pinned.pairing.by_label.file)
    consts_before: list[str] = list_file_lines(tree, consts_path)
    rows_before: list[str] = list_file_lines(tree, rows_path)
    entry: MappedFields = read_zone(tree, chosen.map, pinned.pairing)
    change_zone(tree, entry, _CHANGED_VALUES, pinned.pairing)
    consts_after: list[str] = list_file_lines(tree, consts_path)
    rows_after: list[str] = list_file_lines(tree, rows_path)
    const_numbers: list[int] = list_changed_numbers(consts_before, consts_after)
    row_numbers: list[int] = list_changed_numbers(rows_before, rows_after)
    need((const_numbers, row_numbers) == ([chosen.const_line], [chosen.row_line]),
         f"{pinned.folder}: {chosen.map} changed lines {const_numbers} and {row_numbers}")
    entry_after: MappedFields = read_zone(tree, chosen.map, pinned.pairing)
    wanted: dict[FieldName, SourceText] = {**entry.values, **_CHANGED_VALUES}
    need(entry_after.values == wanted, f"{chosen.map} reads {dict(entry_after.values)}")
    old_values: dict[FieldName, SourceText] = {
        name: entry.values[name] for name in _CHANGED_VALUES}
    change_zone(tree, entry_after, old_values, pinned.pairing)
    need_file(tree, consts_path, consts_before)
    need_file(tree, rows_path, rows_before)
