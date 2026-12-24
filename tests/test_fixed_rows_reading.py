#!/usr/bin/env python3
"""A `FixedRowTable` reading a map's block of a fixed number of rows, found by the map's constant.

The hermetic half writes a head file and the tables' files into a temporary directory and pins how
the constant is found, which block is the map's, where it ends, which lines are rows, what a row's
position says and what makes a block or a table unreadable.

The real half reads the wild tables of every map of the three pinned trees, and compares the lines
and arguments of the entries with the rows a regular expression finds in the raw files.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_fixed_rows_reading.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_fixed_rows_reading.py --runxfail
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
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel, Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.fixed_rows.fixed_row_table import FixedRowTable  # noqa: E402
from crystal_studio_sdk.mappings.fixed_rows.map_constants import (  # noqa: E402
    HeadConstants,
    MapConstants,
)
from crystal_studio_sdk.mappings.mapping import MappedFields, build_problem_entry  # noqa: E402
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree, ParsedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("wild_declarations")
WILD_TABLES: dict[TreeName, TreeWildTables] = _declarations.WILD_TABLES

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .wild_declarations import TreeName, TreeWildTables, WildArea

TestFn = Callable[[], None]
Result = TypeVar("Result")
LineNumbers = list[int]
AsmLines = tuple[str, ...]

MappedNames = frozenset[FieldName]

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


def holds_part(message: str, part: str) -> bool:
    if not part.isdigit():
        return part in message
    return re.search(rf"\b{part}\b", message) is not None


def need_raised(error: BaseException | None, kind: type[Exception], action: str,
                *parts: str) -> None:
    """`error` is a `kind` whose message holds every one of `parts`, a number as a whole one."""
    need(isinstance(error, kind), f"{action} raised {error!r}, not {kind.__name__}")
    message: str = str(error)
    missing: list[str] = [part for part in parts if not holds_part(message, part)]
    need(not missing, f"{action}: the message {message!r} does not name {missing}")


# ----------------------------------------------------------------- test data

BORDER: FieldName = FieldName("border")
CONSTANT: FieldName = FieldName("const")
FORM: FieldName = FieldName("form")
LEVEL: FieldName = FieldName("level")
SPECIES: FieldName = FieldName("species")

MAP: MapLabel = MapLabel("Grove")
OTHER_MAP: MapLabel = MapLabel("Meadow")
#: Named by the constant of `MAP`.
TWIN_MAP: MapLabel = MapLabel("GroveDark")
UNKNOWN_MAP: MapLabel = MapLabel("Absent")
HEADS_PATH: AsmPath = AsmPath("data/maps/attributes.asm")
HEADS: AsmLines = (
    "\tmap_attributes Grove, GROVE, $05",
    "\tmap_attributes Meadow, MEADOW, $07",
    "\tmap_attributes GroveDark, GROVE, $05",
)

GROVE_CONSTANT: SourceText = SourceText("GROVE")
MEADOW_CONSTANT: SourceText = SourceText("MEADOW")
MEADOW_BORDER: SourceText = SourceText("$07")
GRASS: FixedRowTable = WILD_TABLES["vanilla"]["grass"]
WATER: FixedRowTable = WILD_TABLES["vanilla"]["water"]
SWARM: FixedRowTable = WILD_TABLES["vanilla"]["swarm"]
POLISHED_WATER: FixedRowTable = WILD_TABLES["polished"]["water"]
PRISM_WATER: FixedRowTable = WILD_TABLES["prism"]["water"]
FIRST_WATER: AsmPath = AsmPath("data/wild/johto_water.asm")
SECOND_WATER: AsmPath = AsmPath("data/wild/kanto_water.asm")
FIRST_GRASS: AsmPath = AsmPath("data/wild/johto_grass.asm")
SWARM_PATH: AsmPath = AsmPath("data/wild/swarm_grass.asm")

WATER_HEAD: str = "\tdef_water_wildmons GROVE"
OTHER_HEAD: str = "\tdef_water_wildmons MEADOW"
END_WATER: str = "\tend_water_wildmons"
RATE: str = "\tdb 4 percent ; encounter rate"
RATES: str = "\tdb 2 percent, 2 percent, 2 percent"
ROWS: AsmLines = ("\tdb 10, TENTACOOL", "\tdb 12, TENTACRUEL", "\tdb 15, STARYU")
OTHER_ROWS: AsmLines = ("\tdb 20, GOLDEEN", "\tdb 22, SEAKING", "\tdb 24, MAGIKARP")
EXTRA_ROW: str = "\tdb 9, EXTRA"
#: The head on line 1, the rates line on line 2, the rows on lines 3 to 5.
BLOCK: AsmLines = (WATER_HEAD, RATE, *ROWS, END_WATER)
OTHER_BLOCK: AsmLines = (OTHER_HEAD, RATE, *OTHER_ROWS, END_WATER)
ROW_LINES: LineNumbers = [3, 4, 5]
GRASS_ROW_COUNT: int = 21
#: Where the rows of a grass or swarm block stand: under its head and its rates line.
GRASS_ROW_LINES: LineNumbers = list(range(3, 3 + GRASS_ROW_COUNT))
TIMES: tuple[str, ...] = ("morn", "day", "nite")
SLOTS_PER_TIME: int = 7


#: A row shape with a field of its own and a fixed one.
_FIXED_ROD: dict[FieldName, SourceText] = named(rod="OLD")
FISH_ROW: MacroLine = MacroLine("fishmon {hour}, {species}", fixed=_FIXED_ROD)


def list_grass_rows(count: int = GRASS_ROW_COUNT) -> AsmLines:
    """Rows that each hold their own level and species."""
    return tuple(f"\tdb {index + 2}, MON_{index}" for index in range(count))


# ------------------------------------------------------------------- helpers

@contextmanager
def load_files(files: dict[AsmPath, AsmLines]) -> Generator[LoadedTree]:
    """A tree in a temporary directory holding the files of those lines."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        for path, lines in files.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            text: str = "\n".join(lines) + "\n"
            target.write_text(text, "utf-8")
        yield LoadedTree(root)


