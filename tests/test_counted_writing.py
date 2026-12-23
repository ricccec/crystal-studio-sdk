#!/usr/bin/env python3
"""A `CountedTable` adding, changing and removing a row, and the count line that follows the rows.

The hermetic half writes one small asm file into a temporary directory and pins where a new row
goes and how it is written, which columns a change touches, when the count line is rewritten and
which edits are refused.

The real half takes the four event lists of every map of the pinned Prism tree through
`check_round_trip`, which adds each row again and removes it. The only failures are those of the
lists whose count line disagrees with their rows. Patches are applied to the held versions only:
no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_counted_writing.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_counted_writing.py --runxfail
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
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.line_patch import MacroLineError  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import (  # noqa: E402
    RemoveLine,
    ReplaceColumns,
    TextPatch,
)
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel, Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.counted.counted_table import CountedTable  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("counted_declarations")
PRISM_EVENT_LISTS: dict[EventList, CountedTable] = _declarations.PRISM_EVENT_LISTS

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .counted_declarations import EventList

TestFn = Callable[[], None]
Result = TypeVar("Result")
#: A call that asks a table for the patches of one edit of a list held in a tree.
Edit = Callable[[LoadedTree], list[FilePatch]]

_EXPECTED_FAILURES: dict[str, str] = {}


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


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

MAP: MapLabel = MapLabel("Grove")
MAP_PATH: AsmPath = AsmPath("maps/Grove.asm")
HEADER: str = "Grove_MapEventHeader:: db 0, 0"

WARPS: CountedTable = PRISM_EVENT_LISTS["warp"]
COORDS: CountedTable = PRISM_EVENT_LISTS["coord"]
SIGNS: CountedTable = PRISM_EVENT_LISTS["bg"]
PEOPLE: CountedTable = PRISM_EVENT_LISTS["object"]

WARP: str = "\twarp_def 1, 2, 3, MEADOW"
OTHER_WARP: str = "\twarp_def 6, 6, 1, GLADE"
DUMMY_WARP: str = "\tdummy_warp 4, 5"
TRIGGER: str = "\txy_trigger 0, 6, 7, GroveTrigger"
SIGN: str = "\tsignpost 8, 9, SIGNPOST_READ, GroveSign"
PERSON: str = "\tperson_event SPRITE_A, 1, 2, WANDER, 0, 0, -1, -1, PAL_RED, TEXT, 0, GroveNpc, -1"
BROKEN_WARP: str = "\twarp_def 1, 2"

NEW_WARP_VALUES: dict[FieldName, SourceText] = named(y="9", x="8", warp_to="2", target="CAVE")
NEW_WARP: str = "\twarp_def 9, 8, 2, CAVE"
TAIL: tuple[str, ...] = (".CoordEvents", "\tdb 0")
NEW_Y: dict[FieldName, SourceText] = named(y="5")
NEW_TARGET: dict[FieldName, SourceText] = named(target="GLADE")
UNKNOWN_KEY: dict[FieldName, SourceText] = named(colour="RED")
#: Where the count line of a file of one list stands, under its header.
COUNT_LINE_INDEX: int = 1


# ------------------------------------------------------------------- helpers

@contextmanager
def load_map(*lines: str) -> Generator[LoadedTree]:
    """A tree in a temporary directory holding the map's file of `lines`."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        target: Path = root / MAP_PATH
        target.parent.mkdir(parents=True)
        text: str = "\n".join(lines) + "\n"
        target.write_text(text, "utf-8")
        yield LoadedTree(root)


def need_lines(found: list[str], *expected: str) -> None:
    """`found` is the text of a file of the `expected` lines, its last line break included."""
    wanted: list[str] = [*expected, ""]
    need(found == wanted, f"the file holds {found}, expected {wanted}")


def apply_edit(tree: LoadedTree, edit: Edit, action: str) -> list[str]:
    """The lines of the map's file once the patches of `edit` are applied."""
    patches: list[FilePatch] = need_done(lambda: edit(tree), action)
    need_done(lambda: apply_file_patches(tree, patches), f"applying the patches of {action}")
    return tree.read_file(MAP_PATH).render_text().split("\n")


def add_row(table: CountedTable, values: FieldValues, *lines: str) -> list[str]:
    with load_map(*lines) as tree:
        return apply_edit(tree, lambda held: table.patch_to_add(held, MAP, values),
                          f"adding {dict(values)}")


def change_row(table: CountedTable, index: int, changed: FieldValues, *lines: str) -> list[str]:
    """The lines once the entry at `index` of the list holds `changed`."""
    with load_map(*lines) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        return apply_edit(tree, lambda held: table.patch_to_change(held, entry, changed),
                          f"changing entry {index} to {dict(changed)}")


