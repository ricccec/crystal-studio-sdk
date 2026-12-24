#!/usr/bin/env python3
"""A `FixedRowTable` changing a row, and `check_change_round_trip` over the rows of a mapping.

The hermetic half writes a head file and the tables' files into a temporary directory and pins
which columns a change touches, which edits are refused, and what the check reports and leaves
behind. Its faulty mappings are subclasses of `FixedRowTable`.

The real half takes the wild tables of every map of the three pinned trees through the check, and
compares the rows it changed with the rows a regular expression finds in the raw files. Patches
are applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_fixed_rows_writing.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_fixed_rows_writing.py --runxfail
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

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line, LineId  # noqa: E402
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
from crystal_studio_sdk.mappings import checks  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.fixed_rows.fixed_row_table import FixedRowTable  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree, ParsedTree  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("wild_declarations")
WILD_TABLES: dict[TreeName, TreeWildTables] = _declarations.WILD_TABLES

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .wild_declarations import TreeName, TreeWildTables, WildArea

TestFn = Callable[[], None]
Result = TypeVar("Result")
AsmLines = tuple[str, ...]
FileLines = dict[AsmPath, AsmLines]
#: A table, and what each of its files holds.
TableCase = tuple[FixedRowTable, tuple[AsmLines, ...]]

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


def need_raised(error: BaseException | None, kind: type[Exception], action: str,
                *parts: str) -> None:
    """`error` is a `kind` whose message holds every one of `parts`."""
    need(isinstance(error, kind), f"{action} raised {error!r}, not {kind.__name__}")
    message: str = str(error)
    missing: list[str] = [part for part in parts if part not in message]
    need(not missing, f"{action}: the message {message!r} does not name {missing}")


# ----------------------------------------------------------------- test data

FORM: FieldName = FieldName("form")
LEVEL: FieldName = FieldName("level")
SPECIES: FieldName = FieldName("species")

MAP: MapLabel = MapLabel("Grove")
OTHER_MAP: MapLabel = MapLabel("Meadow")
HEADS_PATH: AsmPath = AsmPath("data/maps/attributes.asm")
HEADS: AsmLines = (
    "\tmap_attributes Grove, GROVE, $05",
    "\tmap_attributes Meadow, MEADOW, $07",
)

GRASS: FixedRowTable = WILD_TABLES["vanilla"]["grass"]
WATER: FixedRowTable = WILD_TABLES["vanilla"]["water"]
POLISHED_WATER: FixedRowTable = WILD_TABLES["polished"]["water"]
FIRST_WATER: AsmPath = AsmPath("data/wild/johto_water.asm")
SECOND_WATER: AsmPath = AsmPath("data/wild/kanto_water.asm")
FIRST_GRASS: AsmPath = AsmPath("data/wild/johto_grass.asm")

WATER_HEAD: str = "\tdef_water_wildmons GROVE"
OTHER_HEAD: str = "\tdef_water_wildmons MEADOW"
END_WATER: str = "\tend_water_wildmons"
RATE: str = "\tdb 4 percent ; encounter rate"
RATES: str = "\tdb 2 percent, 2 percent, 2 percent"

ROW: str = "\tdb 10, TENTACOOL"
#: A row whose spacing a rewritten call would lose.
SPACED_ROW: str = "\tdb  12 ,   TENTACRUEL   ; common"
LAST_ROW: str = "\tdb 15, STARYU"
ROWS: AsmLines = (ROW, SPACED_ROW, LAST_ROW)
BROKEN_ROW: str = "\tdb 5"
#: The head on line 1, the rates line on line 2, the rows on lines 3 to 5.
BLOCK: AsmLines = (WATER_HEAD, RATE, *ROWS, END_WATER)
OTHER_BLOCK: AsmLines = (OTHER_HEAD, RATE, "\tdb 20, GOLDEEN", "\tdb 22, SEAKING",
                         "\tdb 24, MAGIKARP", END_WATER)
FIRST_ROW_NUMBER: int = 3
ROW_NUMBERS: range = range(FIRST_ROW_NUMBER, FIRST_ROW_NUMBER + len(ROWS))
#: Where the first row stands among the lines of a block, counted from 0.
FIRST_ROW_INDEX: int = 2
#: Where the rates line stands among the lines of a file that opens with a block, from 0.
RATES_LINE_INDEX: int = 1
#: The columns of the macro name of a row behind a tab.
MACRO_NAME_START: int = 1
MACRO_NAME_END: int = MACRO_NAME_START + len("db")

POLISHED_ROW: str = "\twildmon 3, DUNSPARCE   ; rare"
FORM_ROW: str = "\twildmon 4,  EKANS , ARBOK_FORM"
PLAIN_ROW: str = "\twildmon 5, ZUBAT"
POLISHED_BLOCK: AsmLines = (WATER_HEAD, RATE, POLISHED_ROW, FORM_ROW, PLAIN_ROW, END_WATER)

GRASS_ROW_COUNT: int = 21
SLOTS_PER_TIME: int = 7

#: A row shape with a field of its own and a fixed one.
_FIXED_ROD: dict[FieldName, SourceText] = named(rod="OLD")
FISH_ROW: MacroLine = MacroLine("fishmon {hour}, {species}", fixed=_FIXED_ROD)
#: A row shape that writes no argument, so its entry has no span.
_NO_SPECIES: dict[FieldName, SourceText] = named(species="NOTHING")
EMPTY_ROW: MacroLine = MacroLine("no_mon", fixed=_NO_SPECIES)

#: What the check puts after each written text.
SUFFIX: str = " + 0"


def list_grass_rows() -> AsmLines:
    """Rows that each hold their own level and species."""
    return tuple(f"\tdb {index + 2}, MON_{index}" for index in range(GRASS_ROW_COUNT))


def build_grass_block(rows: AsmLines) -> AsmLines:
    return ("\tdef_grass_wildmons GROVE", RATES, *rows, "\tend_grass_wildmons")


# ------------------------------------------------------------------- helpers

@contextmanager
def load_files(files: FileLines) -> Generator[LoadedTree]:
    """A tree in a temporary directory holding the files of those lines."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        for path, lines in files.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            text: str = "\n".join(lines) + "\n"
            target.write_text(text, "utf-8")
        yield LoadedTree(root)


