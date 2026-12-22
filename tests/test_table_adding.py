#!/usr/bin/env python3
"""A `Table` adding a row, and the check that what a mapping reads survives being written again.

The hermetic half writes small asm files into a temporary directory and pins where a new row
goes, how it is written, which additions are refused, when a head argument computed from the
rows is written, and what `check_round_trip` reports and leaves behind. Its faulty mappings
are subclasses of `Table` that break one method each.

The real half runs the check over the connection and event lists of the pinned trees and
counts the entries it takes through a removal against the raw lines of the tree, split by a
regular expression that shares no code with `Table`. Patches are applied to the held
versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on
its own assertion, or on the `NotImplementedError` of the call it reaches, and a marked
test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_adding.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_adding.py --runxfail   # markers ignored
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
from typing import TYPE_CHECKING, NamedTuple, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line, LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.line_patch import MacroLineError  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.variants import MacroVariants  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import (  # noqa: E402
    InsertLinesAfter,
    RemoveLine,
    ReplaceColumns,
)
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree, ParsedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.head_values import HeadValue, join_direction_flags  # noqa: E402
from crystal_studio_sdk.mappings.tables.row_order import RowOrder  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("table_declarations")
VANILLA_CONNECTIONS: Table = _declarations.VANILLA_CONNECTIONS
POLISHED_CONNECTIONS: Table = _declarations.POLISHED_CONNECTIONS
VANILLA_EVENT_LISTS: dict[EventList, Table] = _declarations.VANILLA_EVENT_LISTS
POLISHED_EVENT_LISTS: dict[EventList, Table] = _declarations.POLISHED_EVENT_LISTS
build_prism_connections_with_flags: Callable[[], Table] = _declarations.build_prism_connections_with_flags

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .table_declarations import EventList

TestFn = Callable[[], None]
_EXPECTED_FAILURES: dict[str, str] = {}

SAMPLE_SIZE: int = 3

VANILLA_CONNECTION_COUNT: int = 142
POLISHED_CONNECTION_COUNT: int = 206
PRISM_CONNECTION_COUNT: int = 86


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def raised_by(call: Callable[[], object]) -> BaseException | None:
    try:
        call()
    except BaseException as exc:
        return exc
    return None


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

MAP: MapLabel = MapLabel("Grove")
OTHER_MAP: MapLabel = MapLabel("Glade")
LIST_PATH: AsmPath = AsmPath("maps/Grove.asm")
OTHER_LIST_PATH: AsmPath = AsmPath("maps/Glade.asm")
LINKS_PATH: AsmPath = AsmPath("data/links.asm")
SIDE_PATH: AsmPath = AsmPath("data/side.asm")

THING_ROW: MacroLine = MacroLine("thing_event {x}, {y}")
_POST_FIXED: dict[FieldName, SourceText] = named(kind="POST")
_POST_DEFAULTS: dict[FieldName, SourceText] = named(flag="-1")
POST_ROW: MacroLine = MacroLine("post_event {x}, {flag?}", fixed=_POST_FIXED, defaults=_POST_DEFAULTS)
SIGN_ROW: MacroLine = MacroLine("sign_event {x}, {kind}, {flag}")
_THINGS_HEAD: MacroLine = MacroLine("def_things")
THINGS: Table = Table(file="maps/{label}.asm", head=_THINGS_HEAD, rows=(THING_ROW, POST_ROW, SIGN_ROW),
                      after_label="{label}_Events", ends=("def_others",), allow=("NOTE",),
                      unreadable_rows=("odd_event",))

LIST_START: tuple[str, ...] = ("Grove_Events:", "\tdef_things")
OTHER_LIST_START: tuple[str, ...] = ("Glade_Events:", "\tdef_things")

_DIRECTION: FieldName = FieldName("direction")
_TARGET: FieldName = FieldName("target")
_DIRECTIONS: tuple[SourceText, ...] = tuple(SourceText(t) for t in ("north", "south", "west", "east"))
_DIRECTION_ORDER: RowOrder = RowOrder(_DIRECTION, _DIRECTIONS)

LINK_ROW: MacroLine = MacroLine("link {direction}, {target}")
_PLAIN_HEAD: MacroLine = MacroLine("map_head {label}, {border}")
LINKS: Table = Table(file="data/links.asm", head=_PLAIN_HEAD, rows=(LINK_ROW,), order=_DIRECTION_ORDER)

_FLAGGED_HEAD: MacroLine = MacroLine("map_head {label}, {dirs}")
_DIRS: FieldName = FieldName("dirs")


def build_links_with_head_value(compute_value: HeadValue, order: RowOrder | None = None) -> Table:
    """A list whose head holds what `compute_value` makes of its rows."""
    derived: dict[FieldName, HeadValue] = {_DIRS: compute_value}
    return Table(file="data/links.asm", head=_FLAGGED_HEAD, rows=(LINK_ROW,), order=order,
                 derived_head_args=derived)


def build_flagged_links(order: RowOrder | None = None) -> Table:
    """A list whose head holds the directions of its rows."""
    flags: HeadValue = join_direction_flags(" | ", upper=True, empty="0")
    return build_links_with_head_value(flags, order)


def name_first_target(rows: Sequence[FieldValues]) -> SourceText:
    return rows[0][_TARGET] if rows else SourceText("NONE")


def name_last_target(rows: Sequence[FieldValues]) -> SourceText:
    return rows[-1][_TARGET] if rows else SourceText("NONE")


# ------------------------------------------------------------------- helpers

FileLines = dict[AsmPath, tuple[str, ...]]


@contextmanager
def load_files(files: FileLines) -> Generator[LoadedTree]:
    """A tree in a temporary directory holding `files`, each of its lines."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        for path, lines in files.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        yield LoadedTree(root)


