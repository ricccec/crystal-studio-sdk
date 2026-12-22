#!/usr/bin/env python3
"""Reading a list split into groups, by a line that opens each group or through a table of
pointers, and pairing two such lists by position into the entry of one map.

The hermetic half writes small asm files into a temporary directory and pins which lines open a
group and which are its rows, what makes a list unreadable, which declarations are refused, and
what a map's entry holds or says when its two rows cannot be paired.

The real half reads every group and every map of the pinned trees and compares with the raw
lines of the tree, split by a regular expression that shares no code with the mappings. No
pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on its
own assertion, and a marked test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_reading.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_reading.py --runxfail   # markers ignored
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.grouped.row_groups import RowGroup, RowGroups  # noqa: E402
from crystal_studio_sdk.mappings.mapping import MappedFields  # noqa: E402
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("map_declarations")
VANILLA_MAP_HEADERS: Parallel = _declarations.VANILLA_MAP_HEADERS
VANILLA_MAP_CONSTS: GroupedList = _declarations.VANILLA_MAP_CONSTS
VANILLA_MAP_ROWS: PointerTable = _declarations.VANILLA_MAP_ROWS
VANILLA_HEADS: Table = _declarations.VANILLA_HEADS
POLISHED_MAP_HEADERS: Parallel = _declarations.POLISHED_MAP_HEADERS
POLISHED_MAP_CONSTS: GroupedList = _declarations.POLISHED_MAP_CONSTS
POLISHED_MAP_ROWS: PointerTable = _declarations.POLISHED_MAP_ROWS
POLISHED_HEADS: Table = _declarations.POLISHED_HEADS
PRISM_MAP_HEADERS: Parallel = _declarations.PRISM_MAP_HEADERS
PRISM_MAP_CONSTS: GroupedList = _declarations.PRISM_MAP_CONSTS
PRISM_MAP_ROWS: PointerTable = _declarations.PRISM_MAP_ROWS
PRISM_HEADS: Table = _declarations.PRISM_HEADS

TestFn = Callable[[], None]
Result = TypeVar("Result")

_EXPECTED_FAILURES: dict[str, str] = {}

SAMPLE_SIZE: int = 3

VANILLA_GROUP_COUNT: int = 26
POLISHED_GROUP_COUNT: int = 37
PRISM_GROUP_COUNT: int = 95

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


def need_unreadable(call: Callable[[], object]) -> str:
    """The message of the `Unreadable` that `call` raises."""
    error: BaseException | None = raised_by(call)
    need(isinstance(error, Unreadable), f"raised {error!r}, not Unreadable")
    return str(error)


def need_naming(message: str, *names: str) -> None:
    """`message` holds each of `names`, a name not running on into a longer number or word."""
    missing: list[str] = [name for name in names
                          if not re.search(rf"{re.escape(name)}(?!\w)", message)]
    need(not missing, f"{message!r} does not name {missing}")


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

CONSTS_PATH: AsmPath = AsmPath("constants/zone_constants.asm")
ROWS_PATH: AsmPath = AsmPath("data/zones.asm")

GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
COPSE: MapLabel = MapLabel("Copse")
BRAKE: MapLabel = MapLabel("Brake")

NAMED_GROUP: MacroLine = MacroLine("newgroup {group}")
BARE_GROUP: MacroLine = MacroLine("newgroup")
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

# The const names are unlike the labels: only a row's position says which map it stands for.
CONST_LINES: tuple[str, ...] = (
    "\tnewgroup WOODS",                         # 1
    "\tzone_const MEADOW, 1, 2",                # 2
    "\tzone_const HEATH, 3, 4",                 # 3
    "\tendgroup",                               # 4
    "",                                         # 5
    "\tnewgroup HILLS",                         # 6
    "\tzone_const FELL, 5, 6",                  # 7
    "\tendgroup",                               # 8
)

ROW_LINES: tuple[str, ...] = (
    'SECTION "Zones", ROMX',                    # 1
    "Pointers:",                                # 2
    "\ttable_width 2",                          # 3
    "\tdw GroupA",                              # 4
    "\tdw GroupB",                              # 5
    "\tassert_table_length 2",                  # 6
    "",                                         # 7
    "GroupA:",                                  # 8
    "\ttable_width 4",                          # 9
    "\tzone Grove, TOWN",                       # 10
    "\tzone Glade, CAVE",                       # 11
    "\tassert_table_length 2",                  # 12
    "",                                         # 13
    "GroupB:",                                  # 14
    "\tzone Copse, GATE",                       # 15
)


class GroupNumbers(NamedTuple):
    """The line numbers of one group."""

    opener: int
    rows: tuple[int, ...]
    new_row_follows: int


ROW_GROUPS: tuple[GroupNumbers, ...] = (GroupNumbers(8, (10, 11), 11),
                                        GroupNumbers(14, (15,), 15))


# ------------------------------------------------------------------- helpers

def format_line_place(path: AsmPath, number: int) -> str:
    return f"{path}:{number}"


@contextmanager
def load_tree(files: Mapping[AsmPath, tuple[str, ...]]) -> Generator[LoadedTree]:
    """A tree in a temporary directory whose files hold the given lines."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        for path, lines in files.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        yield LoadedTree(root)


def build_group_line_numbers(group: RowGroup) -> GroupNumbers:
    rows: tuple[int, ...] = tuple(row.number for row in group.rows)
    return GroupNumbers(group.opener.number, rows, group.new_row_follows.number)