def remove_row(table: CountedTable, index: int, *lines: str) -> list[str]:
    with load_map(*lines) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        return apply_edit(tree, lambda held: table.patch_to_remove(held, entry),
                          f"removing entry {index}")


def list_change_patches(table: CountedTable, index: int, changed: FieldValues,
                        *lines: str) -> list[FilePatch]:
    with load_map(*lines) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        return need_done(lambda: table.patch_to_change(tree, entry, changed),
                         f"changing entry {index} to {dict(changed)}")


def holds_part(message: str, part: str) -> bool:
    if not part.isdigit():
        return part in message
    return re.search(rf"\b{part}\b", message) is not None


def need_raised(error: BaseException | None, kind: type[Exception], action: str,
                *parts: str) -> None:
    """`error` is a `kind` whose message holds every one of `parts`."""
    need(isinstance(error, kind), f"{action} raised {error!r}, not {kind.__name__}")
    message: str = str(error)
    missing: list[str] = [part for part in parts if not holds_part(message, part)]
    need(not missing, f"{action}: the message {message!r} does not name {missing}")


def need_add_raises(kind: type[Exception], table: CountedTable, values: FieldValues,
                    lines: tuple[str, ...], *parts: str) -> None:
    with load_map(*lines) as tree:
        error: BaseException | None = raised_by(lambda: table.patch_to_add(tree, MAP, values))
    need_raised(error, kind, f"adding {dict(values)}", *parts)


def need_change_raises(kind: type[Exception], table: CountedTable, index: int,
                       changed: FieldValues, lines: tuple[str, ...], *parts: str) -> None:
    with load_map(*lines) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        error: BaseException | None = raised_by(
            lambda: table.patch_to_change(tree, entry, changed))
    need_raised(error, kind, f"changing entry {index} to {dict(changed)}", *parts)


def need_removal_raises(kind: type[Exception], table: CountedTable, index: int,
                        lines: tuple[str, ...], *parts: str) -> None:
    with load_map(*lines) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        error: BaseException | None = raised_by(lambda: table.patch_to_remove(tree, entry))
    need_raised(error, kind, f"removing entry {index}", *parts)


def patch_after_reading(tree: LoadedTree, patch: TextPatch) -> None:
    file_patch: FilePatch = FilePatch(MAP_PATH, patch)
    apply_file_patches(tree, [file_patch])


# ------------------------------------------------------- where a row is added

@expected_failure("a new row follows the last row of its list, before what stands after it")
def test_a_new_row_is_appended_after_the_last_row() -> None:
    before: tuple[str, ...] = (HEADER, ".Warps", "\tdb 2", WARP, DUMMY_WARP)
    after: tuple[str, ...] = ("; the triggers", "", ".CoordEvents", "\tdb 1", TRIGGER)
    found: list[str] = add_row(WARPS, NEW_WARP_VALUES, *before, *after)
    need_lines(found, HEADER, ".Warps", "\tdb 3", WARP, DUMMY_WARP, NEW_WARP, *after)


@expected_failure("a new row goes into the list at the table's ordinal and moves only its count")
def test_a_new_row_goes_into_the_list_at_each_ordinal() -> None:
    lists: tuple[str, ...] = (HEADER, "\tdb 1", WARP, "\tdb 1", TRIGGER, "\tdb 1", SIGN,
                              "\tdb 1", PERSON, "GroveScript:", "\topentext")
    expected: tuple[tuple[CountedTable, str, int], ...] = (
        (WARPS, WARP, 1), (COORDS, TRIGGER, 3), (SIGNS, SIGN, 5), (PEOPLE, PERSON, 7))
    for table, row, count_index in expected:
        with load_map(*lists) as tree:
            values: FieldValues = table.read_entries(tree, MAP)[0].values
        found: list[str] = add_row(table, values, *lists)
        wanted: list[str] = list(lists)
        wanted[count_index] = "\tdb 2"
        wanted.insert(count_index + 1, row)
        need_lines(found, *wanted)


@expected_failure("a row added to an empty list follows its count line")
def test_an_empty_list_takes_its_row_after_the_count_line() -> None:
    rest: tuple[str, ...] = ("; none yet", "", ".CoordEvents", "\tdb 1", TRIGGER)
    found: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, "\tdb 0", *rest)
    need_lines(found, HEADER, "\tdb 1", NEW_WARP, *rest)