def read_lines(tree: LoadedTree, path: AsmPath) -> list[str]:
    return tree.read_file(path).render_text().split("\n")


def need_lines(found: list[str], *expected: str) -> None:
    """`found` is the text of a file of the `expected` lines, its last line break included."""
    wanted: list[str] = [*expected, ""]
    need(found == wanted, f"the file holds {found}, expected {wanted}")


def add_row(table: Table, path: AsmPath, values: FieldValues, *lines: str) -> list[str]:
    """The lines of the file once a row of `values` has been added to the list of `MAP`."""
    with load_files({path: lines}) as tree:
        patches: list[FilePatch] = table.patch_to_add(tree, MAP, values)
        apply_file_patches(tree, patches)
        return read_lines(tree, path)


def add_thing(values: FieldValues, *lines: str) -> list[str]:
    return add_row(THINGS, LIST_PATH, values, *lines)


def need_addition_refused(table: Table, values: FieldValues, *lines: str) -> None:
    error: BaseException | None = raised_by(lambda: add_row(table, LINKS_PATH, values, *lines))
    need(isinstance(error, MappingRefused), f"raised {error!r}, not MappingRefused")


NEW_THING: dict[FieldName, SourceText] = named(x="9", y="9")


# ---------------------------------------------------- where a new row is put

@expected_failure("a new row follows the last row, before the blank line and the next head")
def test_a_new_row_is_appended_after_the_last_row() -> None:
    rows: tuple[str, ...] = (*LIST_START, "\tthing_event 1, 1", "\tthing_event 2, 2 ; two")
    rest: tuple[str, ...] = ("", "; the others", "\tdef_others", "\tthing_event 3, 3")
    found: list[str] = add_thing(NEW_THING, *rows, *rest)
    need_lines(found, *rows, "\tthing_event 9, 9", *rest)


@expected_failure("a new row follows the last row, before a line that is only kept")
def test_a_new_row_is_put_before_a_kept_line_that_follows_the_rows() -> None:
    rows: tuple[str, ...] = (*LIST_START, "\tthing_event 1, 1")
    found: list[str] = add_thing(NEW_THING, *rows, "\tNOTE done")
    need_lines(found, *rows, "\tthing_event 9, 9", "\tNOTE done")


@expected_failure("a row that cannot be read counts as the last row")
def test_a_new_row_follows_a_last_row_that_cannot_be_read() -> None:
    rows: tuple[str, ...] = (*LIST_START, "\tthing_event 1, 1", "\todd_event 1", "\tthing_event 2")
    found: list[str] = add_thing(NEW_THING, *rows, "")
    need_lines(found, *rows, "\tthing_event 9, 9", "")