def read_list(listing: RowGroups, *lines: str) -> tuple[GroupNumbers, ...]:
    path: AsmPath = AsmPath(listing.file)
    with load_tree({path: lines}) as tree:
        groups: tuple[RowGroup, ...] = need_done(lambda: listing.read_groups(tree), "reading")
    return tuple(build_group_line_numbers(group) for group in groups)


def need_groups(listing: RowGroups, expected: tuple[GroupNumbers, ...], *lines: str) -> None:
    found: tuple[GroupNumbers, ...] = read_list(listing, *lines)
    need(found == expected, f"read {found}, expected {expected}")


def need_list_unreadable(listing: RowGroups, *lines: str) -> str:
    path: AsmPath = AsmPath(listing.file)
    with load_tree({path: lines}) as tree:
        return need_unreadable(lambda: listing.read_groups(tree))


def need_line_unreadable(listing: RowGroups, number: int, *lines: str) -> None:
    """Reading the list is refused by a message naming line `number` of its file."""
    message: str = need_list_unreadable(listing, *lines)
    path: AsmPath = AsmPath(listing.file)
    named_line: str = format_line_place(path, number)
    need_naming(message, named_line)


def build_consts(group: MacroLine = NAMED_GROUP, ends: tuple[str, ...] = ("endgroup", "DEF"),
                 row: MacroLine = CONST_ROW) -> GroupedList:
    return GroupedList(file=CONSTS_PATH, group=group, row=row, ends=ends)


def build_rows(row: MacroLine = ZONE_ROW, pointer: MacroLine = POINTER,
               before_rows: tuple[str, ...] = WIDTH_LINES,
               after_rows: tuple[str, ...] = LENGTH_LINES) -> PointerTable:
    return PointerTable(file=ROWS_PATH, table=TABLE_LABEL, pointer=pointer, row=row,
                        before_rows=before_rows, after_rows=after_rows)


def build_table_of(*group_lines: str) -> tuple[str, ...]:
    """A pointer table of one group, `GroupA`, whose block starts on line 3 with its label."""
    return ("Pointers:", "\tdw GroupA", *group_lines)


@contextmanager
def load_zones(consts: tuple[str, ...] = CONST_LINES,
               rows: tuple[str, ...] = ROW_LINES) -> Generator[LoadedTree]:
    with load_tree({CONSTS_PATH: consts, ROWS_PATH: rows}) as tree:
        yield tree


def read_zone(tree: LoadedTree, map: MapLabel, zones: Parallel = ZONES) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: zones.read_entries(tree, map), "reading")
    need(len(entries) == 1, f"{len(entries)} entries read for {map}, not one")
    return entries[0]


def need_zone_values(entry: MappedFields, **texts: str) -> None:
    wanted: dict[FieldName, SourceText] = named(**texts)
    need(not entry.problem, f"{entry.map} has the problem {entry.problem!r}")
    need(entry.values == wanted, f"{entry.map} reads {dict(entry.values)}, expected {wanted}")


def need_problem(entry: MappedFields, sentence: str) -> None:
    need(sentence in entry.problem,
         f"{entry.map} has the problem {entry.problem!r}, expected {sentence!r}")
    need(not entry.values and not entry.spans,
         f"{entry.map} holds {dict(entry.values)} and spans {list(entry.spans)}")


def need_naming_rows(message: str, *numbers: int) -> None:
    """`message` names each of the lines `numbers` of the rows file."""
    places: list[str] = [format_line_place(ROWS_PATH, number) for number in numbers]
    need_naming(message, *places)


def need_map_unreadable(map: MapLabel, consts: tuple[str, ...] = CONST_LINES,
                        rows: tuple[str, ...] = ROW_LINES) -> str:
    with load_zones(consts, rows) as tree:
        return need_unreadable(lambda: ZONES.read_entries(tree, map))


# ----------------------------------------------------- a line opens each group

@expected_failure("each opening line starts a group of the rows under it, in their order")
def test_each_group_holds_its_rows_in_order() -> None:
    expected: tuple[GroupNumbers, ...] = (GroupNumbers(1, (2, 3), 3), GroupNumbers(6, (7,), 7))
    need_groups(CONSTS, expected, *CONST_LINES)


@expected_failure("blank and comment-only lines are no rows, and a comment may follow a row")
def test_blank_and_comment_lines_are_skipped_inside_a_group() -> None:
    need_groups(CONSTS, (GroupNumbers(2, (4, 7), 7),),
                "; maps", "\tnewgroup A ; first", "", "\tzone_const X, 1, 1 ; x", "",
                "\t; more", "\tzone_const Y, 1, 1", "; done", "")


@expected_failure("a row that its pattern cannot read is still a row of its group")
def test_a_row_of_the_wrong_shape_is_listed_unread() -> None:
    need_groups(CONSTS, (GroupNumbers(1, (2, 3), 3),),
                "\tnewgroup A", "\tzone_const BROKEN", "\tzone_const Y, 1, 1")


@expected_failure("a row is told by its first word past a local label")
def test_a_row_after_a_local_label_is_a_row_of_the_group() -> None:
    need_groups(CONSTS, (GroupNumbers(1, (2,), 2),),
                "\tnewgroup A", ".first: zone_const X, 1, 1")


@expected_failure("the next opening line closes the open group")
def test_an_opening_line_closes_the_group_before_it() -> None:
    need_groups(CONSTS, (GroupNumbers(1, (2,), 2), GroupNumbers(3, (4,), 4)),
                "\tnewgroup A", "\tzone_const X, 1, 1",
                "\tnewgroup B", "\tzone_const Y, 1, 1")


