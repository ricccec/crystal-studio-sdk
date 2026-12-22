#!/usr/bin/env python3
"""A `Table` changing and removing a row, and the patches applied to the tree it was read from.

The hermetic half writes small asm files into a temporary directory and pins which columns
and lines an edit touches, which edits are refused, when a head argument computed from the
rows is written, and what `apply_file_patches` replaces.

The real half asks every readable row of the pinned trees for no change, changes every
connection and changes it back, and removes every connection of Prism, comparing with the raw
lines of the tree, split by a regular expression that shares no code with `Table`. Patches are
applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on
its own assertion, or on the `NotImplementedError` of the call it reaches, and a marked
test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_writing.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_writing.py --runxfail   # markers ignored
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.apply import apply_patches  # noqa: E402
from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line, LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.line_patch import MacroLineError  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import (  # noqa: E402
    InsertLinesAfter,
    PatchError,
    RemoveLine,
    ReplaceColumns,
)
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.mapping import FilePatch, MappedFields, MappingRefused  # noqa: E402
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree  # noqa: E402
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
CRYSTAL_OFFSET_FIELD: FieldName = FieldName("offset")
PRISM_OFFSET_FIELD: FieldName = FieldName("a")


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
LIST_PATH: AsmPath = AsmPath("maps/Grove.asm")
LINKS_PATH: AsmPath = AsmPath("data/links.asm")

THING_ROW: MacroLine = MacroLine("thing_event {x}, {y}")
_POST_FIXED: dict[FieldName, SourceText] = named(kind="POST")
_POST_DEFAULTS: dict[FieldName, SourceText] = named(flag="-1")
POST_ROW: MacroLine = MacroLine("post_event {x}, {flag?}", fixed=_POST_FIXED, defaults=_POST_DEFAULTS)
SIGN_ROW: MacroLine = MacroLine("sign_event {x}, {kind}, {flag}")
_THINGS_HEAD: MacroLine = MacroLine("def_things")
THINGS: Table = Table(file="maps/{label}.asm", head=_THINGS_HEAD, rows=(THING_ROW, POST_ROW, SIGN_ROW),
                      after_label="{label}_Events", ends=("def_others",),
                      unreadable_rows=("odd_event",))

LIST_START: tuple[str, ...] = ("Grove_Events:", "\tdef_things")

_DIRECTION: FieldName = FieldName("direction")
_TARGET: FieldName = FieldName("target")
_DIRECTIONS: tuple[SourceText, ...] = tuple(SourceText(t) for t in ("north", "south", "west", "east"))
_DIRECTION_ORDER: RowOrder = RowOrder(_DIRECTION, _DIRECTIONS)

LINK_ROW: MacroLine = MacroLine("link {direction}, {target}")
_PLAIN_HEAD: MacroLine = MacroLine("map_head {label}, {border}")
LINKS: Table = Table(file="data/links.asm", head=_PLAIN_HEAD, rows=(LINK_ROW,), order=_DIRECTION_ORDER)

_FLAGGED_HEAD: MacroLine = MacroLine("map_head {label}, {dirs}")
_TWO_ARGUMENT_HEAD: MacroLine = MacroLine("map_head {label}, {dirs}, {last}")


def build_flagged_links(order: RowOrder | None = None) -> Table:
    """A list whose head holds the directions of its rows."""
    flags: HeadValue = join_direction_flags(" | ", upper=True, empty="0")
    derived: dict[FieldName, HeadValue] = {FieldName("dirs"): flags}
    return Table(file="data/links.asm", head=_FLAGGED_HEAD, rows=(LINK_ROW,), order=order,
                 derived_head_args=derived)


def name_last_target(rows: Sequence[FieldValues]) -> SourceText:
    return rows[-1][_TARGET] if rows else SourceText("NONE")


def build_two_argument_links() -> Table:
    """A list whose head holds the directions of its rows and the target of its last one."""
    flags: HeadValue = join_direction_flags(" | ", upper=True, empty="0")
    derived: dict[FieldName, HeadValue] = {FieldName("dirs"): flags, FieldName("last"): name_last_target}
    return Table(file="data/links.asm", head=_TWO_ARGUMENT_HEAD, rows=(LINK_ROW,),
                 derived_head_args=derived)


# ------------------------------------------------------------------- helpers

@contextmanager
def load_files(files: dict[AsmPath, tuple[str, ...]]) -> Generator[LoadedTree]:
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


def change_row(table: Table, path: AsmPath, position: int, changed: FieldValues,
               *lines: str) -> list[str]:
    """The lines of the file once the entry at `position` has been changed."""
    with load_files({path: lines}) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[position]
        patches: list[FilePatch] = table.patch_to_change(tree, entry, changed)
        apply_file_patches(tree, patches)
        return read_lines(tree, path)


def remove_row(table: Table, path: AsmPath, position: int, *lines: str) -> list[str]:
    """The lines of the file once the entry at `position` has been removed."""
    with load_files({path: lines}) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[position]
        patches: list[FilePatch] = table.patch_to_remove(tree, entry)
        apply_file_patches(tree, patches)
        return read_lines(tree, path)


def need_refusal(call: Callable[[], object], *parts: str) -> None:
    """`call` raises `MappingRefused`, and its message holds every one of `parts`."""
    error: BaseException | None = raised_by(call)
    need(isinstance(error, MappingRefused), f"raised {error!r}, not MappingRefused")
    missing: list[str] = [part for part in parts if part not in str(error)]
    need(not missing, f"the message {str(error)!r} does not name {missing}")


def need_change_refused(table: Table, path: AsmPath, position: int, changed: FieldValues,
                        *lines: str) -> None:
    need_refusal(lambda: change_row(table, path, position, changed, *lines))


def need_removal_refused(table: Table, path: AsmPath, position: int, *lines: str) -> None:
    need_refusal(lambda: remove_row(table, path, position, *lines))


def take_line_away(tree: LoadedTree, entry: MappedFields) -> None:
    """Replace the file of `entry` with a version that no longer has its line."""
    asm_file: AsmFile = tree.read_file(entry.path)
    removal: RemoveLine = RemoveLine(entry.line)
    without: AsmFile = apply_patches(asm_file, [removal])
    tree.replace_file(without)


# ------------------------------------------------------------------- changes

@expected_failure("a changed argument replaces exactly its columns, spacing and comment kept")
def test_a_changed_argument_replaces_exactly_its_columns() -> None:
    lines: tuple[str, ...] = (*LIST_START, "\tthing_event  9,  8 ; far", "\tthing_event 1, 2")
    changed: dict[FieldName, SourceText] = named(y="12")
    with load_files({LIST_PATH: lines}) as tree:
        entry: MappedFields = THINGS.read_entries(tree, MAP)[0]
        patches: list[FilePatch] = THINGS.patch_to_change(tree, entry, changed)
        y_field: FieldName = FieldName("y")
        y_span: Span = entry.spans[y_field]
        only_columns: ReplaceColumns = ReplaceColumns(entry.line, y_span.start, y_span.end, "12")
        only_patch: FilePatch = FilePatch(LIST_PATH, only_columns)
        need(patches == [only_patch], f"patched {patches}")
        apply_file_patches(tree, patches)
        found: list[str] = read_lines(tree, LIST_PATH)
    need_lines(found, *LIST_START, "\tthing_event  9,  12 ; far", "\tthing_event 1, 2")


@expected_failure("the values an entry already has patch nothing")
def test_the_same_values_give_no_patch() -> None:
    lines: tuple[str, ...] = (*LIST_START, "\tthing_event  9,  8 ; far", "\tpost_event 5",
                              "\tsign_event 1, BOARD, -1")
    with load_files({LIST_PATH: lines}) as tree:
        written: list[list[FilePatch]] = [THINGS.patch_to_change(tree, entry, entry.values)
                                          for entry in THINGS.read_entries(tree, MAP)]
    need(written == [[], [], []], f"patched {written}")


@expected_failure("a shorthand row keeps its macro when the changed values fit it")
def test_a_shorthand_keeps_its_macro_when_the_change_fits() -> None:
    changed: dict[FieldName, SourceText] = named(x="6")
    found: list[str] = change_row(THINGS, LIST_PATH, 0, changed, *LIST_START, "\tpost_event 5 ; here")
    need_lines(found, *LIST_START, "\tpost_event 6 ; here")


@expected_failure("a shorthand row becomes the long form when the changed values do not fit it")
def test_a_shorthand_becomes_the_long_form_when_the_change_does_not_fit() -> None:
    changed: dict[FieldName, SourceText] = named(kind="BOARD")
    found: list[str] = change_row(THINGS, LIST_PATH, 0, changed, *LIST_START, "\tpost_event 5 ; here")
    need_lines(found, *LIST_START, "\tsign_event 5, BOARD, -1 ; here")


@expected_failure("a value that is not one argument is refused as the macro line refuses it")
def test_a_value_the_row_cannot_be_written_with_raises_the_macro_line_error() -> None:
    changed: dict[FieldName, SourceText] = named(x="1, 2")
    lines: tuple[str, ...] = (*LIST_START, "\tthing_event 9, 8")
    error: BaseException | None = raised_by(
        lambda: change_row(THINGS, LIST_PATH, 0, changed, *lines))
    need(isinstance(error, MacroLineError), f"raised {error!r}, not MacroLineError")


@expected_failure("changing a row behind a local label keeps the label")
def test_changing_a_row_behind_a_local_label_keeps_the_label() -> None:
    changed: dict[FieldName, SourceText] = named(x="7")
    found: list[str] = change_row(THINGS, LIST_PATH, 0, changed, *LIST_START, ".x: thing_event 3, 4")
    need_lines(found, *LIST_START, ".x: thing_event 7, 4")


# ------------------------------------------------------------------ removals

@expected_failure("a removal deletes the row's line and nothing else")
def test_a_removal_deletes_one_line() -> None:
    kept_before: tuple[str, ...] = (*LIST_START, "; near", "\tthing_event 1, 1")
    kept_after: tuple[str, ...] = ("", "\tthing_event 3, 3", "\tdef_others", "\tthing_event 2, 2")
    found: list[str] = remove_row(THINGS, LIST_PATH, 1, *kept_before, "\tthing_event 2, 2 ; gone",
                                  *kept_after)
    need_lines(found, *kept_before, *kept_after)


@expected_failure("a row behind a label is not removed, since the label would go with it")
def test_removing_a_row_behind_a_local_label_is_refused() -> None:
    need_removal_refused(THINGS, LIST_PATH, 0, *LIST_START, ".x: thing_event 3, 4")


# ---------------------------------------------- entries that cannot be edited

@expected_failure("an unreadable row is not changed")
def test_changing_a_problem_entry_is_refused() -> None:
    lines: tuple[str, ...] = (*LIST_START, "\tthing_event 2")
    changed: dict[FieldName, SourceText] = named(x="5")
    need_refusal(lambda: change_row(THINGS, LIST_PATH, 0, changed, *lines), str(LIST_PATH))


@expected_failure("an unreadable row is not removed")
def test_removing_a_problem_entry_is_refused() -> None:
    lines: tuple[str, ...] = (*LIST_START, "\todd_event 1")
    need_refusal(lambda: remove_row(THINGS, LIST_PATH, 0, *lines), str(LIST_PATH))


@expected_failure("changing an entry whose line is gone is refused")
def test_changing_an_entry_whose_line_is_gone_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(x="5")
    with load_files({LIST_PATH: (*LIST_START, "\tthing_event 1, 1")}) as tree:
        entry: MappedFields = THINGS.read_entries(tree, MAP)[0]
        take_line_away(tree, entry)
        need_refusal(lambda: THINGS.patch_to_change(tree, entry, changed), str(LIST_PATH))


@expected_failure("removing an entry whose line is gone is refused")
def test_removing_an_entry_whose_line_is_gone_is_refused() -> None:
    with load_files({LIST_PATH: (*LIST_START, "\tthing_event 1, 1")}) as tree:
        entry: MappedFields = THINGS.read_entries(tree, MAP)[0]
        take_line_away(tree, entry)
        need_refusal(lambda: THINGS.patch_to_remove(tree, entry), str(LIST_PATH))


# ------------------------------------------------------------- the row order

ORDERED_LINKS: tuple[str, ...] = ("\tmap_head Grove, 1", "\tlink north, AAA", "\tlink south, BBB")
UNORDERED_LINKS: tuple[str, ...] = ("\tmap_head Grove, 1", "\tlink south, AAA", "\tlink north, BBB",
                                    "\tlink west, CCC")


@expected_failure("a change that keeps the rows in order rewrites the row where it stands")
def test_a_change_that_keeps_the_order_rewrites_the_row_in_place() -> None:
    changed: dict[FieldName, SourceText] = named(direction="east")
    found: list[str] = change_row(LINKS, LINKS_PATH, 1, changed, *ORDERED_LINKS)
    need_lines(found, "\tmap_head Grove, 1", "\tlink north, AAA", "\tlink east, BBB")


@expected_failure("a new direction is ordered and written without the spaces around it")
def test_a_direction_given_with_spaces_is_ordered_and_written_without_them() -> None:
    changed: dict[FieldName, SourceText] = named(direction=" east ")
    found: list[str] = change_row(LINKS, LINKS_PATH, 1, changed, *ORDERED_LINKS)
    need_lines(found, "\tmap_head Grove, 1", "\tlink north, AAA", "\tlink east, BBB")


@expected_failure("two rows may hold the same direction")
def test_a_change_to_a_direction_another_row_holds_is_allowed() -> None:
    changed: dict[FieldName, SourceText] = named(direction="north")
    found: list[str] = change_row(LINKS, LINKS_PATH, 1, changed, *ORDERED_LINKS)
    need_lines(found, "\tmap_head Grove, 1", "\tlink north, AAA", "\tlink north, BBB")


@expected_failure("a change that would put the rows out of order is refused")
def test_a_change_that_reorders_the_rows_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(direction="east")
    need_change_refused(LINKS, LINKS_PATH, 0, changed, *ORDERED_LINKS)


@expected_failure("a direction outside the order is refused")
def test_a_direction_outside_the_order_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(direction="up")
    need_change_refused(LINKS, LINKS_PATH, 1, changed, *ORDERED_LINKS)


@expected_failure("a new direction is refused beside a row whose direction is outside the order")
def test_a_direction_change_beside_a_row_outside_the_order_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(direction="east")
    need_change_refused(LINKS, LINKS_PATH, 1, changed, "\tmap_head Grove, 1", "\tlink up, AAA",
                        "\tlink south, BBB")


@expected_failure("a new direction is refused in a list out of order above the changed row")
def test_a_direction_change_in_a_list_out_of_order_elsewhere_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(direction="east")
    need_change_refused(LINKS, LINKS_PATH, 2, changed, *UNORDERED_LINKS)


@expected_failure("a new direction is refused beside a row that cannot be read")
def test_a_direction_change_beside_a_problem_row_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(direction="east")
    need_change_refused(LINKS, LINKS_PATH, 1, changed, "\tmap_head Grove, 1", "\tlink north",
                        "\tlink south, BBB")


@expected_failure("another argument changes in a list already out of order")
def test_another_argument_changes_in_a_list_out_of_order() -> None:
    changed: dict[FieldName, SourceText] = named(direction=" north ", target="DDD")
    found: list[str] = change_row(LINKS, LINKS_PATH, 1, changed, *UNORDERED_LINKS)
    need_lines(found, "\tmap_head Grove, 1", "\tlink south, AAA", "\tlink north, DDD",
               "\tlink west, CCC")


# ------------------------------------------------- arguments the head derives

MEADOW_LINKS: tuple[str, ...] = ("\tmap_head Meadow, NORTH", "\tlink north, MMM", "")


@expected_failure("a changed direction rewrites the flags on the head of the same map")
def test_a_change_rewrites_the_derived_head_argument() -> None:
    table: Table = build_flagged_links(_DIRECTION_ORDER)
    changed: dict[FieldName, SourceText] = named(direction="west")
    found: list[str] = change_row(table, LINKS_PATH, 1, changed, *MEADOW_LINKS,
                                  "\tmap_head Grove,  NORTH | SOUTH ; two", "\tlink north, AAA",
                                  "\tlink south, BBB")
    need_lines(found, *MEADOW_LINKS, "\tmap_head Grove,  NORTH | WEST ; two", "\tlink north, AAA",
               "\tlink west, BBB")


@expected_failure("a removed row leaves the flags on the head of the same map")
def test_a_removal_rewrites_the_derived_head_argument() -> None:
    table: Table = build_flagged_links(_DIRECTION_ORDER)
    found: list[str] = remove_row(table, LINKS_PATH, 0, *MEADOW_LINKS,
                                  "\tmap_head Grove, NORTH | SOUTH ; two", "\tlink north, AAA",
                                  "\tlink south, BBB")
    need_lines(found, *MEADOW_LINKS, "\tmap_head Grove, SOUTH ; two", "\tlink south, BBB")


@expected_failure("removing the last row writes the empty value on the head")
def test_removing_the_last_row_writes_the_empty_value() -> None:
    table: Table = build_flagged_links()
    found: list[str] = remove_row(table, LINKS_PATH, 0, "\tmap_head Grove, NORTH", "\tlink north, AAA")
    need_lines(found, "\tmap_head Grove, 0")


@expected_failure("a head already right is not patched by a change of another argument")
def test_a_head_already_right_is_not_patched() -> None:
    table: Table = build_flagged_links()
    changed: dict[FieldName, SourceText] = named(target="ZZZ")
    with load_files({LINKS_PATH: ("\tmap_head Grove, NORTH", "\tlink north, AAA")}) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[0]
        patches: list[FilePatch] = table.patch_to_change(tree, entry, changed)
    patched: list[LineId] = [patch.patch.line for patch in patches]
    need(patched == [entry.line], f"patched {patches}")


@expected_failure("a wrong head is left as it is by a change that moves no derived value")
def test_a_wrong_head_is_left_by_a_change_of_another_argument() -> None:
    table: Table = build_flagged_links()
    changed: dict[FieldName, SourceText] = named(target="ZZZ")
    found: list[str] = change_row(table, LINKS_PATH, 0, changed, "\tmap_head Grove, EAST",
                                  "\tlink north, AAA")
    need_lines(found, "\tmap_head Grove, EAST", "\tlink north, ZZZ")


@expected_failure("spaces around an unchanged direction do not reach the head")
def test_an_unchanged_direction_given_with_spaces_leaves_a_wrong_head() -> None:
    table: Table = build_flagged_links()
    changed: dict[FieldName, SourceText] = named(direction=" north ", target="ZZZ")
    found: list[str] = change_row(table, LINKS_PATH, 0, changed, "\tmap_head Grove, EAST",
                                  "\tlink north, AAA")
    need_lines(found, "\tmap_head Grove, EAST", "\tlink north, ZZZ")


@expected_failure("of two derived arguments only the one the edit moves is written")
def test_only_the_derived_argument_the_edit_moves_is_written() -> None:
    table: Table = build_two_argument_links()
    changed: dict[FieldName, SourceText] = named(target="ZZZ")
    found: list[str] = change_row(table, LINKS_PATH, 0, changed, "\tmap_head Grove, EAST, AAA",
                                  "\tlink north, AAA")
    need_lines(found, "\tmap_head Grove, EAST, ZZZ", "\tlink north, ZZZ")


@expected_failure("a change that moves no derived value goes through beside a problem row")
def test_a_change_that_moves_no_derived_value_goes_through_beside_a_problem_row() -> None:
    table: Table = build_flagged_links()
    changed: dict[FieldName, SourceText] = named(target="ZZZ")
    found: list[str] = change_row(table, LINKS_PATH, 0, changed, "\tmap_head Grove, NORTH | SOUTH",
                                  "\tlink north, AAA", "\tlink south")
    need_lines(found, "\tmap_head Grove, NORTH | SOUTH", "\tlink north, ZZZ", "\tlink south")


@expected_failure("a removal that moves no derived value goes through beside a problem row")
def test_a_removal_that_moves_no_derived_value_goes_through_beside_a_problem_row() -> None:
    derived: dict[FieldName, HeadValue] = {FieldName("dirs"): name_last_target}
    table: Table = replace(LINKS, head=_FLAGGED_HEAD, order=None, derived_head_args=derived)
    found: list[str] = remove_row(table, LINKS_PATH, 0, "\tmap_head Grove, CCC", "\tlink north, AAA",
                                  "\tlink south", "\tlink west, CCC")
    need_lines(found, "\tmap_head Grove, CCC", "\tlink south", "\tlink west, CCC")


@expected_failure("a change that moves a derived value is refused beside a problem row")
def test_a_change_that_moves_a_derived_value_beside_a_problem_row_is_refused() -> None:
    table: Table = build_flagged_links()
    changed: dict[FieldName, SourceText] = named(direction="east")
    need_change_refused(table, LINKS_PATH, 0, changed, "\tmap_head Grove, NORTH | SOUTH",
                        "\tlink north, AAA", "\tlink south")


@expected_failure("a removal that moves a derived value is refused beside a problem row")
def test_a_removal_that_moves_a_derived_value_beside_a_problem_row_is_refused() -> None:
    table: Table = build_flagged_links()
    need_removal_refused(table, LINKS_PATH, 0, "\tmap_head Grove, NORTH | SOUTH", "\tlink north, AAA",
                         "\tlink south")


# ---------------------------------------------------------- direction flags

def build_link_values(*directions: str) -> list[FieldValues]:
    return [named(direction=direction, target="AAA") for direction in directions]


@expected_failure("the directions are joined in the order of the rows, upper-cased when asked")
def test_direction_flags_are_joined_in_row_order_upper_cased() -> None:
    join: HeadValue = join_direction_flags(" | ", upper=True, empty="0")
    rows: list[FieldValues] = build_link_values("east", "north")
    joined: SourceText = join(rows)
    need(joined == "EAST | NORTH", f"joined {joined!r}")


@expected_failure("the directions are joined as written when no upper case is asked")
def test_direction_flags_are_kept_as_written_without_upper_case() -> None:
    join: HeadValue = join_direction_flags("+", upper=False, empty="none")
    rows: list[FieldValues] = build_link_values("west", "East")
    joined: SourceText = join(rows)
    need(joined == "west+East", f"joined {joined!r}")


@expected_failure("no row gives the empty value")
def test_direction_flags_of_no_row_are_the_empty_value() -> None:
    join: HeadValue = join_direction_flags(" | ", upper=True, empty="none")
    joined: SourceText = join([])
    need(joined == "none", f"joined {joined!r}")


# ------------------------------------------------------ patches over files

OTHER_PATH: AsmPath = AsmPath("maps/Other.asm")
TWO_FILES: dict[AsmPath, tuple[str, ...]] = {LINKS_PATH: ("alpha", "beta"), OTHER_PATH: ("gamma", "delta")}


def build_column_patch(tree: LoadedTree, path: AsmPath, number: int, start: int, end: int,
                       text: str) -> FilePatch:
    """The patch writing `text` over those columns of line `number`, counted from 0."""
    line: Line = tree.read_file(path).lines[number]
    columns: ReplaceColumns = ReplaceColumns(line.id, start, end, text)
    return FilePatch(path, columns)


@expected_failure("patches are applied to each file they name, whatever their order")
def test_patches_over_two_files_are_all_applied() -> None:
    with load_files(TWO_FILES) as tree:
        first_line: Line = tree.read_file(LINKS_PATH).lines[0]
        new_line: RawLine = RawLine("epsilon")
        added: InsertLinesAfter = InsertLinesAfter(first_line.id, (new_line,))
        dropped_line: Line = tree.read_file(OTHER_PATH).lines[1]
        removed: RemoveLine = RemoveLine(dropped_line.id)
        patches: list[FilePatch] = [
            FilePatch(LINKS_PATH, added), FilePatch(OTHER_PATH, removed),
            build_column_patch(tree, LINKS_PATH, 1, 0, 1, "B")]
        apply_file_patches(tree, patches)
        links: list[str] = read_lines(tree, LINKS_PATH)
        other: list[str] = read_lines(tree, OTHER_PATH)
    need_lines(links, "alpha", "epsilon", "Beta")
    need_lines(other, "gamma")


def need_nothing_replaced(tree: LoadedTree, patches: list[FilePatch]) -> None:
    """Applying `patches` raises `PatchError` and leaves both files as the versions held."""
    held: list[AsmFile] = [tree.read_file(path) for path in TWO_FILES]
    error: BaseException | None = raised_by(lambda: apply_file_patches(tree, patches))
    need(isinstance(error, PatchError), f"raised {error!r}, not PatchError")
    after: list[AsmFile] = [tree.read_file(path) for path in TWO_FILES]
    changed: list[str] = [new.render_text() for old, new in zip(held, after) if new is not old]
    need(not changed, f"replaced all the same: {changed}")


@expected_failure("a patch that does not fit the second file leaves the first one as it was")
def test_a_patch_error_in_the_second_file_leaves_the_first_unreplaced() -> None:
    with load_files(TWO_FILES) as tree:
        fitting: FilePatch = build_column_patch(tree, LINKS_PATH, 0, 0, 1, "A")
        too_wide: FilePatch = build_column_patch(tree, OTHER_PATH, 0, 0, 99, "G")
        need_nothing_replaced(tree, [fitting, too_wide])


@expected_failure("two patches of one file that overlap are refused")
def test_overlapping_patches_of_one_file_are_refused() -> None:
    with load_files(TWO_FILES) as tree:
        first: FilePatch = build_column_patch(tree, LINKS_PATH, 0, 0, 3, "ALP")
        between: FilePatch = build_column_patch(tree, OTHER_PATH, 0, 0, 1, "G")
        overlapping: FilePatch = build_column_patch(tree, LINKS_PATH, 0, 1, 4, "LPH")
        need_nothing_replaced(tree, [first, between, overlapping])


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?:\.?\w+::?\s+)?(?P<word>\w+)\s*(?P<rest>.*)")
_VANILLA_ROW_WORDS: dict[EventList, str] = {
    "warp": "warp_event", "coord": "coord_event", "bg": "bg_event", "object": "object_event",
}
_POLISHED_SHORTHANDS: tuple[str, ...] = (
    "itemball_event", "keyitemball_event", "tmhmball_event", "cuttree_event",
    "strengthboulder_event", "smashrock_event", "pc_nurse_event", "mart_clerk_event")


class RawCall(NamedTuple):
    number: int
    word: str
    arguments: list[str]


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def read_raw_calls(source: Path) -> list[RawCall]:
    """Every macro call of `source` outside a macro definition, split at its commas."""
    calls: list[RawCall] = []
    inside_definition: bool = False
    for number, raw in enumerate(source.read_text("utf-8").split("\n"), start=1):
        found: re.Match[str] | None = _CALL.match(raw.split(";", 1)[0])
        if found is None:
            continue
        word: str = found.group("word")
        inside_definition = inside_definition or word == "MACRO"
        if not inside_definition:
            arguments: list[str] = [piece.strip() for piece in found.group("rest").split(",")]
            call: RawCall = RawCall(number, word, arguments)
            calls.append(call)
        inside_definition = inside_definition and word != "ENDM"
    return calls


def list_head_maps(source: Path, head_word: str) -> list[MapLabel]:
    return [MapLabel(call.arguments[0]) for call in read_raw_calls(source) if call.word == head_word]


def count_raw_rows(sources: list[Path], words: tuple[str, ...]) -> int:
    return sum(call.word in words for source in sources for call in read_raw_calls(source))


class Unchanged(NamedTuple):
    checked: int
    written: list[str]


def ask_for_no_change(tree: LoadedTree, table: Table, maps: list[MapLabel]) -> Unchanged:
    """Every readable entry of `maps`, asked to change to the values it has."""
    checked: int = 0
    written: list[str] = []
    for map_label in maps:
        readable: list[MappedFields] = [e for e in table.read_entries(tree, map_label) if not e.problem]
        for entry in readable:
            checked += 1
            patches: list[FilePatch] = table.patch_to_change(tree, entry, entry.values)
            if patches:
                written.append(f"{map_label}: {patches}")
    return Unchanged(checked, written)


def need_nothing_written(folder: str, list_name: str, result: Unchanged, oracle_count: int,
                         pinned_count: int) -> None:
    need(oracle_count > 0, f"{folder} {list_name}: the oracle found no row")
    need(not result.written, f"{folder} {list_name}: {len(result.written)} entries are patched, "
                             f"first {result.written[:SAMPLE_SIZE]}")
    need(result.checked == oracle_count == pinned_count,
         f"{folder} {list_name}: {result.checked} checked, {oracle_count} in the file, "
         f"{pinned_count} expected")


def need_connections_unchanged(folder: str, table: Table, head_word: str, pinned_count: int) -> None:
    root: Path = require_tree_root(folder)
    source: Path = root / table.file
    maps: list[MapLabel] = list_head_maps(source, head_word)
    started: float = time.perf_counter()
    tree: LoadedTree = LoadedTree(root)
    result: Unchanged = ask_for_no_change(tree, table, maps)
    print(f"  {folder}: {result.checked} connections unchanged in {time.perf_counter() - started:.1f}s")
    oracle_count: int = count_raw_rows([source], ("connection",))
    need_nothing_written(folder, "connections", result, oracle_count, pinned_count)


def need_event_lists_unchanged(folder: str, tables: dict[EventList, Table],
                               words: dict[EventList, tuple[str, ...]],
                               pinned_counts: dict[EventList, int]) -> None:
    root: Path = require_tree_root(folder)
    sources: list[Path] = sorted((root / "maps").glob("*.asm"))
    maps: list[MapLabel] = [MapLabel(source.stem) for source in sources]
    tree: LoadedTree = LoadedTree(root)
    for name, table in tables.items():
        started: float = time.perf_counter()
        result: Unchanged = ask_for_no_change(tree, table, maps)
        print(f"  {folder}: {result.checked} {name} rows unchanged in "
              f"{time.perf_counter() - started:.1f}s")
        oracle_count: int = count_raw_rows(sources, words[name])
        need_nothing_written(folder, name, result, oracle_count, pinned_counts[name])


@expected_failure("no connection of pokecrystal is patched by the values it has")
def test_no_connection_of_pokecrystal_is_patched_by_its_own_values() -> None:
    need_connections_unchanged("pokecrystal", VANILLA_CONNECTIONS, "map_attributes", VANILLA_CONNECTION_COUNT)


@expected_failure("no connection of polishedcrystal is patched by the values it has")
def test_no_connection_of_polishedcrystal_is_patched_by_its_own_values() -> None:
    need_connections_unchanged("polishedcrystal", POLISHED_CONNECTIONS, "map_attributes", POLISHED_CONNECTION_COUNT)


@expected_failure("no connection of Prism, nor its head, is patched by the values it has")
def test_no_connection_of_prism_is_patched_by_its_own_values() -> None:
    table: Table = build_prism_connections_with_flags()
    need_connections_unchanged("pokeprism", table, "map_header_2", PRISM_CONNECTION_COUNT)


@expected_failure("no event row of pokecrystal is patched by the values it has")
def test_no_event_row_of_pokecrystal_is_patched_by_its_own_values() -> None:
    words: dict[EventList, tuple[str, ...]] = {
        name: (word,) for name, word in _VANILLA_ROW_WORDS.items()}
    counts: dict[EventList, int] = {"warp": 1312, "coord": 114, "bg": 792, "object": 1466}
    need_event_lists_unchanged("pokecrystal", VANILLA_EVENT_LISTS, words, counts)


@expected_failure("no readable event row of polishedcrystal is patched by the values it has")
def test_no_event_row_of_polishedcrystal_is_patched_by_its_own_values() -> None:
    words: dict[EventList, tuple[str, ...]] = {
        name: (word,) for name, word in _VANILLA_ROW_WORDS.items()}
    words["object"] = ("object_event", *_POLISHED_SHORTHANDS)
    counts: dict[EventList, int] = {"warp": 2074, "coord": 279, "bg": 1378, "object": 2697}
    need_event_lists_unchanged("polishedcrystal", POLISHED_EVENT_LISTS, words, counts)


def apply_offset_change(tree: LoadedTree, table: Table, map_label: MapLabel, position: int,
                        offset_field: FieldName, offset: SourceText) -> None:
    entry: MappedFields = table.read_entries(tree, map_label)[position]
    changed: dict[FieldName, SourceText] = {offset_field: offset}
    patches: list[FilePatch] = table.patch_to_change(tree, entry, changed)
    apply_file_patches(tree, patches)


def change_and_restore_offsets(tree: LoadedTree, table: Table, map_label: MapLabel,
                               offset_field: FieldName) -> list[str]:
    """What went wrong changing each connection of the map and changing it back."""
    path: AsmPath = AsmPath(table.file)
    broken: list[str] = []
    for position, entry in enumerate(table.read_entries(tree, map_label)):
        original: list[str] = read_lines(tree, path)
        number: int = tree.read_file(path).find_line(entry.line).number
        old: SourceText = entry.values[offset_field]
        new: SourceText = SourceText(f"{old} + 1")
        apply_offset_change(tree, table, map_label, position, offset_field, new)
        edited: list[str] = read_lines(tree, path)
        differing: list[int] = [at for at, (a, b) in enumerate(zip(original, edited), start=1) if a != b]
        if differing != [number] or len(edited) != len(original):
            broken.append(f"{map_label}:{number}: the change differs on lines {differing}")
        apply_offset_change(tree, table, map_label, position, offset_field, old)
        if read_lines(tree, path) != original:
            broken.append(f"{map_label}:{number}: changing it back does not give the original text")
    return broken


def need_offsets_changed_and_restored(folder: str, table: Table, head_word: str,
                                      offset_field: FieldName, pinned_count: int) -> None:
    root: Path = require_tree_root(folder)
    source: Path = root / table.file
    tree: LoadedTree = LoadedTree(root)
    started: float = time.perf_counter()
    broken: list[str] = []
    total: int = 0
    for map_label in list_head_maps(source, head_word):
        total += len(table.read_entries(tree, map_label))
        failures: list[str] = change_and_restore_offsets(tree, table, map_label, offset_field)
        broken.extend(failures)
    print(f"  {folder}: {total} connections changed and restored in {time.perf_counter() - started:.1f}s")
    oracle_count: int = count_raw_rows([source], ("connection",))
    need(oracle_count > 0, f"{folder}: the oracle found no connection")
    need(not broken, f"{folder}: {len(broken)} failures, first {broken[:SAMPLE_SIZE]}")
    need(total == oracle_count == pinned_count,
         f"{folder}: {total} changed, {oracle_count} in the file, {pinned_count} expected")


@expected_failure("changing a connection of pokecrystal differs on its line alone, and undoes")
def test_every_connection_of_pokecrystal_changes_on_its_line_alone() -> None:
    need_offsets_changed_and_restored("pokecrystal", VANILLA_CONNECTIONS, "map_attributes",
                                      CRYSTAL_OFFSET_FIELD, VANILLA_CONNECTION_COUNT)


@expected_failure("changing a connection of polishedcrystal differs on its line alone, and undoes")
def test_every_connection_of_polishedcrystal_changes_on_its_line_alone() -> None:
    need_offsets_changed_and_restored("polishedcrystal", POLISHED_CONNECTIONS, "map_attributes",
                                      CRYSTAL_OFFSET_FIELD, POLISHED_CONNECTION_COUNT)


@expected_failure("changing a connection of Prism differs on its line alone, and undoes")
def test_every_connection_of_prism_changes_on_its_line_alone() -> None:
    table: Table = build_prism_connections_with_flags()
    need_offsets_changed_and_restored("pokeprism", table, "map_header_2", PRISM_OFFSET_FIELD,
                                      PRISM_CONNECTION_COUNT)


class RawConnection(NamedTuple):
    head_number: int
    position: int
    number: int
    map: MapLabel
    directions: list[str]


def list_raw_prism_connections(source: Path) -> list[RawConnection]:
    """Each connection line, with its map's head and the directions of every row under that head."""
    found: list[RawConnection] = []
    head: RawCall | None = None
    directions: list[str] = []
    for call in read_raw_calls(source):
        if call.word == "map_header_2":
            head = call
            directions = []
        elif call.word == "connection":
            assert head is not None
            map_label: MapLabel = MapLabel(head.arguments[0])
            row: RawConnection = RawConnection(head.number, len(directions), call.number, map_label,
                                               directions)
            found.append(row)
            directions.append(call.arguments[0])
    return found