def build_tree_files(table: FixedRowTable, *contents: AsmLines) -> FileLines:
    """The head file, and each of the table's files holding its share of `contents`, in the
    table's order; a file past them is empty."""
    files: FileLines = {HEADS_PATH: HEADS}
    for index, name in enumerate(table.files):
        lines: AsmLines = contents[index] if index < len(contents) else ()
        files[AsmPath(name)] = lines
    return files


def need_lines(tree: LoadedTree, path: AsmPath, expected: Sequence[str]) -> None:
    """The file holds the `expected` lines, its last line break included."""
    found: list[str] = tree.read_file(path).render_text().split("\n")
    wanted: list[str] = [*expected, ""]
    need(found == wanted, f"{path} holds {found}, expected {wanted}")


def replace_row(block: AsmLines, index: int, line: str) -> list[str]:
    """The lines of `block` with its row `index`, from 0, written as `line`."""
    lines: list[str] = list(block)
    lines[FIRST_ROW_INDEX + index] = line
    return lines


def apply_change(table: FixedRowTable, tree: LoadedTree, entry: MappedFields,
                 changed: FieldValues) -> None:
    action: str = f"changing the row to {dict(changed)}"
    patches: list[FilePatch] = need_done(
        lambda: table.patch_to_change(tree, entry, changed), action)
    need_done(lambda: apply_file_patches(tree, patches), f"applying the patches of {action}")


def need_change_writes(table: FixedRowTable, block: AsmLines, index: int,
                       changed: FieldValues, line: str) -> None:
    """Changing the row `index` of the map's block turns it into `line` and touches no other."""
    path: AsmPath = AsmPath(table.files[0])
    files: FileLines = build_tree_files(table, block)
    with load_files(files) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        apply_change(table, tree, entry, changed)
        expected: list[str] = replace_row(block, index, line)
        need_lines(tree, path, expected)


def need_no_patch(table: FixedRowTable, block: AsmLines, index: int,
                  changed: FieldValues) -> None:
    files: FileLines = build_tree_files(table, block)
    with load_files(files) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        patches: list[FilePatch] = need_done(
            lambda: table.patch_to_change(tree, entry, changed),
            f"changing the row to {dict(changed)}")
    need(patches == [], f"changing to {dict(changed)} gives {patches}")


def need_change_raises(kind: type[Exception], table: FixedRowTable, block: AsmLines, index: int,
                       changed: FieldValues, *parts: str) -> None:
    files: FileLines = build_tree_files(table, block)
    with load_files(files) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        error: BaseException | None = raised_by(
            lambda: table.patch_to_change(tree, entry, changed))
    need_raised(error, kind, f"changing to {dict(changed)}", *parts)


