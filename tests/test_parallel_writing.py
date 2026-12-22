#!/usr/bin/env python3
"""Changing, removing and adding the two rows that stand for one map in two lists paired by
position.

The hermetic half writes small asm files into a temporary directory and pins which lines a
change, a removal and an addition write, and which of them are refused.

The real half adds and removes a copy of every map of the pinned trees, and changes one field of
each file of one map and back. The maps are found in the raw lines of the tree by a regular
expression that shares no code with the mappings. No pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on its
own assertion, and a marked test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_writing.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_writing.py --runxfail   # markers ignored
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.line_patch import MacroLineError  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import (  # noqa: E402
    FieldName,
    FieldValues,
    SourceText,
)
from pret_toolkit.asmedit.linemodel.patches import (  # noqa: E402
    InsertLinesAfter,
    RemoveLine,
    ReplaceColumns,
    TextPatch,
)
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_map_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree, ParsedTree  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("map_declarations")
VANILLA_MAP_HEADERS: Parallel = _declarations.VANILLA_MAP_HEADERS
POLISHED_MAP_HEADERS: Parallel = _declarations.POLISHED_MAP_HEADERS
PRISM_MAP_HEADERS: Parallel = _declarations.PRISM_MAP_HEADERS

TestFn = Callable[[], None]
Result = TypeVar("Result")

_EXPECTED_FAILURES: dict[str, str] = {}

SAMPLE_SIZE: int = 3

VANILLA_MAP_COUNT: int = 388
POLISHED_MAP_COUNT: int = 607
PRISM_MAP_COUNT: int = 448


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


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


def raised_by(call: Callable[[], object]) -> BaseException | None:
    try:
        call()
    except BaseException as exc:
        return exc
    return None


def need_refused(call: Callable[[], object]) -> str:
    """The message of the `MappingRefused` that `call` raises."""
    error: BaseException | None = raised_by(call)
    need(isinstance(error, MappingRefused), f"raised {error!r}, not MappingRefused")
    return str(error)


def need_macro_line_error(call: Callable[[], object]) -> None:
    error: BaseException | None = raised_by(call)
    need(isinstance(error, MacroLineError), f"raised {error!r}, not MacroLineError")


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

CONSTS_PATH: AsmPath = AsmPath("constants/zone_constants.asm")
ROWS_PATH: AsmPath = AsmPath("data/zones.asm")

GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
DELL: MapLabel = MapLabel("Dell")
COPSE: MapLabel = MapLabel("Copse")
THICKET: MapLabel = MapLabel("Thicket")

NAMED_GROUP: MacroLine = MacroLine("newgroup {group}")
CONST_ROW: MacroLine = MacroLine("zone_const {const}, {width}, {height}")
HEIGHT_FIRST_ROW: MacroLine = MacroLine("zone_dims {const}, {height}, {width}")
ZONE_ROW: MacroLine = MacroLine("zone {label}, {tileset}")


def build_consts(row: MacroLine = CONST_ROW) -> GroupedList:
    return GroupedList(file=CONSTS_PATH, group=NAMED_GROUP, row=row, ends=("endgroup",))


def build_rows(row: MacroLine = ZONE_ROW) -> PointerTable:
    pointer: MacroLine = MacroLine("dw {group_label}")
    return PointerTable(file=ROWS_PATH, table="Pointers", pointer=pointer, row=row,
                        before_rows=("table_width",), after_rows=("assert_table_length",))


_CONSTS: GroupedList = build_consts()
_HEIGHT_FIRST_CONSTS: GroupedList = build_consts(HEIGHT_FIRST_ROW)
_ROWS: PointerTable = build_rows()
ZONES: Parallel = Parallel(_CONSTS, _ROWS)
HEIGHT_FIRST_ZONES: Parallel = Parallel(_HEIGHT_FIRST_CONSTS, _ROWS)

_SEASON: dict[FieldName, SourceText] = named(season="SPRING")
_INDOORS: dict[FieldName, SourceText] = named(indoors="FALSE")
_SEASONED_ROW: MacroLine = MacroLine(CONST_ROW.pattern, fixed=_SEASON)
_INDOOR_ROW: MacroLine = MacroLine(ZONE_ROW.pattern, fixed=_INDOORS)
_SEASONED_CONSTS: GroupedList = build_consts(_SEASONED_ROW)
_INDOOR_ROWS: PointerTable = build_rows(_INDOOR_ROW)
FIXED_ZONES: Parallel = Parallel(_SEASONED_CONSTS, _INDOOR_ROWS)

# The odd spacing shows that a change writes over its own arguments only.
CONST_LINES: tuple[str, ...] = (
    "\tnewgroup WOODS",                             # 1
    "\tzone_const MEADOW,  1,   2 ; first",         # 2
    "\tzone_const HEATH,  3, 4 ; second",           # 3
    "\tzone_const MOOR, 5, 6",                      # 4
    "\tendgroup",                                   # 5
    "",                                             # 6
    "\tnewgroup HILLS",                             # 7
    "\tzone_const FELL, 7, 8",                      # 8
    "\tendgroup",                                   # 9
)

ROW_LINES: tuple[str, ...] = (
    'SECTION "Zones", ROMX',                        # 1
    "Pointers:",                                    # 2
    "\ttable_width 2",                              # 3
    "\tdw GroupA",                                  # 4
    "\tdw GroupB",                                  # 5
    "\tassert_table_length 2",                      # 6
    "",                                             # 7
    "GroupA:",                                      # 8
    "\ttable_width 4",                              # 9
    "\tzone Grove,   TOWN ; first",                 # 10
    "\tzone Glade,  CAVE ; second",                 # 11
    "\tzone Dell, ROUTE",                           # 12
    "\tassert_table_length 3",                      # 13
    "",                                             # 14
    "GroupB:",                                      # 15
    "\ttable_width 4",                              # 16
    "\tzone Copse, GATE",                           # 17
    "\tassert_table_length 1",                      # 18
)

# The first group with one constant more than its rows, and with one fewer.
LONG_CONSTS: tuple[str, ...] = (*CONST_LINES[:4], "\tzone_const FEN, 1, 1", *CONST_LINES[4:])
SHORT_CONSTS: tuple[str, ...] = (*CONST_LINES[:3], *CONST_LINES[4:])

THICKET_VALUES: dict[FieldName, SourceText] = named(
    label="Thicket", const="THICKET", width="9", height="10", tileset="PARK", group="1")
THICKET_CONST: str = "\tzone_const THICKET, 9, 10"
THICKET_ROW: str = "\tzone Thicket, PARK"

# A group with no row between two that have one. The last row of each list has an indent
# unlike that of the lines around the empty group.
EMPTY_GROUP_CONSTS: tuple[str, ...] = (
    "\tnewgroup WOODS",                             # 1
    "\tzone_const MEADOW, 1, 2",                    # 2
    "\tendgroup",                                   # 3
    "\tnewgroup MARSH",                             # 4
    "\tendgroup",                                   # 5
    "\tnewgroup HILLS",                             # 6
    "\t\tzone_const FELL, 7, 8",                    # 7
    "\tendgroup",                                   # 8
)

EMPTY_GROUP_ROWS: tuple[str, ...] = (
    "Pointers:",                                    # 1
    "\tdw GroupA",                                  # 2
    "\tdw GroupB",                                  # 3
    "\tdw GroupC",                                  # 4
    "GroupA:",                                      # 5
    "\tzone Grove, TOWN",                           # 6
    "GroupB:",                                      # 7
    "\ttable_width 4",                              # 8
    "\tassert_table_length 0",                      # 9
    "GroupC:",                                      # 10
    "   zone Copse, GATE",                          # 11
)


# ------------------------------------------------------------------- helpers

def format_line_place(path: AsmPath, number: int) -> str:
    return f"{path}:{number}"


@contextmanager
def load_zones(consts: tuple[str, ...] = CONST_LINES,
               rows: tuple[str, ...] = ROW_LINES) -> Generator[LoadedTree]:
    """A tree in a temporary directory whose two lists hold the given lines."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        for path, lines in ((CONSTS_PATH, consts), (ROWS_PATH, rows)):
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        yield LoadedTree(root)