def build_tree_files(table: FixedRowTable, *contents: AsmLines,
               heads: AsmLines = HEADS) -> dict[AsmPath, AsmLines]:
    """The head file, and each of the table's files holding its share of `contents`, in the
    table's order; a file past them is empty."""
    files: dict[AsmPath, AsmLines] = {HEADS_PATH: heads}
    for index, name in enumerate(table.files):
        lines: AsmLines = contents[index] if index < len(contents) else ()
        files[AsmPath(name)] = lines
    return files


class ReadBlock(NamedTuple):
    entries: list[MappedFields]
    held: dict[AsmPath, AsmFile]

    def numbers(self) -> LineNumbers:
        return [self.held[entry.path].find_line(entry.line).number for entry in self.entries]

    def paths(self) -> set[AsmPath]:
        return {entry.path for entry in self.entries}


def read_files(table: FixedRowTable, files: dict[AsmPath, AsmLines],
               map: MapLabel = MAP) -> ReadBlock:
    with load_files(files) as tree:
        entries: list[MappedFields] = need_done(lambda: table.read_entries(tree, map),
                                                f"reading the block of {map}")
        held: dict[AsmPath, AsmFile] = {entry.path: tree.read_file(entry.path)
                                        for entry in entries}
    return ReadBlock(entries, held)


def read_block(table: FixedRowTable, *contents: AsmLines, map: MapLabel = MAP) -> ReadBlock:
    files: dict[AsmPath, AsmLines] = build_tree_files(table, *contents)
    return read_files(table, files, map)


def need_unreadable_files(table: FixedRowTable, files: dict[AsmPath, AsmLines], *parts: str,
                          map: MapLabel = MAP) -> None:
    with load_files(files) as tree:
        error: BaseException | None = raised_by(lambda: table.read_entries(tree, map))
    need_raised(error, Unreadable, f"reading the block of {map}", *parts)


def need_unreadable(table: FixedRowTable, contents: Sequence[AsmLines], *parts: str,
                    map: MapLabel = MAP) -> None:
    files: dict[AsmPath, AsmLines] = build_tree_files(table, *contents)
    need_unreadable_files(table, files, *parts, map=map)


def need_rows(read: ReadBlock, numbers: LineNumbers) -> None:
    """The entries of `read` stand on the lines `numbers`, and none has a problem."""
    problems: list[str] = [entry.problem for entry in read.entries if entry.problem]
    need(not problems, f"read the problems {problems}")
    need(read.numbers() == numbers, f"read lines {read.numbers()}, not {numbers}")


def need_species(read: ReadBlock, *expected: str) -> None:
    found: list[str] = [str(entry.values.get(SPECIES)) for entry in read.entries]
    need(found == list(expected), f"read the species {found}, not {list(expected)}")


# ------------------------------------------------------------ mapped fields

@expected_failure("the mapped fields are those of every row shape and of the positions")
def test_a_fixed_list_maps_the_row_fields_and_the_position_fields() -> None:
    expected: tuple[tuple[FixedRowTable, MappedNames], ...] = (
        (GRASS, frozenset(named(level="", species="", time="", slot=""))),
        (WATER, frozenset(named(level="", species="", slot=""))),
        (POLISHED_WATER, frozenset(named(level="", species="", form="", slot=""))),
    )
    for table, fields in expected:
        found: MappedNames = need_done(table.list_mapped_fields, "listing the fields")
        need(found == fields, f"mapped {sorted(found)}, not {sorted(fields)}")


@expected_failure("a field that one row shape holds, or fixes, is mapped")
def test_every_row_shape_adds_its_fields() -> None:
    both: FixedRowTable = replace(WATER, rows=(*WATER.rows, FISH_ROW))
    found: MappedNames = need_done(both.list_mapped_fields, "listing the fields")
    expected: MappedNames = frozenset(
        named(level="", species="", hour="", rod="", slot=""))
    need(found == expected, f"mapped {sorted(found)}, not {sorted(expected)}")


# -------------------------------------------------------- the map's constant