@expected_failure("a row behind a local label is the row a new one follows")
def test_a_new_row_follows_a_last_row_behind_a_label() -> None:
    labelled: str = ".last: warp_def 1, 2, 3, MEADOW"
    found: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, "\tdb 1", labelled, *TAIL)
    need_lines(found, HEADER, "\tdb 2", labelled, NEW_WARP, *TAIL)


@expected_failure("the rows of a macro definition are neither counted nor followed")
def test_a_row_is_added_past_no_line_of_a_macro() -> None:
    macro: tuple[str, ...] = ("MACRO helper", "\twarp_def 9, 9, 9, GONE", "ENDM")
    found: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, "\tdb 1", WARP, *macro, *TAIL)
    need_lines(found, HEADER, "\tdb 2", WARP, NEW_WARP, *macro, *TAIL)


# ----------------------------------------------------------- how it is written

@expected_failure("an added row takes the table's row indent, not that of the count line")
def test_a_labelled_empty_list_takes_its_row_at_the_row_indent() -> None:
    found: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, ".Warps: db 0", *TAIL)
    need_lines(found, HEADER, ".Warps: db 1", NEW_WARP, *TAIL)


@expected_failure("an added row takes the declared row indent, whatever the lines around it have")
def test_an_added_row_takes_a_declared_row_indent() -> None:
    spaced: CountedTable = replace(WARPS, row_indent="    ")
    added: str = "    warp_def 9, 8, 2, CAVE"
    found: list[str] = add_row(spaced, NEW_WARP_VALUES, HEADER, "\tdb 1", WARP)
    need_lines(found, HEADER, "\tdb 2", WARP, added)
    labelled: list[str] = add_row(spaced, NEW_WARP_VALUES, HEADER, ".Warps: db 0")
    need_lines(labelled, HEADER, ".Warps: db 1", added)


@expected_failure("a new row is written in the shape that takes its values")
def test_a_new_row_is_written_in_the_shape_its_values_fit() -> None:
    values: dict[FieldName, SourceText] = named(y="7", x="3")
    found: list[str] = add_row(WARPS, values, HEADER, "\tdb 1", WARP)
    need_lines(found, HEADER, "\tdb 2", WARP, "\tdummy_warp 7, 3")


@expected_failure("of the shapes that take the values, the first one declared is written")
def test_the_first_shape_that_takes_the_values_is_written() -> None:
    first: MacroLine = MacroLine("near_warp {y}, {x}")
    second: MacroLine = MacroLine("far_warp {y}, {x}")
    values: dict[FieldName, SourceText] = named(y="7", x="3")
    for shapes, word in (((first, second), "near_warp"), ((second, first), "far_warp")):
        table: CountedTable = replace(WARPS, rows=shapes)
        found: list[str] = add_row(table, values, HEADER, "\tdb 0")
        need_lines(found, HEADER, "\tdb 1", f"\t{word} 7, 3")


@expected_failure("an optional argument is written when given and left out when not")
def test_an_optional_argument_is_written_only_when_given() -> None:
    values: dict[FieldName, SourceText] = named(scene="1", y="2", x="3", script="Go")
    found: list[str] = add_row(COORDS, values, HEADER, "\tdb 0", "\tdb 0")
    need_lines(found, HEADER, "\tdb 0", "\tdb 1", "\txy_trigger 1, 2, 3, Go")
    with_event: dict[FieldName, SourceText] = {**values, **named(event="EVENT_GO")}
    longer: list[str] = add_row(COORDS, with_event, HEADER, "\tdb 0", "\tdb 0")
    need_lines(longer, HEADER, "\tdb 0", "\tdb 1", "\txy_trigger 1, 2, 3, Go, EVENT_GO")


@expected_failure("the values of a new row are written without the spaces around them")
def test_a_new_row_is_written_from_padded_values_without_their_spaces() -> None:
    padded: dict[FieldName, SourceText] = named(y=" 9 ", x="8\t", warp_to=" 2", target="CAVE ")
    found: list[str] = add_row(WARPS, padded, HEADER, "\tdb 0")
    need_lines(found, HEADER, "\tdb 1", NEW_WARP)


@expected_failure("an addition with a required value missing raises the macro line error")
def test_a_missing_required_value_raises_the_macro_line_error() -> None:
    values: dict[FieldName, SourceText] = named(x="3", warp_to="1", target="CAVE")
    need_add_raises(MacroLineError, WARPS, values, (HEADER, "\tdb 1", WARP))


# -------------------------------------------------------------- the count line