def list_file_lines(tree: LoadedTree, path: AsmPath) -> list[str]:
    text: str = tree.read_file(path).render_text()
    return text.removesuffix("\n").split("\n")


def need_file(tree: LoadedTree, path: AsmPath, expected: Sequence[str]) -> None:
    found: list[str] = list_file_lines(tree, path)
    need(found == list(expected), f"{path} holds {found}, expected {list(expected)}")


def need_files(tree: LoadedTree, consts: Sequence[str] = CONST_LINES,
               rows: Sequence[str] = ROW_LINES) -> None:
    need_file(tree, CONSTS_PATH, consts)
    need_file(tree, ROWS_PATH, rows)


def replace_text_line(lines: tuple[str, ...], number: int, text: str) -> tuple[str, ...]:
    return (*lines[:number - 1], text, *lines[number:])


def insert_text_line(lines: tuple[str, ...], number: int, text: str) -> tuple[str, ...]:
    """`lines` with `text` below line `number`."""
    return (*lines[:number], text, *lines[number:])


def delete_text_line(lines: tuple[str, ...], number: int) -> tuple[str, ...]:
    return (*lines[:number - 1], *lines[number:])


def find_line(tree: LoadedTree, path: AsmPath, number: int) -> Line:
    return tree.read_file(path).lines[number - 1]


def edit_tree(tree: LoadedTree, path: AsmPath, patch: TextPatch) -> None:
    """An edit made to the tree behind the back of the entries already read."""
    file_patch: FilePatch = FilePatch(path, patch)
    apply_file_patches(tree, [file_patch])


