#!/usr/bin/env python3
"""Helpers for one-file-per-map lists: a list and its map files in a temporary directory, the line
and file helpers, and the oracle that reads the maps of the pinned trees.
"""

from __future__ import annotations

import importlib
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_map_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.includes.file_set import FileSet  # noqa: E402
from crystal_studio_sdk.mappings.includes.sections import SectionName  # noqa: E402
from crystal_studio_sdk.mappings.mapping import MAP_FIELD, EntityFieldMapping, MappedFields  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree  # noqa: E402


# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
declarations: ModuleType = importlib.import_module("include_declarations")

Result = TypeVar("Result")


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

SECTION_FIELD: FieldName = FieldName("script_section")

GROVE: MapLabel = MapLabel("Grove")

SECTION_NAME: SectionName = SectionName("Script Data 1")


def build_values(map: MapLabel = GROVE,
                 section: SectionName | None = SECTION_NAME) -> dict[FieldName, SourceText]:
    """The values of `map`'s entry; no section field when `section` is None."""
    values: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(map)}
    if section is not None:
        values[SECTION_FIELD] = SourceText(section)
    return values


def read_entry(mapping: EntityFieldMapping, tree: LoadedTree, map: MapLabel) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: mapping.read_entries(tree, map),
                                            f"reading the entry of {map}")
    need(len(entries) == 1, f"{map}: {len(entries)} entries, expected one")
    return entries[0]


# --------------------------------------------------------------- real trees

_SECTION_LINE: re.Pattern[str] = re.compile(r'\s*SECTION\s+"(?P<name>[^"]*)"')

_MAP_INCLUDE_LINE: re.Pattern[str] = re.compile(r'\s*INCLUDE\s+"maps/(?P<label>\w+)\.asm"')

_SAMPLE_SIZE: int = 3


class PinnedScripts(NamedTuple):
    folder: str
    mapping: FileSet
    rows_path: AsmPath                        # the list that names every map
    row_word: str
    map_count: int

CRYSTAL_ROWS_PATH: AsmPath = AsmPath("data/maps/maps.asm")


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def list_code_lines(source: Path) -> list[str]:
    """The lines of `source` that hold code, without their comments, macro definitions left
    out."""
    lines: list[str] = []
    inside_definition: bool = False
    text: str = source.read_text("utf-8")
    for raw in text.split("\n"):
        code: str = raw.split(";", 1)[0].rstrip()
        words: list[str] = code.split()
        inside_definition = inside_definition or words[:1] == ["MACRO"]
        if words and not inside_definition:
            lines.append(code)
        inside_definition = inside_definition and words[:1] != ["ENDM"]
    return lines


def list_maps(pinned: PinnedScripts, root: Path) -> list[MapLabel]:
    call: re.Pattern[str] = re.compile(rf"\s*{pinned.row_word}\s+(?P<label>\w+)\s*,")
    lines: list[str] = list_code_lines(root / pinned.rows_path)
    found: list[re.Match[str] | None] = [call.match(code) for code in lines]
    maps: list[MapLabel] = [MapLabel(match.group("label")) for match in found if match]
    need(len(set(maps)) == pinned.map_count,
         f"{pinned.folder}: the oracle finds {len(maps)} maps")
    return maps


def read_raw_sections(source: Path) -> dict[MapLabel, SectionName]:
    """For each map file that `source` includes, the `SECTION` above its line."""
    sections: dict[MapLabel, SectionName] = {}
    current: SectionName | None = None
    lines: list[str] = list_code_lines(source)
    for code in lines:
        opened: re.Match[str] | None = _SECTION_LINE.match(code)
        if opened is not None:
            current = SectionName(opened.group("name"))
        included: re.Match[str] | None = _MAP_INCLUDE_LINE.match(code)
        if included is not None and current is not None:
            sections[MapLabel(included.group("label"))] = current
    return sections


def need_every_map_read(pinned: PinnedScripts) -> None:
    root: Path = require_tree_root(pinned.folder)
    maps: list[MapLabel] = list_maps(pinned, root)
    sections: dict[MapLabel, SectionName] = read_raw_sections(root / pinned.mapping.listing)
    tree: LoadedTree = LoadedTree(root)
    wrong: list[str] = []
    for map in maps:
        entry: MappedFields = read_entry(pinned.mapping, tree, map)
        wanted: dict[FieldName, SourceText] = build_values(map, sections[map])
        if entry.problem or entry.values != wanted:
            wrong.append(f"{map}: {entry.problem or dict(entry.values)}")
    need(not wrong, f"{pinned.folder}: {len(wrong)} maps read otherwise than the oracle, "
                    f"such as {wrong[:_SAMPLE_SIZE]}")


def need_every_map_round_trip(pinned: PinnedScripts) -> None:
    root: Path = require_tree_root(pinned.folder)
    maps: list[MapLabel] = list_maps(pinned, root)
    tree: LoadedTree = LoadedTree(root)
    problems: list[str] = [read_entry(pinned.mapping, tree, map).problem for map in maps]
    troubled: list[str] = [problem for problem in problems if problem]
    need(not troubled, f"{pinned.folder}: {len(troubled)} maps have a problem")
    failures: list[str] = need_done(lambda: check_map_round_trip(pinned.mapping, tree, maps),
                                    f"{pinned.folder}: the round trip")
    need(failures == [], f"{pinned.folder}: {len(failures)} failures, "
                         f"such as {failures[:_SAMPLE_SIZE]}")
