#!/usr/bin/env python3
"""Changing, removing and adding the two rows that stand for one map in two lists paired by
position.

The hermetic half writes small asm files into a temporary directory and pins which lines a
change, a removal and an addition write, and which of them are refused.

The real half of pokecrystal adds and removes a copy of every map of the tree, and changes one
field of each file of one map and back. The maps are found in the raw lines of the tree by a
regular expression that shares no code with the mappings. No pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_writing.py
"""

from __future__ import annotations

import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.line_patch import MacroLineError  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import (
    InsertLinesAfter,
    RemoveLine,
    ReplaceColumns,
    TextPatch,
)  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.mapping import FilePatch, MappedFields, MappingRefused  # noqa: E402
from crystal_studio_sdk.contract.files import LoadedTree  # noqa: E402
from parallel_writing_checks import (
    declarations,
    need,
    need_done,
    named,
    CONSTS_PATH,
    ROWS_PATH,
    CONST_ROW,
    ZONE_ROW,
    build_consts,
    build_rows,
    ROWS,
    ZONES,
    need_file,
    read_zone,
    apply_patches_of,
    change_zone,
    PinnedMaps,
    need_every_map_round_tripped,
    need_one_map_changed_and_back,
)  # noqa: E402


VANILLA_MAP_HEADERS: Parallel = declarations.VANILLA_MAP_HEADERS

TestFn = Callable[[], None]

VANILLA_MAP_COUNT: int = 388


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

GROVE: MapLabel = MapLabel("Grove")

GLADE: MapLabel = MapLabel("Glade")

DELL: MapLabel = MapLabel("Dell")

COPSE: MapLabel = MapLabel("Copse")

THICKET: MapLabel = MapLabel("Thicket")

HEIGHT_FIRST_ROW: MacroLine = MacroLine("zone_dims {const}, {height}, {width}")

_HEIGHT_FIRST_CONSTS: GroupedList = build_consts(HEIGHT_FIRST_ROW)

HEIGHT_FIRST_ZONES: Parallel = Parallel(_HEIGHT_FIRST_CONSTS, ROWS)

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

def test_a_change_in_the_first_list_replaces_one_argument() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GROVE)
        changed: dict[FieldName, SourceText] = named(width="9")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = replace_text_line(
            CONST_LINES, 2, "\tzone_const MEADOW,  9,   2 ; first")
        need_files(tree, expected_consts)


def test_a_change_in_the_second_list_replaces_one_argument() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GROVE)
        changed: dict[FieldName, SourceText] = named(tileset="PARK")
        change_zone(tree, entry, changed)
        expected_rows: tuple[str, ...] = replace_text_line(
            ROW_LINES, 10, "\tzone Grove,   PARK ; first")
        need_files(tree, rows=expected_rows)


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


def test_a_change_to_the_same_values_gives_no_patch() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        need_no_patch(tree, entry, entry.values)


def test_the_same_values_given_with_spaces_give_no_patch() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(label=" Glade ", width=" 3 ", group=" 1 ")
        need_no_patch(tree, entry, changed)


def test_a_value_given_with_spaces_is_written_without_them() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        changed: dict[FieldName, SourceText] = named(width=" 9 ")
        change_zone(tree, entry, changed)
        expected_consts: tuple[str, ...] = (
            replace_text_line(CONST_LINES, 8, "\tzone_const FELL, 9, 8"))
        need_files(tree, expected_consts)


def test_unchanged_fixed_values_give_no_patch() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE, FIXED_ZONES)
        need_no_patch(tree, entry, entry.values, FIXED_ZONES)


def test_a_change_of_an_unknown_field_is_an_error() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(width="9", colour="RED")
        need_macro_line_error(lambda: ZONES.patch_to_change(tree, entry, changed))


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


def test_a_change_of_group_is_refused() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        changed: dict[FieldName, SourceText] = named(group="2", width="9")
        need_change_refused(tree, entry, changed)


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


def test_a_group_the_map_has_left_is_refused() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        open_group_before_hills(tree)
        changed: dict[FieldName, SourceText] = named(group="2")
        need_change_refused(tree, entry, changed)