@expected_failure("the constant of a map is the value of the declared field of its head")
def test_the_head_constants_answer_the_declared_field_of_the_map_head() -> None:
    by_const: MapConstants = WATER.constants
    head: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
    heads: Table = Table(file=HEADS_PATH, head=head, rows=())
    by_border: MapConstants = HeadConstants(heads, BORDER)
    expected: tuple[tuple[MapConstants, MapLabel, SourceText], ...] = (
        (by_const, MAP, GROVE_CONSTANT), (by_const, OTHER_MAP, MEADOW_CONSTANT),
        (by_const, TWIN_MAP, GROVE_CONSTANT), (by_border, OTHER_MAP, MEADOW_BORDER))
    with load_files({HEADS_PATH: HEADS}) as tree:
        for constants, map, text in expected:
            found: SourceText = need_done(lambda: constants.find_constant(tree, map),
                                          f"finding the constant of {map}")
            need(found == text, f"found {found!r} for {map}, not {text!r}")


@expected_failure("a map with no head has no constant and cannot be read")
def test_a_map_with_no_head_is_unreadable() -> None:
    files: dict[AsmPath, AsmLines] = build_tree_files(WATER, BLOCK)
    with load_files(files) as tree:
        error: BaseException | None = raised_by(
            lambda: WATER.constants.find_constant(tree, UNKNOWN_MAP))
    need_raised(error, Unreadable, "finding the constant", str(UNKNOWN_MAP))
    need_unreadable_files(WATER, files, str(UNKNOWN_MAP), map=UNKNOWN_MAP)


#: What a head file says of a head it cannot give the values of.
HEAD_PROBLEM: str = "more than one shape reads this head"


class ProblemHeads(Table):
    """A head-only table whose entry cannot be read."""

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        path: AsmPath = AsmPath(self.file)
        asm_file: AsmFile = files.read_file(path)
        entry: MappedFields = build_problem_entry(map, path, asm_file.lines[0], HEAD_PROBLEM)
        return [entry]


@expected_failure("a head entry with a problem makes the map unreadable, with that problem")
def test_a_head_entry_with_a_problem_is_unreadable_with_that_problem() -> None:
    head: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
    heads: ProblemHeads = ProblemHeads(file=HEADS_PATH, head=head, rows=())
    constants: HeadConstants = HeadConstants(heads, CONSTANT)
    table: FixedRowTable = replace(WATER, constants=constants)
    files: dict[AsmPath, AsmLines] = build_tree_files(table, BLOCK)
    with load_files(files) as tree:
        error: BaseException | None = raised_by(lambda: constants.find_constant(tree, MAP))
    need_raised(error, Unreadable, "finding the constant", HEAD_PROBLEM, f"{HEADS_PATH}:1")
    need_unreadable_files(table, files, HEAD_PROBLEM, f"{HEADS_PATH}:1")


class GivenConstants(MapConstants):
    """Answers one constant for every map."""

    def __init__(self, constant: SourceText) -> None:
        self._constant: SourceText = constant

    def find_constant(self, files: ParsedTree, map: MapLabel) -> SourceText:
        return self._constant


@expected_failure("the block read is the one of the constant the given `MapConstants` answers")
def test_the_block_of_the_constant_the_map_constants_give_is_read() -> None:
    meadow: GivenConstants = GivenConstants(MEADOW_CONSTANT)
    table: FixedRowTable = replace(WATER, constants=meadow)
    files: dict[AsmPath, AsmLines] = {FIRST_WATER: (*BLOCK, *OTHER_BLOCK), SECOND_WATER: ()}
    read: ReadBlock = read_files(table, files)
    need_species(read, "GOLDEEN", "SEAKING", "MAGIKARP")
    need({entry.map for entry in read.entries} == {MAP}, "the entries are not the asked map's")


# ------------------------------------------------------------ finding a block

@expected_failure("a block is found by its constant in whichever file of the table holds it")
def test_a_block_is_found_by_its_constant_in_any_file() -> None:
    cave: AsmLines = ("\tdef_water_wildmons GROVE_CAVE", RATE, *OTHER_ROWS, END_WATER)
    before: AsmLines = (*cave, *OTHER_BLOCK)
    for contents, path, numbers in (((before, BLOCK), SECOND_WATER, ROW_LINES),
                                    ((BLOCK, before), FIRST_WATER, ROW_LINES),
                                    (((*before, *BLOCK), ()), FIRST_WATER, [15, 16, 17])):
        read: ReadBlock = read_block(WATER, *contents)
        need_rows(read, numbers)
        need(read.paths() == {path}, f"read from {read.paths()}, not {path}")
        need_species(read, "TENTACOOL", "TENTACRUEL", "STARYU")


@expected_failure("a map whose constant has no block has no entry")
def test_a_map_with_no_block_has_no_entry() -> None:
    for contents in ((OTHER_BLOCK, ()), ((), ()), (("JohtoWaterWildMons:", "\tdb -1"), ())):
        read: ReadBlock = read_block(WATER, *contents)
        need(read.entries == [], f"read lines {read.numbers()}")