def rewrite_line(tree: LoadedTree, path: AsmPath, number: int, code: str) -> None:
    """Line `number` gets the code `code`, and stays the same line with the same comment."""
    line: Line = find_line(tree, path, number)
    written: int = len(line.code.rstrip())
    patch: ReplaceColumns = ReplaceColumns(line.id, 0, written, code)
    edit_tree(tree, path, patch)


def insert_lines(tree: LoadedTree, path: AsmPath, number: int, *texts: str) -> None:
    line: Line = find_line(tree, path, number)
    raw_lines: tuple[RawLine, ...] = tuple(RawLine(text) for text in texts)
    patch: InsertLinesAfter = InsertLinesAfter(line.id, raw_lines)
    edit_tree(tree, path, patch)


def delete_line(tree: LoadedTree, path: AsmPath, number: int) -> None:
    line: Line = find_line(tree, path, number)
    patch: RemoveLine = RemoveLine(line.id)
    edit_tree(tree, path, patch)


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


def remove_zone(tree: LoadedTree, entry: MappedFields) -> None:
    apply_patches_of(tree, lambda: ZONES.patch_to_remove(tree, entry), "removing")


def add_zone(tree: LoadedTree, values: FieldValues, map: MapLabel = THICKET,
             zones: Parallel = ZONES) -> None:
    apply_patches_of(tree, lambda: zones.patch_to_add(tree, map, values), "adding")


def need_no_patch(tree: LoadedTree, entry: MappedFields, changed: FieldValues,
                  zones: Parallel = ZONES) -> None:
    patches: list[FilePatch] = need_done(
        lambda: zones.patch_to_change(tree, entry, changed), "changing")
    need(patches == [], f"patched by {patches}")


def need_change_refused(tree: LoadedTree, entry: MappedFields, changed: FieldValues) -> str:
    return need_refused(lambda: ZONES.patch_to_change(tree, entry, changed))


def need_removal_refused(tree: LoadedTree, entry: MappedFields) -> str:
    return need_refused(lambda: ZONES.patch_to_remove(tree, entry))


def need_addition_refused(values: FieldValues, map: MapLabel = THICKET,
                          consts: tuple[str, ...] = CONST_LINES,
                          rows: tuple[str, ...] = ROW_LINES) -> None:
    with load_zones(consts, rows) as tree:
        need_refused(lambda: ZONES.patch_to_add(tree, map, values))


# -------------------------------------------------------------------- change

@expected_failure("a field of the list paired by position is written over in its own row only")
def test_a_change_in_the_first_list_replaces_one_argument() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GROVE)
        changed: dict[FieldName, SourceText] = named(width="9")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = replace_text_line(
            CONST_LINES, 2, "\tzone_const MEADOW,  9,   2 ; first")
        need_files(tree, expected_consts)


@expected_failure("a field of the list matched by label is written over in its own row only")
def test_a_change_in_the_second_list_replaces_one_argument() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GROVE)
        changed: dict[FieldName, SourceText] = named(tileset="PARK")
        change_zone(tree, entry, changed)
        expected_rows: tuple[str, ...] = replace_text_line(
            ROW_LINES, 10, "\tzone Grove,   PARK ; first")
        need_files(tree, rows=expected_rows)


@expected_failure("one change writes the fields of both rows, each in its own file")
def test_a_change_in_both_lists_patches_both_rows() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(height="40", tileset="PARK")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = replace_text_line(
            CONST_LINES, 3, "\tzone_const HEATH,  3, 40 ; second")
        expected_rows: tuple[str, ...] = (
            replace_text_line(ROW_LINES, 11, "\tzone Glade,  PARK ; second"))
        need_files(tree, expected_consts, expected_rows)


@expected_failure("a change to the values the rows hold patches nothing")
def test_a_change_to_the_same_values_gives_no_patch() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        need_no_patch(tree, entry, entry.values)


@expected_failure("the values of a change are stripped before they are compared")
def test_the_same_values_given_with_spaces_give_no_patch() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(label=" Glade ", width=" 3 ", group=" 1 ")
        need_no_patch(tree, entry, changed)


@expected_failure("the values of a change are written stripped")
def test_a_value_given_with_spaces_is_written_without_them() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        changed: dict[FieldName, SourceText] = named(width=" 9 ")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = (
            replace_text_line(CONST_LINES, 8, "\tzone_const FELL, 9, 8"))
        need_files(tree, expected_consts)


@expected_failure("a fixed value restated belongs to the row that fixes it")
def test_unchanged_fixed_values_give_no_patch() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE, FIXED_ZONES)
        need_no_patch(tree, entry, entry.values, FIXED_ZONES)


@expected_failure("a key that neither row has is refused, not dropped")
def test_a_change_of_an_unknown_field_is_an_error() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(width="9", colour="RED")
        need_macro_line_error(lambda: ZONES.patch_to_change(tree, entry, changed))