def need_group_closed_by(closing: str) -> None:
    """After `closing`, a line that is no row belongs to no group and is ignored."""
    need_groups(CONSTS, (GroupNumbers(1, (2,), 2), GroupNumbers(5, (6,), 6)),
                "\tnewgroup A", "\tzone_const X, 1, 1", closing, "\tdb 0",
                "\tnewgroup B", "\tzone_const Y, 1, 1")


@expected_failure("a global label closes the open group")
def test_a_global_label_closes_the_group() -> None:
    need_group_closed_by("Between:")


@expected_failure("a global label written with two colons closes the open group")
def test_an_exported_label_closes_the_group() -> None:
    need_group_closed_by("Between::")


@expected_failure("the first ending word of the list closes the open group")
def test_an_ending_word_closes_the_group() -> None:
    need_group_closed_by("\tendgroup")


@expected_failure("every ending word of the list closes the open group")
def test_another_ending_word_closes_the_group() -> None:
    need_group_closed_by("\tDEF COUNT EQU 1")


@expected_failure("a bare opening line opens a group and an ending word closes the last one")
def test_the_last_of_bare_groups_is_closed_by_an_ending_word() -> None:
    consts: GroupedList = build_consts(group=BARE_GROUP, ends=("DEF",))
    need_groups(consts, (GroupNumbers(1, (2,), 2), GroupNumbers(3, (4,), 4)),
                "\tnewgroup", "\tzone_const X, 1, 1", "\tnewgroup ; 2", "\tzone_const Y, 1, 1",
                "DEF NUM_GROUPS EQU const_value", "DEF OTHER EQU 2")


@expected_failure("a row added to a group with no rows goes after its opening line")
def test_a_row_of_an_empty_group_follows_the_opening_line() -> None:
    need_groups(CONSTS, (GroupNumbers(1, (), 1), GroupNumbers(4, (5,), 5)),
                "\tnewgroup A", "\t; none yet", "\tendgroup",
                "\tnewgroup B", "\tzone_const Y, 1, 1")


@expected_failure("lines inside a macro definition open no group and are no rows")
def test_a_grouped_list_reads_no_macro_body() -> None:
    need_groups(CONSTS, (GroupNumbers(5, (6, 11), 11),),
                "MACRO newgroup", "\tzone_const \\1, 0, 0", "\tnewgroup \\2", "ENDM",
                "\tnewgroup A", "\tzone_const X, 1, 1",
                "MACRO other", "\tzone_const Y, 1, 1", "\tdb 0", "ENDM",
                "\tzone_const Z, 1, 1")


@expected_failure("an opening line its pattern cannot read makes the list unreadable")
def test_an_opening_line_without_its_argument_is_unreadable() -> None:
    need_line_unreadable(CONSTS, 3, "\tnewgroup A", "\tzone_const X, 1, 1", "\tnewgroup")


@expected_failure("a bare opening pattern does not read a line with an argument")
def test_an_argument_on_a_bare_opening_line_is_unreadable() -> None:
    consts: GroupedList = build_consts(group=BARE_GROUP)
    need_line_unreadable(consts, 1, "\tnewgroup A", "\tzone_const X, 1, 1")


@expected_failure("a line in a group that is no row makes the list unreadable")
def test_another_line_in_a_group_is_unreadable() -> None:
    need_line_unreadable(CONSTS, 3, "\tnewgroup A", "\tzone_const X, 1, 1", "\tconst_skip",
                         "\tendgroup")


@expected_failure("an ending word the list does not declare is an unknown line of the group")
def test_an_undeclared_ending_word_is_unreadable() -> None:
    consts: GroupedList = build_consts(ends=())
    need_line_unreadable(consts, 3, "\tnewgroup A", "\tzone_const X, 1, 1", "\tendgroup")


@expected_failure("a row before the first group makes the list unreadable")
def test_a_row_before_the_first_group_is_unreadable() -> None:
    need_line_unreadable(CONSTS, 1, "\tzone_const X, 1, 1", "\tnewgroup A")


@expected_failure("a row after an ending word makes the list unreadable")
def test_a_row_after_a_closed_group_is_unreadable() -> None:
    need_line_unreadable(CONSTS, 3, "\tnewgroup A", "\tendgroup", "\tzone_const X, 1, 1")


@expected_failure("a row on the line of a global label is outside every group")
def test_a_row_beside_a_global_label_is_unreadable() -> None:
    need_line_unreadable(CONSTS, 2, "\tnewgroup A", "Stray: zone_const X, 1, 1")


@expected_failure("a row beside a label with two colons is outside every group")
def test_a_row_beside_an_exported_label_is_unreadable() -> None:
    need_line_unreadable(CONSTS, 2, "\tnewgroup A", "Stray:: zone_const X, 1, 1")


@expected_failure("a list with no group is unreadable")
def test_a_list_with_no_group_is_unreadable() -> None:
    need_list_unreadable(CONSTS, "; nothing here", "DEF COUNT EQU 0")


@expected_failure("a group opened only inside a macro definition is no group")
def test_a_list_whose_only_group_is_in_a_macro_is_unreadable() -> None:
    need_list_unreadable(CONSTS, "MACRO opening", "\tnewgroup \\1", "ENDM")


# -------------------------------------------- a table of pointers to the groups

@expected_failure("each pointer names a group, whose rows are those under its label")
def test_each_pointed_group_holds_its_rows() -> None:
    need_groups(ROWS, ROW_GROUPS, *ROW_LINES)


@expected_failure("groups come in the order of the pointers, not of their labels in the file")
def test_the_groups_come_in_pointer_order() -> None:
    need_groups(ROWS, (GroupNumbers(6, (7,), 7), GroupNumbers(1, (2,), 2)),
                "GroupB:", "\tzone Copse, GATE",
                "Pointers::", "\tdw GroupA", "\tdw GroupB",
                "GroupA::", "\tzone Grove, TOWN")