@expected_failure("two blocks of one constant are refused, naming both heads")
def test_two_blocks_of_one_constant_are_unreadable() -> None:
    need_unreadable(WATER, ((*BLOCK, *BLOCK), ()), f"{FIRST_WATER}:1", f"{FIRST_WATER}:7")
    need_unreadable(WATER, (BLOCK, BLOCK), f"{FIRST_WATER}:1", f"{SECOND_WATER}:1")
    need_unreadable(WATER, ((*BLOCK, *BLOCK), BLOCK), f"{FIRST_WATER}:1", f"{FIRST_WATER}:7",
                    f"{SECOND_WATER}:1")


@expected_failure("a head of the table's macro that cannot be read stops every map of the table")
def test_a_head_that_cannot_be_read_is_unreadable() -> None:
    for broken in ("\tdef_water_wildmons GROVE, 2", "\tdef_water_wildmons"):
        need_unreadable(WATER, ((broken, *BLOCK), ()), f"{FIRST_WATER}:1")
        need_unreadable(WATER, (BLOCK, (*OTHER_BLOCK, broken)), f"{SECOND_WATER}:7")
        need_unreadable(WATER, ((broken,), ()), f"{FIRST_WATER}:1", map=OTHER_MAP)


@expected_failure("a head or a row inside a macro definition is never read")
def test_lines_of_a_macro_definition_are_not_read() -> None:
    macro: AsmLines = ("MACRO helper", WATER_HEAD, "\tdef_water_wildmons \\1, \\2", RATE, *ROWS,
                       "ENDM")
    absent: ReadBlock = read_block(WATER, macro)
    need(absent.entries == [], f"read lines {absent.numbers()} of the macro")
    inner: AsmLines = ("MACRO inner", EXTRA_ROW, "ENDM")
    read: ReadBlock = read_block(WATER, (*macro, WATER_HEAD, RATE, *inner, *ROWS, END_WATER))
    need_rows(read, [14, 15, 16])


@expected_failure("a missing file of the table is unreadable, whichever file holds the block")
def test_a_missing_file_of_the_table_is_unreadable() -> None:
    for present, absent in ((FIRST_WATER, SECOND_WATER), (SECOND_WATER, FIRST_WATER)):
        files: dict[AsmPath, AsmLines] = {HEADS_PATH: HEADS, present: BLOCK}
        need_unreadable_files(WATER, files, str(absent))


@expected_failure("a missing head file is unreadable")
def test_a_missing_head_file_is_unreadable() -> None:
    files: dict[AsmPath, AsmLines] = {FIRST_WATER: BLOCK, SECOND_WATER: ()}
    need_unreadable_files(WATER, files, str(HEADS_PATH))


# ---------------------------------------------------------- where it ends

@expected_failure("a macro named in `ends` ends the block")
def test_a_name_of_ends_ends_the_block() -> None:
    read: ReadBlock = read_block(WATER, (*BLOCK, EXTRA_ROW, "\tstray_macro 4"))
    need_rows(read, ROW_LINES)
    heads: AsmLines = ("\tmap_header_2 Grove, GROVE, $9, 0",)
    files: dict[AsmPath, AsmLines] = {AsmPath(name): ("\tendwildmap",) for name in PRISM_WATER.files}
    files[AsmPath("maps/second_map_headers.asm")] = heads
    last: AsmPath = AsmPath(PRISM_WATER.files[-1])
    files[last] = ("\twildmap GROVE", RATE, *ROWS, "\tendwildmap", EXTRA_ROW)
    ended: ReadBlock = read_files(PRISM_WATER, files)
    need_rows(ended, ROW_LINES)


@expected_failure("the next head ends the block")
def test_the_next_head_ends_the_block() -> None:
    rows: AsmLines = list_grass_rows()
    lines: AsmLines = ("\tmap_id GROVE", RATES, *rows, "\tmap_id MEADOW", RATES, *rows)
    read: ReadBlock = read_block(SWARM, lines)
    need_rows(read, GRASS_ROW_LINES)


@expected_failure("the line `end_line` reads ends the block")
def test_the_end_line_ends_the_block() -> None:
    rows: AsmLines = list_grass_rows()
    for end in ("\tdb -1 ; end", "\tdb  -1"):
        lines: AsmLines = ("\tmap_id GROVE", RATES, *rows, end, EXTRA_ROW, "\tstray_macro 4")
        read: ReadBlock = read_block(SWARM, lines)
        need_rows(read, GRASS_ROW_LINES)


@expected_failure("a line of the end line's macro that `end_line` does not read ends nothing")
def test_a_line_the_end_line_does_not_read_ends_no_block() -> None:
    rows: AsmLines = list_grass_rows()
    lines: AsmLines = ("\tmap_id GROVE", RATES, *rows[:4], "\tdb 0", *rows[4:])
    # The one-argument line is a row that cannot be read, so it counts beside the others.
    rows_with_extra: str = str(GRASS_ROW_COUNT + 1)
    need_unreadable(SWARM, (lines,), f"{SWARM_PATH}:1", rows_with_extra, str(GRASS_ROW_COUNT))


