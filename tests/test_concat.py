#!/usr/bin/env python3
"""A `Concat`: the entries of several mappings one after the other, each part fixing some fields.

The hermetic half writes a grass file and a water file into a temporary directory, each read by a
`Table` of its own, and pins what the entries hold, which file an edit reaches and what is refused.
The head of each file names the species of its first row, so an edit handed to the wrong table
leaves a head behind. A line id is unique in its file only, and entries of a `Concat` come from
several.

The real half takes named maps of the three pinned trees through the wild tables, and compares the
entries with the rows a regular expression finds in the raw files. Patches are applied to the held
versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_concat.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_concat.py --runxfail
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

from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line, LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel, Unreadable  # noqa: E402
from crystal_studio_sdk.mappings import checks  # noqa: E402
from crystal_studio_sdk.mappings.concat import Concat, ConcatPart  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree, ParsedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.head_values import HeadValue  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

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

MAP: MapLabel = MapLabel("Grove")
#: Maps whose files one test alone reads: their line ids are counted from the same start.
UNREAD_MAP: MapLabel = MapLabel("Thicket")
UNGROWN_MAP: MapLabel = MapLabel("Copse")
GRASS_PATH: AsmPath = AsmPath("wild/Grove_grass.asm")
WATER_PATH: AsmPath = AsmPath("wild/Grove_water.asm")

_LEAD: FieldName = FieldName("lead")
_AREA: FieldName = FieldName("area")
_LEVEL: FieldName = FieldName("level")
_SPECIES: FieldName = FieldName("species")
_FORM: FieldName = FieldName("form")

GRASS_ROW: MacroLine = MacroLine("grass_mon {level}, {species}")
WATER_ROW: MacroLine = MacroLine("water_mon {level}, {species}")
WATER_FORM_ROW: MacroLine = MacroLine("water_form {level}, {species}, {form}")


def _name_first_species(rows: Sequence[FieldValues]) -> SourceText:
    return rows[0][_SPECIES] if rows else SourceText("NONE")


def _declare_part_table(file: str, head: str, *rows: MacroLine) -> Table:
    """A list whose head holds the species of its first row."""
    head_line: MacroLine = MacroLine(head)
    lead: HeadValue = _name_first_species
    derived: dict[FieldName, HeadValue] = {_LEAD: lead}
    return Table(file=file, head=head_line, rows=rows, derived_head_args=derived)


GRASS: Table = _declare_part_table("wild/{label}_grass.asm", "def_grass {label}, {lead}", GRASS_ROW)
WATER: Table = _declare_part_table("wild/{label}_water.asm", "def_water {label}, {lead}", WATER_ROW,
                                   WATER_FORM_ROW)

IN_GRASS: dict[FieldName, SourceText] = named(area="grass")
IN_WATER: dict[FieldName, SourceText] = named(area="water")
GRASS_PART: ConcatPart = (GRASS, IN_GRASS)
WATER_PART: ConcatPart = (WATER, IN_WATER)

GRASS_LINES: AsmLines = (
    "\tdef_grass Grove, PIDGEY",
    "\tgrass_mon 2, PIDGEY",
    "\tgrass_mon  3 ,   RATTATA   ; common",
)
WATER_LINES: AsmLines = (
    "\tdef_water Grove, TENTACOOL",
    "\twater_mon 10, TENTACOOL",
    "\twater_mon  12 ,   TENTACRUEL   ; rare",
)
FILES: FileLines = {GRASS_PATH: GRASS_LINES, WATER_PATH: WATER_LINES}

#: Where the rows stand among the entries of the grass part followed by the water part.
FIRST_GRASS_ENTRY: int = 0
SECOND_GRASS_ENTRY: int = 1
FIRST_WATER_ENTRY: int = 2
SECOND_WATER_ENTRY: int = 3
ENTRY_COUNT: int = SECOND_WATER_ENTRY + 1
#: Where the second row stands among the entries of its own part.
SECOND_ROW: int = 1

BROKEN_WATER_LINES: AsmLines = (
    "\tdef_water Grove, TENTACOOL",
    "\twater_mon 10, TENTACOOL",
    "\twater_mon 5",
)

#: Two fields tell these parts apart, and each of their values is shared by two of them.
_MORNING_GRASS: dict[FieldName, SourceText] = named(area="grass", time="morn")
_NIGHT_GRASS: dict[FieldName, SourceText] = named(area="grass", time="nite")
_NIGHT_WATER: dict[FieldName, SourceText] = named(area="water", time="nite")
NIGHT_ROW: MacroLine = MacroLine("night_mon {level}, {species}")
NIGHT_GRASS_TABLE: Table = _declare_part_table("wild/{label}_night.asm", "def_night {label}, {lead}",
                                               NIGHT_ROW)
NIGHT_PATH: AsmPath = AsmPath("wild/Grove_night.asm")
NIGHT_LINES: AsmLines = ("\tdef_night Grove, HOOTHOOT", "\tnight_mon 4, HOOTHOOT")
TIMED_PARTS: tuple[ConcatPart, ...] = (
    (GRASS, _MORNING_GRASS), (NIGHT_GRASS_TABLE, _NIGHT_GRASS), (WATER, _NIGHT_WATER))
TIMED_FILES: FileLines = {**FILES, NIGHT_PATH: NIGHT_LINES}
NIGHT_GRASS_ENTRY: int = 2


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


def build_concat(*parts: ConcatPart) -> Concat:
    """The `Concat` of `parts`, of the grass part and then the water part when none is given."""
    given: tuple[ConcatPart, ...] = parts or (GRASS_PART, WATER_PART)
    return need_done(lambda: Concat(*given), "declaring the Concat")


def read_concat(concat: Concat, tree: LoadedTree, map: MapLabel = MAP) -> list[MappedFields]:
    return need_done(lambda: concat.read_entries(tree, map), f"reading {map}")


def need_lines(tree: LoadedTree, path: AsmPath, expected: AsmLines) -> None:
    """The file holds the `expected` lines, its last line break included."""
    found: list[str] = tree.read_file(path).render_text().split("\n")
    wanted: list[str] = [*expected, ""]
    need(found == wanted, f"{path} holds {found}, expected {wanted}")


def apply_edit(tree: LoadedTree, edit: Callable[[], list[FilePatch]], action: str) -> None:
    patches: list[FilePatch] = need_done(edit, action)
    need_done(lambda: apply_file_patches(tree, patches), f"applying the patches of {action}")


def need_both_files(tree: LoadedTree, grass: AsmLines, water: AsmLines) -> None:
    need_lines(tree, GRASS_PATH, grass)
    need_lines(tree, WATER_PATH, water)


def need_change_leaves(index: int, changed: FieldValues, grass: AsmLines,
                       water: AsmLines) -> None:
    """Changing the entry `index` leaves the grass and water files holding these lines."""
    concat: Concat = build_concat()
    with load_files(FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[index]
        apply_edit(tree, lambda: concat.patch_to_change(tree, entry, changed),
                   f"changing {dict(changed)}")
        need_both_files(tree, grass, water)


def need_removal_leaves(index: int, grass: AsmLines, water: AsmLines) -> None:
    concat: Concat = build_concat()
    with load_files(FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[index]
        apply_edit(tree, lambda: concat.patch_to_remove(tree, entry), "removing the entry")
        need_both_files(tree, grass, water)


def need_addition_leaves(values: FieldValues, grass: AsmLines,
                         water: AsmLines) -> None:
    concat: Concat = build_concat()
    with load_files(FILES) as tree:
        apply_edit(tree, lambda: concat.patch_to_add(tree, MAP, values), f"adding {dict(values)}")
        need_both_files(tree, grass, water)


def need_addition_refused(parts: tuple[ConcatPart, ...], files: FileLines, values: FieldValues,
                          *named_values: str) -> None:
    concat: Concat = build_concat(*parts)
    with load_files(files) as tree:
        error: BaseException | None = raised_by(lambda: concat.patch_to_add(tree, MAP, values))
    need_raised(error, MappingRefused, f"adding {dict(values)}", *named_values)


def need_declaration_refused(*parts: ConcatPart) -> None:
    error: BaseException | None = raised_by(lambda: Concat(*parts))
    fixed: list[FieldValues] = [values for _, values in parts]
    need_raised(error, ValueError, f"declaring parts that fix {fixed}")


# ------------------------------------------------------------------- reading

def add_fixed_values(entries: Sequence[MappedFields], fixed: FieldValues) -> list[MappedFields]:
    """`entries`, each holding the `fixed` values beside its own."""
    held: list[MappedFields] = []
    for entry in entries:
        values: FieldValues = {**entry.values, **fixed}
        with_fixed: MappedFields = replace(entry, values=values)
        held.append(with_fixed)
    return held

@expected_failure("the entries of the parts come one part after the other, with its fixed values")
def test_the_entries_follow_the_parts_and_hold_their_fixed_values() -> None:
    concat: Concat = build_concat()
    with load_files(FILES) as tree:
        found: list[MappedFields] = read_concat(concat, tree)
        of_grass: list[MappedFields] = GRASS.read_entries(tree, MAP)
        of_water: list[MappedFields] = WATER.read_entries(tree, MAP)
    in_grass: list[MappedFields] = add_fixed_values(of_grass, IN_GRASS)
    in_water: list[MappedFields] = add_fixed_values(of_water, IN_WATER)
    expected: list[MappedFields] = [*in_grass, *in_water]
    need(found == expected, f"read {found}, expected {expected}")


@expected_failure("the parts are read in the order they are given")
def test_the_parts_are_read_in_the_order_given() -> None:
    concat: Concat = build_concat(WATER_PART, GRASS_PART)
    with load_files(FILES) as tree:
        entries: list[MappedFields] = read_concat(concat, tree)
    found: list[AsmPath] = [entry.path for entry in entries]
    expected: list[AsmPath] = [WATER_PATH, WATER_PATH, GRASS_PATH, GRASS_PATH]
    need(found == expected, f"read {found}, expected {expected}")


@expected_failure("a single part is a Concat, and its entries hold every field it fixes")
def test_an_entry_holds_every_field_its_part_fixes() -> None:
    night_part: ConcatPart = (NIGHT_GRASS_TABLE, _NIGHT_GRASS)
    concat: Concat = build_concat(night_part)
    with load_files(TIMED_FILES) as tree:
        entries: list[MappedFields] = read_concat(concat, tree)
    found: list[FieldValues] = [entry.values for entry in entries]
    expected: list[FieldValues] = [
        named(level="4", species="HOOTHOOT", area="grass", time="nite")]
    need(found == expected, f"read {found}, expected {expected}")


@expected_failure("the mapped fields are those of every part and the fixed ones")
def test_the_mapped_fields_are_those_of_every_part_and_the_fixed_ones() -> None:
    concat: Concat = build_concat()
    found: frozenset[FieldName] = need_done(concat.list_mapped_fields, "listing the fields")
    expected: frozenset[FieldName] = frozenset({_LEVEL, _SPECIES, _FORM, _AREA})
    need(found == expected, f"the fields are {sorted(found)}, expected {sorted(expected)}")


@expected_failure("a row that cannot be read keeps its place and holds no values, fixed ones "
                  "included")
def test_a_problem_entry_keeps_its_place_and_holds_no_values() -> None:
    concat: Concat = build_concat(WATER_PART, GRASS_PART)
    files: FileLines = {**FILES, WATER_PATH: BROKEN_WATER_LINES}
    with load_files(files) as tree:
        entries: list[MappedFields] = read_concat(concat, tree)
        own: MappedFields = WATER.read_entries(tree, MAP)[SECOND_ROW]
    need(len(entries) == ENTRY_COUNT, f"read {entries}")
    broken: MappedFields = entries[SECOND_ROW]
    need(broken == own, f"read {broken}, expected {own}")
    need(bool(broken.problem) and not broken.values, f"read {broken}")


@expected_failure("a part that cannot be read makes the whole read raise")
def test_a_part_that_cannot_be_read_makes_the_read_raise() -> None:
    for missing in (GRASS_PATH, WATER_PATH):
        files: FileLines = {path: lines for path, lines in FILES.items() if path != missing}
        concat: Concat = build_concat()
        with load_files(files) as tree:
            error: BaseException | None = raised_by(lambda: concat.read_entries(tree, MAP))
        need_raised(error, Unreadable, f"reading without {missing}", str(missing))


# ---------------------------------------------------- an edit reaches its part

@expected_failure("a change reaches the file of the entry's part, through that part, and no other")
def test_a_change_reaches_the_file_of_its_part_alone() -> None:
    species: FieldValues = named(species="SEEL")
    need_change_leaves(FIRST_GRASS_ENTRY, species,
                       ("\tdef_grass Grove, SEEL", "\tgrass_mon 2, SEEL", GRASS_LINES[2]), WATER_LINES)
    need_change_leaves(FIRST_WATER_ENTRY, species, GRASS_LINES,
                       ("\tdef_water Grove, SEEL", "\twater_mon 10, SEEL", WATER_LINES[2]))


@expected_failure("a change writes the columns of the changed argument and nothing else")
def test_a_change_writes_the_changed_columns_alone() -> None:
    level: FieldValues = named(level="13")
    need_change_leaves(SECOND_GRASS_ENTRY, level,
                       (*GRASS_LINES[:2], "\tgrass_mon  13 ,   RATTATA   ; common"), WATER_LINES)
    need_change_leaves(SECOND_WATER_ENTRY, level, GRASS_LINES,
                       (*WATER_LINES[:2], "\twater_mon  13 ,   TENTACRUEL   ; rare"))


@expected_failure("a removal reaches the file of the entry's part, through that part, and no other")
def test_a_removal_reaches_the_file_of_its_part_alone() -> None:
    need_removal_leaves(FIRST_GRASS_ENTRY, ("\tdef_grass Grove, RATTATA", GRASS_LINES[2]), WATER_LINES)
    need_removal_leaves(FIRST_WATER_ENTRY, GRASS_LINES,
                        ("\tdef_water Grove, TENTACRUEL", WATER_LINES[2]))


@expected_failure("an addition goes to the part its fixed value names, which does not see it")
def test_an_addition_goes_to_the_part_its_fixed_value_names() -> None:
    in_grass: FieldValues = named(area="grass", level="7", species="SENTRET")
    need_addition_leaves(in_grass, (*GRASS_LINES, "\tgrass_mon 7, SENTRET"), WATER_LINES)
    in_water: FieldValues = named(area="water", level="20", species="GOLDEEN")
    need_addition_leaves(in_water, GRASS_LINES, (*WATER_LINES, "\twater_mon 20, GOLDEEN"))


@expected_failure("the fixed value of an addition is taken without the spaces around it")
def test_an_addition_takes_a_padded_fixed_value() -> None:
    values: FieldValues = named(area=" water\t", level="20", species="GOLDEEN")
    need_addition_leaves(values, GRASS_LINES, (*WATER_LINES, "\twater_mon 20, GOLDEEN"))


class GivenToPart(NamedTuple):
    entry: MappedFields
    changed: FieldValues | None               # None for a removal


class RecordingPart(EntityFieldMapping):
    """Passes everything on to a table, and records the lines it reads and what each edit of an
    entry is given."""

    def __init__(self, table: EntityFieldMapping) -> None:
        self._table: EntityFieldMapping = table
        self.given: list[GivenToPart] = []
        self.read_lines: set[LineId] = set()

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self._table.list_mapped_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        entries: list[MappedFields] = self._table.read_entries(files, map)
        self.read_lines.update(entry.line for entry in entries)
        return entries

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        return self._table.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        record: GivenToPart = GivenToPart(entry, changed)
        self.given.append(record)
        return self._table.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        record: GivenToPart = GivenToPart(entry, None)
        self.given.append(record)
        return self._table.patch_to_remove(files, entry)


@expected_failure("a part is given its own entry, and the changes without the fixed fields")
def test_a_part_is_given_the_entry_and_the_changes_without_the_fixed_fields() -> None:
    recording: RecordingPart = RecordingPart(WATER)
    recorded_part: ConcatPart = (recording, IN_WATER)
    concat: Concat = build_concat(GRASS_PART, recorded_part)
    changed: FieldValues = named(area="water", level="13")
    with load_files(FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[SECOND_WATER_ENTRY]
        own: MappedFields = WATER.read_entries(tree, MAP)[SECOND_ROW]
        need_done(lambda: concat.patch_to_change(tree, entry, changed), "changing the level")
        need_done(lambda: concat.patch_to_remove(tree, entry), "removing the entry")
    level: FieldValues = named(level="13")
    expected: list[GivenToPart] = [GivenToPart(own, level), GivenToPart(own, None)]
    need(recording.given == expected, f"the part was given {recording.given}, not {expected}")


# ------------------------------------------------------------- the fixed field

@expected_failure("the fixed value an entry holds is no change")
def test_the_fixed_value_an_entry_holds_gives_no_patch() -> None:
    concat: Concat = build_concat()
    with load_files(FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[SECOND_WATER_ENTRY]
        held: tuple[FieldValues, ...] = (named(area="water"), named(area=" water "), entry.values)
        for changed in held:
            patches: list[FilePatch] = need_done(
                lambda: concat.patch_to_change(tree, entry, changed), f"changing {dict(changed)}")
            need(patches == [], f"changing to {dict(changed)} gives {patches}")


@expected_failure("a restated fixed value is dropped and the other changes are written")
def test_a_restated_fixed_value_leaves_the_other_changes_to_be_written() -> None:
    changed: FieldValues = named(area="water\t", level="13")
    need_change_leaves(SECOND_WATER_ENTRY, changed, GRASS_LINES,
                       (*WATER_LINES[:2], "\twater_mon  13 ,   TENTACRUEL   ; rare"))


@expected_failure("a change does not move an entry to another part")
def test_a_fixed_field_changed_to_another_value_is_refused() -> None:
    concat: Concat = build_concat()
    refused: tuple[FieldValues, ...] = (named(area="grass"), named(area="cave"), named(area=""),
                                        named(area="grass", level="13"))
    with load_files(FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[SECOND_WATER_ENTRY]
        for changed in refused:
            error: BaseException | None = raised_by(
                lambda: concat.patch_to_change(tree, entry, changed))
            need_raised(error, MappingRefused, f"changing {dict(changed)}", "area")


@expected_failure("an addition that does not say its part is refused, naming the parts' values")
def test_an_addition_without_a_fixed_value_of_a_part_is_refused() -> None:
    refused: tuple[FieldValues, ...] = (
        named(level="7", species="SENTRET"), named(area="cave", level="7", species="SENTRET"),
        named(area="", level="7", species="SENTRET"))
    for values in refused:
        need_addition_refused((GRASS_PART, WATER_PART), FILES, values, "grass", "water")


@expected_failure("an entry that cannot be read is not changed: no part can be told")
def test_a_problem_entry_is_not_changed() -> None:
    concat: Concat = build_concat()
    files: FileLines = {**FILES, WATER_PATH: BROKEN_WATER_LINES}
    with load_files(files) as tree:
        entry: MappedFields = read_concat(concat, tree)[SECOND_WATER_ENTRY]
        refused: tuple[FieldValues, ...] = (named(level="13"), named(area="water"), named())
        for changed in refused:
            error: BaseException | None = raised_by(
                lambda: concat.patch_to_change(tree, entry, changed))
            need_raised(error, MappingRefused, f"changing {dict(changed)}", entry.problem)


@expected_failure("an entry that cannot be read is not removed: no part can be told")
def test_a_problem_entry_is_not_removed() -> None:
    concat: Concat = build_concat()
    files: FileLines = {**FILES, WATER_PATH: BROKEN_WATER_LINES}
    with load_files(files) as tree:
        entry: MappedFields = read_concat(concat, tree)[SECOND_WATER_ENTRY]
        error: BaseException | None = raised_by(lambda: concat.patch_to_remove(tree, entry))
    need_raised(error, MappingRefused, "removing a problem entry", entry.problem)


# ------------------------------------------------- the change check over parts

@expected_failure("the change check reads back the row of its own file, though another part's "
                  "file holds a line of the same id")
def test_every_row_is_changed_back_where_two_files_share_line_ids() -> None:
    grass_path: AsmPath = AsmPath(f"wild/{UNREAD_MAP}_grass.asm")
    water_path: AsmPath = AsmPath(f"wild/{UNREAD_MAP}_water.asm")
    grass: AsmLines = ("\tdef_grass Thicket, ODDISH", "\tgrass_mon 2, ODDISH")
    water: AsmLines = ("\tdef_water Thicket, SEEL", "\twater_mon 10, SEEL")
    concat: Concat = build_concat()
    files: FileLines = {grass_path: grass, water_path: water}
    with load_files(files) as tree:
        entries: list[MappedFields] = read_concat(concat, tree, UNREAD_MAP)
        need(len({entry.line for entry in entries}) == 1 and len(entries) == 2,
             f"the two rows do not share a line id: {entries}")
        failures: list[str] = need_done(
            lambda: checks.check_change_round_trip(concat, tree, [UNREAD_MAP]), "checking")
    need(not failures, f"failures: {failures}")


@expected_failure("the add and remove check sees the added row, though a row of another part's "
                  "file has the id it gets")
def test_every_row_survives_add_and_remove_where_an_added_row_gets_a_taken_id() -> None:
    grass_path: AsmPath = AsmPath(f"wild/{UNGROWN_MAP}_grass.asm")
    water_path: AsmPath = AsmPath(f"wild/{UNGROWN_MAP}_water.asm")
    grass: AsmLines = ("\tdef_grass Copse, ODDISH", "\tgrass_mon 2, ODDISH")
    water: AsmLines = ("\tdef_water Copse, SEEL", "\twater_mon 10, SEEL", "\twater_mon 11, SEEL",
                       "\twater_mon 12, SEEL", "\twater_mon 13, SEEL", "\twater_mon 14, SEEL")
    recording: RecordingPart = RecordingPart(GRASS)
    recorded_part: ConcatPart = (recording, IN_GRASS)
    concat: Concat = build_concat(recorded_part, WATER_PART)
    files: FileLines = {grass_path: grass, water_path: water}
    with load_files(files) as tree:
        entries: list[MappedFields] = read_concat(concat, tree, UNGROWN_MAP)
        grass_before: set[LineId] = set(recording.read_lines)
        water_lines: set[LineId] = {entry.line for entry in entries if entry.path == water_path}
        failures: list[str] = need_done(
            lambda: checks.check_round_trip(concat, tree, [UNGROWN_MAP]), "checking")
    added: set[LineId] = recording.read_lines - grass_before
    need(bool(added) and added <= water_lines,
         f"the added rows got the ids {added}, the water rows have {water_lines}")
    need(not failures, f"failures: {failures}")


# ------------------------------------------------------- two fields that tell

@expected_failure("a part is told by all of its fixed values")
def test_an_edit_goes_to_the_part_that_holds_all_the_fixed_values() -> None:
    concat: Concat = build_concat(*TIMED_PARTS)
    level: FieldValues = named(level="9")
    added: FieldValues = named(area="grass", time="nite", level="6", species="SPINARAK")
    with load_files(TIMED_FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[NIGHT_GRASS_ENTRY]
        apply_edit(tree, lambda: concat.patch_to_change(tree, entry, level), "changing the level")
        apply_edit(tree, lambda: concat.patch_to_add(tree, MAP, added), "adding at night")
        need_both_files(tree, GRASS_LINES, WATER_LINES)
        need_lines(tree, NIGHT_PATH, ("\tdef_night Grove, HOOTHOOT", "\tnight_mon 9, HOOTHOOT",
                                      "\tnight_mon 6, SPINARAK"))


@expected_failure("an addition is refused when no part holds all of its fixed values")
def test_an_addition_no_part_holds_all_the_values_of_is_refused() -> None:
    refused: tuple[FieldValues, ...] = (
        named(area="water", time="morn", level="7", species="SENTRET"),
        named(area="grass", level="7", species="SENTRET"),
        named(time="nite", level="7", species="SENTRET"))
    for values in refused:
        need_addition_refused(TIMED_PARTS, TIMED_FILES, values, "grass", "water", "morn", "nite")


@expected_failure("neither of two fixed fields is changed")
def test_neither_of_two_fixed_fields_is_changed() -> None:
    concat: Concat = build_concat(*TIMED_PARTS)
    refused: tuple[FieldValues, ...] = (named(area="water"), named(time="morn"))
    with load_files(TIMED_FILES) as tree:
        entry: MappedFields = read_concat(concat, tree)[NIGHT_GRASS_ENTRY]
        for changed in refused:
            error: BaseException | None = raised_by(
                lambda: concat.patch_to_change(tree, entry, changed))
            need_raised(error, MappingRefused, f"changing {dict(changed)}", *changed)


# --------------------------------------------------------------- declarations

@expected_failure("a Concat needs a part")
def test_a_concat_of_no_part_is_refused() -> None:
    need_declaration_refused()


@expected_failure("a part has to fix a field")
def test_a_part_that_fixes_nothing_is_refused() -> None:
    nothing: dict[FieldName, SourceText] = named()
    fixing_nothing: ConcatPart = (GRASS, nothing)
    need_declaration_refused(fixing_nothing)


@expected_failure("every part fixes the same field names")
def test_parts_that_fix_different_fields_are_refused() -> None:
    other_name: dict[FieldName, SourceText] = named(place="water")
    one_more: dict[FieldName, SourceText] = named(area="water", time="nite")
    nothing: dict[FieldName, SourceText] = named()
    for second in (other_name, one_more, nothing):
        differing: ConcatPart = (WATER, second)
        need_declaration_refused(GRASS_PART, differing)
        need_declaration_refused(differing, GRASS_PART)


@expected_failure("two parts with the same fixed values cannot be told apart")
def test_two_parts_with_the_same_fixed_values_are_refused() -> None:
    repeated: ConcatPart = (WATER, IN_GRASS)
    need_declaration_refused(GRASS_PART, repeated)
    repeated_later: ConcatPart = (NIGHT_GRASS_TABLE, IN_GRASS)
    need_declaration_refused(GRASS_PART, WATER_PART, repeated_later)
    reordered: dict[FieldName, SourceText] = named(time="nite", area="grass")
    night_part: ConcatPart = (NIGHT_GRASS_TABLE, _NIGHT_GRASS)
    reordered_part: ConcatPart = (GRASS, reordered)
    need_declaration_refused(night_part, reordered_part)


@expected_failure("a part may not map a field that the parts fix")
def test_a_part_that_maps_a_fixed_field_is_refused() -> None:
    low: dict[FieldName, SourceText] = named(level="5")
    high: dict[FieldName, SourceText] = named(level="9")
    mapping_it: ConcatPart = (GRASS, low)
    other_head: MacroLine = MacroLine("def_other {label}")
    other_row: MacroLine = MacroLine("other_mon {species}")
    other: Table = Table(file="wild/other.asm", head=other_head, rows=(other_row,))
    free_of_it: ConcatPart = (other, high)
    need_declaration_refused(mapping_it, free_of_it)
    need_declaration_refused(free_of_it, mapping_it)


# --------------------------------------------------------------- real trees

TREE_FOLDERS: dict[TreeName, str] = {
    "vanilla": "pokecrystal", "polished": "polishedcrystal", "prism": "pokeprism",
}
_RAW_HEAD: re.Pattern[str] = re.compile(
    r"\t(?:def_grass_wildmons|def_water_wildmons|map_id|wildmap) +(?P<constant>\w+)\b.*")
_RAW_END: re.Pattern[str] = re.compile(r"(?:\t(?:end_\w+|endwildmap|db -1)\b|\w+:).*")
#: A row of a wild block: a level, a species and maybe a form. A rates line has no species.
_RAW_ROW: re.Pattern[str] = re.compile(
    r"\t(?:db|wildmon) +(?P<level>[^,;]+), (?P<species>[A-Z]\w*)(?:, (?P<form>[A-Z]\w*))?"
    r"[ \t]*(?:;.*)?")


class WildRow(NamedTuple):
    area: SourceText
    path: AsmPath
    number: int
    level: SourceText
    species: SourceText
    form: SourceText | None


class NamedMap(NamedTuple):
    tree_name: TreeName
    map: MapLabel
    constant: SourceText
    row_counts: dict[WildArea, int]           # of every area the tree has a table for


GRASS_ROW_COUNT: int = 21
WATER_ROW_COUNT: int = 3
_CRYSTAL_ROUTE_COUNTS: dict[WildArea, int] = {
    "grass": GRASS_ROW_COUNT, "water": WATER_ROW_COUNT, "swarm": GRASS_ROW_COUNT}
_ORANGE_ROUTE_COUNTS: dict[WildArea, int] = {"grass": GRASS_ROW_COUNT, "water": 0, "swarm": 0}
_PRISM_RIDGE_COUNTS: dict[WildArea, int] = {"grass": GRASS_ROW_COUNT, "water": WATER_ROW_COUNT}

_ROUTE_35: MapLabel = MapLabel("Route35")
_ROUTE_35_CONSTANT: SourceText = SourceText("ROUTE_35")
VANILLA_ROUTE: NamedMap = NamedMap("vanilla", _ROUTE_35, _ROUTE_35_CONSTANT, _CRYSTAL_ROUTE_COUNTS)
POLISHED_ROUTE: NamedMap = NamedMap("polished", _ROUTE_35, _ROUTE_35_CONSTANT,
                                    _CRYSTAL_ROUTE_COUNTS)
_ROUTE_49: MapLabel = MapLabel("Route49")
_ROUTE_49_CONSTANT: SourceText = SourceText("ROUTE_49")
POLISHED_ORANGE_ROUTE: NamedMap = NamedMap("polished", _ROUTE_49, _ROUTE_49_CONSTANT,
                                           _ORANGE_ROUTE_COUNTS)
_CAPER_RIDGE: MapLabel = MapLabel("CaperRidge")
_CAPER_RIDGE_CONSTANT: SourceText = SourceText("CAPER_RIDGE")
PRISM_RIDGE: NamedMap = NamedMap("prism", _CAPER_RIDGE, _CAPER_RIDGE_CONSTANT, _PRISM_RIDGE_COUNTS)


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


def list_raw_rows_of_file(root: Path, name: str, area: WildArea,
                          constant: SourceText) -> list[WildRow]:
    """The rows of the file that stand under a head of `constant`."""
    found: list[WildRow] = []
    under: SourceText | None = None
    of_area: SourceText = SourceText(area)
    path: AsmPath = AsmPath(name)
    text: str = (root / name).read_text("utf-8")
    for number, line in enumerate(text.split("\n"), start=1):
        head: re.Match[str] | None = _RAW_HEAD.fullmatch(line)
        row: re.Match[str] | None = _RAW_ROW.fullmatch(line)
        if head is not None:
            under = SourceText(head["constant"])
        elif _RAW_END.fullmatch(line):
            under = None
        elif row is not None and under == constant:
            level: SourceText = SourceText(row["level"].strip())
            species: SourceText = SourceText(row["species"])
            form: SourceText | None = SourceText(row["form"]) if row["form"] else None
            wild_row: WildRow = WildRow(of_area, path, number, level, species, form)
            found.append(wild_row)
    return found


def list_raw_rows(wanted: NamedMap) -> list[WildRow]:
    """The rows under the map's constant, area by area, as many as the map is known to have."""
    root: Path = require_root(wanted.tree_name)
    found: list[WildRow] = []
    for area, count in wanted.row_counts.items():
        of_area: list[WildRow] = []
        for name in WILD_TABLES[wanted.tree_name][area].files:
            of_file: list[WildRow] = list_raw_rows_of_file(root, name, area, wanted.constant)
            of_area.extend(of_file)
        need(len(of_area) == count,
             f"the oracle found {len(of_area)} {area} rows of {wanted.constant}, not {count}")
        found.extend(of_area)
    return found