class LateChange(NamedTuple):
    error: BaseException | None
    lines: list[str]                          # of the block's file, once the change was tried


def change_after_patch(table: FixedRowTable, index: int, patch: Callable[[LineId], TextPatch],
                       changed: FieldValues) -> LateChange:
    """What changing the row `index` raises and leaves, once `patch` has been applied to the
    row's line after the row was read."""
    path: AsmPath = AsmPath(table.files[0])
    files: FileLines = build_tree_files(table, BLOCK)
    with load_files(files) as tree:
        entry: MappedFields = table.read_entries(tree, MAP)[index]
        made: TextPatch = patch(entry.line)
        later: FilePatch = FilePatch(path, made)
        apply_file_patches(tree, [later])
        def change_row() -> None:
            patches: list[FilePatch] = table.patch_to_change(tree, entry, changed)
            apply_file_patches(tree, patches)

        error: BaseException | None = raised_by(change_row)
        lines: list[str] = tree.read_file(path).render_text().split("\n")
    return LateChange(error, lines)


# ------------------------------------------------------- what a change writes

@expected_failure("changing one argument replaces exactly its columns and keeps the comment")
def test_a_change_of_one_argument_replaces_exactly_its_columns() -> None:
    new_level: FieldValues = named(level="13")
    need_change_writes(WATER, BLOCK, 1, new_level, "\tdb  13 ,   TENTACRUEL   ; common")
    new_species: FieldValues = named(species="SEEL")
    need_change_writes(WATER, BLOCK, 1, new_species, "\tdb  12 ,   SEEL   ; common")


@expected_failure("two arguments are changed at once, each in its own columns")
def test_a_change_of_both_arguments_replaces_each_in_its_columns() -> None:
    changed: FieldValues = named(level="30", species="SEEL")
    need_change_writes(WATER, BLOCK, 1, changed, "\tdb  30 ,   SEEL   ; common")


@expected_failure("the row of the changed entry is written, at whatever place it stands")
def test_a_change_writes_the_row_of_its_entry() -> None:
    changed: FieldValues = named(level="16")
    need_change_writes(WATER, BLOCK, 2, changed, "\tdb 16, STARYU")


@expected_failure("a change is written to the file that holds the block, and to no other")
def test_a_change_is_written_to_the_file_that_holds_the_block() -> None:
    files: FileLines = build_tree_files(WATER, OTHER_BLOCK, BLOCK)
    with load_files(files) as tree:
        entry: MappedFields = WATER.read_entries(tree, MAP)[0]
        changed: FieldValues = named(level="11")
        apply_change(WATER, tree, entry, changed)
        need_lines(tree, FIRST_WATER, OTHER_BLOCK)
        expected: list[str] = replace_row(BLOCK, 0, "\tdb 11, TENTACOOL")
        need_lines(tree, SECOND_WATER, expected)


@expected_failure("an entry's own values with one altered change only that argument")
def test_a_change_that_restates_the_position_writes_only_the_other_fields() -> None:
    grass_rows: AsmLines = list_grass_rows()
    rows: list[str] = list(grass_rows)
    index: int = SLOTS_PER_TIME + 3
    rows[index] = "\tdb  12 ,  MON_10 ; day"
    block: AsmLines = build_grass_block(tuple(rows))
    files: FileLines = build_tree_files(GRASS, block)
    with load_files(files) as tree:
        entry: MappedFields = GRASS.read_entries(tree, MAP)[index]
        new_level: SourceText = SourceText("40")
        changed: FieldValues = {**entry.values, LEVEL: new_level}
        apply_change(GRASS, tree, entry, changed)
        expected: list[str] = replace_row(block, index, "\tdb  40 ,  MON_10 ; day")
        need_lines(tree, FIRST_GRASS, expected)


@expected_failure("a form is added after the species, before the comment")
def test_a_form_is_added() -> None:
    changed: FieldValues = named(form="THREE_SEGMENT_FORM")
    need_change_writes(POLISHED_WATER, POLISHED_BLOCK, 0, changed,
                       "\twildmon 3, DUNSPARCE, THREE_SEGMENT_FORM   ; rare")