@expected_failure("an empty list takes its first row right after the head")
def test_an_empty_list_takes_its_row_after_the_head() -> None:
    rest: tuple[str, ...] = ("", "\tdef_others", "\tthing_event 3, 3")
    found: list[str] = add_thing(NEW_THING, *LIST_START, *rest)
    need_lines(found, *LIST_START, "\tthing_event 9, 9", *rest)


@expected_failure("a new row takes the indent of the head, not of the rows")
def test_a_new_row_takes_the_indent_of_the_head() -> None:
    lines: tuple[str, ...] = ("Grove_Events:", "    def_things ; here", "\tthing_event 1, 1")
    found: list[str] = add_thing(NEW_THING, *lines)
    need_lines(found, *lines, "    thing_event 9, 9")


# ------------------------------------------------------------ how it is written

@expected_failure("a shorthand is written for values it fits")
def test_a_shorthand_is_preferred_for_values_it_fits() -> None:
    values: dict[FieldName, SourceText] = named(x="5", kind="POST", flag="-1")
    found: list[str] = add_thing(values, *LIST_START)
    need_lines(found, *LIST_START, "\tpost_event 5, -1")


@expected_failure("values no shorthand fits are written in the long form")
def test_values_no_shorthand_fits_are_written_in_the_long_form() -> None:
    values: dict[FieldName, SourceText] = named(x="5", kind="BOARD", flag="-1")
    found: list[str] = add_thing(values, *LIST_START)
    need_lines(found, *LIST_START, "\tsign_event 5, BOARD, -1")


@expected_failure("a missing required value is refused as the macro line refuses it")
def test_a_missing_required_value_raises_the_macro_line_error() -> None:
    values: dict[FieldName, SourceText] = named(y="5")
    error: BaseException | None = raised_by(lambda: add_thing(values, *LIST_START))
    need(isinstance(error, MacroLineError), f"raised {error!r}, not MacroLineError")


# --------------------------------------------------------------- ordered rows

LINK_HEAD: str = "\tmap_head Grove, 1"


def add_link(direction: str, *rows: str) -> list[str]:
    """The lines once a link to `NEW` in `direction` is added under `rows`, then a blank line."""
    values: dict[FieldName, SourceText] = named(direction=direction, target="NEW")
    return add_row(LINKS, LINKS_PATH, values, LINK_HEAD, *rows, "")


@expected_failure("a new north goes before south, right after the head")
def test_a_new_direction_that_ranks_first_goes_after_the_head() -> None:
    found: list[str] = add_link("north", "\tlink south, BBB")
    need_lines(found, LINK_HEAD, "\tlink north, NEW", "\tlink south, BBB", "")


@expected_failure("a new east goes last")
def test_a_new_direction_that_ranks_last_goes_after_the_last_row() -> None:
    found: list[str] = add_link("east", "\tlink north, AAA", "\tlink south, BBB")
    need_lines(found, LINK_HEAD, "\tlink north, AAA", "\tlink south, BBB", "\tlink east, NEW", "")


@expected_failure("a new south goes between north and west")
def test_a_new_direction_goes_between_its_neighbours_in_the_order() -> None:
    found: list[str] = add_link("south", "\tlink north, AAA", "\tlink west, CCC")
    need_lines(found, LINK_HEAD, "\tlink north, AAA", "\tlink south, NEW", "\tlink west, CCC", "")


@expected_failure("a new row follows the rows that hold the same direction")
def test_a_new_row_follows_a_row_of_the_same_direction() -> None:
    found: list[str] = add_link("north", "\tlink north, AAA", "\tlink south, BBB")
    need_lines(found, LINK_HEAD, "\tlink north, AAA", "\tlink north, NEW", "\tlink south, BBB", "")


@expected_failure("a new row follows the last row ranking no later, though an earlier one ranks later")
def test_a_new_row_follows_the_last_row_that_ranks_no_later_in_a_list_out_of_order() -> None:
    found: list[str] = add_link("north", "\tlink south, BBB", "\tlink north, AAA")
    need_lines(found, LINK_HEAD, "\tlink south, BBB", "\tlink north, AAA", "\tlink north, NEW", "")


@expected_failure("an empty ordered list takes its first row after the head")
def test_an_empty_ordered_list_takes_its_row_after_the_head() -> None:
    found: list[str] = add_link("west")
    need_lines(found, LINK_HEAD, "\tlink west, NEW", "")


