#!/usr/bin/env python3
"""A `CountedTable` reading one of the lists that follow a label, each opened by its number of rows.

The hermetic half writes one small asm file into a temporary directory and pins which line opens
a list, what may stand before the first one, where the lists end, which lines are rows and which
make a list unreadable.

The real half reads the four event lists of every map of the pinned Prism tree, and compares the
lines of the entries with the rows a regular expression finds in the raw file.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_counted_reading.py
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator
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
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel, Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.counted.counted_table import CountedTable  # noqa: E402
from crystal_studio_sdk.mappings.mapping import MappedFields  # noqa: E402
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("counted_declarations")
PRISM_EVENT_LISTS: dict[EventList, CountedTable] = _declarations.PRISM_EVENT_LISTS

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .counted_declarations import EventList

TestFn = Callable[[], None]
Result = TypeVar("Result")
LineNumbers = list[int]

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
DUMMY_WARP: str = "\tdummy_warp 4, 5"
TRIGGER: str = "\txy_trigger 0, 6, 7, GroveTrigger"
SIGN: str = "\tsignpost 8, 9, SIGNPOST_READ, GroveSign"
PERSON: str = "\tperson_event SPRITE_A, 1, 2, WANDER, 0, 0, -1, -1, PAL_RED, TEXT, 0, GroveNpc, -1"

THREE_LISTS: tuple[str, ...] = (
    HEADER, "",
    ".Warps", "\tdb 2", WARP, DUMMY_WARP, "",
    ".CoordEvents", "\tdb 1", TRIGGER, "",
    ".BGEvents", "\tdb 1", SIGN, "",
)
OBJECT_LIST: tuple[str, ...] = (".ObjectEvents", "\tdb 1", PERSON)
#: One map's four lists. The rows stand on lines 5, 6, 10, 14 and 18.
FOUR_LISTS: tuple[str, ...] = THREE_LISTS + OBJECT_LIST


# ------------------------------------------------------------------- helpers

class ReadList(NamedTuple):
    entries: list[MappedFields]
    asm_file: AsmFile

    def numbers(self) -> LineNumbers:
        return [self.asm_file.find_line(entry.line).number for entry in self.entries]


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


def read_list(table: CountedTable, *lines: str) -> ReadList:
    with load_map(*lines) as tree:
        entries: list[MappedFields] = need_done(lambda: table.read_entries(tree, MAP),
                                                f"reading list {table.ordinal}")
        asm_file: AsmFile = tree.read_file(MAP_PATH)
    return ReadList(entries, asm_file)


def holds_part(message: str, part: str) -> bool:
    if not part.isdigit():
        return part in message
    return re.search(rf"\b{part}\b", message) is not None


def need_unreadable(table: CountedTable, lines: tuple[str, ...], *parts: str,
                    map: MapLabel = MAP) -> None:
    """Reading `map`'s list raises `Unreadable`, its message holding every one of `parts`, a
    number as a whole one."""
    with load_map(*lines) as tree:
        error: BaseException | None = raised_by(lambda: table.read_entries(tree, map))
    need(isinstance(error, Unreadable),
         f"reading list {table.ordinal} of {map} raised {error!r}, not Unreadable")
    message: str = str(error)
    missing: list[str] = [part for part in parts if not holds_part(message, part)]
    need(not missing, f"the message {message!r} does not name {missing}")


def need_rows(read: ReadList, numbers: LineNumbers) -> None:
    """The entries of `read` stand on the lines `numbers`, and none has a problem."""
    need(read.numbers() == numbers, f"read lines {read.numbers()}, not {numbers}")
    problems: list[str] = [entry.problem for entry in read.entries if entry.problem]
    need(not problems, f"read the problems {problems}")


# ------------------------------------------------------------ mapped fields

@expected_failure("a counted list does not name the fields it maps yet")
def test_a_counted_list_maps_the_fields_of_every_row_shape() -> None:
    warps: frozenset[FieldName] = need_done(WARPS.list_mapped_fields, "listing the warp fields")
    need(warps == frozenset(named(y="", x="", warp_to="", target="")), f"mapped {sorted(warps)}")
    shortest_first: CountedTable = replace(WARPS, rows=WARPS.rows[::-1])
    reordered: frozenset[FieldName] = need_done(shortest_first.list_mapped_fields,
                                                "listing the fields of the reordered shapes")
    need(reordered == warps, f"the shortest shape first maps {sorted(reordered)}")
    coords: frozenset[FieldName] = need_done(COORDS.list_mapped_fields, "listing the coord fields")
    need(coords == frozenset(named(scene="", y="", x="", script="", event="")),
         f"mapped {sorted(coords)}")


# ------------------------------------------------------------- which list

@expected_failure("the list at each position after the label is not read yet")
def test_the_list_at_each_ordinal_is_read_in_file_order() -> None:
    expected: tuple[tuple[CountedTable, LineNumbers], ...] = (
        (WARPS, [5, 6]), (COORDS, [10]), (SIGNS, [14]), (PEOPLE, [18]))
    for table, numbers in expected:
        read: ReadList = read_list(table, *FOUR_LISTS)
        need_rows(read, numbers)


@expected_failure("the rows of a counted list are not read with their values yet")
def test_an_entry_holds_the_values_of_its_row_and_their_spans() -> None:
    read: ReadList = read_list(WARPS, HEADER, "\tdb 2", "\twarp_def  7,  46 , 3, MEADOW ; far",
                               DUMMY_WARP)
    need_rows(read, [3, 4])
    found: list[dict[FieldName, SourceText]] = [dict(entry.values) for entry in read.entries]
    need(found == [named(y="7", x="46", warp_to="3", target="MEADOW"), named(y="4", x="5")],
         f"read {found}")
    variants: list[MacroLine | None] = [entry.variant for entry in read.entries]
    need(variants == list(WARPS.rows), f"read as {variants}")
    for entry in read.entries:
        code: str = read.asm_file.find_line(entry.line).code
        need((entry.map, entry.path) == (MAP, MAP_PATH), f"read {entry.map}, {entry.path}")
        need(set(entry.spans) == set(entry.values), f"spans for {sorted(entry.spans)}")
        for name, span in entry.spans.items():
            written: str = code[span.start:span.end]
            need((written, span.line, span.path) == (entry.values[name], entry.line, entry.path),
                 f"the span of {name} holds {written!r} on line {span.line} of {span.path}")


# -------------------------------------------------- before the first count

@expected_failure("a filler on the label's line is not read over yet")
def test_a_filler_on_the_label_line_is_no_count_line() -> None:
    read: ReadList = read_list(WARPS, "Grove_MapEventHeader: db 0, 0", "\tdb 1", WARP)
    need_rows(read, [3])


@expected_failure("a filler on a line of its own is not read over yet")
def test_a_filler_on_its_own_line_is_no_count_line() -> None:
    for filler in ("\tdb 0, 0", ".Filler: db 0, 0"):
        read: ReadList = read_list(WARPS, "Grove_MapEventHeader::", filler, "\tdb 1", WARP)
        need_rows(read, [4])


@expected_failure("comments and labels before the first count line are not read over yet")
def test_blank_lines_comments_and_labels_may_stand_before_the_first_count_line() -> None:
    read: ReadList = read_list(WARPS, "Grove_MapEventHeader::", "", "; warps", "\t; db 9",
                               ".Warps", ".Again:", "\tdb 0, 0", "\tdb 1", WARP)
    need_rows(read, [9])


@expected_failure("an unknown line before the first count line is not refused yet")
def test_another_line_before_the_first_count_line_is_unreadable() -> None:
    for other in ("\tdw 4", "\tdb 1, 2, 3", "\tDB 1", WARP):
        lines: tuple[str, ...] = (HEADER, other, *FOUR_LISTS[1:])
        for table in PRISM_EVENT_LISTS.values():
            need_unreadable(table, lines, f"{MAP_PATH}:2", other.strip())


@expected_failure("an unknown line on the label's line is not refused yet")
def test_another_line_on_the_label_line_is_unreadable() -> None:
    for other in ("dw 4", "db 2"):
        lines: tuple[str, ...] = (f"Grove_MapEventHeader:: {other}", *FOUR_LISTS[1:])
        for table in PRISM_EVENT_LISTS.values():
            need_unreadable(table, lines, f"{MAP_PATH}:1", other)


@expected_failure("a filler that is not declared is not refused yet")
def test_a_filler_is_unreadable_when_none_is_declared() -> None:
    bare: CountedTable = replace(WARPS, filler=None)
    need_unreadable(bare, (HEADER, "\tdb 1", WARP), f"{MAP_PATH}:1", "db 0, 0")
    need_unreadable(bare, ("Grove_MapEventHeader::", "\tdb 0, 0", "\tdb 1", WARP),
                    f"{MAP_PATH}:2", "db 0, 0")


# -------------------------------------------------------- where lists stand

@expected_failure("lists under a second label are not read yet")
def test_a_second_global_label_under_the_header_does_not_end_the_lists() -> None:
    read: ReadList = read_list(WARPS, "Grove_MapEventHeader::", "; the dark one", "",
                               "GroveDark_MapEventHeader:: db 0, 0", "", ".Warps", "\tdb 1", WARP)
    need_rows(read, [8])


@expected_failure("lines above the label are not left out yet")
def test_lists_above_the_label_are_not_read() -> None:
    read: ReadList = read_list(WARPS, "Meadow_MapEventHeader:: db 0, 0", "\tdb 1", DUMMY_WARP,
                               HEADER, "\tdb 1", WARP)
    need_rows(read, [6])


@expected_failure("the end of the lists at a later label is not read yet")
def test_a_later_global_label_ends_the_lists() -> None:
    lines: tuple[str, ...] = (HEADER, "\tdb 1", WARP, "Meadow_MapEventHeader:: db 0, 0", "\tdb 1",
                              DUMMY_WARP)
    read: ReadList = read_list(WARPS, *lines)
    need_rows(read, [3])
    need_unreadable(COORDS, lines, str(MAP_PATH))
    scripted: ReadList = read_list(PEOPLE, *FOUR_LISTS, "GroveScript:", "\topentext")
    need_rows(scripted, [18])


@expected_failure("a label's own filler does not yet count as code before a later label")
def test_a_label_after_a_filled_header_line_ends_the_lists() -> None:
    need_unreadable(WARPS, (HEADER, "GroveScript:", "\tdb 1", WARP), str(MAP_PATH))


@expected_failure("a list label alone does not yet count as code before a later label")
def test_a_label_after_a_list_label_ends_the_lists() -> None:
    need_unreadable(WARPS, ("Grove_MapEventHeader::", ".Warps", "GroveScript::", "\tdb 1", WARP),
                    str(MAP_PATH))


@expected_failure("a count line behind a label is not read yet")
def test_a_count_line_behind_a_label_opens_a_list() -> None:
    lines: tuple[str, ...] = (HEADER, ".Warps: db 1", WARP, ".CoordEvents:: db 1", TRIGGER)
    warps: ReadList = read_list(WARPS, *lines)
    need_rows(warps, [3])
    coords: ReadList = read_list(COORDS, *lines)
    need_rows(coords, [5])


# ------------------------------------------------------------------ the rows

@expected_failure("labels, blank lines and comments inside a list are not skipped yet")
def test_local_labels_blank_lines_and_comments_are_skipped() -> None:
    read: ReadList = read_list(WARPS, HEADER, "\tdb 2", "", "; a comment",
                               "\t; warp_def 9, 9, 9, GONE", ".Bare", ".XYTriggers:", "  .Object::",
                               "\t.Signposts: ; named", WARP, "", DUMMY_WARP, ".CoordEvents",
                               "\tdb 0")
    need_rows(read, [10, 12])


@expected_failure("a row behind a label is not read yet")
def test_a_row_behind_a_local_label_is_an_entry() -> None:
    read: ReadList = read_list(WARPS, HEADER, "\tdb 1", ".first: warp_def 1, 2, 3, MEADOW")
    need_rows(read, [3])


@expected_failure("an empty counted list is not read yet")
def test_an_empty_list_has_no_entry() -> None:
    lines: tuple[str, ...] = (HEADER, ".Warps", "\tdb 0", "", ".CoordEvents", "\tdb 1", TRIGGER,
                              ".BGEvents", "\tdb 0", ".ObjectEvents", "\tdb 0")
    for table in (WARPS, SIGNS, PEOPLE):
        read: ReadList = read_list(table, *lines)
        need(read.entries == [], f"list {table.ordinal} read lines {read.numbers()}")


@expected_failure("a line that is no row of the list is not refused yet")
def test_a_line_that_is_no_row_of_the_list_is_unreadable() -> None:
    others: tuple[str, ...] = (SIGN, "\tstray_macro 4", "\tIF DEF(DEBUG)", "\tDB 2", "\tdb 0, 0")
    for other in others:
        lines: tuple[str, ...] = (HEADER, "\tdb 1", WARP, other, ".CoordEvents", "\tdb 0")
        need_unreadable(WARPS, lines, f"{MAP_PATH}:4", other.strip())


@expected_failure("a list is not yet read beside an unknown line in a later one")
def test_an_unknown_line_in_a_later_list_leaves_an_earlier_one_readable() -> None:
    read: ReadList = read_list(WARPS, HEADER, "\tdb 1", WARP, ".CoordEvents", "\tdb 1", TRIGGER,
                               "\tstray_macro 4")
    need_rows(read, [3])


@expected_failure("a list is not yet read beside an unknown line in an earlier one")
def test_an_unknown_line_in_an_earlier_list_leaves_a_later_one_readable() -> None:
    read: ReadList = read_list(COORDS, HEADER, "\tdb 1", WARP, "\tstray_macro 4", ".CoordEvents",
                               "\tdb 1", TRIGGER)
    need_rows(read, [7])


@expected_failure("a row with a wrong number of arguments is not read as a problem yet")
def test_a_wrong_argument_count_is_a_problem_entry_in_place() -> None:
    read: ReadList = read_list(WARPS, HEADER, "\tdb 3", WARP, "\twarp_def 1, 2", DUMMY_WARP)
    need(read.numbers() == [3, 4, 5], f"read lines {read.numbers()}")
    problems: list[bool] = [bool(entry.problem) for entry in read.entries]
    need(problems == [False, True, False], f"problems at {problems}")
    broken: MappedFields = read.entries[1]
    need(f"{MAP_PATH}:4" in broken.problem, f"the problem {broken.problem!r} does not name its line")
    need(not broken.values and not broken.spans,
         f"a problem entry carries values {dict(broken.values)} and spans {dict(broken.spans)}")


@expected_failure("rows are not read past a count that is too high")
def test_a_count_above_the_number_of_rows_reads_the_rows() -> None:
    read: ReadList = read_list(WARPS, HEADER, "\tdb 3", WARP, DUMMY_WARP, ".CoordEvents", "\tdb 0")
    need_rows(read, [3, 4])


@expected_failure("rows are not read past a count that is too low")
def test_a_count_below_the_number_of_rows_reads_every_row() -> None:
    for count in ("1", "0", "NUM_WARPS"):
        read: ReadList = read_list(WARPS, HEADER, f"\tdb {count}", WARP, DUMMY_WARP)
        need_rows(read, [3, 4])


@expected_failure("lines of a macro definition are not yet left out of counted lists")
def test_count_lines_and_rows_inside_a_macro_are_not_read() -> None:
    lines: tuple[str, ...] = (
        HEADER, "MACRO helper", "\tdb 9", "\twarp_def 9, 9, 9, GONE", "ENDM",
        "\tdb 1", WARP, "MACRO other", "\tdb 9", "\twarp_def 8, 8, 8, GONE", "ENDM", DUMMY_WARP,
        "\tdb 1", TRIGGER,
    )
    warps: ReadList = read_list(WARPS, *lines)
    need_rows(warps, [7, 12])
    coords: ReadList = read_list(COORDS, *lines)
    need_rows(coords, [14])


# ------------------------------------------------------- what cannot be read

@expected_failure("a list past the last count line is not refused yet")
def test_too_few_count_lines_are_unreadable() -> None:
    two_lists: tuple[str, ...] = (HEADER, "\tdb 1", WARP, ".CoordEvents", "\tdb 0")
    need_unreadable(PEOPLE, two_lists, str(MAP_PATH), "Grove_MapEventHeader", "2", "3")
    need_unreadable(SIGNS, (HEADER,), str(MAP_PATH), "Grove_MapEventHeader", "0", "2")


@expected_failure("a map that lacks its last list does not yet read the others")
def test_a_map_without_its_last_list_still_reads_the_others() -> None:
    for table, numbers in ((WARPS, [5, 6]), (COORDS, [10]), (SIGNS, [14])):
        read: ReadList = read_list(table, *THREE_LISTS)
        need_rows(read, numbers)
    need_unreadable(PEOPLE, THREE_LISTS, str(MAP_PATH))


@expected_failure("a map with no event header is not refused yet")
def test_a_missing_label_is_unreadable() -> None:
    need_unreadable(WARPS, ("\tdb 1", WARP), "Grove_MapEventHeader")


@expected_failure("a doubled event header is not refused yet")
def test_a_doubled_label_is_unreadable() -> None:
    need_unreadable(WARPS, (HEADER, "\tdb 0", HEADER, "\tdb 0"), "Grove_MapEventHeader")


@expected_failure("a map with no file is not refused yet")
def test_a_missing_file_is_unreadable() -> None:
    absent: MapLabel = MapLabel("Absent")
    need_unreadable(WARPS, FOUR_LISTS, "maps/Absent.asm", map=absent)


# -------------------------------------------------------------- declaration

@expected_failure("a count line without exactly one field is not refused yet")
def test_a_count_line_must_have_exactly_one_field() -> None:
    for pattern in ("def_things", "db {first}, {second}"):
        count: MacroLine = MacroLine(pattern)
        error: BaseException | None = raised_by(lambda: replace(WARPS, count=count))
        need(isinstance(error, ValueError), f"a count line `{pattern}` raised {error!r}")


@expected_failure("a counted list with no row shape is not refused yet")
def test_a_counted_list_must_have_a_row_shape() -> None:
    error: BaseException | None = raised_by(lambda: replace(WARPS, rows=()))
    need(isinstance(error, ValueError), f"a list with no row shape raised {error!r}")


# --------------------------------------------------------------- real tree

PRISM_FOLDER: str = "pokeprism"
_MAP_HEADER_2: re.Pattern[str] = re.compile(r"^\tmap_header_2 (\w+),", re.MULTILINE)
_ROW_WORDS: dict[EventList, tuple[str, ...]] = {
    "warp": ("warp_def", "dummy_warp"), "coord": ("xy_trigger",), "bg": ("signpost",),
    "object": ("person_event",),
}
MAP_COUNT: int = 448
ROW_COUNTS: dict[EventList, int] = {"warp": 1612, "coord": 145, "bg": 662, "object": 1403}
#: Its file has three count lines: there is no object list to read.
NO_OBJECT_LIST: MapLabel = MapLabel("HaywardMartElevator")
#: Its header stands in the file of `MoundB2F`: it has no file of its own.
NO_FILE: MapLabel = MapLabel("MoundB2FDark")


@cache
def require_prism_root() -> Path:
    """The pinned Prism tree; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(PRISM_FOLDER)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{PRISM_FOLDER}: no pinned checkout at {root}")
    return root


