#!/usr/bin/env python3
"""Helpers for adding `Table` rows: a tree in a temporary directory, the row and list helpers, and
the oracle that reads the connection and event lists of the pinned trees.
"""

from __future__ import annotations

import importlib
import re
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .table_declarations import EventList

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.mapping import EntityFieldMapping, FilePatch, MappedFields  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree, ParsedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402


# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
declarations: ModuleType = importlib.import_module("table_declarations")

SAMPLE_SIZE: int = 3


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?:\.?\w+::?\s+)?(?P<word>\w+)\s*(?P<rest>.*)")

VANILLA_ROW_WORDS: dict[EventList, str] = {
    "warp": "warp_event", "coord": "coord_event", "bg": "bg_event", "object": "object_event",
}


class RawCall(NamedTuple):
    word: str
    first_argument: str


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def read_raw_calls(source: Path) -> list[RawCall]:
    """Every macro call of `source` outside a macro definition."""
    calls: list[RawCall] = []
    inside_definition: bool = False
    for raw in source.read_text("utf-8").split("\n"):
        found: re.Match[str] | None = _CALL.match(raw.split(";", 1)[0])
        if found is None:
            continue
        word: str = found.group("word")
        inside_definition = inside_definition or word == "MACRO"
        if not inside_definition:
            first_argument: str = found.group("rest").split(",")[0].strip()
            call: RawCall = RawCall(word, first_argument)
            calls.append(call)
        inside_definition = inside_definition and word != "ENDM"
    return calls


def list_head_maps(source: Path, head_word: str) -> list[MapLabel]:
    return [MapLabel(call.first_argument) for call in read_raw_calls(source) if call.word == head_word]


def count_raw_rows(sources: list[Path], words: tuple[str, ...]) -> int:
    return sum(call.word in words for source in sources for call in read_raw_calls(source))


class RecordingMapping(EntityFieldMapping):
    """`table`, noting the line of every entry it is asked to change and counting removals."""

    def __init__(self, table: Table) -> None:
        self.table: Table = table
        self.asked_to_change: set[tuple[AsmPath, LineId]] = set()
        self.removals: int = 0

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self.table.list_mapped_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        return self.table.read_entries(files, map)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        return self.table.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        self.asked_to_change.add((entry.path, entry.line))
        return self.table.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        self.removals += 1
        return self.table.patch_to_remove(files, entry)


class PinnedList(NamedTuple):
    name: str                                 # the tree and the list, for messages
    oracle_count: int
    pinned_count: int


def need_round_trip(tree: LoadedTree, table: Table, maps: list[MapLabel],
                    paths_read: list[AsmPath], pinned: PinnedList) -> None:
    held: list[AsmFile] = [tree.read_file(path) for path in paths_read]
    mapping: RecordingMapping = RecordingMapping(table)
    started: float = time.perf_counter()
    failures: list[str] = check_round_trip(mapping, tree, maps)
    changed_count: int = len(mapping.asked_to_change)
    print(f"  {pinned.name}: {changed_count} entries checked in {time.perf_counter() - started:.1f}s")
    need(not failures, f"{pinned.name}: {len(failures)} failures, first {failures[:SAMPLE_SIZE]}")
    need(pinned.oracle_count > 0, f"{pinned.name}: the oracle found no row")
    need(changed_count == mapping.removals == pinned.oracle_count == pinned.pinned_count,
         f"{pinned.name}: {changed_count} asked to change, {mapping.removals} removed, "
         f"{pinned.oracle_count} in the files, {pinned.pinned_count} expected")
    moved: list[AsmPath] = [path for path, before in zip(paths_read, held)
                            if tree.read_file(path) is not before]
    need(not moved, f"{pinned.name}: not put back: {moved[:SAMPLE_SIZE]}")


def need_connections_round_trip(folder: str, table: Table, head_word: str,
                                pinned_count: int) -> None:
    root: Path = require_tree_root(folder)
    source: Path = root / table.file
    maps: list[MapLabel] = list_head_maps(source, head_word)
    path: AsmPath = AsmPath(table.file)
    oracle_count: int = count_raw_rows([source], ("connection",))
    pinned: PinnedList = PinnedList(f"{folder} connections", oracle_count, pinned_count)
    tree: LoadedTree = LoadedTree(root)
    need_round_trip(tree, table, maps, [path], pinned)


def need_event_lists_round_trip(folder: str, tables: dict[EventList, Table],
                                words: dict[EventList, tuple[str, ...]],
                                pinned_counts: dict[EventList, int]) -> None:
    root: Path = require_tree_root(folder)
    sources: list[Path] = sorted((root / "maps").glob("*.asm"))
    maps: list[MapLabel] = [MapLabel(source.stem) for source in sources]
    paths_read: list[AsmPath] = [AsmPath(f"maps/{source.name}") for source in sources]
    tree: LoadedTree = LoadedTree(root)
    for name, table in tables.items():
        oracle_count: int = count_raw_rows(sources, words[name])
        pinned: PinnedList = PinnedList(f"{folder} {name} rows", oracle_count, pinned_counts[name])
        need_round_trip(tree, table, maps, paths_read, pinned)