@expected_failure("a direction given with spaces is ordered and written without them")
def test_a_new_direction_given_with_spaces_is_ordered_without_them() -> None:
    found: list[str] = add_link(" south ", "\tlink north, AAA", "\tlink west, CCC")
    need_lines(found, LINK_HEAD, "\tlink north, AAA", "\tlink south, NEW", "\tlink west, CCC", "")


@expected_failure("a new direction outside the order is refused")
def test_a_new_direction_outside_the_order_is_refused() -> None:
    values: dict[FieldName, SourceText] = named(direction="up", target="NEW")
    need_addition_refused(LINKS, values, LINK_HEAD, "\tlink north, AAA")


@expected_failure("a row is not added beside one whose direction is outside the order")
def test_a_row_is_not_added_beside_a_row_outside_the_order() -> None:
    values: dict[FieldName, SourceText] = named(direction="east", target="NEW")
    need_addition_refused(LINKS, values, LINK_HEAD, "\tlink up, AAA", "\tlink south, BBB")


@expected_failure("a row is not added to an ordered list that holds a row which cannot be read")
def test_a_row_is_not_added_to_an_ordered_list_with_a_problem_row() -> None:
    values: dict[FieldName, SourceText] = named(direction="east", target="NEW")
    need_addition_refused(LINKS, values, LINK_HEAD, "\tlink north", "\tlink south, BBB")


# ------------------------------------------------- arguments the head derives

MEADOW_LINKS: tuple[str, ...] = ("\tmap_head Meadow, NORTH", "\tlink north, MMM", "")


def add_link_to(table: Table, direction: str, *lines: str) -> list[str]:
    values: dict[FieldName, SourceText] = named(direction=direction, target="NEW")
    return add_row(table, LINKS_PATH, values, *lines)


@expected_failure("the head gains the new direction in the place the row takes")
def test_the_derived_head_argument_gains_the_new_direction_in_order() -> None:
    table: Table = build_flagged_links(_DIRECTION_ORDER)
    found: list[str] = add_link_to(table, "south", *MEADOW_LINKS,
                                   "\tmap_head Grove,  NORTH | WEST ; two", "\tlink north, AAA",
                                   "\tlink west, CCC")
    need_lines(found, *MEADOW_LINKS, "\tmap_head Grove,  NORTH | SOUTH | WEST ; two",
               "\tlink north, AAA", "\tlink south, NEW", "\tlink west, CCC")


@expected_failure("the first row of a list is written together with the head it changes")
def test_the_first_row_of_a_list_rewrites_the_head_it_follows() -> None:
    table: Table = build_flagged_links(_DIRECTION_ORDER)
    found: list[str] = add_link_to(table, "north", "\tmap_head Grove, 0 ; none")
    need_lines(found, "\tmap_head Grove, NORTH ; none", "\tlink north, NEW")


@expected_failure("the head is computed from the new direction without the spaces around it")
def test_the_head_holds_a_new_direction_without_the_spaces_around_it() -> None:
    table: Table = build_flagged_links()
    found: list[str] = add_link_to(table, " south ", "\tmap_head Grove, NORTH", "\tlink north, AAA")
    need_lines(found, "\tmap_head Grove, NORTH | SOUTH", "\tlink north, AAA", "\tlink south, NEW")


@expected_failure("a new row that moves no derived value leaves a wrong head as it is")
def test_a_wrong_head_is_left_by_a_row_that_moves_no_derived_value() -> None:
    table: Table = build_links_with_head_value(name_last_target, _DIRECTION_ORDER)
    found: list[str] = add_link_to(table, "north", "\tmap_head Grove, WRONG", "\tlink south, BBB")
    need_lines(found, "\tmap_head Grove, WRONG", "\tlink north, NEW", "\tlink south, BBB")


@expected_failure("a row that moves a derived value is refused beside a row which cannot be read")
def test_a_row_that_moves_a_derived_value_is_refused_beside_a_problem_row() -> None:
    table: Table = build_flagged_links()
    values: dict[FieldName, SourceText] = named(direction="east", target="NEW")
    need_addition_refused(table, values, "\tmap_head Grove, NORTH", "\tlink north, AAA",
                          "\tlink south")