@expected_failure("a form is changed in its own columns")
def test_a_form_is_changed() -> None:
    changed: FieldValues = named(form="ALOLAN_FORM")
    need_change_writes(POLISHED_WATER, POLISHED_BLOCK, 1, changed,
                       "\twildmon 4,  EKANS , ALOLAN_FORM")


@expected_failure("a form given as empty is removed with its comma")
def test_an_empty_form_removes_the_form() -> None:
    no_form: FieldValues = named(form="")
    need_change_writes(POLISHED_WATER, POLISHED_BLOCK, 1, no_form, "\twildmon 4,  EKANS")


@expected_failure("a row behind a label keeps its label when changed")
def test_a_change_keeps_the_label_of_the_row() -> None:
    block: AsmLines = (WATER_HEAD, RATE, ".first: db 10, TENTACOOL", SPACED_ROW, LAST_ROW,
                       END_WATER)
    changed: FieldValues = named(level="11")
    need_change_writes(WATER, block, 0, changed, ".first: db 11, TENTACOOL")


@expected_failure("a row of a second shape is changed by its own shape")
def test_a_row_of_a_second_shape_is_changed_by_its_own_shape() -> None:
    both: FixedRowTable = replace(WATER, rows=(*WATER.rows, FISH_ROW))
    block: AsmLines = (WATER_HEAD, RATE, ROW, "\tfishmon  NITE, MAGIKARP", LAST_ROW, END_WATER)
    changed: FieldValues = named(hour="DAY")
    need_change_writes(both, block, 1, changed, "\tfishmon  DAY, MAGIKARP")


@expected_failure("a field only another shape holds writes the row in that shape")
def test_a_field_of_another_shape_writes_the_row_in_that_shape() -> None:
    both: FixedRowTable = replace(WATER, rows=(*WATER.rows, FISH_ROW))
    changed: FieldValues = named(hour="DAY")
    need_change_writes(both, BLOCK, 0, changed, "\tfishmon DAY, TENTACOOL")


@expected_failure("a new text is written without the spaces around it")
def test_a_padded_value_is_written_without_its_spaces() -> None:
    changed: FieldValues = named(level=" 13 ", species="SEEL\t")
    need_change_writes(WATER, BLOCK, 1, changed, "\tdb  13 ,   SEEL   ; common")


@expected_failure("a row beside one that cannot be read is changed, and that one is left")
def test_a_row_beside_an_unreadable_one_is_changed() -> None:
    block: AsmLines = (WATER_HEAD, RATE, BROKEN_ROW, SPACED_ROW, LAST_ROW, END_WATER)
    changed: FieldValues = named(level="13")
    need_change_writes(WATER, block, 1, changed, "\tdb  13 ,   TENTACRUEL   ; common")


# ------------------------------------------------------------- nothing to do

@expected_failure("the values an entry holds, its time and slot included, give no patch")
def test_the_values_an_entry_holds_give_no_patch() -> None:
    rows: AsmLines = list_grass_rows()
    grass: AsmLines = build_grass_block(rows)
    cases: tuple[tuple[FixedRowTable, AsmLines, int], ...] = (
        (GRASS, grass, SLOTS_PER_TIME + 1), (WATER, BLOCK, 1), (POLISHED_WATER, POLISHED_BLOCK, 1),
        (POLISHED_WATER, POLISHED_BLOCK, 2))
    for table, block, index in cases:
        files: FileLines = build_tree_files(table, block)
        with load_files(files) as tree:
            entry: MappedFields = table.read_entries(tree, MAP)[index]
        need_no_patch(table, block, index, entry.values)
    nothing: FieldValues = named()
    need_no_patch(WATER, BLOCK, 1, nothing)


@expected_failure("a value or position that differs only in its spaces gives no patch")
def test_a_padded_value_the_row_holds_gives_no_patch() -> None:
    held: FieldValues = named(level=" 12 ", slot=" 1\t")
    need_no_patch(WATER, BLOCK, 1, held)
    rows: AsmLines = list_grass_rows()
    grass: AsmLines = build_grass_block(rows)
    padded: FieldValues = named(time=" morn ", slot="0 ")
    need_no_patch(GRASS, grass, 0, padded)


@expected_failure("a position given with spaces around it equals the same one without them")
def test_a_padded_position_of_the_entry_is_no_other_position() -> None:
    def find_padded_slot(index: int) -> FieldValues:
        return named(slot=f" {index} ")

    padded: FixedRowTable = replace(WATER, fields_from_position=find_padded_slot)
    changed: FieldValues = named(level="13", slot="1")
    need_change_writes(padded, BLOCK, 1, changed, "\tdb  13 ,   TENTACRUEL   ; common")