@expected_failure("the pointer's named field says which label is the group's")
def test_the_group_label_is_the_pointer_field_of_that_name() -> None:
    pointer: MacroLine = MacroLine("dab {bank}, {group_label}")
    rows: PointerTable = build_rows(pointer=pointer)
    need_groups(rows, (GroupNumbers(3, (4,), 4),),
                "Pointers:", "\tdab 1, GroupA", "GroupA:", "\tzone Grove, TOWN")


@expected_failure("pointers and rows are told by their first word past a local label")
def test_local_labels_before_a_pointer_and_a_row_are_passed_over() -> None:
    need_groups(ROWS, (GroupNumbers(3, (4,), 4),),
                "Pointers:", ".first: dw GroupA", "GroupA: ; comment", ".one: zone Grove, TOWN")


@expected_failure("a row its pattern cannot read is still a row of its group")
def test_a_pointed_row_of_the_wrong_shape_is_listed_unread() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:", "\tzone Grove")
    need_groups(ROWS, (GroupNumbers(3, (4,), 4),), *block)


@expected_failure("the pointer block and a group's block end at the next global label")
def test_a_block_ends_at_the_next_global_label() -> None:
    need_groups(ROWS, (GroupNumbers(5, (6,), 6),),
                "Pointers:", "\tdw GroupA", "Unused::", "\tdw Nowhere",
                "GroupA:", "\tzone Grove, TOWN", "Other:", "\tdb 0", "\tzone Stray, TOWN")


@expected_failure("every kept macro name is passed over in both kinds of block")
def test_the_kept_lines_of_a_block_are_skipped() -> None:
    rows: PointerTable = build_rows(before_rows=("table_width", "list_start"),
                                    after_rows=("assert_table_length", "list_end"))
    need_groups(rows, (GroupNumbers(6, (9,), 9),),
                "Pointers:", "\tlist_start", "\tdw GroupA", "\tlist_end",
                "\tassert_table_length 1",
                "GroupA:", "\ttable_width 4", "\tlist_start", "\tzone Grove, TOWN",
                "\tlist_end", "\tassert_table_length 1")


@expected_failure("a row added to a group with rows goes after the last row")
def test_a_pointed_row_follows_the_last_row() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:", "\ttable_width 4", "\tzone Grove, TOWN", "",
                                            "\tzone Glade, CAVE", "; last",
                                            "\tassert_table_length 2")
    need_groups(ROWS, (GroupNumbers(3, (5, 7), 7),), *block)


@expected_failure("in a group with no rows a new one follows the last line kept above rows")
def test_a_row_of_an_empty_block_follows_the_lines_above_rows() -> None:
    rows: PointerTable = build_rows(before_rows=("table_width", "list_start"))
    block: tuple[str, ...] = build_table_of("GroupA:", "\ttable_width 4", "\tlist_start", "; none",
                                            "\tassert_table_length 0")
    need_groups(rows, (GroupNumbers(3, (), 5),), *block)


@expected_failure("in a group with no rows and no line above them a new one follows the label")
def test_a_row_of_a_bare_empty_block_follows_the_label() -> None:
    need_groups(ROWS, (GroupNumbers(4, (), 4), GroupNumbers(6, (), 6)),
                "Pointers:", "\tdw GroupA", "\tdw GroupB",
                "GroupA:", "\tassert_table_length 0", "GroupB:")


@expected_failure("lines inside a macro definition are no pointers and no rows")
def test_a_pointer_table_reads_no_macro_body() -> None:
    need_groups(ROWS, (GroupNumbers(7, (8, 13), 13),),
                "Pointers:", "MACRO far", "\tdw \\1", "\tdb 0", "ENDM", "\tdw GroupA",
                "GroupA:", "\tzone Grove, TOWN",
                "MACRO other", "\tzone \\1, TOWN", "\tdb 0", "ENDM",
                "\tzone Glade, CAVE")


@expected_failure("a missing table label makes the list unreadable")
def test_a_missing_table_label_is_unreadable() -> None:
    message: str = need_list_unreadable(ROWS, "Elsewhere:", "\tdw GroupA", "GroupA:")
    need_naming(message, TABLE_LABEL)


@expected_failure("a table label defined twice makes the list unreadable")
def test_a_duplicated_table_label_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:", "Pointers:")
    message: str = need_list_unreadable(ROWS, *block)
    need_naming(message, TABLE_LABEL)


@expected_failure("a pointer to a missing label makes the list unreadable")
def test_a_missing_group_label_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupB:")
    message: str = need_list_unreadable(ROWS, *block)
    need_naming(message, "GroupA")


@expected_failure("a group label defined twice makes the list unreadable")
def test_a_duplicated_group_label_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:", "GroupA:")
    message: str = need_list_unreadable(ROWS, *block)
    need_naming(message, "GroupA")


@expected_failure("a pointer its pattern cannot read makes the list unreadable")
def test_an_unreadable_pointer_is_unreadable() -> None:
    need_line_unreadable(ROWS, 3, "Pointers:", "\tdw GroupA", "\tdw GroupA, GroupB", "GroupA:")


@expected_failure("a line of the pointer block that is no pointer makes the list unreadable")
def test_another_line_in_the_pointer_block_is_unreadable() -> None:
    need_line_unreadable(ROWS, 3, "Pointers:", "\tdw GroupA", "\tdb 0", "GroupA:")


@expected_failure("a row in the pointer block makes the list unreadable")
def test_a_row_in_the_pointer_block_is_unreadable() -> None:
    need_line_unreadable(ROWS, 3, "Pointers:", "\tdw GroupA", "\tzone Grove, TOWN", "GroupA:")