@expected_failure("a row that moves no derived value is added beside a row which cannot be read")
def test_a_row_that_moves_no_derived_value_is_added_beside_a_problem_row() -> None:
    table: Table = build_links_with_head_value(name_first_target)
    lines: tuple[str, ...] = ("\tmap_head Grove, WRONG", "\tlink north, AAA", "\tlink south")
    found: list[str] = add_link_to(table, "east", *lines)
    need_lines(found, *lines, "\tlink east, NEW")


# ----------------------------------------------------------- mappings at fault

def build_faulty_things(faulty: type[Table]) -> Table:
    """`THINGS` as an instance of the subclass `faulty`."""
    return faulty(file=THINGS.file, head=THINGS.head, rows=THINGS.rows,
                  after_label=THINGS.after_label, ends=THINGS.ends, allow=THINGS.allow,
                  unreadable_rows=THINGS.unreadable_rows)


def build_line_after_first(files: ParsedTree, path: AsmPath, text: str) -> FilePatch:
    first: Line = files.read_file(path).lines[0]
    new_line: RawLine = RawLine(text)
    insertion: InsertLinesAfter = InsertLinesAfter(first.id, (new_line,))
    return FilePatch(path, insertion)


class PatchesUnchangedValues(Table):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        comment: FilePatch = build_line_after_first(files, entry.path, "; touched")
        return [comment]


class RemovesNothing(Table):
    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        return []