@expected_failure("the count goes up with an added row and down with a removed one")
def test_the_count_goes_up_and_down_with_the_rows() -> None:
    added: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, "\tdb 2", WARP, DUMMY_WARP, *TAIL)
    need_lines(added, HEADER, "\tdb 3", WARP, DUMMY_WARP, NEW_WARP, *TAIL)
    removed: list[str] = remove_row(WARPS, 0, HEADER, "\tdb 2", WARP, DUMMY_WARP, *TAIL)
    need_lines(removed, HEADER, "\tdb 1", DUMMY_WARP, *TAIL)


@expected_failure("a rewritten count line keeps its label, its spacing and its comment")
def test_a_labelled_count_line_keeps_its_label_and_comment() -> None:
    count: str = ".Warps::  db   1 ; how many: 1"
    added: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, count, WARP)
    need_lines(added, HEADER, ".Warps::  db   2 ; how many: 1", WARP, NEW_WARP)
    removed: list[str] = remove_row(WARPS, 0, HEADER, count, WARP)
    need_lines(removed, HEADER, ".Warps::  db   0 ; how many: 1")


@expected_failure("the count is written under whatever name and macro the count line declares")
def test_the_count_is_written_in_the_declared_count_line() -> None:
    count: MacroLine = MacroLine("list_size {total}")
    table: CountedTable = replace(WARPS, count=count)
    added: list[str] = add_row(table, NEW_WARP_VALUES, HEADER, "\tlist_size 1", WARP)
    need_lines(added, HEADER, "\tlist_size 2", WARP, NEW_WARP)
    removed: list[str] = remove_row(table, 0, HEADER, "\tlist_size 1", WARP)
    need_lines(removed, HEADER, "\tlist_size 0")


@expected_failure("a wrong count becomes the number of rows when a row is added")
def test_a_wrong_count_becomes_the_true_one_on_an_addition() -> None:
    for written in ("0", "1", "3", "7"):
        lines: tuple[str, ...] = (HEADER, f"\tdb {written}", WARP, DUMMY_WARP, *TAIL)
        found: list[str] = add_row(WARPS, NEW_WARP_VALUES, *lines)
        need_lines(found, HEADER, "\tdb 3", WARP, DUMMY_WARP, NEW_WARP, *TAIL)


@expected_failure("a wrong count becomes the number of rows when a row is removed")
def test_a_wrong_count_becomes_the_true_one_on_a_removal() -> None:
    for written in ("0", "1", "3", "7"):
        lines: tuple[str, ...] = (HEADER, f"\tdb {written}", WARP, DUMMY_WARP, *TAIL)
        found: list[str] = remove_row(WARPS, 1, *lines)
        need_lines(found, HEADER, "\tdb 1", WARP, *TAIL)


@expected_failure("a change leaves the count as it is written, wrong or no number")
def test_a_change_leaves_the_count_as_written() -> None:
    for written in ("7", "0", "NUM_WARPS"):
        lines: tuple[str, ...] = (HEADER, f"\tdb {written}", WARP, DUMMY_WARP)
        found: list[str] = change_row(WARPS, 0, NEW_Y, *lines)
        need_lines(found, HEADER, f"\tdb {written}", "\twarp_def 5, 2, 3, MEADOW", DUMMY_WARP)


# ---------------------------------------------------------------------- change

@expected_failure("a change rewrites only the columns of the arguments that differ")
def test_a_change_touches_only_the_arguments_that_differ() -> None:
    row: str = "\twarp_def  7,  46 , 3,MEADOW ; far"
    changed: dict[FieldName, SourceText] = named(y="7", x="12", warp_to="3", target="GLADE")
    found: list[str] = change_row(WARPS, 1, changed, HEADER, "\tdb 2", DUMMY_WARP, row, *TAIL)
    need_lines(found, HEADER, "\tdb 2", DUMMY_WARP, "\twarp_def  7,  12 , 3,GLADE ; far", *TAIL)


@expected_failure("a changed row keeps its label and its indent")
def test_a_change_keeps_the_label_of_a_row() -> None:
    changed: dict[FieldName, SourceText] = named(x="12")
    found: list[str] = change_row(WARPS, 0, changed, HEADER, "\tdb 1",
                                  ".first:  warp_def 1, 2, 3, MEADOW")
    need_lines(found, HEADER, "\tdb 1", ".first:  warp_def 1, 12, 3, MEADOW")