@expected_failure("a global label ends the block")
def test_a_global_label_ends_the_block() -> None:
    for label in ("KantoWaterWildMons:", "Other::"):
        read: ReadBlock = read_block(WATER, (WATER_HEAD, RATE, *ROWS, label, EXTRA_ROW))
        need_rows(read, ROW_LINES)


@expected_failure("the end of the file ends the block")
def test_the_end_of_the_file_ends_the_block() -> None:
    read: ReadBlock = read_block(WATER, (WATER_HEAD, RATE, *ROWS))
    need_rows(read, ROW_LINES)


# ----------------------------------------------------------- the rates line

@expected_failure("the rates line is read over: it is no row and no field")
def test_the_skip_line_is_no_row() -> None:
    for rate in (RATE, "\tdb 1", "\tdb 2 percent"):
        read: ReadBlock = read_block(WATER, (WATER_HEAD, rate, *ROWS, END_WATER))
        need_rows(read, ROW_LINES)
    rows: AsmLines = list_grass_rows()
    for rates in (RATES, "\tdb 3, 3, 3"):
        lines: AsmLines = ("\tdef_grass_wildmons GROVE", rates, *rows, "\tend_grass_wildmons")
        grass: ReadBlock = read_block(GRASS, lines)
        need_rows(grass, GRASS_ROW_LINES)


@expected_failure("blank and comment lines are read over, before the rates line too")
def test_blank_and_comment_lines_are_skipped() -> None:
    lines: AsmLines = (WATER_HEAD, "", "; rates", "\t; db 1", RATE, "\t; morn", ROWS[0], "",
                       ROWS[1], "; db 9, GONE", ROWS[2], END_WATER)
    read: ReadBlock = read_block(WATER, lines)
    need_rows(read, [7, 9, 11])


@expected_failure("only the first code line is the rates line")
def test_a_second_rates_line_is_counted_as_a_row() -> None:
    need_unreadable(WATER, ((WATER_HEAD, RATE, RATE, *ROWS, END_WATER),), f"{FIRST_WATER}:1",
                    "4", "3")


@expected_failure("with a rates line declared, a block that opens with anything else is refused")
def test_a_block_with_no_rates_line_is_unreadable() -> None:
    head: AsmLines = ("; one", "; two", "; three", "; four", "; five", "; six", WATER_HEAD)
    need_unreadable(WATER, ((*head, "\t; rates", *ROWS, END_WATER),), f"{FIRST_WATER}:9")
    need_unreadable(WATER, ((*head, END_WATER),), f"{FIRST_WATER}:7")


@expected_failure("with no rates line declared, the first code line is a row")
def test_a_table_with_no_skip_reads_its_first_line_as_a_row() -> None:
    bare: FixedRowTable = replace(WATER, skip=None)
    read: ReadBlock = read_block(bare, (WATER_HEAD, *ROWS, END_WATER))
    need_rows(read, [2, 3, 4])


# ------------------------------------------------------------------ the rows