@expected_failure("a width is written where a height-first row holds it")
def test_a_change_of_a_height_first_row_lands_in_its_order() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tzone_dims MEADOW, 2, 1",
                               "\tnewgroup B", "\tzone_dims FELL, 8, 7")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "\tdw GroupB",
                             "GroupA:", "\tzone Grove, TOWN", "GroupB:", "\tzone Copse, GATE")
    with load_zones(consts, rows) as tree:
        entry: MappedFields = read_zone(tree, GROVE, HEIGHT_FIRST_ZONES)
        changed: dict[FieldName, SourceText] = named(width="9")
        change_zone(tree, entry, changed, HEIGHT_FIRST_ZONES)
        expected_consts: tuple[str, ...] = replace_text_line(consts, 2, "\tzone_dims MEADOW, 2, 9")
        need_files(tree, expected_consts, rows)


@expected_failure("a change never moves a map to another group")
def test_a_change_of_group_is_refused() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(group="2", width="9")
        need_change_refused(tree, entry, changed)


@expected_failure("the group a map is in may be given with a change")
def test_a_change_may_name_the_group_the_map_is_in() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        changed: dict[FieldName, SourceText] = named(group="2", width="9")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = (
            replace_text_line(CONST_LINES, 8, "\tzone_const FELL, 9, 8"))
        need_files(tree, expected_consts)


def open_group_before_hills(tree: LoadedTree) -> None:
    """A new empty group before the second, so that the second becomes the third."""
    insert_lines(tree, CONSTS_PATH, 5, "\tnewgroup NEW", "\tendgroup")
    insert_lines(tree, ROWS_PATH, len(ROW_LINES), "GroupNew:")
    insert_lines(tree, ROWS_PATH, 4, "\tdw GroupNew")


@expected_failure("the group of a change is compared with where the rows are now")
def test_a_group_the_map_has_left_is_refused() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        open_group_before_hills(tree)
        changed: dict[FieldName, SourceText] = named(group="2")
        need_change_refused(tree, entry, changed)


@expected_failure("a map whose group number has grown may be given its new number")
def test_the_group_the_map_is_in_now_is_accepted() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        open_group_before_hills(tree)
        changed: dict[FieldName, SourceText] = named(group="3")
        need_no_patch(tree, entry, changed)


@expected_failure("a map is renamed to a label no row names")
def test_a_map_is_renamed_to_a_free_label() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(label="Thicket")
        change_zone(tree, entry, changed)
        expected_rows: tuple[str, ...] = (
            replace_text_line(ROW_LINES, 11, "\tzone Thicket,  CAVE ; second"))
        need_files(tree, rows=expected_rows)


def need_rename_refused(label: SourceText) -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(label=label)
        need_change_refused(tree, entry, changed)


@expected_failure("a map cannot take the label of a row of its group")
def test_renaming_onto_a_label_of_the_group_is_refused() -> None:
    label: SourceText = SourceText("Grove")
    need_rename_refused(label)


@expected_failure("a map cannot take the label of a row of another group")
def test_renaming_onto_a_label_of_another_group_is_refused() -> None:
    label: SourceText = SourceText("Copse")
    need_rename_refused(label)


@expected_failure("a taken label is taken with spaces around it too")
def test_renaming_onto_a_taken_label_given_with_spaces_is_refused() -> None:
    label: SourceText = SourceText(" Copse ")
    need_rename_refused(label)


@expected_failure("a local label before a row stays when its arguments change")
def test_a_change_keeps_the_label_of_a_labelled_row() -> None:
    consts: tuple[str, ...] = replace_text_line(CONST_LINES, 3, ".here: zone_const HEATH, 3, 4")
    rows: tuple[str, ...] = replace_text_line(ROW_LINES, 11, ".here: zone Glade, CAVE")
    with load_zones(consts, rows) as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(width="9", tileset="PARK")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = (
            replace_text_line(consts, 3, ".here: zone_const HEATH, 9, 4"))
        expected_rows: tuple[str, ...] = replace_text_line(rows, 11, ".here: zone Glade, PARK")
        need_files(tree, expected_consts, expected_rows)


# ------------------------------------------- a change to a file read earlier

@expected_failure("a value is compared with the row as it is now, not as the entry read it")
def test_a_change_back_in_the_first_list_is_written() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        rewrite_line(tree, CONSTS_PATH, 3, "\tzone_const HEATH,  9, 4")
        changed: dict[FieldName, SourceText] = named(width="3")
        change_zone(tree, entry, changed)
        need_files(tree)


@expected_failure("a value of the labelled row is compared with the row as it is now")
def test_a_change_back_in_the_second_list_is_written() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        rewrite_line(tree, ROWS_PATH, 11, "\tzone Glade,  PARK")
        changed: dict[FieldName, SourceText] = named(tileset="CAVE")
        change_zone(tree, entry, changed)
        need_files(tree)