class AddsNothing(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        return []


class AddsAnotherValue(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        other: FieldValues = {**values, FieldName("x"): SourceText("77")}
        return super().patch_to_add(files, map, other)


class AddsTwoLinesAndRemovesBoth(Table):
    """Only the count of added lines tells it apart: its removal restores the text."""

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        last_row: MappedFields = self.read_entries(files, map)[-1]
        variants: MacroVariants = MacroVariants(*self.rows)
        text: str = variants.render_line(values)
        row: RawLine = RawLine(f"\t{text}")
        insertion: InsertLinesAfter = InsertLinesAfter(last_row.line, (row, row))
        return [FilePatch(last_row.path, insertion)]

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        entries: list[MappedFields] = self.read_entries(files, entry.map)
        alike: list[MappedFields] = [e for e in entries if e.values == entry.values]
        removals: list[RemoveLine] = [RemoveLine(e.line) for e in alike[1:]]
        return [FilePatch(entry.path, removal) for removal in removals]


class AddsToAnotherFileToo(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        side: FilePatch = build_line_after_first(files, SIDE_PATH, "; left behind")
        return [side, *super().patch_to_add(files, map, values)]


class RemovesAndWritesAnotherFile(Table):
    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        side: FilePatch = build_line_after_first(files, SIDE_PATH, "; left behind")
        return [*super().patch_to_remove(files, entry), side]


class RefusesChange(Table):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise MappingRefused("no change")


class RefusesAddWithMacroLineError(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise MacroLineError("no such line")


class AddsPatchThatDoesNotFit(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        path: AsmPath = AsmPath(self.file.format(label=map))
        first: Line = files.read_file(path).lines[0]
        too_wide: ReplaceColumns = ReplaceColumns(first.id, 0, len(first.code) + 1, "x")
        return [FilePatch(path, too_wide)]


class RefusesRemove(Table):
    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise MappingRefused("no removal")


class BrokenMapping(RuntimeError):
    """An error that is not a refusal of the change."""


class BreaksOnRemove(Table):
    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise BrokenMapping("broken")


FIRST_THING_X: str = "1"                      # tells the first row of `TWO_THINGS` from the second


class RefusesFirstAddAndRemovesNothing(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        if values[FieldName("x")] == FIRST_THING_X:
            raise MappingRefused("not this one")
        return super().patch_to_add(files, map, values)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        return []


# ------------------------------------------------------- the round-trip check

TWO_THINGS: FileLines = {
    LIST_PATH: (*LIST_START, f"\tthing_event {FIRST_THING_X},  8 ; far", "\tpost_event 2", "", "\tdef_others"),
    SIDE_PATH: ("; side",),
}
TWO_THINGS_COUNT: int = 2
TWO_MAPS: FileLines = {
    LIST_PATH: (*LIST_START, "\tthing_event 1, 1"),
    OTHER_LIST_PATH: (*OTHER_LIST_START, "\tthing_event 2, 2"),
}


class Checked(NamedTuple):
    failures: list[str]
    moved: list[AsmPath]                      # files no longer held as the version from before


def check_tree(mapping: EntityFieldMapping, files: FileLines, maps: list[MapLabel]) -> Checked:
    with load_files(files) as tree:
        held: dict[AsmPath, AsmFile] = {path: tree.read_file(path) for path in files}
        failures: list[str] = check_round_trip(mapping, tree, maps)
        moved: list[AsmPath] = [path for path in files if tree.read_file(path) is not held[path]]
    return Checked(failures, moved)


def need_failures(mapping: EntityFieldMapping, files: FileLines, maps: list[MapLabel],
                  count: int) -> None:
    """The check reports `count` failures and holds every file as it did before."""
    result: Checked = check_tree(mapping, files, maps)
    need(len(result.failures) == count and all(result.failures),
         f"{len(result.failures)} failures, {count} expected: {result.failures}")
    need(not result.moved, f"not put back: {result.moved}")


def need_every_entry_reported(faulty: type[Table]) -> None:
    mapping: Table = build_faulty_things(faulty)
    need_failures(mapping, TWO_THINGS, [MAP], TWO_THINGS_COUNT)


@expected_failure("a mapping that loses nothing has no failure, and its files are held as before")
def test_a_sound_mapping_has_no_failure_and_leaves_the_files_held() -> None:
    need_failures(THINGS, TWO_THINGS, [MAP], 0)


@expected_failure("the head computed from the rows survives the round trip")
def test_a_sound_mapping_with_a_derived_head_has_no_failure() -> None:
    table: Table = build_flagged_links(_DIRECTION_ORDER)
    files: FileLines = {LINKS_PATH: ("\tmap_head Grove, NORTH | WEST", "\tlink north, AAA",
                                     "\tlink west, CCC")}
    need_failures(table, files, [MAP], 0)


@expected_failure("a row that cannot be read is left out of the check")
def test_a_row_that_cannot_be_read_is_not_checked() -> None:
    lines: tuple[str, ...] = (*LIST_START, "\tthing_event 1, 1", "\todd_event 1", "\tthing_event 2")
    need_failures(THINGS, {LIST_PATH: lines}, [MAP], 0)


@expected_failure("a patch for the values an entry already has is a failure")
def test_patching_unchanged_values_is_reported() -> None:
    need_every_entry_reported(PatchesUnchangedValues)


@expected_failure("a removal that leaves the added row is a failure, and the tree is put back")
def test_a_removal_that_removes_nothing_is_reported() -> None:
    need_every_entry_reported(RemovesNothing)


@expected_failure("an addition that adds no line is a failure")
def test_an_addition_that_adds_no_line_is_reported() -> None:
    need_every_entry_reported(AddsNothing)


@expected_failure("an added row that reads back with other values is a failure")
def test_an_added_row_with_other_values_is_reported() -> None:
    need_every_entry_reported(AddsAnotherValue)


@expected_failure("an addition of two lines is a failure, even when both are taken back")
def test_an_addition_of_two_lines_is_reported() -> None:
    need_every_entry_reported(AddsTwoLinesAndRemovesBoth)


@expected_failure("a file the addition changed and the removal did not restore is a failure")
def test_another_file_left_changed_by_the_addition_is_reported() -> None:
    need_every_entry_reported(AddsToAnotherFileToo)


@expected_failure("a file only the removal changed is checked too, and put back")
def test_another_file_changed_by_the_removal_is_reported() -> None:
    need_every_entry_reported(RemovesAndWritesAnotherFile)


@expected_failure("a refused change is a failure sentence")
def test_a_refused_change_is_reported() -> None:
    need_every_entry_reported(RefusesChange)


@expected_failure("a value the row cannot be written with is a failure sentence")
def test_a_macro_line_error_from_an_addition_is_reported() -> None:
    need_every_entry_reported(RefusesAddWithMacroLineError)


@expected_failure("a patch that cannot be applied is a failure sentence")
def test_a_patch_that_cannot_be_applied_is_reported() -> None:
    need_every_entry_reported(AddsPatchThatDoesNotFit)


@expected_failure("a refused removal is a failure sentence, and the added row is taken back")
def test_a_refused_removal_is_reported_and_the_tree_is_put_back() -> None:
    need_every_entry_reported(RefusesRemove)


@expected_failure("the check goes on to the next entry after a refusal")
def test_the_entry_after_a_refused_one_is_still_checked() -> None:
    mapping: Table = build_faulty_things(RefusesFirstAddAndRemovesNothing)
    need_failures(mapping, TWO_THINGS, [MAP], TWO_THINGS_COUNT)


@expected_failure("every map given is checked")
def test_every_map_given_is_checked() -> None:
    mapping: Table = build_faulty_things(RemovesNothing)
    need_failures(mapping, TWO_MAPS, [MAP, OTHER_MAP], len(TWO_MAPS))


@expected_failure("an error that is no refusal comes out, and the tree is put back all the same")
def test_an_error_that_is_no_refusal_leaves_the_tree_as_it_was() -> None:
    mapping: Table = build_faulty_things(BreaksOnRemove)
    with load_files(TWO_THINGS) as tree:
        held: AsmFile = tree.read_file(LIST_PATH)
        error: BaseException | None = raised_by(lambda: check_round_trip(mapping, tree, [MAP]))
        after: AsmFile = tree.read_file(LIST_PATH)
    need(isinstance(error, BrokenMapping), f"raised {error!r}, not BrokenMapping")
    need(after is held, f"the file is left as {after.render_text()!r}")


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?:\.?\w+::?\s+)?(?P<word>\w+)\s*(?P<rest>.*)")
_VANILLA_ROW_WORDS: dict[EventList, str] = {
    "warp": "warp_event", "coord": "coord_event", "bg": "bg_event", "object": "object_event",
}
_POLISHED_SHORTHANDS: tuple[str, ...] = (
    "itemball_event", "keyitemball_event", "tmhmball_event", "cuttree_event",
    "strengthboulder_event", "smashrock_event", "pc_nurse_event", "mart_clerk_event")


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


@expected_failure("every connection of pokecrystal survives the round trip")
def test_every_connection_of_pokecrystal_survives_the_round_trip() -> None:
    need_connections_round_trip("pokecrystal", VANILLA_CONNECTIONS, "map_attributes",
                                VANILLA_CONNECTION_COUNT)


@expected_failure("every connection of polishedcrystal survives the round trip")
def test_every_connection_of_polishedcrystal_survives_the_round_trip() -> None:
    need_connections_round_trip("polishedcrystal", POLISHED_CONNECTIONS, "map_attributes",
                                POLISHED_CONNECTION_COUNT)


@expected_failure("every connection of Prism, with its head's flags, survives the round trip")
def test_every_connection_of_prism_survives_the_round_trip() -> None:
    table: Table = build_prism_connections_with_flags()
    need_connections_round_trip("pokeprism", table, "map_header_2", PRISM_CONNECTION_COUNT)


@expected_failure("every event row of pokecrystal survives the round trip")
def test_every_event_row_of_pokecrystal_survives_the_round_trip() -> None:
    words: dict[EventList, tuple[str, ...]] = {
        name: (word,) for name, word in _VANILLA_ROW_WORDS.items()}
    counts: dict[EventList, int] = {"warp": 1312, "coord": 114, "bg": 792, "object": 1466}
    need_event_lists_round_trip("pokecrystal", VANILLA_EVENT_LISTS, words, counts)


@expected_failure("every readable event row of polishedcrystal survives the round trip")
def test_every_readable_event_row_of_polishedcrystal_survives_the_round_trip() -> None:
    words: dict[EventList, tuple[str, ...]] = {
        name: (word,) for name, word in _VANILLA_ROW_WORDS.items()}
    words["object"] = ("object_event", *_POLISHED_SHORTHANDS)
    counts: dict[EventList, int] = {"warp": 2074, "coord": 279, "bg": 1378, "object": 2697}
    need_event_lists_round_trip("polishedcrystal", POLISHED_EVENT_LISTS, words, counts)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order, marked or not."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main(argv: list[str]) -> int:
    run_markers_ignored: bool = "--runxfail" in argv
    unexpected: int = 0
    for name, fn in collect_tests():
        reason: str | None = _EXPECTED_FAILURES.get(name)
        marked: bool = reason is not None and not run_markers_ignored
        try:
            fn()
        except (AssertionError, NotImplementedError) as exc:
            detail: str = str(exc) or type(exc).__name__
            if marked:
                print(f"  ok   {name} (expected failure: {reason})")
            else:
                print(f"  FAIL {name}: {type(exc).__name__}: {detail}")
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
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