@expected_failure("a row given a warp and a target changes into the longer shape")
def test_a_change_moves_a_row_to_the_shape_its_values_need() -> None:
    changed: dict[FieldName, SourceText] = named(warp_to="2", target="CAVE")
    found: list[str] = change_row(WARPS, 0, changed, HEADER, "\tdb 1", f"{DUMMY_WARP} ; hole")
    need_lines(found, HEADER, "\tdb 1", "\twarp_def 4, 5, 2, CAVE ; hole")


@expected_failure("changing a row to the values it holds gives no patch")
def test_the_same_values_give_no_patch() -> None:
    lines: tuple[str, ...] = (HEADER, "\tdb 7", "\twarp_def  1, 2 , 3, MEADOW", DUMMY_WARP)
    for index, values in ((0, named(y="1", x="2", warp_to="3", target="MEADOW")),
                          (0, named(y=" 1 ", target="MEADOW\t")),
                          (1, named(y="4", x=" 5"))):
        patches: list[FilePatch] = list_change_patches(WARPS, index, values, *lines)
        need(patches == [], f"changing entry {index} to {values} gives {patches}")


@expected_failure("a changed value is written without the spaces around it")
def test_a_change_writes_a_padded_value_without_its_spaces() -> None:
    padded: dict[FieldName, SourceText] = named(target="  GLADE ")
    found: list[str] = change_row(WARPS, 0, padded, HEADER, "\tdb 1", WARP)
    need_lines(found, HEADER, "\tdb 1", "\twarp_def 1, 2, 3, GLADE")


@expected_failure("a line rewritten after it was read is patched as it is now")
def test_a_change_patches_the_line_as_it_is_now() -> None:
    with load_map(HEADER, "\tdb 1", WARP) as tree:
        entry: MappedFields = WARPS.read_entries(tree, MAP)[0]
        widened: ReplaceColumns = ReplaceColumns(entry.line, 0, len(WARP),
                                                 "\twarp_def 100, 2, 3, MEADOW")
        patch_after_reading(tree, widened)
        found: list[str] = apply_edit(
            tree, lambda held: WARPS.patch_to_change(held, entry, NEW_TARGET),
            "changing a rewritten line")
    need_lines(found, HEADER, "\tdb 1", "\twarp_def 100, 2, 3, GLADE")


@expected_failure("a line that no shape of the entry reads any more raises the macro line error")
def test_a_change_of_a_line_turned_into_another_raises_the_macro_line_error() -> None:
    with load_map(HEADER, "\tdb 1", WARP) as tree:
        entry: MappedFields = WARPS.read_entries(tree, MAP)[0]
        other: ReplaceColumns = ReplaceColumns(entry.line, 0, len(WARP), DUMMY_WARP)
        patch_after_reading(tree, other)
        error: BaseException | None = raised_by(
            lambda: WARPS.patch_to_change(tree, entry, NEW_Y))
    need_raised(error, MacroLineError, "changing a line turned into a dummy warp")


@expected_failure("an addition with a key that is no field of a shape raises the macro line error")
def test_an_unknown_key_in_an_addition_raises_the_macro_line_error() -> None:
    values: dict[FieldName, SourceText] = {**NEW_WARP_VALUES, **UNKNOWN_KEY}
    need_add_raises(MacroLineError, WARPS, values, (HEADER, "\tdb 1", WARP))


@expected_failure("a change with a key that is no field of a shape raises the macro line error")
def test_an_unknown_key_in_a_change_raises_the_macro_line_error() -> None:
    need_change_raises(MacroLineError, WARPS, 0, UNKNOWN_KEY, (HEADER, "\tdb 1", WARP))


# --------------------------------------------------------------------- removal

@expected_failure("removing the last row of a list leaves it with a count of zero")
def test_removing_the_last_row_leaves_a_count_of_zero() -> None:
    found: list[str] = remove_row(WARPS, 0, HEADER, ".Warps", "\tdb 1", WARP, "", *TAIL)
    need_lines(found, HEADER, ".Warps", "\tdb 0", "", *TAIL)


@expected_failure("a removal takes the row's line and leaves the comments and blanks around it")
def test_a_comment_above_a_removed_row_stays() -> None:
    lines: tuple[str, ...] = (HEADER, "\tdb 3", WARP, "", "; the hole", f"{DUMMY_WARP} ; 2",
                              "; the far one", OTHER_WARP)
    found: list[str] = remove_row(WARPS, 1, *lines)
    need_lines(found, HEADER, "\tdb 2", WARP, "", "; the hole", "; the far one", OTHER_WARP)


@expected_failure("a row behind a label is not removed, which would remove the label")
def test_a_row_behind_a_label_is_not_removed() -> None:
    lines: tuple[str, ...] = (HEADER, "\tdb 2", WARP, ".hole: dummy_warp 4, 5")
    need_removal_raises(MappingRefused, WARPS, 1, lines)