# ------------------------------------------------------------------ refusals

@expected_failure("a change to another time of day is refused, naming the field")
def test_another_time_is_refused() -> None:
    rows: AsmLines = list_grass_rows()
    block: AsmLines = build_grass_block(rows)
    refused: tuple[FieldValues, ...] = (named(time="day"), named(time=""),
                                        named(time="nite", level="9"))
    for changed in refused:
        need_change_raises(MappingRefused, GRASS, block, 0, changed, "time")


@expected_failure("a change to another slot is refused, naming the field")
def test_another_slot_is_refused() -> None:
    refused: tuple[FieldValues, ...] = (named(slot="0"), named(slot=""), named(slot="2", level="9"))
    for changed in refused:
        need_change_raises(MappingRefused, WATER, BLOCK, 1, changed, "slot")


@expected_failure("a row that cannot be read is not changed")
def test_a_row_that_cannot_be_read_is_not_changed() -> None:
    block: AsmLines = (WATER_HEAD, RATE, BROKEN_ROW, SPACED_ROW, LAST_ROW, END_WATER)
    place: str = f"{FIRST_WATER}:{FIRST_ROW_NUMBER}"
    refused: tuple[FieldValues, ...] = (named(level="13"), named())
    for changed in refused:
        need_change_raises(MappingRefused, WATER, block, 0, changed, place)


@expected_failure("a row whose line has gone since it was read is not changed")
def test_a_row_whose_line_is_gone_is_not_changed() -> None:
    changed: FieldValues = named(level="13")
    late: LateChange = change_after_patch(WATER, 1, RemoveLine, changed)
    need_raised(late.error, MappingRefused, "changing a gone row")
    need(SPACED_ROW not in late.lines and len(late.lines) == len(BLOCK),
         f"the file holds {late.lines}")


@expected_failure("a line that is now another macro raises A's macro line error")
def test_a_line_changed_into_another_macro_raises_the_macro_line_error() -> None:
    def write_other_macro(line: LineId) -> TextPatch:
        return ReplaceColumns(line, MACRO_NAME_START, MACRO_NAME_END, "dw")

    changed: FieldValues = named(level="13")
    late: LateChange = change_after_patch(WATER, 0, write_other_macro, changed)
    need_raised(late.error, MacroLineError, "changing a line that is another macro now")
    found: str = late.lines[FIRST_ROW_INDEX]
    need(found == "\tdw 10, TENTACOOL", f"the line is {found!r}")


@expected_failure("a line rewritten since it was read is patched as it is now")
def test_a_line_rewritten_after_the_read_is_patched_as_it_is_now() -> None:
    def respace_line(line: LineId) -> TextPatch:
        return ReplaceColumns(line, 0, len(ROW), "    db    10, TENTACOOL")

    changed: FieldValues = named(level="13")
    late: LateChange = change_after_patch(WATER, 0, respace_line, changed)
    need(late.error is None, f"changing the respaced row raised {late.error!r}")
    found: str = late.lines[FIRST_ROW_INDEX]
    need(found == "    db    13, TENTACOOL", f"the line is {found!r}")


@expected_failure("a required argument cannot be emptied")
def test_an_empty_required_value_raises_the_macro_line_error() -> None:
    refused: tuple[FieldValues, ...] = (named(level=""), named(species=""))
    for changed in refused:
        need_change_raises(MacroLineError, WATER, BLOCK, 0, changed)


@expected_failure("a key that is no field of the row raises A's macro line error")
def test_a_key_that_is_no_field_raises_the_macro_line_error() -> None:
    refused: tuple[FieldValues, ...] = (named(colour="RED"), named(level="13", form="A_FORM"),
                                        named(time="morn"))
    for changed in refused:
        need_change_raises(MacroLineError, WATER, BLOCK, 0, changed)


@expected_failure("a list of a fixed number of rows takes no new one, naming its files and the map")
def test_an_addition_is_refused() -> None:
    values: FieldValues = named(level="9", species="SEEL")
    named_files: tuple[str, str] = (str(FIRST_WATER), str(SECOND_WATER))
    files: FileLines = build_tree_files(WATER, BLOCK)
    for map in (MAP, OTHER_MAP):
        with load_files(files) as tree:
            error: BaseException | None = raised_by(
                lambda: WATER.patch_to_add(tree, map, values))
        need_raised(error, MappingRefused, f"adding a row to {map}", *named_files, str(map))


