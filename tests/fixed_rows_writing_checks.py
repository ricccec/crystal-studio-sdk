#!/usr/bin/env python3
"""Helpers for changing `FixedRowTable` rows: a tree in a temporary directory, the change checks,
and the oracle that reads the wild rows of the three pinned trees.
"""

from __future__ import annotations

import importlib
import re
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple, TypeVar

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .wild_declarations import TreeName, TreeWildTables, WildArea

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line, LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel, Unreadable  # noqa: E402
from crystal_studio_sdk.mappings import checks  # noqa: E402
from crystal_studio_sdk.mappings.mapping import EntityFieldMapping, FilePatch, MappedFields  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree, ParsedTree  # noqa: E402


# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("wild_declarations")

WILD_TABLES: dict[TreeName, TreeWildTables] = _declarations.WILD_TABLES

Result = TypeVar("Result")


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


#: What the check puts after each written text.
SUFFIX: str = " + 0"


class RecordedChange(NamedTuple):
    path: AsmPath
    line: LineId
    texts: dict[FieldName, SourceText]        # the changed values that end in the suffix


class RecordingMapping(EntityFieldMapping):
    """Passes everything on to a table, and records the new texts each change is given."""

    def __init__(self, table: EntityFieldMapping) -> None:
        self._table: EntityFieldMapping = table
        self.changes: list[RecordedChange] = []

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self._table.list_mapped_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        return self._table.read_entries(files, map)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        return self._table.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        texts: dict[FieldName, SourceText] = {
            name: value for name, value in changed.items() if value.endswith(SUFFIX)}
        if texts:
            record: RecordedChange = RecordedChange(entry.path, entry.line, texts)
            self.changes.append(record)
        return self._table.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        return self._table.patch_to_remove(files, entry)


# --------------------------------------------------------------- real tree

TREE_FOLDERS: dict[TreeName, str] = {
    "vanilla": "pokecrystal", "polished": "polishedcrystal", "prism": "pokeprism",
}

ROW_COUNTS: dict[TreeName, dict[WildArea, int]] = {
    "vanilla": {"grass": 1911, "water": 186, "swarm": 42},
    "polished": {"grass": 3402, "water": 321, "swarm": 42},
    "prism": {"grass": 2205, "water": 237},
}

PRISM_MAP_COUNT: int = 448

_CRYSTAL_HEADS: re.Pattern[str] = re.compile(r"^\tmap_attributes (\w+),", re.MULTILINE)

_PRISM_HEADS: re.Pattern[str] = re.compile(r"^\tmap_header_2 (\w+),", re.MULTILINE)


#: A row of a wild block: a level, a species and maybe a form. A rates line has no species.
_RAW_ROW: re.Pattern[str] = re.compile(
    r"\t(?:db|wildmon) +([^,;]+), ([A-Z]\w*)(?:, ([A-Z]\w*))?[ \t]*(?:;.*)?")


class RawRow(NamedTuple):
    path: AsmPath
    number: int


@cache
def require_root(tree_name: TreeName) -> Path:
    """The pinned tree; a missing one fails, naming the path looked for."""
    folder: str = TREE_FOLDERS[tree_name]
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


@cache
def load_tree(tree_name: TreeName) -> LoadedTree:
    root: Path = require_root(tree_name)
    return LoadedTree(root)


@cache
def list_maps(tree_name: TreeName) -> tuple[MapLabel, ...]:
    root: Path = require_root(tree_name)
    if tree_name != "prism":
        heads: str = (root / "data/maps/attributes.asm").read_text("utf-8")
        labels: list[str] = _CRYSTAL_HEADS.findall(heads)
        maps: tuple[MapLabel, ...] = tuple(MapLabel(label) for label in labels)
        need(bool(maps), f"the oracle found no map of {tree_name}")
        return maps
    headers: str = (root / "maps/second_map_headers.asm").read_text("utf-8")
    prism_labels: list[str] = _PRISM_HEADS.findall(headers)
    with_file: tuple[MapLabel, ...] = tuple(MapLabel(label) for label in prism_labels
                                            if (root / f"maps/{label}.asm").is_file())
    need(len(with_file) == PRISM_MAP_COUNT,
         f"the oracle found {len(with_file)} maps, not {PRISM_MAP_COUNT}")
    return with_file


def list_raw_rows(tree_name: TreeName, area: WildArea) -> set[RawRow]:
    root: Path = require_root(tree_name)
    found: set[RawRow] = set()
    for name in WILD_TABLES[tree_name][area].files:
        text: str = (root / name).read_text("utf-8")
        lines: list[RawLine] = [RawLine(line) for line in text.split("\n")]
        path: AsmPath = AsmPath(name)
        rows: list[RawRow] = [RawRow(path, number) for number, line in enumerate(lines, start=1)
                              if _RAW_ROW.fullmatch(line)]
        found.update(rows)
    return found


def find_raw_row(tree: LoadedTree, change: RecordedChange) -> RawRow:
    line: Line = tree.read_file(change.path).find_line(change.line)
    return RawRow(change.path, line.number)


def need_every_row_changed_back(tree_name: TreeName, area: WildArea) -> None:
    """The check over every map reports nothing, and the rows it changed are the raw ones."""
    raw: set[RawRow] = list_raw_rows(tree_name, area)
    expected: int = ROW_COUNTS[tree_name][area]
    need(len(raw) == expected, f"the oracle found {len(raw)} rows, not {expected}")
    tree: LoadedTree = load_tree(tree_name)
    maps: tuple[MapLabel, ...] = list_maps(tree_name)
    recording: RecordingMapping = RecordingMapping(WILD_TABLES[tree_name][area])
    failures: list[str] = need_done(
        lambda: checks.check_change_round_trip(recording, tree, maps),
        f"checking the {area} of {tree_name}")
    need(not failures, f"{len(failures)} failures, the first: {failures[:3]}")
    changed: set[RawRow] = {find_raw_row(tree, change) for change in recording.changes}
    missed: list[RawRow] = sorted(raw - changed)
    need(changed == raw, f"{len(changed)} rows changed, not {expected}; missed {missed[:3]}")
    print(f"       {tree_name} {area}: {len(changed)} entries changed and changed back")