def build_wild_concat(wanted: NamedMap) -> Concat:
    parts: list[ConcatPart] = []
    for area in wanted.row_counts:
        fixed: FieldValues = named(area=area)
        part: ConcatPart = (WILD_TABLES[wanted.tree_name][area], fixed)
        parts.append(part)
    return build_concat(*parts)


def describe_wild_row(tree: LoadedTree, entry: MappedFields) -> WildRow:
    line: Line = tree.read_file(entry.path).find_line(entry.line)
    values: FieldValues = entry.values
    return WildRow(values[_AREA], entry.path, line.number, values[_LEVEL], values[_SPECIES],
                   values.get(_FORM))


def need_entries_match_files(wanted: NamedMap) -> None:
    raw: list[WildRow] = list_raw_rows(wanted)
    concat: Concat = build_wild_concat(wanted)
    tree: LoadedTree = load_tree(wanted.tree_name)
    entries: list[MappedFields] = read_concat(concat, tree, wanted.map)
    problems: list[str] = [entry.problem for entry in entries if entry.problem]
    need(not problems, f"problems: {problems[:3]}")
    found: list[WildRow] = [describe_wild_row(tree, entry) for entry in entries]
    need(found == raw, f"read {len(found)} rows, not the {len(raw)} of the files: {found[:3]}")