def test_the_group_the_map_is_in_now_is_accepted() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
        open_group_before_hills(tree)
        changed: dict[FieldName, SourceText] = named(group="3")
        need_no_patch(tree, entry, changed)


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


def test_renaming_onto_a_label_of_the_group_is_refused() -> None:
    label: SourceText = SourceText("Grove")
    need_rename_refused(label)


def test_renaming_onto_a_label_of_another_group_is_refused() -> None:
    label: SourceText = SourceText("Copse")
    need_rename_refused(label)


def test_renaming_onto_a_taken_label_given_with_spaces_is_refused() -> None:
    label: SourceText = SourceText(" Copse ")
    need_rename_refused(label)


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

def test_a_change_back_in_the_first_list_is_written() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        rewrite_line(tree, CONSTS_PATH, 3, "\tzone_const HEATH,  9, 4")
        changed: dict[FieldName, SourceText] = named(width="3")
        change_zone(tree, entry, changed)
        need_files(tree)


def test_a_change_back_in_the_second_list_is_written() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        rewrite_line(tree, ROWS_PATH, 11, "\tzone Glade,  PARK")
        changed: dict[FieldName, SourceText] = named(tileset="CAVE")
        change_zone(tree, entry, changed)
        need_files(tree)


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


def test_an_entry_with_a_problem_is_not_changed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_problem_entry_and_repair(tree)
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


def test_an_entry_with_a_problem_is_not_removed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_problem_entry_and_repair(tree)
        need_removal_refused(tree, entry)


def read_glade_and_delete_its_rows(tree: LoadedTree) -> MappedFields:
    entry: MappedFields = read_zone(tree, GLADE)
    delete_line(tree, CONSTS_PATH, 3)
    delete_line(tree, ROWS_PATH, 11)
    return entry


def test_an_entry_whose_line_is_gone_is_not_changed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_delete_its_rows(tree)
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


def test_an_entry_whose_line_is_gone_is_not_removed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_delete_its_rows(tree)
        need_removal_refused(tree, entry)


def test_a_change_is_refused_once_the_group_has_one_constant_more() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        insert_lines(tree, CONSTS_PATH, 4, "\tzone_const FEN, 1, 1")
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


def test_a_removal_is_refused_once_the_group_has_one_constant_fewer() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, DELL)
        delete_line(tree, CONSTS_PATH, 4)
        need_removal_refused(tree, entry)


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


def test_an_edit_is_refused_once_the_constant_cannot_be_read() -> None:
    changed: dict[FieldName, SourceText] = named(tileset="PARK")
    need_edits_refused_once_unreadable(CONSTS_PATH, 3, "\tzone_const HEATH", changed)


def test_an_edit_is_refused_once_the_labelled_row_cannot_be_read() -> None:
    changed: dict[FieldName, SourceText] = named(width="9")
    need_edits_refused_once_unreadable(ROWS_PATH, 11, "\tzone Glade", changed)


def read_glade_and_rename_its_row(tree: LoadedTree) -> MappedFields:
    entry: MappedFields = read_zone(tree, GLADE)
    rewrite_line(tree, ROWS_PATH, 11, "\tzone Thicket,  CAVE")
    return entry


def test_an_entry_whose_row_was_renamed_is_not_changed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_rename_its_row(tree)
        changed: dict[FieldName, SourceText] = named(width="9")
        need_change_refused(tree, entry, changed)


def test_an_entry_whose_row_was_renamed_is_not_removed() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_glade_and_rename_its_row(tree)
        need_removal_refused(tree, entry)


# ------------------------------------------------------------------- removal

def test_removing_a_map_from_the_middle_of_a_group_deletes_its_two_lines() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        remove_zone(tree, entry)
        expected_consts: tuple[str, ...] = delete_text_line(CONST_LINES, 3)
        expected_rows: tuple[str, ...] = delete_text_line(ROW_LINES, 11)
        need_files(tree, expected_consts, expected_rows)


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


def test_a_map_with_a_labelled_constant_is_not_removed() -> None:
    consts: tuple[str, ...] = replace_text_line(CONST_LINES, 3, ".here: zone_const HEATH, 3, 4")
    need_labelled_removal_refused(consts, ROW_LINES)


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


def test_a_new_map_goes_after_the_last_row_of_its_group() -> None:
    group: SourceText = SourceText("1")
    need_thicket_added(group, 4, 12)


