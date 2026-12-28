#!/usr/bin/env python3
"""Helpers for `Table` heads: a table in a temporary directory, the head and row helpers, and the
oracle that reads the heads of the pinned trees.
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
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import RemoveLine  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings import checks  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree, ParsedTree  # noqa: E402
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


def read_head(table: Table, tree: LoadedTree, map: MapLabel) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: table.read_entries(tree, map), "reading")
    need(len(entries) == 1, f"{len(entries)} entries read for {map}, not one")
    return entries[0]


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?:\.?\w+::?\s+)?(?P<word>\w+)\s*(?P<rest>.*)")

_GLOBAL_LABEL: re.Pattern[str] = re.compile(r"[A-Za-z_]\w*:")


class RawHead(NamedTuple):
    arguments: tuple[SourceText, ...]
    has_lines_below: bool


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


def read_raw_heads(source: Path, head_word: str) -> dict[MapLabel, RawHead]:
    """The head of each map, and whether code stands under it before the next head or label."""
    heads: dict[MapLabel, RawHead] = {}
    open_head: MapLabel | None = None
    for code in list_raw_code_lines(source):
        found: re.Match[str] | None = _CALL.match(code)
        if found is not None and found.group("word") == head_word:
            arguments: tuple[SourceText, ...] = tuple(
                SourceText(argument.strip()) for argument in found.group("rest").split(","))
            open_head = MapLabel(arguments[0])
            heads[open_head] = RawHead(arguments, False)
        elif _GLOBAL_LABEL.match(code):
            open_head = None
        elif open_head is not None:
            heads[open_head] = heads[open_head]._replace(has_lines_below=True)
    return heads


class PinnedHeads(NamedTuple):
    folder: str
    table: Table
    head_word: str
    fields: tuple[FieldName, ...]             # the fields of the head's arguments, in order
    head_count: int
    with_lines_below: int

CRYSTAL_FIELDS: tuple[FieldName, ...] = (FieldName("label"), FieldName("const"), FieldName("border"))


class LoadedHeads(NamedTuple):
    tree: LoadedTree
    heads: dict[MapLabel, RawHead]            # as the raw lines of the tree hold them


def load_pinned_heads(pinned: PinnedHeads) -> LoadedHeads:
    root: Path = require_tree_root(pinned.folder)
    heads: dict[MapLabel, RawHead] = read_raw_heads(root / pinned.table.file, pinned.head_word)
    need(len(heads) == pinned.head_count,
         f"{pinned.folder}: the oracle finds {len(heads)} heads, {pinned.head_count} expected")
    tree: LoadedTree = LoadedTree(root)
    return LoadedHeads(tree, heads)


def need_every_head_read(pinned: PinnedHeads) -> None:
    loaded: LoadedHeads = load_pinned_heads(pinned)
    wrong: list[str] = []
    started: float = time.perf_counter()
    for map, head in loaded.heads.items():
        entry: MappedFields = read_head(pinned.table, loaded.tree, map)
        wanted: dict[FieldName, SourceText] = dict(zip(pinned.fields, head.arguments))
        if entry.problem or entry.values != wanted:
            wrong.append(f"{map}: {dict(entry.values)} {entry.problem}")
    print(f"  {pinned.folder}: {len(loaded.heads)} heads read in "
          f"{time.perf_counter() - started:.1f}s")
    need(not wrong, f"{pinned.folder}: {len(wrong)} heads read wrong, first {wrong[:SAMPLE_SIZE]}")


def need_removal_refused_for_heads_with_lines_below(pinned: PinnedHeads) -> None:
    loaded: LoadedHeads = load_pinned_heads(pinned)
    wanted: set[MapLabel] = {map for map, head in loaded.heads.items() if head.has_lines_below}
    refused: set[MapLabel] = set()
    for map in loaded.heads:
        entry: MappedFields = read_head(pinned.table, loaded.tree, map)
        try:
            patches: list[FilePatch] = pinned.table.patch_to_remove(loaded.tree, entry)
        except MappingRefused:
            refused.add(map)
            continue
        removal: RemoveLine = RemoveLine(entry.line)
        expected: FilePatch = FilePatch(entry.path, removal)
        need(patches == [expected], f"{map}: removed by {patches}")
    need(refused == wanted and len(refused) == pinned.with_lines_below,
         f"{pinned.folder}: {len(refused)} removals refused, {pinned.with_lines_below} expected; "
         f"differing: {sorted(refused ^ wanted)[:SAMPLE_SIZE]}")


class RecordingMapping(EntityFieldMapping):
    """`table`, counting the additions and removals it is asked for."""

    def __init__(self, table: Table) -> None:
        self.table: Table = table
        self.additions: int = 0
        self.removals: int = 0

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self.table.list_mapped_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        return self.table.read_entries(files, map)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        self.additions += 1
        return self.table.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        return self.table.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        self.removals += 1
        return self.table.patch_to_remove(files, entry)


def need_map_round_trip(pinned: PinnedHeads) -> None:
    loaded: LoadedHeads = load_pinned_heads(pinned)
    path: AsmPath = AsmPath(pinned.table.file)
    held: AsmFile = loaded.tree.read_file(path)
    mapping: RecordingMapping = RecordingMapping(pinned.table)
    started: float = time.perf_counter()
    failures: list[str] = need_done(
        lambda: checks.check_map_round_trip(mapping, loaded.tree, list(loaded.heads)), "checking")
    print(f"  {pinned.folder}: {mapping.removals} heads checked in "
          f"{time.perf_counter() - started:.1f}s")
    need(not failures, f"{pinned.folder}: {len(failures)} failures, first {failures[:SAMPLE_SIZE]}")
    need(mapping.additions == mapping.removals == pinned.head_count,
         f"{pinned.folder}: {mapping.additions} added, {mapping.removals} removed")
    need(loaded.tree.read_file(path) is held, f"{pinned.folder}: {path} is not put back")