@expected_failure("a line of a group's block that is no row makes the list unreadable")
def test_another_line_in_a_group_block_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:", "\tzone Grove, TOWN", "\tdb 0")
    need_line_unreadable(ROWS, 5, *block)


@expected_failure("a pointer in a group's block makes the list unreadable")
def test_a_pointer_in_a_group_block_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:", "\tdw GroupA")
    need_line_unreadable(ROWS, 4, *block)


@expected_failure("a kept line the list does not declare is an unknown line of the block")
def test_an_undeclared_line_above_rows_is_unreadable() -> None:
    rows: PointerTable = build_rows(before_rows=())
    block: tuple[str, ...] = build_table_of("GroupA:", "\ttable_width 4")
    need_line_unreadable(rows, 4, *block)


@expected_failure("a kept line below rows that is not declared is an unknown line")
def test_an_undeclared_line_below_rows_is_unreadable() -> None:
    rows: PointerTable = build_rows(after_rows=())
    block: tuple[str, ...] = build_table_of("GroupA:", "\tassert_table_length 0")
    need_line_unreadable(rows, 4, *block)


@expected_failure("a pointer table with no pointer is unreadable")
def test_a_table_with_no_pointer_is_unreadable() -> None:
    need_list_unreadable(ROWS, "Pointers:", "\ttable_width 2", "\tassert_table_length 0",
                         "GroupA:", "\tzone Grove, TOWN")


@expected_failure("two pointers to one label make the list unreadable")
def test_two_pointers_to_one_group_are_unreadable() -> None:
    need_list_unreadable(ROWS, "Pointers:", "\tdw GroupA", "\tdw GroupA",
                         "GroupA:", "\tzone Grove, TOWN")


@expected_failure("a row on the line of a group's label makes the list unreadable")
def test_a_row_beside_a_group_label_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA: zone Grove, TOWN", "\tzone Glade, CAVE")
    need_list_unreadable(ROWS, *block)


@expected_failure("a row beside a group's label with two colons makes the list unreadable")
def test_a_row_beside_an_exported_group_label_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA:: zone Grove, TOWN", "\tzone Glade, CAVE")
    need_list_unreadable(ROWS, *block)


@expected_failure("any code after a group's label on its line makes the list unreadable")
def test_a_kept_line_beside_a_group_label_is_unreadable() -> None:
    block: tuple[str, ...] = build_table_of("GroupA: table_width 4", "\tzone Glade, CAVE")
    need_list_unreadable(ROWS, *block)


def need_code_beside_table_label_unreadable(table_line: str) -> None:
    """The pointers on the lines below would read on their own."""
    need_list_unreadable(ROWS, table_line, "\tdw GroupB",
                         "GroupA:", "\tzone Grove, TOWN", "GroupB:", "\tzone Copse, GATE")


@expected_failure("a pointer on the line of the table's label makes the list unreadable")
def test_a_pointer_beside_the_table_label_is_unreadable() -> None:
    need_code_beside_table_label_unreadable("Pointers: dw GroupA")


@expected_failure("a pointer beside the table's label with two colons is unreadable")
def test_a_pointer_beside_an_exported_table_label_is_unreadable() -> None:
    need_code_beside_table_label_unreadable("Pointers:: dw GroupA")


@expected_failure("any code after the table's label on its line makes the list unreadable")
def test_a_kept_line_beside_the_table_label_is_unreadable() -> None:
    need_code_beside_table_label_unreadable("Pointers: table_width 2")


# ------------------------------------------------- the pair that is one map

@expected_failure("a pair of lists needs the label field in the list matched by label")
def test_pairing_needs_a_label_in_the_second_list() -> None:
    row: MacroLine = MacroLine("zone {name}, {tileset}")
    unlabelled: PointerTable = build_rows(row=row)
    error: BaseException | None = raised_by(lambda: Parallel(CONSTS, unlabelled))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


@expected_failure("a label field in the list paired by position does not name the maps")
def test_pairing_the_lists_the_wrong_way_round_is_refused() -> None:
    error: BaseException | None = raised_by(lambda: Parallel(ROWS, CONSTS))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


@expected_failure("two lists whose rows share a field cannot be paired")
def test_pairing_rows_that_share_a_field_is_refused() -> None:
    row: MacroLine = MacroLine("zone_const {const}, {tileset}")
    sharing: GroupedList = build_consts(row=row)
    error: BaseException | None = raised_by(lambda: Parallel(sharing, ROWS))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


@expected_failure("the group number is the pair's own field, so no first row may have it")
def test_pairing_a_position_row_with_a_group_field_is_refused() -> None:
    row: MacroLine = MacroLine("zone_const {const}, {group}")
    taken: GroupedList = build_consts(row=row)
    error: BaseException | None = raised_by(lambda: Parallel(taken, ROWS))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


@expected_failure("the group number is the pair's own field, so no second row may have it")
def test_pairing_a_label_row_with_a_group_field_is_refused() -> None:
    row: MacroLine = MacroLine("zone {label}, {group}")
    taken: PointerTable = build_rows(row=row)
    error: BaseException | None = raised_by(lambda: Parallel(CONSTS, taken))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


def need_pairing_refused(by_position: RowGroups, by_label: RowGroups) -> None:
    error: BaseException | None = raised_by(lambda: Parallel(by_position, by_label))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


def build_consts_fixing(**texts: str) -> GroupedList:
    fixed: dict[FieldName, SourceText] = named(**texts)
    row: MacroLine = MacroLine(CONST_ROW.pattern, fixed=fixed)
    return build_consts(row=row)