@expected_failure("a list of a fixed number of rows loses none, naming its files")
def test_a_removal_is_refused() -> None:
    named_files: tuple[str, str] = (str(FIRST_WATER), str(SECOND_WATER))
    files: FileLines = build_tree_files(WATER, OTHER_BLOCK, BLOCK)
    with load_files(files) as tree:
        entry: MappedFields = WATER.read_entries(tree, MAP)[1]
        error: BaseException | None = raised_by(lambda: WATER.patch_to_remove(tree, entry))
    need_raised(error, MappingRefused, "removing a row", *named_files)


# -------------------------------------------------------- the change check

class WritesNothing(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        return []


class PatchesUnchangedValues(FixedRowTable):
    """Gives a patch that alters nothing where there is nothing to change."""

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        patches: list[FilePatch] = super().patch_to_change(files, entry, changed)
        empty: ReplaceColumns = ReplaceColumns(entry.line, 0, 0, "")
        return patches or [FilePatch(entry.path, empty)]


def holds_suffix(values: FieldValues) -> bool:
    return any(value.endswith(SUFFIX) for value in values.values())


class PatchesSecondLine(FixedRowTable):
    """Also writes on the rates line when it writes a new text, and leaves it so."""

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        patches: list[FilePatch] = super().patch_to_change(files, entry, changed)
        if not holds_suffix(changed) or holds_suffix(entry.values):
            return patches
        rates: Line = files.read_file(entry.path).lines[RATES_LINE_INDEX]
        end: int = len(rates.code.rstrip())
        side: ReplaceColumns = ReplaceColumns(rates.id, end, end, "0")
        return [*patches, FilePatch(entry.path, side)]


class WritesAllButLevel(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        kept: FieldValues = {name: value for name, value in changed.items() if name != LEVEL}
        return super().patch_to_change(files, entry, kept)


class AlsoWritesForm(FixedRowTable):
    """Gives the row a form beside the new texts, and takes it away when they go back."""

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        form: SourceText = SourceText("EXTRA_FORM" if holds_suffix(changed) else "")
        with_form: FieldValues = {**changed, FORM: form}
        return super().patch_to_change(files, entry, with_form)


class LeavesRowUnreadable(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        if not holds_suffix(changed):
            return super().patch_to_change(files, entry, changed)
        line: Line = files.read_file(entry.path).find_line(entry.line)
        end: int = len(line.code.rstrip())
        extra: ReplaceColumns = ReplaceColumns(line.id, end, end, ", 1")
        return [FilePatch(entry.path, extra)]


class RefusesChange(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise MappingRefused("no change")


class RefusesChangeBack(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        if holds_suffix(entry.values):
            raise MappingRefused("no way back")
        return super().patch_to_change(files, entry, changed)


class GivesPatchThatDoesNotFit(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        if not holds_suffix(changed):
            return super().patch_to_change(files, entry, changed)
        line: Line = files.read_file(entry.path).find_line(entry.line)
        too_wide: ReplaceColumns = ReplaceColumns(line.id, 0, len(line.code) + 1, "x")
        return [FilePatch(entry.path, too_wide)]


class BrokenMapping(RuntimeError):
    """An error that is not a refusal of the change."""


class BreaksOnChangeBack(FixedRowTable):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        if holds_suffix(entry.values):
            raise BrokenMapping("broken")
        return super().patch_to_change(files, entry, changed)


def build_faulty_table(faulty: type[FixedRowTable], table: FixedRowTable) -> FixedRowTable:
    return faulty(**vars(table))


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


class Checked(NamedTuple):
    failures: list[str]
    moved: list[AsmPath]                      # files no longer held as the version from before


def check_tree(mapping: EntityFieldMapping, files: FileLines,
               maps: Sequence[MapLabel] = (MAP,)) -> Checked:
    with load_files(files) as tree:
        held: dict[AsmPath, AsmFile] = {path: tree.read_file(path) for path in files}
        failures: list[str] = need_done(
            lambda: checks.check_change_round_trip(mapping, tree, maps), "checking")
        moved: list[AsmPath] = [path for path in files if tree.read_file(path) is not held[path]]
    return Checked(failures, moved)


def name_places(path: AsmPath, numbers: Sequence[int], map: MapLabel = MAP) -> list[str]:
    return [f"{path}:{number} (map {map}): " for number in numbers]


def need_reported(result: Checked, places: Sequence[str]) -> None:
    """Every place has a failure sentence, no sentence is of another place, and every file is
    held as before."""
    silent: list[str] = [place for place in places
                         if not any(said.startswith(place) for said in result.failures)]
    need(not silent, f"no failure for {silent}: {result.failures}")
    other: list[str] = [said for said in result.failures
                        if not any(said.startswith(place) and len(said) > len(place)
                                   for place in places)]
    need(not other, f"failures of another place or saying nothing: {other}")
    need(not result.moved, f"not put back: {result.moved}")


def need_every_row_reported(faulty: type[FixedRowTable],
                            table: FixedRowTable = WATER, block: AsmLines = BLOCK) -> None:
    mapping: FixedRowTable = build_faulty_table(faulty, table)
    files: FileLines = build_tree_files(table, block)
    result: Checked = check_tree(mapping, files)
    places: list[str] = name_places(FIRST_WATER, ROW_NUMBERS)
    need_reported(result, places)


@expected_failure("a table that writes its changes faithfully has no failure and keeps its files")
def test_a_sound_table_has_no_failure_and_leaves_the_files_held() -> None:
    rows: AsmLines = list_grass_rows()
    grass: AsmLines = build_grass_block(rows)
    cases: tuple[TableCase, ...] = (
        (GRASS, (grass,)), (WATER, (OTHER_BLOCK, BLOCK)), (POLISHED_WATER, (POLISHED_BLOCK,)))
    for table, contents in cases:
        files: FileLines = build_tree_files(table, *contents)
        result: Checked = check_tree(table, files, (MAP, OTHER_MAP))
        need(result.failures == [], f"failures {result.failures}")
        need(not result.moved, f"not put back: {result.moved}")


@expected_failure("every written field of a row is given its text with the suffix, all at once")
def test_every_written_field_is_changed_at_once() -> None:
    recording: RecordingMapping = RecordingMapping(POLISHED_WATER)
    files: FileLines = build_tree_files(POLISHED_WATER, POLISHED_BLOCK)
    result: Checked = check_tree(recording, files)
    need(result.failures == [], f"failures {result.failures}")
    found: list[dict[FieldName, SourceText]] = [change.texts for change in recording.changes]
    expected: list[dict[FieldName, SourceText]] = [
        named(level="3 + 0", species="DUNSPARCE + 0"),
        named(level="4 + 0", species="EKANS + 0", form="ARBOK_FORM + 0"),
        named(level="5 + 0", species="ZUBAT + 0"),
    ]
    need(found == expected, f"changed to {found}")


@expected_failure("a change that writes nothing is reported for each row")
def test_a_change_that_writes_nothing_is_reported() -> None:
    need_every_row_reported(WritesNothing)


@expected_failure("a patch for unchanged values is reported for each row")
def test_patching_unchanged_values_is_reported() -> None:
    need_every_row_reported(PatchesUnchangedValues)


@expected_failure("a line left changed after changing back is reported and put back")
def test_a_second_line_left_changed_is_reported_and_put_back() -> None:
    need_every_row_reported(PatchesSecondLine)


@expected_failure("a written field that does not hold its new text is reported")
def test_a_field_left_unwritten_is_reported() -> None:
    need_every_row_reported(WritesAllButLevel)


@expected_failure("a field that was not changed but holds another value is reported")
def test_a_field_changed_beside_the_written_ones_is_reported() -> None:
    block: AsmLines = (WATER_HEAD, RATE, POLISHED_ROW, PLAIN_ROW, PLAIN_ROW, END_WATER)
    need_every_row_reported(AlsoWritesForm, POLISHED_WATER, block)


@expected_failure("a row that reads with a problem after the change is reported and put back")
def test_a_row_left_unreadable_by_the_change_is_reported() -> None:
    need_every_row_reported(LeavesRowUnreadable)


@expected_failure("a refused change is reported and the next row is still checked")
def test_a_refused_change_is_reported_and_the_check_goes_on() -> None:
    need_every_row_reported(RefusesChange)


@expected_failure("a change refused on the way back is reported and the file put back")
def test_a_refused_change_back_is_reported_and_the_file_put_back() -> None:
    need_every_row_reported(RefusesChangeBack)


@expected_failure("a patch that cannot be applied is reported")
def test_a_patch_that_cannot_be_applied_is_reported() -> None:
    need_every_row_reported(GivesPatchThatDoesNotFit)


@expected_failure("an error that is no refusal comes out and leaves the file as it was")
def test_an_error_that_is_no_refusal_leaves_the_file_as_it_was() -> None:
    mapping: FixedRowTable = build_faulty_table(BreaksOnChangeBack, WATER)
    files: FileLines = build_tree_files(WATER, BLOCK)
    with load_files(files) as tree:
        held: AsmFile = tree.read_file(FIRST_WATER)
        error: BaseException | None = raised_by(
            lambda: checks.check_change_round_trip(mapping, tree, [MAP]))
        after: AsmFile = tree.read_file(FIRST_WATER)
    need(isinstance(error, BrokenMapping), f"raised {error!r}, not BrokenMapping")
    need(after is held, f"the file is left as {after.render_text()!r}")


@expected_failure("a row that cannot be read is not checked")
def test_a_row_that_cannot_be_read_is_not_checked() -> None:
    block: AsmLines = (WATER_HEAD, RATE, BROKEN_ROW, SPACED_ROW, LAST_ROW, END_WATER)
    files: FileLines = build_tree_files(WATER, block)
    sound: Checked = check_tree(WATER, files)
    need(sound.failures == [], f"failures {sound.failures}")
    mapping: FixedRowTable = build_faulty_table(RefusesChange, WATER)
    result: Checked = check_tree(mapping, files)
    places: list[str] = name_places(FIRST_WATER, ROW_NUMBERS[1:])
    need_reported(result, places)


@expected_failure("a row that writes no argument has nothing to change and is not checked")
def test_a_row_with_no_span_is_not_checked() -> None:
    table: FixedRowTable = replace(WATER, rows=(*WATER.rows, EMPTY_ROW))
    block: AsmLines = (WATER_HEAD, RATE, "\tno_mon", SPACED_ROW, LAST_ROW, END_WATER)
    mapping: FixedRowTable = build_faulty_table(RefusesChange, table)
    files: FileLines = build_tree_files(table, block)
    result: Checked = check_tree(mapping, files)
    places: list[str] = name_places(FIRST_WATER, ROW_NUMBERS[1:])
    need_reported(result, places)


@expected_failure("the rows of every map given are checked")
def test_every_map_given_is_checked() -> None:
    mapping: FixedRowTable = build_faulty_table(RefusesChange, WATER)
    files: FileLines = build_tree_files(WATER, BLOCK, OTHER_BLOCK)
    result: Checked = check_tree(mapping, files, (MAP, OTHER_MAP))
    first: list[str] = name_places(FIRST_WATER, ROW_NUMBERS)
    second: list[str] = name_places(SECOND_WATER, ROW_NUMBERS, OTHER_MAP)
    places: list[str] = [*first, *second]
    need_reported(result, places)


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


@expected_failure("every grass row of pokecrystal is changed and changed back without loss")
def test_every_grass_row_of_vanilla_survives_a_change() -> None:
    need_every_row_changed_back("vanilla", "grass")


@expected_failure("every water row of pokecrystal is changed and changed back without loss")
def test_every_water_row_of_vanilla_survives_a_change() -> None:
    need_every_row_changed_back("vanilla", "water")


@expected_failure("every swarm row of pokecrystal is changed and changed back without loss")
def test_every_swarm_row_of_vanilla_survives_a_change() -> None:
    need_every_row_changed_back("vanilla", "swarm")


@expected_failure("every grass row of polishedcrystal is changed and changed back without loss")
def test_every_grass_row_of_polished_survives_a_change() -> None:
    need_every_row_changed_back("polished", "grass")


@expected_failure("every water row of polishedcrystal is changed and changed back without loss")
def test_every_water_row_of_polished_survives_a_change() -> None:
    need_every_row_changed_back("polished", "water")


@expected_failure("every swarm row of polishedcrystal is changed and changed back without loss")
def test_every_swarm_row_of_polished_survives_a_change() -> None:
    need_every_row_changed_back("polished", "swarm")


@expected_failure("every grass row of Prism is changed and changed back without loss")
def test_every_grass_row_of_prism_survives_a_change() -> None:
    need_every_row_changed_back("prism", "grass")


@expected_failure("every water row of Prism is changed and changed back without loss")
def test_every_water_row_of_prism_survives_a_change() -> None:
    need_every_row_changed_back("prism", "water")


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