@cache
def load_prism() -> LoadedTree:
    root: Path = require_prism_root()
    return LoadedTree(root)


@cache
def list_prism_maps() -> tuple[MapLabel, ...]:
    root: Path = require_prism_root()
    headers: str = (root / "maps/second_map_headers.asm").read_text("utf-8")
    labels: list[str] = _MAP_HEADER_2.findall(headers)
    maps: tuple[MapLabel, ...] = tuple(MapLabel(label) for label in labels
                                       if (root / f"maps/{label}.asm").is_file())
    need(len(maps) == MAP_COUNT, f"the oracle found {len(maps)} maps, not {MAP_COUNT}")
    return maps


def list_raw_row_numbers(map: MapLabel, words: tuple[str, ...]) -> LineNumbers:
    """The numbers of the lines of the map's file that open, after one tab, with one of `words`."""
    source: Path = require_prism_root() / f"maps/{map}.asm"
    lines: list[str] = source.read_text("utf-8").split("\n")
    openings: tuple[str, ...] = tuple(f"\t{word} " for word in words)
    return [number for number, line in enumerate(lines, start=1) if line.startswith(openings)]


def need_every_row_read(event_list: EventList, maps: tuple[MapLabel, ...]) -> None:
    table: CountedTable = PRISM_EVENT_LISTS[event_list]
    tree: LoadedTree = load_prism()
    total: int = 0
    for map in maps:
        entries: list[MappedFields] = need_done(lambda: table.read_entries(tree, map),
                                                f"reading the {event_list} list of {map}")
        asm_path: AsmPath = AsmPath(f"maps/{map}.asm")
        asm_file: AsmFile = tree.read_file(asm_path)
        read: ReadList = ReadList(entries, asm_file)
        expected: LineNumbers = list_raw_row_numbers(map, _ROW_WORDS[event_list])
        need_rows(read, expected)
        total += len(entries)
    need(total == ROW_COUNTS[event_list],
         f"{total} {event_list} entries, not {ROW_COUNTS[event_list]}")
    print(f"       {event_list}: {total} entries over {len(maps)} maps")