def build_rows_fixing(pattern: str = ZONE_ROW.pattern, **texts: str) -> PointerTable:
    fixed: dict[FieldName, SourceText] = named(**texts)
    row: MacroLine = MacroLine(pattern, fixed=fixed)
    return build_rows(row=row)


@expected_failure("a fixed label is no label field of the pattern matched by label")
def test_pairing_needs_the_label_in_the_second_pattern() -> None:
    fixed_label: PointerTable = build_rows_fixing("zone {name}, {tileset}", label="Grove")
    need_pairing_refused(CONSTS, fixed_label)


@expected_failure("a key both rows fix is a shared field")
def test_pairing_rows_that_fix_the_same_key_is_refused() -> None:
    consts: GroupedList = build_consts_fixing(season="SPRING")
    rows: PointerTable = build_rows_fixing(season="FALL")
    need_pairing_refused(consts, rows)


@expected_failure("a key the first row fixes and the second writes is a shared field")
def test_pairing_a_first_row_fixing_a_second_row_field_is_refused() -> None:
    consts: GroupedList = build_consts_fixing(tileset="CAVE")
    need_pairing_refused(consts, ROWS)


@expected_failure("a key the second row fixes and the first writes is a shared field")
def test_pairing_a_second_row_fixing_a_first_row_field_is_refused() -> None:
    rows: PointerTable = build_rows_fixing(width="1")
    need_pairing_refused(CONSTS, rows)


@expected_failure("no first row may fix the key of the group number")
def test_pairing_a_position_row_that_fixes_group_is_refused() -> None:
    consts: GroupedList = build_consts_fixing(group="1")
    need_pairing_refused(consts, ROWS)


@expected_failure("no second row may fix the key of the group number")
def test_pairing_a_label_row_that_fixes_group_is_refused() -> None:
    rows: PointerTable = build_rows_fixing(group="1")
    need_pairing_refused(CONSTS, rows)


_SEASON: dict[FieldName, SourceText] = named(season="SPRING")
_INDOORS: dict[FieldName, SourceText] = named(indoors="FALSE")
_WEATHER: dict[FieldName, SourceText] = named(weather="CLEAR")
_SEASONED_ROW: MacroLine = MacroLine(CONST_ROW.pattern, fixed=_SEASON)
_WEATHERED_ROW: MacroLine = MacroLine("zone {label}, {tileset}, {weather?}", fixed=_INDOORS,
                                      defaults=_WEATHER)
SEASONED_CONSTS: GroupedList = build_consts(row=_SEASONED_ROW)
WEATHERED_ROWS: PointerTable = build_rows(row=_WEATHERED_ROW)


@expected_failure("the pair maps the fields of both rows, fixed ones included, and the group")
def test_the_pair_maps_the_fields_of_both_rows_and_the_group() -> None:
    zones: Parallel = Parallel(SEASONED_CONSTS, WEATHERED_ROWS)
    found: frozenset[FieldName] = need_done(zones.list_mapped_fields, "listing the fields")
    names: tuple[str, ...] = ("const", "width", "height", "season", "label", "tileset",
                              "weather", "indoors", "group")
    wanted: frozenset[FieldName] = frozenset(FieldName(name) for name in names)
    need(found == wanted, f"mapped fields {sorted(found)}, expected {sorted(wanted)}")


@expected_failure("a map's entry holds what both its rows stand for and its group's number")
def test_the_entry_holds_the_values_of_both_rows_and_the_group() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
    need(entry.map == GLADE, f"the entry is for {entry.map}")
    need_zone_values(entry, const="HEATH", width="3", height="4", label="Glade",
                     tileset="CAVE", group="1")


@expected_failure("the second group is group 2, paired from its own first row")
def test_a_map_of_the_second_group_is_paired_within_it() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, COPSE)
    need_zone_values(entry, const="FELL", width="5", height="6", label="Copse",
                     tileset="GATE", group="2")


@expected_failure("fixed and default values of both rows are values with no span")
def test_the_entry_holds_fixed_and_default_values() -> None:
    zones: Parallel = Parallel(SEASONED_CONSTS, WEATHERED_ROWS)
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GROVE, zones)
    need_zone_values(entry, const="MEADOW", width="1", height="2", season="SPRING",
                     label="Grove", tileset="TOWN", weather="CLEAR", indoors="FALSE", group="1")
    names: tuple[str, ...] = ("const", "width", "height", "label", "tileset")
    wanted: set[FieldName] = {FieldName(name) for name in names}
    need(set(entry.spans) == wanted, f"spans of {sorted(entry.spans)}")


@expected_failure("an entry is identified by the labelled row and read as its pattern")
def test_the_entry_stands_on_the_labelled_row() -> None:
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        line: Line = tree.read_file(ROWS_PATH).find_line(entry.line)
    need((entry.path, line.number) == (ROWS_PATH, 11),
         f"the entry stands on {entry.path}:{line.number}")
    need(entry.variant == ZONE_ROW, f"read as {entry.variant}")


@expected_failure("each span of an entry is in the file and on the line of its own row")
def test_the_entry_spans_both_files() -> None:
    found: dict[FieldName, tuple[AsmPath, int, str]] = {}
    with load_zones() as tree:
        entry: MappedFields = read_zone(tree, GLADE)
        for name, span in entry.spans.items():
            found[name] = describe_span(tree, span)
    wanted: dict[FieldName, tuple[AsmPath, int, str]] = {
        FieldName("const"): (CONSTS_PATH, 3, "HEATH"),
        FieldName("width"): (CONSTS_PATH, 3, "3"),
        FieldName("height"): (CONSTS_PATH, 3, "4"),
        FieldName("label"): (ROWS_PATH, 11, "Glade"),
        FieldName("tileset"): (ROWS_PATH, 11, "CAVE"),
    }
    need(found == wanted, f"spans {found}, expected {wanted}")