# -------------------------------------------- beside what cannot be trusted

@expected_failure("no row is added to a list while one of its rows cannot be read")
def test_a_row_is_not_added_beside_a_problem_row() -> None:
    for rows in ((BROKEN_WARP, WARP), (WARP, BROKEN_WARP)):
        need_add_raises(MappingRefused, WARPS, NEW_WARP_VALUES, (HEADER, "\tdb 2", *rows),
                        str(MAP_PATH), "cannot be read")


@expected_failure("no row is removed from a list while another of its rows cannot be read")
def test_a_row_is_not_removed_beside_a_problem_row() -> None:
    lines: tuple[str, ...] = (HEADER, "\tdb 2", WARP, BROKEN_WARP)
    need_removal_raises(MappingRefused, WARPS, 0, lines, str(MAP_PATH), "cannot be read")


@expected_failure("a row beside one that cannot be read is changed")
def test_a_change_goes_through_beside_a_problem_row() -> None:
    found: list[str] = change_row(WARPS, 0, NEW_Y, HEADER, "\tdb 2", WARP, BROKEN_WARP)
    need_lines(found, HEADER, "\tdb 2", "\twarp_def 5, 2, 3, MEADOW", BROKEN_WARP)


@expected_failure("a problem row or a count that is no number stops no edit of another list")
def test_another_list_that_cannot_be_trusted_stops_no_edit() -> None:
    other: tuple[str, ...] = ("\tdb NUM_TRIGGERS", "\txy_trigger 0")
    added: list[str] = add_row(WARPS, NEW_WARP_VALUES, HEADER, "\tdb 1", WARP, *other)
    need_lines(added, HEADER, "\tdb 2", WARP, NEW_WARP, *other)
    removed: list[str] = remove_row(WARPS, 0, HEADER, "\tdb 1", WARP, *other)
    need_lines(removed, HEADER, "\tdb 0", *other)


@expected_failure("a row that cannot be read is neither changed nor removed")
def test_a_problem_entry_is_neither_changed_nor_removed() -> None:
    lines: tuple[str, ...] = (HEADER, "\tdb 2", WARP, BROKEN_WARP)
    need_change_raises(MappingRefused, WARPS, 1, NEW_Y, lines)
    need_removal_raises(MappingRefused, WARPS, 1, lines)


@expected_failure("a row whose line is gone is neither changed nor removed")
def test_a_gone_line_is_neither_changed_nor_removed() -> None:
    with load_map(HEADER, "\tdb 2", WARP, DUMMY_WARP) as tree:
        entry: MappedFields = WARPS.read_entries(tree, MAP)[1]
        removal: RemoveLine = RemoveLine(entry.line)
        patch_after_reading(tree, removal)
        changed: BaseException | None = raised_by(
            lambda: WARPS.patch_to_change(tree, entry, NEW_Y))
        removed: BaseException | None = raised_by(lambda: WARPS.patch_to_remove(tree, entry))
    need_raised(changed, MappingRefused, "changing a gone line")
    need_raised(removed, MappingRefused, "removing a gone line")


NOT_DECIMAL_COUNTS: tuple[str, ...] = ("NUM_WARPS", "$2", "1 + 1", "-1")


@expected_failure("a row is not added under a count that is no decimal number")
def test_an_addition_is_refused_under_a_count_that_is_no_number() -> None:
    for written in NOT_DECIMAL_COUNTS:
        lines: tuple[str, ...] = (HEADER, "", f".Warps: db {written}", WARP, DUMMY_WARP)
        need_add_raises(MappingRefused, WARPS, NEW_WARP_VALUES, lines, f"{MAP_PATH}:3", written)
    empty: tuple[str, ...] = (HEADER, "\tdb NUM_WARPS")
    need_add_raises(MappingRefused, WARPS, NEW_WARP_VALUES, empty, f"{MAP_PATH}:2", "NUM_WARPS")


@expected_failure("a row is not removed under a count that is no decimal number")
def test_a_removal_is_refused_under_a_count_that_is_no_number() -> None:
    for written in NOT_DECIMAL_COUNTS:
        lines: tuple[str, ...] = (HEADER, "", f"\tdb {written}", WARP, DUMMY_WARP)
        need_removal_raises(MappingRefused, WARPS, 0, lines, f"{MAP_PATH}:3", written)


# ------------------------------------------------------- a list not there