@expected_failure("`time` and `slot` of a row are told by its position, and have no span")
def test_each_row_holds_the_time_and_slot_of_its_position() -> None:
    rows: AsmLines = list_grass_rows()
    day_start: int = SLOTS_PER_TIME
    nite_start: int = day_start + SLOTS_PER_TIME
    commented: AsmLines = ("\t; morn", *rows[:day_start], "\t; day", *rows[day_start:nite_start],
                           "\t; nite", *rows[nite_start:])
    lines: AsmLines = ("\tdef_grass_wildmons GROVE", RATES, *commented, "\tend_grass_wildmons")
    read: ReadBlock = read_block(GRASS, lines)
    need(len(read.entries) == GRASS_ROW_COUNT, f"read {len(read.entries)} rows")
    for index, entry in enumerate(read.entries):
        time_of_day: str = TIMES[index // SLOTS_PER_TIME]
        slot: str = str(index % SLOTS_PER_TIME)
        expected: FieldValues = named(level=str(index + 2), species=f"MON_{index}",
                                      time=time_of_day, slot=slot)
        need(dict(entry.values) == expected, f"row {index} holds {dict(entry.values)}")
        need(set(entry.spans) == set(named(level="", species="")),
             f"row {index} has spans for {sorted(entry.spans)}")


@expected_failure("an entry holds its row's stripped values, their spans and its shape")
def test_an_entry_holds_the_values_of_its_row_and_their_spans() -> None:
    lines: AsmLines = (WATER_HEAD, RATE, "\tdb  10 ,  TENTACOOL   ; common", *ROWS[1:], END_WATER)
    read: ReadBlock = read_block(WATER, lines)
    need_rows(read, ROW_LINES)
    first: MappedFields = read.entries[0]
    expected: FieldValues = named(level="10", species="TENTACOOL", slot="0")
    need(dict(first.values) == expected, f"read {dict(first.values)}")
    need((first.map, first.path, first.variant) == (MAP, FIRST_WATER, WATER.rows[0]),
         f"read {first.map}, {first.path}, {first.variant}")
    code: str = read.held[FIRST_WATER].find_line(first.line).code
    for name, span in first.spans.items():
        written: str = code[span.start:span.end]
        need((written, span.line, span.path) == (first.values[name], first.line, first.path),
             f"the span of {name} holds {written!r} on line {span.line} of {span.path}")


@expected_failure("a row is read by whichever shape fits it, and holds what that shape fixes")
def test_a_block_of_two_row_shapes_reads_each_row_by_its_own() -> None:
    both: FixedRowTable = replace(WATER, rows=(*WATER.rows, FISH_ROW))
    lines: AsmLines = (WATER_HEAD, RATE, ROWS[0], "\tfishmon NITE, MAGIKARP", ROWS[2], END_WATER)
    read: ReadBlock = read_block(both, lines)
    need_rows(read, ROW_LINES)
    found: list[dict[FieldName, SourceText]] = [dict(entry.values) for entry in read.entries]
    expected: list[dict[FieldName, SourceText]] = [
        named(level="10", species="TENTACOOL", slot="0"),
        named(hour="NITE", species="MAGIKARP", rod="OLD", slot="1"),
        named(level="15", species="STARYU", slot="2"),
    ]
    need(found == expected, f"read {found}")
    variants: list[MacroLine | None] = [entry.variant for entry in read.entries]
    need(variants == [WATER.rows[0], FISH_ROW, WATER.rows[0]], f"read as {variants}")
    spanned: MappedNames = frozenset(read.entries[1].spans)
    need(spanned == frozenset(named(hour="", species="")), f"spans for {sorted(spanned)}")


@expected_failure("an expression is kept as text and a form is an optional field")
def test_an_expression_level_and_a_form_are_kept_as_written() -> None:
    lines: AsmLines = (WATER_HEAD, RATE, "\twildmon LEVEL_FROM_BADGES - 2, MAGNEMITE",
                       "\twildmon 3, DUNSPARCE, THREE_SEGMENT_FORM", "\twildmon 4, ZUBAT",
                       END_WATER)
    read: ReadBlock = read_block(POLISHED_WATER, lines)
    need_rows(read, ROW_LINES)
    found: list[dict[FieldName, SourceText]] = [dict(entry.values) for entry in read.entries]
    expected: list[dict[FieldName, SourceText]] = [
        named(level="LEVEL_FROM_BADGES - 2", species="MAGNEMITE", slot="0"),
        named(level="3", species="DUNSPARCE", form="THREE_SEGMENT_FORM", slot="1"),
        named(level="4", species="ZUBAT", slot="2"),
    ]
    need(found == expected, f"read {found}")


#: The position of the row that is given one argument too few.
BROKEN_INDEX: int = 3


@expected_failure("a row whose arguments do not fit is a problem entry that keeps its position")
def test_a_wrong_argument_count_is_a_problem_entry_in_place() -> None:
    rows: AsmLines = list_grass_rows()
    lines: AsmLines = ("\tdef_grass_wildmons GROVE", RATES, *rows[:BROKEN_INDEX], "\tdb 5",
                       *rows[BROKEN_INDEX + 1:],
                       "\tend_grass_wildmons")
    read: ReadBlock = read_block(GRASS, lines)
    need(read.numbers() == GRASS_ROW_LINES, f"read lines {read.numbers()}")
    problems: list[int] = [index for index, entry in enumerate(read.entries) if entry.problem]
    need(problems == [BROKEN_INDEX], f"problems at {problems}")
    broken: MappedFields = read.entries[BROKEN_INDEX]
    need(f"{FIRST_GRASS}:6" in broken.problem, f"the problem {broken.problem!r}")
    need(not broken.values and not broken.spans,
         f"a problem entry carries values {dict(broken.values)} and spans {dict(broken.spans)}")
    after: MappedFields = read.entries[BROKEN_INDEX + 1]
    expected: FieldValues = named(level="6", species="MON_4", time="morn", slot="4")
    need(dict(after.values) == expected, f"the row after it holds {dict(after.values)}")


@expected_failure("a line that is no row makes the block unreadable")
def test_a_line_that_is_no_row_is_unreadable() -> None:
    others: AsmLines = ("\tstray_macro 4", "\tIF DEF(DEBUG)", "\tDB 9, EXTRA", "\twildmon 3, ZUBAT",
                        ".here", "\tdw 4")
    for other in others:
        lines: AsmLines = (WATER_HEAD, RATE, *ROWS[:2], other, ROWS[2], END_WATER)
        need_unreadable(WATER, (lines,), f"{FIRST_WATER}:5", other.strip())


@expected_failure("a block with another number of rows is refused, naming its head")
def test_a_block_with_another_number_of_rows_is_unreadable() -> None:
    head: AsmLines = ("; one", "; two", "; three", "; four", "; five", "; six", WATER_HEAD, RATE)
    for rows, count in ((ROWS[:2], "2"), ((*ROWS, EXTRA_ROW), "4"), ((), "0")):
        lines: AsmLines = (*head, *rows, END_WATER)
        need_unreadable(WATER, (lines,), f"{FIRST_WATER}:7", count, "3")


@expected_failure("the declared number of rows is the one a block must have")
def test_a_list_of_one_row_reads_a_block_of_one_row() -> None:
    one: FixedRowTable = replace(WATER, fixed_rows=1)
    read: ReadBlock = read_block(one, (WATER_HEAD, RATE, ROWS[0], END_WATER))
    need_rows(read, [3])
    need_unreadable(one, (BLOCK,), f"{FIRST_WATER}:1", "3", "1")


# -------------------------------------------------------------- declaration

def give_at_every_row(position: FieldValues) -> Callable[[int], FieldValues]:
    def find_position(index: int) -> FieldValues:
        return position
    return find_position

def need_refused(build: Callable[[], object], setting: str) -> None:
    error: BaseException | None = raised_by(build)
    need(isinstance(error, ValueError), f"{setting} raised {error!r}, not ValueError")


@expected_failure("head constants need a head-only table")
def test_head_constants_over_a_table_with_rows_are_refused() -> None:
    head: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
    row: MacroLine = MacroLine("connection {direction}, {const}")
    listed: Table = Table(file=HEADS_PATH, head=head, rows=(row,))
    need_refused(lambda: HeadConstants(listed, CONSTANT), "a table with rows")


@expected_failure("head constants need a field the head maps")
def test_head_constants_of_a_field_the_head_does_not_map_are_refused() -> None:
    head: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
    heads: Table = Table(file=HEADS_PATH, head=head, rows=())
    unmapped: FieldName = FieldName("landmark")
    need_refused(lambda: HeadConstants(heads, unmapped), "a field not mapped")


@expected_failure("the head line of a fixed list has exactly one field")
def test_a_head_without_exactly_one_field_is_refused() -> None:
    for pattern in ("def_water_wildmons", "def_water_wildmons {const}, {extra}"):
        head: MacroLine = MacroLine(pattern)
        need_refused(lambda: replace(WATER, head=head), f"a head `{pattern}`")


@expected_failure("a fixed list needs a file to be in")
def test_a_table_with_no_files_is_refused() -> None:
    need_refused(lambda: replace(WATER, files=()), "no files")


@expected_failure("a fixed list needs a row shape")
def test_a_table_with_no_row_shape_is_refused() -> None:
    need_refused(lambda: replace(WATER, rows=()), "no row shape")


@expected_failure("a fixed list has at least one row")
def test_a_table_of_fewer_than_one_row_is_refused() -> None:
    for count in (0, -1):
        need_refused(lambda: replace(WATER, fixed_rows=count), f"{count} rows")


@expected_failure("a position cannot say a field that a row holds")
def test_a_position_field_that_a_row_holds_is_refused() -> None:
    both: tuple[MacroLine, ...] = (*WATER.rows, FISH_ROW)
    for name in ("level", "hour", "rod"):
        position: FieldValues = named(slot="0", **{name: "0"})
        finder: Callable[[int], FieldValues] = give_at_every_row(position)
        need_refused(lambda: replace(WATER, rows=both, fields_from_position=finder),
                     f"a position saying `{name}`")


# --------------------------------------------------------------- real tree

TREE_FOLDERS: dict[TreeName, str] = {
    "vanilla": "pokecrystal", "polished": "polishedcrystal", "prism": "pokeprism",
}
ROW_COUNTS: dict[TreeName, dict[WildArea, int]] = {
    "vanilla": {"grass": 1911, "water": 186, "swarm": 42},
    "polished": {"grass": 3402, "water": 321, "swarm": 42},
    "prism": {"grass": 2205, "water": 237},
}
#: The maps with entries in any of the tree's tables.
WILD_MAP_COUNTS: dict[TreeName, int] = {"vanilla": 114, "polished": 198, "prism": 130}
FORM_ROW_COUNT: int = 219
PRISM_MAP_COUNT: int = 448
_CRYSTAL_HEADS: re.Pattern[str] = re.compile(r"^\tmap_attributes (\w+),", re.MULTILINE)
_PRISM_HEADS: re.Pattern[str] = re.compile(r"^\tmap_header_2 (\w+),", re.MULTILINE)
#: A row of a wild block: a level, a species and maybe a form. A rates line has no species.
_RAW_ROW: re.Pattern[str] = re.compile(
    r"\t(?:db|wildmon) +([^,;]+), ([A-Z]\w*)(?:, ([A-Z]\w*))?[ \t]*(?:;.*)?")


class WildRow(NamedTuple):
    path: AsmPath
    number: int
    level: SourceText
    species: SourceText
    form: SourceText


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


def list_raw_rows(tree_name: TreeName, area: WildArea) -> list[WildRow]:
    root: Path = require_root(tree_name)
    found: list[WildRow] = []
    for name in WILD_TABLES[tree_name][area].files:
        lines: list[str] = (root / name).read_text("utf-8").split("\n")
        for number, line in enumerate(lines, start=1):
            match: re.Match[str] | None = _RAW_ROW.fullmatch(line)
            if match is None:
                continue
            level, species, form = [SourceText(text) for text in match.groups(default="")]
            path: AsmPath = AsmPath(name)
            row: WildRow = WildRow(path, number, level, species, form)
            found.append(row)
    return found


@cache
def read_wild_entries(tree_name: TreeName, area: WildArea) -> tuple[MappedFields, ...]:
    """The entries of every map of the tree in one of its tables."""
    table: FixedRowTable = WILD_TABLES[tree_name][area]
    tree: LoadedTree = load_tree(tree_name)
    entries: list[MappedFields] = []
    for map in list_maps(tree_name):
        of_map: list[MappedFields] = need_done(lambda: table.read_entries(tree, map),
                                               f"reading the {area} of {map}")
        entries.extend(of_map)
    return tuple(entries)


def describe_entry(tree_name: TreeName, entry: MappedFields) -> WildRow:
    number: int = load_tree(tree_name).read_file(entry.path).find_line(entry.line).number
    level: SourceText = entry.values[LEVEL]
    species: SourceText = entry.values[SPECIES]
    no_form: SourceText = SourceText("")
    form: SourceText = entry.values.get(FORM, no_form)
    return WildRow(entry.path, number, level, species, form)


def need_every_row_read(tree_name: TreeName, area: WildArea) -> None:
    raw: list[WildRow] = list_raw_rows(tree_name, area)
    expected: int = ROW_COUNTS[tree_name][area]
    need(len(raw) == expected, f"the oracle found {len(raw)} rows, not {expected}")
    entries: tuple[MappedFields, ...] = read_wild_entries(tree_name, area)
    problems: list[str] = [entry.problem for entry in entries if entry.problem]
    need(not problems, f"{len(problems)} problems, the first: {problems[:3]}")
    need(len(entries) == expected, f"{len(entries)} {area} entries, not {expected}")
    read: list[WildRow] = [describe_entry(tree_name, entry) for entry in entries]
    missed: list[WildRow] = sorted(set(raw) - set(read))
    need(sorted(read) == sorted(raw), f"the entries are not the raw rows; missed {missed[:3]}")
    print(f"       {tree_name} {area}: {len(entries)} entries")


def need_wild_maps(tree_name: TreeName) -> None:
    maps: set[MapLabel] = set()
    for area in WILD_TABLES[tree_name]:
        entries: tuple[MappedFields, ...] = read_wild_entries(tree_name, area)
        maps.update(entry.map for entry in entries)
    expected: int = WILD_MAP_COUNTS[tree_name]
    need(len(maps) == expected, f"{len(maps)} maps of {tree_name} have entries, not {expected}")


@expected_failure("every wild grass row of pokecrystal is read")
def test_every_grass_row_of_vanilla_is_read() -> None:
    need_every_row_read("vanilla", "grass")


@expected_failure("every wild water row of pokecrystal is read")
def test_every_water_row_of_vanilla_is_read() -> None:
    need_every_row_read("vanilla", "water")


@expected_failure("every swarm row of pokecrystal is read, up to the list's end mark")
def test_every_swarm_row_of_vanilla_is_read() -> None:
    need_every_row_read("vanilla", "swarm")


@expected_failure("every wild grass row of polishedcrystal is read")
def test_every_grass_row_of_polished_is_read() -> None:
    need_every_row_read("polished", "grass")


@expected_failure("every wild water row of polishedcrystal is read")
def test_every_water_row_of_polished_is_read() -> None:
    need_every_row_read("polished", "water")


@expected_failure("every swarm row of polishedcrystal is read")
def test_every_swarm_row_of_polished_is_read() -> None:
    need_every_row_read("polished", "swarm")


@expected_failure("every row of polishedcrystal with a form holds it")
def test_every_form_of_polished_is_read() -> None:
    areas: tuple[WildArea, ...] = ("grass", "water", "swarm")
    entries: list[MappedFields] = []
    for area in areas:
        of_area: tuple[MappedFields, ...] = read_wild_entries("polished", area)
        entries.extend(of_area)
    with_form: int = sum(1 for entry in entries if FORM in entry.values)
    need(with_form == FORM_ROW_COUNT, f"{with_form} entries hold a form, not {FORM_ROW_COUNT}")


@expected_failure("every wild grass row of Prism is read")
def test_every_grass_row_of_prism_is_read() -> None:
    need_every_row_read("prism", "grass")


@expected_failure("every wild water row of Prism is read")
def test_every_water_row_of_prism_is_read() -> None:
    need_every_row_read("prism", "water")


@expected_failure("the maps of pokecrystal with wild entries are those with a block")
def test_the_maps_of_vanilla_with_wild_entries_are_counted() -> None:
    need_wild_maps("vanilla")


@expected_failure("the maps of polishedcrystal with wild entries are those with a block")
def test_the_maps_of_polished_with_wild_entries_are_counted() -> None:
    need_wild_maps("polished")


@expected_failure("the maps of Prism with wild entries are those with a block")
def test_the_maps_of_prism_with_wild_entries_are_counted() -> None:
    need_wild_maps("prism")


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