def test_a_new_map_goes_into_the_group_asked_for() -> None:
    group: SourceText = SourceText("2")
    need_thicket_added(group, 8, 17)


def test_a_map_is_added_to_a_group_in_step_beside_one_that_is_not() -> None:
    group: SourceText = SourceText("2")
    need_thicket_added(group, 9, 17, LONG_CONSTS)


def test_an_added_map_reads_back_as_one_entry() -> None:
    with load_zones() as tree:
        add_zone(tree, THICKET_VALUES)
        entry: MappedFields = read_zone(tree, THICKET)
    need(entry.values == THICKET_VALUES, f"reads {dict(entry.values)}")


def test_a_new_row_takes_the_indent_of_the_last_row_of_its_group() -> None:
    consts: tuple[str, ...] = replace_text_line(CONST_LINES, 4, "\t\tzone_const MOOR, 5, 6")
    rows: tuple[str, ...] = replace_text_line(ROW_LINES, 12, "    zone Dell, ROUTE")
    with load_zones(consts, rows) as tree:
        add_zone(tree, THICKET_VALUES)
        expected_consts: tuple[str, ...] = (
            insert_text_line(consts, 4, "\t\tzone_const THICKET, 9, 10"))
        expected_rows: tuple[str, ...] = insert_text_line(rows, 12, "    zone Thicket, PARK")
        need_files(tree, expected_consts, expected_rows)


def test_a_map_is_added_to_an_empty_group() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(group="2")}
    with load_zones(EMPTY_GROUP_CONSTS, EMPTY_GROUP_ROWS) as tree:
        add_zone(tree, values)
        expected_consts: tuple[str, ...] = (
            insert_text_line(EMPTY_GROUP_CONSTS, 4, "\t\tzone_const THICKET, 9, 10"))
        expected_rows: tuple[str, ...] = (
            insert_text_line(EMPTY_GROUP_ROWS, 8, "   zone Thicket, PARK"))
        need_files(tree, expected_consts, expected_rows)


def test_a_new_map_is_added_for_a_label_given_with_spaces() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(label=" Thicket ")}
    with load_zones() as tree:
        add_zone(tree, values)
        expected_consts: tuple[str, ...] = insert_text_line(CONST_LINES, 4, THICKET_CONST)
        expected_rows: tuple[str, ...] = insert_text_line(ROW_LINES, 12, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


def test_a_new_height_first_row_lands_in_its_order() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tzone_dims MEADOW, 2, 1")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "GroupA:", "\tzone Grove, TOWN")
    with load_zones(consts, rows) as tree:
        add_zone(tree, THICKET_VALUES, zones=HEIGHT_FIRST_ZONES)
        expected_consts: tuple[str, ...] = (*consts, "\tzone_dims THICKET, 10, 9")
        expected_rows: tuple[str, ...] = (*rows, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


def test_a_new_map_is_added_with_its_fixed_values() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **_SEASON, **_INDOORS}
    with load_zones() as tree:
        add_zone(tree, values, zones=FIXED_ZONES)
        expected_consts: tuple[str, ...] = insert_text_line(CONST_LINES, 4, THICKET_CONST)
        expected_rows: tuple[str, ...] = insert_text_line(ROW_LINES, 12, THICKET_ROW)
        need_files(tree, expected_consts, expected_rows)


def test_an_addition_with_an_unknown_field_is_an_error() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(colour="RED")}
    with load_zones() as tree:
        need_macro_line_error(lambda: ZONES.patch_to_add(tree, THICKET, values))


def build_values_without(name: FieldName) -> dict[FieldName, SourceText]:
    return {field: value for field, value in THICKET_VALUES.items() if field != name}


def test_a_map_with_no_label_is_refused() -> None:
    name: FieldName = FieldName("label")
    values: dict[FieldName, SourceText] = build_values_without(name)
    need_addition_refused(values)


def test_a_map_added_under_another_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(label="Brake")}
    need_addition_refused(values)


def need_second_row_refused(map: MapLabel, label: SourceText) -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(label=label)}
    need_addition_refused(values, map)