@expected_failure("the columns of an argument are those of the row as it is now")
def test_a_change_of_a_row_whose_arguments_have_moved_lands_on_them() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        rewrite_line(tree, CONSTS_PATH, 3, "\tzone_const HEATHLAND, 3, 4")
        rewrite_line(tree, ROWS_PATH, 11, "\tzone   Glade,    CAVE")
        changed: dict[FieldName, SourceText] = named(height="40", tileset="PARK")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = (
            replace_text_line(CONST_LINES, 3,
                              "\tzone_const HEATHLAND, 3, 40 ; second"))
        expected_rows: tuple[str, ...] = (
            replace_text_line(ROW_LINES, 11, "\tzone   Glade,    PARK ; second"))
        need_files(tree, expected_consts, expected_rows)


@expected_failure("the pair is found by where the labelled row stands now")
def test_a_change_after_an_earlier_pair_is_gone_follows_the_row() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        delete_line(tree, CONSTS_PATH, 2)
        delete_line(tree, ROWS_PATH, 10)
        changed: dict[FieldName, SourceText] = named(width="9")
        change_zone(tree, entry, changed)
        consts: tuple[str, ...] = replace_text_line(
            CONST_LINES, 3, "\tzone_const HEATH,  9, 4 ; second")
        expected_consts: tuple[str, ...] = delete_text_line(consts, 2)
        expected_rows: tuple[str, ...] = delete_text_line(ROW_LINES, 10)
        need_files(tree, expected_consts, expected_rows)


@expected_failure("the constant edited is the one standing at the labelled row's place now")
def test_a_change_goes_to_the_constant_now_paired_with_the_row() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        delete_line(tree, CONSTS_PATH, 2)
        insert_lines(tree, CONSTS_PATH, 3, "\tzone_const FEN, 1, 1")
        changed: dict[FieldName, SourceText] = named(width="9")
        change_zone(tree, entry, changed)
        consts: tuple[str, ...] = delete_text_line(CONST_LINES, 2)
        moved: tuple[str, ...] = insert_text_line(consts, 3, "\tzone_const FEN, 1, 1")
        expected_consts: tuple[str, ...] = replace_text_line(moved, 3, "\tzone_const MOOR, 9, 6")
        need_files(tree, expected_consts)


# -------------------------------------- entries a change or removal refuses

def read_problem_entry_and_repair(tree: LoadedTree) -> MappedFields:
    """The entry read while its constant could not be read, after the line is sound again."""
    rewrite_line(tree, CONSTS_PATH, 3, "\tzone_const HEATH")
    entries: list[MappedFields] = ZONES.read_entries(tree, GLADE)
    need(len(entries) == 1 and bool(entries[0].problem), f"read {entries}")
    rewrite_line(tree, CONSTS_PATH, 3, "\tzone_const HEATH,  3, 4")
    return entries[0]


@expected_failure("an entry with a problem is not changed")
def test_an_entry_with_a_problem_is_not_changed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_problem_entry_and_repair(tree)
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


@expected_failure("an entry with a problem is not removed")
def test_an_entry_with_a_problem_is_not_removed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_problem_entry_and_repair(tree)
        need_removal_refused(tree, entry)


def read_glade_and_delete_its_rows(tree: LoadedTree) -> MappedFields:
    entry: MappedFields = read_zone(tree, GLADE)
    delete_line(tree, CONSTS_PATH, 3)
    delete_line(tree, ROWS_PATH, 11)
    return entry


@expected_failure("an entry whose line is gone is not changed")
def test_an_entry_whose_line_is_gone_is_not_changed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_delete_its_rows(tree)
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


@expected_failure("an entry whose line is gone is not removed")
def test_an_entry_whose_line_is_gone_is_not_removed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_delete_its_rows(tree)
        need_removal_refused(tree, entry)


@expected_failure("no row is changed once the lists of its group differ in length")
def test_a_change_is_refused_once_the_group_has_one_constant_more() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        insert_lines(tree, CONSTS_PATH, 4, "\tzone_const FEN, 1, 1")
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


@expected_failure("no row is removed once the lists of its group differ in length")
def test_a_removal_is_refused_once_the_group_has_one_constant_fewer() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, DELL)
        delete_line(tree, CONSTS_PATH, 4)
        need_removal_refused(tree, entry)


@expected_failure("a group out of step does not stop a change in another")
def test_a_change_is_made_in_a_group_in_step_beside_one_that_is_not() -> None:
    with load_zones(LONG_CONSTS) as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        changed: dict[FieldName, SourceText] = named(width="9")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = (
            replace_text_line(LONG_CONSTS, 9, "\tzone_const FELL, 9, 8"))
        need_files(tree, expected_consts)


def need_edits_refused_once_unreadable(path: AsmPath, number: int, code: str,
                                       changed: FieldValues) -> None:
    """With line `number` of `path` broken after the entry was read, a change of the other
    row and a removal are refused, naming the line."""
    place: str = format_line_place(path, number)
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        rewrite_line(tree, path, number, code)
        change_message: str = need_change_refused(tree, entry, changed)
        removal_message: str = need_removal_refused(tree, entry)
        for message in (change_message, removal_message):
            need(re.search(rf"{re.escape(place)}(?!\d)", message) is not None,
                 f"{message!r} does not name {place}")