@expected_failure("a row is not added to a list the map does not have")
def test_an_addition_to_a_list_that_is_not_there_is_unreadable() -> None:
    values: FieldValues = NEW_WARP_VALUES
    need_add_raises(Unreadable, SIGNS, values, (HEADER, "\tdb 1", WARP), str(MAP_PATH))
    need_add_raises(Unreadable, WARPS, values, ("\tdb 1", WARP), "Grove_MapEventHeader")
    need_add_raises(Unreadable, WARPS, values, (HEADER, "\tstray_macro 4", "\tdb 0"),
                    f"{MAP_PATH}:2")


@expected_failure("a row of a list whose count line is gone is neither changed nor removed")
def test_an_edit_of_a_list_that_is_no_longer_there_is_unreadable() -> None:
    with load_map(HEADER, "\tdb 1", WARP) as tree:
        entry: MappedFields = WARPS.read_entries(tree, MAP)[0]
        count_line: Line = tree.read_file(MAP_PATH).lines[COUNT_LINE_INDEX]
        removal: RemoveLine = RemoveLine(count_line.id)
        patch_after_reading(tree, removal)
        changed: BaseException | None = raised_by(
            lambda: WARPS.patch_to_change(tree, entry, NEW_Y))
        removed: BaseException | None = raised_by(lambda: WARPS.patch_to_remove(tree, entry))
    need_raised(changed, Unreadable, "changing a row of a gone list", str(MAP_PATH))
    need_raised(removed, Unreadable, "removing a row of a gone list", str(MAP_PATH))


# --------------------------------------------------------------- real tree

PRISM_FOLDER: str = "pokeprism"
_MAP_HEADER_2: re.Pattern[str] = re.compile(r"^\tmap_header_2 (\w+),", re.MULTILINE)
_ROW_WORDS: dict[EventList, tuple[str, ...]] = {
    "warp": ("warp_def", "dummy_warp"), "coord": ("xy_trigger",), "bg": ("signpost",),
    "object": ("person_event",),
}
MAP_COUNT: int = 448
ROW_COUNTS: dict[EventList, int] = {"warp": 1612, "coord": 145, "bg": 662, "object": 1403}
#: Its file has three count lines: there is no object list to check.
NO_OBJECT_LIST: MapLabel = MapLabel("HaywardMartElevator")


class WrongCount(NamedTuple):
    written: int                              # what the object list's count line holds
    rows: int                                 # how many rows stand under it


WRONG_OBJECT_COUNTS: dict[MapLabel, WrongCount] = {
    MapLabel("EagulouCity"): WrongCount(4, 3),
    MapLabel("MysteryZoneLeagueAirport"): WrongCount(3, 1),
    MapLabel("PhloxLab1F"): WrongCount(6, 7),
    MapLabel("SaffronCopycatsHouse"): WrongCount(4, 5),
}


@cache
def require_prism_root() -> Path:
    """The pinned Prism tree; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(PRISM_FOLDER)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{PRISM_FOLDER}: no pinned checkout at {root}")
    return root


@cache
def list_prism_maps() -> tuple[MapLabel, ...]:
    root: Path = require_prism_root()
    headers: str = (root / "maps/second_map_headers.asm").read_text("utf-8")
    labels: list[str] = _MAP_HEADER_2.findall(headers)
    maps: tuple[MapLabel, ...] = tuple(MapLabel(label) for label in labels
                                       if (root / f"maps/{label}.asm").is_file())
    need(len(maps) == MAP_COUNT, f"the oracle found {len(maps)} maps, not {MAP_COUNT}")
    return maps


def read_disk_lines(map: MapLabel) -> list[RawLine]:
    source: Path = require_prism_root() / f"maps/{map}.asm"
    return [RawLine(line) for line in source.read_text("utf-8").split("\n")]


def count_raw_rows(map: MapLabel, words: tuple[str, ...]) -> int:
    """The lines of the map's file that open, after one tab, with one of `words`."""
    openings: tuple[str, ...] = tuple(f"\t{word} " for word in words)
    lines: list[RawLine] = read_disk_lines(map)
    return sum(1 for line in lines if line.startswith(openings))


def list_round_trip_failures(event_list: EventList, maps: Sequence[MapLabel]) -> list[str]:
    """The failures of `check_round_trip` over the list of `maps`, once the table is shown to
    read every row the raw files hold there."""
    table: CountedTable = PRISM_EVENT_LISTS[event_list]
    root: Path = require_prism_root()
    tree: LoadedTree = LoadedTree(root)
    read: int = sum(len(table.read_entries(tree, map)) for map in maps)
    raw: int = sum(count_raw_rows(map, _ROW_WORDS[event_list]) for map in maps)
    need(read == raw == ROW_COUNTS[event_list],
         f"{read} {event_list} entries and {raw} raw rows, not {ROW_COUNTS[event_list]}")
    started: float = time.perf_counter()
    failures: list[str] = need_done(lambda: check_round_trip(table, tree, maps),
                                    f"checking the {event_list} lists")
    elapsed: float = time.perf_counter() - started
    print(f"       {event_list}: {read} entries over {len(maps)} maps in {elapsed:.1f}s")
    return failures