def test_a_second_row_for_a_map_of_the_group_is_refused() -> None:
    label: SourceText = SourceText("Grove")
    need_second_row_refused(GROVE, label)


def test_a_second_row_for_a_map_of_another_group_is_refused() -> None:
    label: SourceText = SourceText("Copse")
    need_second_row_refused(COPSE, label)


def test_a_second_row_for_a_label_given_with_spaces_is_refused() -> None:
    label: SourceText = SourceText(" Grove ")
    need_second_row_refused(GROVE, label)


def test_an_addition_is_refused_when_the_first_list_has_a_group_more() -> None:
    consts: tuple[str, ...] = (*CONST_LINES, "\tnewgroup MORE", "\tendgroup")
    need_addition_refused(THICKET_VALUES, consts=consts)


def test_an_addition_is_refused_when_the_second_list_has_a_group_more() -> None:
    rows: tuple[str, ...] = (*ROW_LINES[:5], "\tdw GroupC", *ROW_LINES[5:], "GroupC:")
    need_addition_refused(THICKET_VALUES, rows=rows)


def test_a_map_with_no_group_is_refused() -> None:
    name: FieldName = FieldName("group")
    values: dict[FieldName, SourceText] = build_values_without(name)
    need_addition_refused(values)


def need_group_refused(group: SourceText) -> None:
    values: dict[FieldName, SourceText] = {**THICKET_VALUES, **named(group=group)}
    need_addition_refused(values)


def test_group_zero_is_refused() -> None:
    group: SourceText = SourceText("0")
    need_group_refused(group)


def test_a_negative_group_is_refused() -> None:
    group: SourceText = SourceText("-1")
    need_group_refused(group)


def test_a_group_past_the_last_is_refused() -> None:
    group: SourceText = SourceText("3")
    need_group_refused(group)


def test_a_group_that_is_a_word_is_refused() -> None:
    group: SourceText = SourceText("WOODS")
    need_group_refused(group)


def test_a_group_that_is_a_fraction_is_refused() -> None:
    group: SourceText = SourceText("1.5")
    need_group_refused(group)


def test_an_addition_to_a_group_with_a_constant_too_many_is_refused() -> None:
    need_addition_refused(THICKET_VALUES, consts=LONG_CONSTS)


def test_an_addition_to_a_group_with_a_constant_too_few_is_refused() -> None:
    need_addition_refused(THICKET_VALUES, consts=SHORT_CONSTS)


# In both, the first group is empty in both lists, and only one list has a row anywhere.
def test_an_addition_is_refused_when_the_first_list_has_no_row() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tendgroup", "\tnewgroup B", "\tendgroup")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "\tdw GroupB",
                             "GroupA:", "GroupB:", "\tzone Copse, GATE")
    need_addition_refused(THICKET_VALUES, consts=consts, rows=rows)


def test_an_addition_is_refused_when_the_second_list_has_no_row() -> None:
    consts: tuple[str, ...] = ("\tnewgroup A", "\tendgroup",
                               "\tnewgroup B", "\tzone_const FELL, 7, 8", "\tendgroup")
    rows: tuple[str, ...] = ("Pointers:", "\tdw GroupA", "\tdw GroupB", "GroupA:", "GroupB:")
    need_addition_refused(THICKET_VALUES, consts=consts, rows=rows)

VANILLA: PinnedMaps = PinnedMaps(
    "pokecrystal", VANILLA_MAP_HEADERS, "map_const", "map", VANILLA_MAP_COUNT)


def test_every_map_of_pokecrystal_round_trips() -> None:
    need_every_map_round_tripped(VANILLA)


def test_a_map_of_pokecrystal_is_changed_and_changed_back() -> None:
    need_one_map_changed_and_back(VANILLA)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main() -> int:
    failed: int = 0
    started: float = time.perf_counter()
    for name, fn in collect_tests():
        try:
            fn()
        except Exception as exc:
            detail: str = str(exc) or type(exc).__name__
            print(f"  FAIL {name}: {type(exc).__name__}: {detail}")
            failed += 1
            continue
        print(f"  ok   {name}")
    print(f"\nrun time {time.perf_counter() - started:.1f}s")
    print(f"{'FAILURES: ' + str(failed) if failed else 'all ok'}")
    return 1 if failed else 0

if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