@expected_failure("a pair whose constant can no longer be read is not edited")
def test_an_edit_is_refused_once_the_constant_cannot_be_read() -> None:
    changed: dict[FieldName, SourceText] = named(tileset="PARK")
    need_edits_refused_once_unreadable(CONSTS_PATH, 3, "\tzone_const HEATH", changed)


@expected_failure("a pair whose labelled row can no longer be read is not edited")
def test_an_edit_is_refused_once_the_labelled_row_cannot_be_read() -> None:
    changed: dict[FieldName, SourceText] = named(width="9")
    need_edits_refused_once_unreadable(ROWS_PATH, 11, "\tzone Glade", changed)


def read_glade_and_rename_its_row(tree: LoadedTree) -> MappedFields:
    entry: MappedFields = read_zone(tree, GLADE)
    rewrite_line(tree, ROWS_PATH, 11, "\tzone Thicket,  CAVE")
    return entry


@expected_failure("a row that names another map by now is not changed")
def test_an_entry_whose_row_was_renamed_is_not_changed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_rename_its_row(tree)
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


@expected_failure("a row that names another map by now is not removed")
def test_an_entry_whose_row_was_renamed_is_not_removed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_rename_its_row(tree)
        need_removal_refused(tree, entry)


# ------------------------------------------------------------------- removal

@expected_failure("a removal deletes both rows, and the maps after it move up together")
def test_removing_a_map_from_the_middle_of_a_group_deletes_its_two_lines() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        remove_zone(tree, entry)
        expected_consts: tuple[str, ...] = delete_text_line(CONST_LINES, 3)
        expected_rows: tuple[str, ...] = delete_text_line(ROW_LINES, 11)
        need_files(tree, expected_consts, expected_rows)


@expected_failure("the only map of a group is removed and its group stays")
def test_removing_the_only_map_of_a_group_leaves_the_group() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        remove_zone(tree, entry)
        expected_consts: tuple[str, ...] = delete_text_line(CONST_LINES, 8)
        expected_rows: tuple[str, ...] = delete_text_line(ROW_LINES, 17)
        need_files(tree, expected_consts, expected_rows)


def need_labelled_removal_refused(consts: tuple[str, ...], rows: tuple[str, ...]) -> None:
    with load_zones(consts, rows) as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        need_removal_refused(tree, entry)


@expected_failure("a label before the constant is never removed with it")
def test_a_map_with_a_labelled_constant_is_not_removed() -> None:
    consts: tuple[str, ...] = replace_text_line(CONST_LINES, 3, ".here: zone_const HEATH, 3, 4")
    need_labelled_removal_refused(consts, ROW_LINES)


@expected_failure("a label before the labelled row is never removed with it")
def test_a_map_with_a_labelled_row_is_not_removed() -> None:
    rows: tuple[str, ...] = replace_text_line(ROW_LINES, 11, ".here: zone Glade, CAVE")
    need_labelled_removal_refused(CONST_LINES, rows)


# ------------------------------------------------------------------ addition

def need_thicket_added(group: SourceText, const_after: int, row_after: int,
                       consts: tuple[str, ...] = CONST_LINES) -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(group=group)}
    with load_zones(consts) as tree:
        add_zone(tree, values)
        expected_consts: tuple[str, ...] = insert_text_line(consts, const_after, THICKET_CONST)
        expected_rows: tuple[str, ...] = insert_text_line(ROW_LINES, row_after, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


@expected_failure("a new map goes after the last row of its group in both lists")
def test_a_new_map_goes_after_the_last_row_of_its_group() -> None:
    group: SourceText = SourceText("1")
    need_thicket_added(group, 4, 12)


@expected_failure("a new map goes into the group asked for and no other")
def test_a_new_map_goes_into_the_group_asked_for() -> None:
    group: SourceText = SourceText("2")
    need_thicket_added(group, 8, 17)


@expected_failure("a group out of step does not stop an addition to another")
def test_a_map_is_added_to_a_group_in_step_beside_one_that_is_not() -> None:
    group: SourceText = SourceText("2")
    need_thicket_added(group, 9, 17, LONG_CONSTS)


@expected_failure("an added map reads as one entry with the values it was added with")
def test_an_added_map_reads_back_as_one_entry() -> None:
    with load_zones() as tree:
        add_zone(tree, THICKET_VALUES)
        entry: MappedFields = read_zone(tree, THICKET)
    need(entry.values == THICKET_VALUES, f"reads {dict(entry.values)}")


@expected_failure("each new row takes the indent of the last row of its group in its own list")
def test_a_new_row_takes_the_indent_of_the_last_row_of_its_group() -> None:
    consts: tuple[str, ...] = replace_text_line(CONST_LINES, 4, "\t\tzone_const MOOR, 5, 6")
    rows: tuple[str, ...] = replace_text_line(ROW_LINES, 12, "    zone Dell, ROUTE")
    with load_zones(consts, rows) as tree:
        add_zone(tree, THICKET_VALUES)
        expected_consts: tuple[str, ...] = (
            insert_text_line(consts, 4, "\t\tzone_const THICKET, 9, 10"))
        expected_rows: tuple[str, ...] = insert_text_line(rows, 12, "    zone Thicket, PARK")
        need_files(tree, expected_consts, expected_rows)


@expected_failure("a map is added to an empty group, with the indent of each list's last row")
def test_a_map_is_added_to_an_empty_group() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(group="2")}
    with load_zones(EMPTY_GROUP_CONSTS, EMPTY_GROUP_ROWS) as tree:
        add_zone(tree, values)
        expected_consts: tuple[str, ...] = (
            insert_text_line(EMPTY_GROUP_CONSTS, 4, "\t\tzone_const THICKET, 9, 10"))
        expected_rows: tuple[str, ...] = (
            insert_text_line(EMPTY_GROUP_ROWS, 8, "   zone Thicket, PARK"))
        need_files(tree, expected_consts, expected_rows)