def need_no_failure(event_list: EventList) -> None:
    maps: tuple[MapLabel, ...] = list_prism_maps()
    failures: list[str] = list_round_trip_failures(event_list, maps)
    need(not failures, f"{len(failures)} failures, the first: {failures[:3]}")


@expected_failure("every warp of Prism is added again and removed without loss")
def test_every_warp_of_prism_survives_the_round_trip() -> None:
    need_no_failure("warp")


@expected_failure("every coord event of Prism is added again and removed without loss")
def test_every_coord_event_of_prism_survives_the_round_trip() -> None:
    need_no_failure("coord")


@expected_failure("every signpost of Prism is added again and removed without loss")
def test_every_signpost_of_prism_survives_the_round_trip() -> None:
    need_no_failure("bg")


@expected_failure("only the people of the four lists with a wrong count do not come back as they were")
def test_only_the_lists_with_a_wrong_count_fail_the_round_trip() -> None:
    maps: tuple[MapLabel, ...] = list_prism_maps()
    listed: tuple[MapLabel, ...] = tuple(map for map in maps if map != NO_OBJECT_LIST)
    need(len(listed) == MAP_COUNT - 1, f"{NO_OBJECT_LIST} is not among the maps")
    failures: list[str] = list_round_trip_failures("object", listed)
    expected: int = sum(wrong.rows for wrong in WRONG_OBJECT_COUNTS.values())
    need(len(failures) == expected, f"{len(failures)} failures, not {expected}: {failures[:3]}")
    for map, wrong in WRONG_OBJECT_COUNTS.items():
        ending: str = f"(map {map}): adding and removing it leaves changed: maps/{map}.asm"
        of_map: list[str] = [failure for failure in failures if failure.endswith(ending)]
        need(len(of_map) == wrong.rows, f"{len(of_map)} failures for {map}, not {wrong.rows}")


def add_and_remove_person(map: MapLabel) -> list[RawLine]:
    """The lines of the map's file once its last person is added again and removed."""
    root: Path = require_prism_root()
    tree: LoadedTree = LoadedTree(root)
    path: AsmPath = AsmPath(f"maps/{map}.asm")
    before: list[MappedFields] = PEOPLE.read_entries(tree, map)
    additions: list[FilePatch] = need_done(
        lambda: PEOPLE.patch_to_add(tree, map, before[-1].values), f"adding a person to {map}")
    apply_file_patches(tree, additions)
    added: MappedFields = PEOPLE.read_entries(tree, map)[-1]
    removals: list[FilePatch] = need_done(lambda: PEOPLE.patch_to_remove(tree, added),
                                          f"removing the person added to {map}")
    apply_file_patches(tree, removals)
    text: str = tree.read_file(path).render_text()
    return [RawLine(line) for line in text.split("\n")]


@expected_failure("adding and removing a person corrects a wrong count and changes nothing else")
def test_only_the_wrong_count_line_differs_after_adding_and_removing_a_person() -> None:
    for map, wrong in WRONG_OBJECT_COUNTS.items():
        disk: list[RawLine] = read_disk_lines(map)
        rows: int = count_raw_rows(map, _ROW_WORDS["object"])
        need(rows == wrong.rows, f"the raw file of {map} holds {rows} people, not {wrong.rows}")
        found: list[RawLine] = add_and_remove_person(map)
        need(len(found) == len(disk), f"{map} has {len(found)} lines, not {len(disk)}")
        differing: list[tuple[RawLine, RawLine]] = [
            (old, new) for old, new in zip(disk, found) if old != new]
        need(len(differing) == 1, f"{map}: the lines differing are {differing}")
        old, new = differing[0]
        corrected: str = old.replace(f"db {wrong.written}", f"db {wrong.rows}")
        need(corrected != old and new == corrected, f"{map}: {old!r} became {new!r}")


# ------------------------------------------------------------------ runner

def collect_tests() -> list[tuple[str, TestFn]]:
    return [(name, fn) for name, fn in globals().items() if name.startswith("test_")]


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
    raise SystemExit(exit_code)