def describe_span(tree: LoadedTree, span: Span) -> tuple[AsmPath, int, str]:
    """The file, the line number and the text that the columns of `span` cover."""
    line: Line = tree.read_file(span.path).find_line(span.line)
    return span.path, line.number, line.code[span.start:span.end]


@expected_failure("a map no row names is unreadable, naming the file and the map")
def test_a_map_with_no_row_is_unreadable() -> None:
    message: str = need_map_unreadable(BRAKE)
    need_naming(message, ROWS_PATH, BRAKE)


@expected_failure("a map no row names is told with the rows that cannot be read")
def test_a_missing_map_names_the_unreadable_rows() -> None:
    rows: tuple[str, ...] = (*ROW_LINES, "\tzone Brake", "\tzone Thicket, TOWN, EXTRA")
    consts: tuple[str, ...] = (*CONST_LINES[:-1], "\tzone_const A, 1, 1", "\tzone_const B, 1, 1")
    message: str = need_map_unreadable(BRAKE, consts, rows)
    first: int = len(ROW_LINES) + 1
    need_naming_rows(message, first, first + 1)
    need_naming(message, BRAKE)


@expected_failure("two rows naming one map in one group make it unreadable")
def test_two_rows_of_one_group_naming_a_map_are_unreadable() -> None:
    rows: tuple[str, ...] = (*ROW_LINES[:10], "\tzone Grove, CAVE", *ROW_LINES[11:])
    message: str = need_map_unreadable(GROVE, rows=rows)
    need_naming_rows(message, 10, 11)


@expected_failure("two rows naming one map in two groups make it unreadable")
def test_two_rows_of_two_groups_naming_a_map_are_unreadable() -> None:
    rows: tuple[str, ...] = (*ROW_LINES[:14], "\tzone Grove, GATE")
    message: str = need_map_unreadable(GROVE, rows=rows)
    need_naming_rows(message, 10, 15)


@expected_failure("a labelled row that cannot be read changes nothing for the other maps")
def test_an_unreadable_labelled_row_leaves_other_maps_readable() -> None:
    rows: tuple[str, ...] = (*ROW_LINES[:9], "\tzone Grove", *ROW_LINES[10:])
    with load_zones(rows=rows) as tree:
        neighbour: MappedFields = read_zone(tree, GLADE)
        other: MappedFields = read_zone(tree, COPSE)
    need_zone_values(neighbour, const="HEATH", width="3", height="4", label="Glade",
                     tileset="CAVE", group="1")
    need_zone_values(other, const="FELL", width="5", height="6", label="Copse",
                     tileset="GATE", group="2")


def need_group_counts_reported(consts: tuple[str, ...], rows: tuple[str, ...],
                               const_count: int, row_count: int) -> None:
    message: str = need_map_unreadable(GROVE, consts, rows)
    need_naming(message, CONSTS_PATH, ROWS_PATH)
    without_paths: str = message.replace(CONSTS_PATH, "").replace(ROWS_PATH, "")
    counts: list[str] = re.findall(r"\b\d+\b", without_paths)
    need(str(const_count) in counts and str(row_count) in counts,
         f"{message!r} does not give the counts {const_count} and {row_count}")


@expected_failure("more groups in the list paired by position are reported with both counts")
def test_an_extra_group_of_constants_is_unreadable() -> None:
    consts: tuple[str, ...] = (*CONST_LINES, "\tnewgroup MORE")
    need_group_counts_reported(consts, ROW_LINES, 3, 2)


@expected_failure("more groups in the labelled list are reported with both counts")
def test_an_extra_group_of_rows_is_unreadable() -> None:
    rows: tuple[str, ...] = (*ROW_LINES[:5], "\tdw GroupC", *ROW_LINES[5:], "GroupC:")
    need_group_counts_reported(CONST_LINES, rows, 2, 3)


# The first group with one constant fewer than its rows, and with one more.
SHORT_CONSTS: tuple[str, ...] = (*CONST_LINES[:2], *CONST_LINES[3:])
LONG_CONSTS: tuple[str, ...] = (*CONST_LINES[:3], "\tzone_const MOOR, 7, 8", *CONST_LINES[3:])


def need_length_problem(consts: tuple[str, ...], map: MapLabel, row_number: int,
                        sentence: str) -> None:
    with load_zones(consts) as tree:
        entry: MappedFields = read_zone(tree, map)
        line: Line = tree.read_file(ROWS_PATH).find_line(entry.line)
    need_problem(entry, sentence)
    need((entry.path, line.number) == (ROWS_PATH, row_number),
         f"the entry stands on {entry.path}:{line.number}")


@expected_failure("a group with too few constants says so, even for a row that has one")
def test_a_short_group_of_constants_is_a_problem_of_its_maps() -> None:
    need_length_problem(SHORT_CONSTS, GROVE, 10, "group 1: 1 zone_const, 2 zone rows")


@expected_failure("a row with no constant at its place is a problem, not an error")
def test_a_row_past_the_constants_of_its_group_is_a_problem() -> None:
    need_length_problem(SHORT_CONSTS, GLADE, 11, "group 1: 1 zone_const, 2 zone rows")


@expected_failure("a group with too many constants says so")
def test_a_long_group_of_constants_is_a_problem_of_its_maps() -> None:
    need_length_problem(LONG_CONSTS, GROVE, 10, "group 1: 3 zone_const, 2 zone rows")