def build_text_without(original: list[str], row: RawConnection) -> list[str]:
    """`original` without the line of `row`, its head holding the flags of the other rows."""
    others: list[str] = [d.upper() for at, d in enumerate(row.directions) if at != row.position]
    flags: str = " | ".join(others) or "0"
    expected: list[str] = list(original)
    head: str = expected[row.head_number - 1]
    code, mark, comment = head.partition(";")
    start: str = code.rsplit(",", 1)[0]
    padding: str = code[len(code.rstrip()):]
    expected[row.head_number - 1] = f"{start}, {flags}{padding}{mark}{comment}"
    del expected[row.number - 1]
    return expected


@expected_failure("removing a connection of Prism takes its line and rewrites the flags of its head")
def test_every_connection_of_prism_is_removed_with_its_flag() -> None:
    table: Table = build_prism_connections_with_flags()
    root: Path = require_tree_root("pokeprism")
    source: Path = root / table.file
    path: AsmPath = AsmPath(table.file)
    original: list[str] = source.read_text("utf-8").split("\n")
    rows: list[RawConnection] = list_raw_prism_connections(source)
    started: float = time.perf_counter()
    broken: list[str] = []
    for row in rows:
        tree: LoadedTree = LoadedTree(root)
        entry: MappedFields = table.read_entries(tree, row.map)[row.position]
        patches: list[FilePatch] = table.patch_to_remove(tree, entry)
        apply_file_patches(tree, patches)
        if read_lines(tree, path) != build_text_without(original, row):
            broken.append(f"{row.map}:{row.number}")
    print(f"  pokeprism: {len(rows)} connections removed in {time.perf_counter() - started:.1f}s")
    need(len(rows) == PRISM_CONNECTION_COUNT,
         f"the oracle found {len(rows)} connections, {PRISM_CONNECTION_COUNT} expected")
    need(not broken, f"{len(broken)} removals leave another text, first {broken[:SAMPLE_SIZE]}")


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