@expected_failure("a label given with spaces names the map, and is written without them")
def test_a_new_map_is_added_for_a_label_given_with_spaces() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(label=" Thicket ")}
    with load_zones() as tree:
        add_zone(tree, values)
        expected_consts: tuple[str, ...] = insert_text_line(CONST_LINES, 4, THICKET_CONST)
        expected_rows: tuple[str, ...] = insert_text_line(ROW_LINES, 12, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


@expected_failure("a new height-first row writes the height before the width")
def test_a_new_height_first_row_lands_in_its_order() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tzone_dims MEADOW, 2, 1")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "GroupA:", "\tzone Grove, TOWN")
    with load_zones(consts, rows) as tree:
        add_zone(tree, THICKET_VALUES, zones=HEIGHT_FIRST_ZONES)
        expected_consts: tuple[str, ...] = (*consts, "\tzone_dims THICKET, 10, 9")
        expected_rows: tuple[str, ...] = (*rows, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


@expected_failure("each fixed value of a new map goes to the row that fixes it")
def test_a_new_map_is_added_with_its_fixed_values() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **_SEASON, **_INDOORS}
    with load_zones() as tree:
        add_zone(tree, values, zones=FIXED_ZONES)
        expected_consts: tuple[str, ...] = insert_text_line(CONST_LINES, 4, THICKET_CONST)
        expected_rows: tuple[str, ...] = insert_text_line(ROW_LINES, 12, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


@expected_failure("a key that neither row has is refused in an addition, not dropped")
def test_an_addition_with_an_unknown_field_is_an_error() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(colour="RED")}
    with load_zones() as tree:
        need_macro_line_error(lambda: ZONES.patch_to_add(tree, THICKET, values))


def build_values_without(name: FieldName) -> dict[FieldName, SourceText]:
    return {field: value for field, value in THICKET_VALUES.items() if field != name}


@expected_failure("an addition names its map")
def test_a_map_with_no_label_is_refused() -> None:
    name: FieldName = FieldName("label")
    values: dict[FieldName, SourceText] = build_values_without(name)
    need_addition_refused(values)


@expected_failure("the added row names the map that was asked for")
def test_a_map_added_under_another_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(label="Brake")}
    need_addition_refused(values)


def need_second_row_refused(map: MapLabel, label: SourceText) -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(label=label)}
    need_addition_refused(values, map)


@expected_failure("a map has one row: a label the group holds is not added again")
def test_a_second_row_for_a_map_of_the_group_is_refused() -> None:
    label: SourceText = SourceText("Grove")
    need_second_row_refused(GROVE, label)


@expected_failure("a map has one row: a label of another group is not added again")
def test_a_second_row_for_a_map_of_another_group_is_refused() -> None:
    label: SourceText = SourceText("Copse")
    need_second_row_refused(COPSE, label)


@expected_failure("a taken label is not added again with spaces around it")
def test_a_second_row_for_a_label_given_with_spaces_is_refused() -> None:
    label: SourceText = SourceText(" Grove ")
    need_second_row_refused(GROVE, label)


@expected_failure("no map is added while the first list has a group more")
def test_an_addition_is_refused_when_the_first_list_has_a_group_more() -> None:
    consts: tuple[str, ...] = (*CONST_LINES, "\tnewgroup MORE", "\tendgroup")
    need_addition_refused(THICKET_VALUES, consts=consts)


@expected_failure("no map is added while the second list has a group more")
def test_an_addition_is_refused_when_the_second_list_has_a_group_more() -> None:
    rows: tuple[str, ...] = (*ROW_LINES[:5], "\tdw GroupC", *ROW_LINES[5:], "GroupC:")
    need_addition_refused(THICKET_VALUES, rows=rows)


@expected_failure("an addition names the group it goes into")
def test_a_map_with_no_group_is_refused() -> None:
    name: FieldName = FieldName("group")
    values: dict[FieldName, SourceText] = build_values_without(name)
    need_addition_refused(values)