@expected_failure("the warp lists of the pinned tree are not read yet")
def test_every_warp_of_prism_is_read() -> None:
    maps: tuple[MapLabel, ...] = list_prism_maps()
    need_every_row_read("warp", maps)


@expected_failure("the coord lists of the pinned tree are not read yet")
def test_every_coord_event_of_prism_is_read() -> None:
    maps: tuple[MapLabel, ...] = list_prism_maps()
    need_every_row_read("coord", maps)


@expected_failure("the signpost lists of the pinned tree are not read yet")
def test_every_signpost_of_prism_is_read() -> None:
    maps: tuple[MapLabel, ...] = list_prism_maps()
    need_every_row_read("bg", maps)


@expected_failure("the object lists of the pinned tree are not read yet")
def test_every_person_of_prism_is_read() -> None:
    maps: tuple[MapLabel, ...] = list_prism_maps()
    listed: tuple[MapLabel, ...] = tuple(map for map in maps if map != NO_OBJECT_LIST)
    need(len(listed) == MAP_COUNT - 1, f"{NO_OBJECT_LIST} is not among the maps")
    need_every_row_read("object", listed)


@expected_failure("the pinned map with three lists is not refused its object list yet")
def test_the_prism_map_without_an_object_list_is_unreadable_there() -> None:
    tree: LoadedTree = load_prism()
    error: BaseException | None = raised_by(lambda: PEOPLE.read_entries(tree, NO_OBJECT_LIST))
    need(isinstance(error, Unreadable), f"{NO_OBJECT_LIST} raised {error!r}, not Unreadable")


@expected_failure("a pinned map with no file is not refused yet")
def test_the_prism_map_without_a_file_is_unreadable() -> None:
    tree: LoadedTree = load_prism()
    for event_list, table in PRISM_EVENT_LISTS.items():
        error: BaseException | None = raised_by(lambda: table.read_entries(tree, NO_FILE))
        need(isinstance(error, Unreadable), f"{event_list} of {NO_FILE} raised {error!r}")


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