def need_second_group_readable(consts: tuple[str, ...]) -> None:
    with load_zones(consts) as tree:
        entry: MappedFields = read_zone(tree, COPSE)
    need_zone_values(entry, const="FELL", width="5", height="6", label="Copse",
                     tileset="GATE", group="2")


@expected_failure("a short group leaves the pairs of the next group as they were")
def test_a_short_group_does_not_shift_the_next_one() -> None:
    need_second_group_readable(SHORT_CONSTS)


@expected_failure("a long group leaves the pairs of the next group as they were")
def test_a_long_group_does_not_shift_the_next_one() -> None:
    need_second_group_readable(LONG_CONSTS)


@expected_failure("an unreadable row at the map's place is the problem of that map")
def test_an_unreadable_paired_row_is_a_problem() -> None:
    consts: tuple[str, ...] = (*CONST_LINES[:2], "\tzone_const HEATH", *CONST_LINES[3:])
    with load_zones(consts) as tree:
        entry: MappedFields = read_zone(tree, GLADE)
    need_problem(entry, f"{format_line_place(CONSTS_PATH, 3)}: no shape of the row reads this line")


@expected_failure("an unreadable row is no problem of the other maps of its group")
def test_an_unreadable_row_leaves_its_neighbour_readable() -> None:
    consts: tuple[str, ...] = (*CONST_LINES[:2], "\tzone_const HEATH", *CONST_LINES[3:])
    with load_zones(consts) as tree:
        entry: MappedFields = read_zone(tree, GROVE)
    need_zone_values(entry, const="MEADOW", width="1", height="2", label="Grove",
                     tileset="TOWN", group="1")


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?P<word>\w+)\s*(?P<rest>.*)")
_GLOBAL_LABEL: re.Pattern[str] = re.compile(r"(?P<label>[A-Za-z_]\w*)::?")
_POINTER_TABLE_LABEL: str = "MapGroupPointers"
_POINTER_WORD: str = "dw"
_GROUP_WORD: str = "newgroup"
_PRISM_EMPTY_GROUP: int = 40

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


_CRYSTAL_CONST_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "const", "width", "height"))
_PRISM_CONST_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "const", "height", "width"))
_VANILLA_ROW_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "label", "tileset", "environment", "landmark", "music", "phone", "palette", "fish_group"))
_POLISHED_ROW_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "label", "tileset", "environment", "sign", "location", "music", "phone", "palette"))
_PRISM_ROW_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "label", "tileset", "permission", "location", "music", "phone", "palette", "fish_group"))

VANILLA: PinnedMaps = PinnedMaps(
    "pokecrystal", VANILLA_MAP_HEADERS, VANILLA_MAP_CONSTS, VANILLA_MAP_ROWS, VANILLA_HEADS,
    "map_const", "map", _CRYSTAL_CONST_FIELDS, _VANILLA_ROW_FIELDS,
    VANILLA_GROUP_COUNT, VANILLA_MAP_COUNT, (), frozenset())
POLISHED: PinnedMaps = PinnedMaps(
    "polishedcrystal", POLISHED_MAP_HEADERS, POLISHED_MAP_CONSTS, POLISHED_MAP_ROWS,
    POLISHED_HEADS, "map_const", "map", _CRYSTAL_CONST_FIELDS, _POLISHED_ROW_FIELDS,
    POLISHED_GROUP_COUNT, POLISHED_MAP_COUNT, (), frozenset({MapLabel("LavRadioTower4F")}))
PRISM: PinnedMaps = PinnedMaps(
    "pokeprism", PRISM_MAP_HEADERS, PRISM_MAP_CONSTS, PRISM_MAP_ROWS, PRISM_HEADS,
    "mapgroup", "map_header", _PRISM_CONST_FIELDS, _PRISM_ROW_FIELDS,
    PRISM_GROUP_COUNT, PRISM_MAP_COUNT, (_PRISM_EMPTY_GROUP,), frozenset())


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


@expected_failure("both map lists of pokecrystal read into its groups")
def test_every_group_of_pokecrystal_is_read() -> None:
    need_both_lists_read(VANILLA)


@expected_failure("both map lists of polishedcrystal read into its groups")
def test_every_group_of_polishedcrystal_is_read() -> None:
    need_both_lists_read(POLISHED)


@expected_failure("both map lists of Prism read into its groups, one of them empty")
def test_every_group_of_prism_is_read() -> None:
    need_both_lists_read(PRISM)


@expected_failure("every map of pokecrystal is one entry of both its rows")
def test_every_map_of_pokecrystal_is_read() -> None:
    need_every_map_read(VANILLA)


@expected_failure("every map of polishedcrystal is one entry of both its rows")
def test_every_map_of_polishedcrystal_is_read() -> None:
    need_every_map_read(POLISHED)


@expected_failure("every map of Prism is one entry of both its rows")
def test_every_map_of_prism_is_read() -> None:
    need_every_map_read(PRISM)


@expected_failure("every map of pokecrystal is paired with the const its head names")
def test_pokecrystal_pairs_each_map_with_the_const_of_its_head() -> None:
    need_paired_consts_of_heads(VANILLA)


@expected_failure("all but one map of polishedcrystal is paired with its head's const")
def test_polishedcrystal_pairs_all_but_one_map_with_the_const_of_its_head() -> None:
    need_paired_consts_of_heads(POLISHED)


@expected_failure("every map of Prism is paired with the const its head names")
def test_prism_pairs_each_map_with_the_const_of_its_head() -> None:
    need_paired_consts_of_heads(PRISM)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order, marked or not."""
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