def need_group_refused(group: SourceText) -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(group=group)}
    need_addition_refused(values)


@expected_failure("groups are numbered from 1, so there is no group 0")
def test_group_zero_is_refused() -> None:
    group: SourceText = SourceText("0")
    need_group_refused(group)


@expected_failure("a negative number is no group")
def test_a_negative_group_is_refused() -> None:
    group: SourceText = SourceText("-1")
    need_group_refused(group)


@expected_failure("no group is made: a number past the last group is refused")
def test_a_group_past_the_last_is_refused() -> None:
    group: SourceText = SourceText("3")
    need_group_refused(group)


@expected_failure("a group given by name is refused")
def test_a_group_that_is_a_word_is_refused() -> None:
    group: SourceText = SourceText("WOODS")
    need_group_refused(group)


@expected_failure("a group number that is not whole is refused")
def test_a_group_that_is_a_fraction_is_refused() -> None:
    group: SourceText = SourceText("1.5")
    need_group_refused(group)


@expected_failure("no map is added to a group with more constants than rows")
def test_an_addition_to_a_group_with_a_constant_too_many_is_refused() -> None:
    need_addition_refused(THICKET_VALUES, consts=LONG_CONSTS)


@expected_failure("no map is added to a group with fewer constants than rows")
def test_an_addition_to_a_group_with_a_constant_too_few_is_refused() -> None:
    need_addition_refused(THICKET_VALUES, consts=SHORT_CONSTS)


# In both, the first group is empty in both lists, and only one list has a row anywhere.
@expected_failure("no map is added when the first list has no row to take an indent from")
def test_an_addition_is_refused_when_the_first_list_has_no_row() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tendgroup", "\tnewgroup B", "\tendgroup")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "\tdw GroupB",
                             "GroupA:", "GroupB:", "\tzone Copse, GATE")
    need_addition_refused(THICKET_VALUES, consts=consts, rows=rows)


@expected_failure("no map is added when the second list has no row to take an indent from")
def test_an_addition_is_refused_when_the_second_list_has_no_row() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tendgroup",
                               "\tnewgroup B", "\tzone_const FELL, 7, 8", "\tendgroup")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "\tdw GroupB", "GroupA:", "GroupB:")
    need_addition_refused(THICKET_VALUES, consts=consts, rows=rows)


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


VANILLA: PinnedMaps = PinnedMaps(
    "pokecrystal", VANILLA_MAP_HEADERS, "map_const", "map", VANILLA_MAP_COUNT)
POLISHED: PinnedMaps = PinnedMaps(
    "polishedcrystal", POLISHED_MAP_HEADERS, "map_const", "map", POLISHED_MAP_COUNT)
PRISM: PinnedMaps = PinnedMaps(
    "pokeprism", PRISM_MAP_HEADERS, "mapgroup", "map_header", PRISM_MAP_COUNT)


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


@expected_failure("every map of pokecrystal can be added again and removed without loss")
def test_every_map_of_pokecrystal_round_trips() -> None:
    need_every_map_round_tripped(VANILLA)


@expected_failure("every map of polishedcrystal can be added again and removed without loss")
def test_every_map_of_polishedcrystal_round_trips() -> None:
    need_every_map_round_tripped(POLISHED)


@expected_failure("every map of Prism can be added again and removed without loss")
def test_every_map_of_prism_round_trips() -> None:
    need_every_map_round_tripped(PRISM)


@expected_failure("a map of pokecrystal is changed on one line of each file and back")
def test_a_map_of_pokecrystal_is_changed_and_changed_back() -> None:
    need_one_map_changed_and_back(VANILLA)


@expected_failure("a map of polishedcrystal is changed on one line of each file and back")
def test_a_map_of_polishedcrystal_is_changed_and_changed_back() -> None:
    need_one_map_changed_and_back(POLISHED)


@expected_failure("a map of Prism is changed on one line of each file and back")
def test_a_map_of_prism_is_changed_and_changed_back() -> None:
    need_one_map_changed_and_back(PRISM)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main(argv: list[str]) -> int:
    run_markers_ignored: bool = "--runxfail" in argv
    unexpected: int = 0
    started: float = time.perf_counter()
    for name, fn in collect_tests():
        reason: str | None = _EXPECTED_FAILURES.get(name)
        marked: bool = reason is not None and not run_markers_ignored
        try:
            fn()
        except AssertionError as exc:
            if marked:
                print(f"  ok   {name} (expected failure: {reason})")
            else:
                print(f"  FAIL {name}: {exc}")
                unexpected += 1
            continue
        except Exception as exc:
            print(f"  FAIL {name}: {type(exc).__name__}: {exc}")
            unexpected += 1
            continue
        if marked:
            print(f"  FAIL {name}: passes while marked as an expected failure; "
                  "remove its expected_failure decorator")
            unexpected += 1
        else:
            print(f"  ok   {name}")
    print(f"\nrun time {time.perf_counter() - started:.1f}s")
    print(f"{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