def need_every_row_changed_back(wanted: NamedMap) -> None:
    concat: Concat = build_wild_concat(wanted)
    tree: LoadedTree = load_tree(wanted.tree_name)
    entries: list[MappedFields] = read_concat(concat, tree, wanted.map)
    expected: int = sum(wanted.row_counts.values())
    need(len(entries) == expected, f"read {len(entries)} rows to check, not {expected}")
    failures: list[str] = need_done(
        lambda: checks.check_change_round_trip(concat, tree, [wanted.map]),
        f"checking {wanted.map}")
    need(not failures, f"{len(failures)} failures, the first: {failures[:3]}")


@expected_failure("vanilla's grass, water and swarm rows of a map are read one area after another")
def test_the_wild_rows_of_a_vanilla_map_are_those_of_the_files() -> None:
    need_entries_match_files(VANILLA_ROUTE)


@expected_failure("polished's grass, water and swarm rows of a map are read one area after another")
def test_the_wild_rows_of_a_polished_map_are_those_of_the_files() -> None:
    need_entries_match_files(POLISHED_ROUTE)


@expected_failure("a map of polished's orange files has its grass rows and no other")
def test_the_wild_rows_of_a_polished_orange_map_are_those_of_the_files() -> None:
    need_entries_match_files(POLISHED_ORANGE_ROUTE)


@expected_failure("a Prism map's grass and water rows are read from two regions' files")
def test_the_wild_rows_of_a_prism_map_are_those_of_the_files() -> None:
    need_entries_match_files(PRISM_RIDGE)


@expected_failure("every wild row of a vanilla map survives a change through the Concat")
def test_every_wild_row_of_a_vanilla_map_survives_a_change() -> None:
    need_every_row_changed_back(VANILLA_ROUTE)


@expected_failure("every wild row of a polished map survives a change through the Concat")
def test_every_wild_row_of_a_polished_map_survives_a_change() -> None:
    need_every_row_changed_back(POLISHED_ROUTE)


@expected_failure("every wild row of a polished orange map survives a change through the Concat")
def test_every_wild_row_of_a_polished_orange_map_survives_a_change() -> None:
    need_every_row_changed_back(POLISHED_ORANGE_ROUTE)


@expected_failure("every wild row of a Prism map survives a change through the Concat")
def test_every_wild_row_of_a_prism_map_survives_a_change() -> None:
    need_every_row_changed_back(PRISM_RIDGE)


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
