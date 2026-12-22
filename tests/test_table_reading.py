#!/usr/bin/env python3
"""A `Table` reading the list under a head line, through the `LoadedTree` it reads from.

The hermetic half writes small asm files into a temporary directory and pins how the head is
found, which lines are rows, where the block ends, which line makes a list unreadable and
which one only its own entry, and what `LoadedTree` holds.

The real half reads every connection of the three trees and every event list of pokecrystal
and polishedcrystal, and compares each entry with the raw lines of the tree, split by a
regular expression that shares no code with `Table`.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on
its own assertion, or on the `NotImplementedError` of the call it reaches, and a marked
test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_reading.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_reading.py --runxfail   # markers ignored
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, NamedTuple, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.parse import build_file, mint_line_ids  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel, Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.mapping import MappedFields  # noqa: E402
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("table_declarations")
VANILLA_CONNECTIONS: Table = _declarations.VANILLA_CONNECTIONS
POLISHED_CONNECTIONS: Table = _declarations.POLISHED_CONNECTIONS
PRISM_CONNECTIONS: Table = _declarations.PRISM_CONNECTIONS
VANILLA_EVENT_LISTS: dict[EventList, Table] = _declarations.VANILLA_EVENT_LISTS
POLISHED_EVENT_LISTS: dict[EventList, Table] = _declarations.POLISHED_EVENT_LISTS

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .table_declarations import EventList

TestFn = Callable[[], None]
_EXPECTED_FAILURES: dict[str, str] = {}

SAMPLE_SIZE: int = 3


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

_THINGS_HEAD: MacroLine = MacroLine("def_things")
_MAP_HEAD: MacroLine = MacroLine("map_head {label}, {border}")
THINGS: Table = Table(file="maps/{label}.asm", head=_THINGS_HEAD, rows=(THING_ROW, POST_ROW),
                      after_label="{label}_Events", ends=("def_others",), allow=("DEF",),
                      unreadable_rows=("odd_event",))
LINK_ROW: MacroLine = MacroLine("link {direction}, {target}")
LINKS: Table = Table(file="data/links.asm", head=_MAP_HEAD,
                     rows=(LINK_ROW,))

LIST_START: tuple[str, ...] = ("Grove_Events:", "\tdef_things")


# ------------------------------------------------------------------- helpers

class ReadList(NamedTuple):
    entries: list[MappedFields]
    asm_file: AsmFile

    def numbers(self) -> list[int]:
        return [self.asm_file.find_line(entry.line).number for entry in self.entries]


@contextmanager
def write_tree(path: AsmPath, content: bytes) -> Generator[Path]:
    """A temporary directory holding one file of `content`."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        target: Path = root / path
        target.parent.mkdir(parents=True)
        target.write_bytes(content)
        yield root


def encode_lines(*lines: str) -> bytes:
    text: str = "\n".join(lines) + "\n"
    return text.encode("utf-8")


@contextmanager
def load_tree(path: AsmPath, *lines: str) -> Generator[LoadedTree]:
    """A tree in a temporary directory holding one file of `lines`."""
    content: bytes = encode_lines(*lines)
    with write_tree(path, content) as root:
        yield LoadedTree(root)


def read_table(table: Table, path: AsmPath, *lines: str) -> ReadList:
    with load_tree(path, *lines) as tree:
        entries: list[MappedFields] = table.read_entries(tree, MAP)
        asm_file: AsmFile = tree.read_file(path)
    return ReadList(entries, asm_file)


def read_things(*lines: str) -> ReadList:
    return read_table(THINGS, LIST_PATH, *lines)


def read_links(*lines: str) -> ReadList:
    return read_table(LINKS, LINKS_PATH, *lines)


def list_texts(read: ReadList, name: str) -> list[str]:
    """What each entry holds under `name`, in order; "?" where it holds nothing."""
    field_name: FieldName = FieldName(name)
    return [str(entry.values.get(field_name, "?")) for entry in read.entries]


def need_unreadable(call: Callable[[], object], *parts: str) -> None:
    """`call` raises `Unreadable`, and its message holds every one of `parts`, a number as a whole
    one."""
    error: BaseException | None = raised_by(call)
    need(isinstance(error, Unreadable), f"raised {error!r}, not Unreadable")
    message: str = str(error)
    missing: list[str] = [part for part in parts if not holds_part(message, part)]
    need(not missing, f"the message {message!r} does not name {missing}")


def holds_part(message: str, part: str) -> bool:
    if not part.isdigit():
        return part in message
    return re.search(rf"\b{part}\b", message) is not None


def need_problem_entry(entry: MappedFields, *parts: str) -> None:
    """`entry` stands for a row that was not read, its problem holding every one of `parts`."""
    need(bool(entry.problem), f"the entry has no problem: {dict(entry.values)}")
    need(not entry.values and not entry.spans,
         f"a problem entry carries values {dict(entry.values)} and spans {dict(entry.spans)}")
    missing: list[str] = [part for part in parts if part not in entry.problem]
    need(not missing, f"the problem {entry.problem!r} does not name {missing}")


# -------------------------------------------------------------- LoadedTree

@expected_failure("a tree hands out one version of a file it has read")
def test_a_tree_returns_the_same_file_twice() -> None:
    with load_tree(LIST_PATH, *LIST_START) as tree:
        first: AsmFile = tree.read_file(LIST_PATH)
        second: AsmFile = tree.read_file(LIST_PATH)
    need(first is second, "two reads of one file gave two versions")


@expected_failure("a file that changes on disk after it was read is still the version held")
def test_a_tree_keeps_its_version_when_the_disk_changes() -> None:
    before: bytes = encode_lines("first")
    with write_tree(LIST_PATH, before) as root:
        tree: LoadedTree = LoadedTree(root)
        held: AsmFile = tree.read_file(LIST_PATH)
        (root / LIST_PATH).write_bytes(encode_lines("second"))
        again: AsmFile = tree.read_file(LIST_PATH)
    need(again is held, f"the second read gave {again.render_text()!r}")


def build_replacement(*lines: str) -> AsmFile:
    """A version of the list file holding `lines`, as an edit would leave it."""
    raw_lines: list[RawLine] = [RawLine(line) for line in lines]
    ids: tuple[LineId, ...] = mint_line_ids(LIST_PATH, len(raw_lines))
    return build_file(LIST_PATH, raw_lines, ids)


@expected_failure("a replaced file is the version of its path from then on")
def test_a_tree_returns_the_replaced_file_afterwards() -> None:
    replacement: AsmFile = build_replacement(*LIST_START, "\tthing_event 7, 7")
    with load_tree(LIST_PATH, *LIST_START) as tree:
        tree.read_file(LIST_PATH)
        tree.replace_file(replacement)
        again: AsmFile = tree.read_file(LIST_PATH)
    need(again is replacement, f"the read after the replacement gave {again.render_text()!r}")


@expected_failure("a list is read from the version of the file the tree holds")
def test_a_list_is_read_from_the_version_the_tree_holds() -> None:
    replacement: AsmFile = build_replacement(*LIST_START, "\tthing_event 7, 7")
    with load_tree(LIST_PATH, *LIST_START, "\tthing_event 1, 1") as tree:
        tree.replace_file(replacement)
        entries: list[MappedFields] = THINGS.read_entries(tree, MAP)
    found: list[LineId] = [entry.line for entry in entries]
    need(found == [replacement.lines[-1].id], f"read lines {found}, not the replaced file's row")


@expected_failure("a file that is not there makes the tree unreadable, naming the path")
def test_a_missing_file_is_unreadable() -> None:
    absent: AsmPath = AsmPath("maps/Absent.asm")
    with load_tree(LIST_PATH, *LIST_START) as tree:
        need_unreadable(lambda: tree.read_file(absent), str(absent))
        unlisted: MapLabel = MapLabel("Absent")
        need_unreadable(lambda: THINGS.read_entries(tree, unlisted), str(absent))


@expected_failure("a file that is not UTF-8 is unreadable, naming the path")
def test_a_file_that_is_not_utf_8_is_unreadable() -> None:
    with write_tree(LIST_PATH, b"Grove_Events:\n\tdef_things ; \xff\xfe\n") as root:
        tree: LoadedTree = LoadedTree(root)
        need_unreadable(lambda: tree.read_file(LIST_PATH), str(LIST_PATH))
        need_unreadable(lambda: THINGS.read_entries(tree, MAP), str(LIST_PATH))


# ------------------------------------------------------------ mapped fields

@expected_failure("a table maps the fields and fixed values of its row shapes, not those of its head")
def test_a_table_maps_the_fields_of_every_row_shape() -> None:
    things: frozenset[FieldName] = THINGS.list_mapped_fields()
    need(things == frozenset(named(x="", y="", flag="", kind="")), f"mapped {sorted(things)}")
    links: frozenset[FieldName] = LINKS.list_mapped_fields()
    need(links == frozenset(named(direction="", target="")), f"mapped {sorted(links)}")


# --------------------------------------------------------------- the head

@expected_failure("without a label to start after, the head is the one that names the map")
def test_the_head_is_found_by_the_map_it_names() -> None:
    read: ReadList = read_links("\tmap_head Meadow, 1", "\tlink north, AAA", "",
                                "\tmap_head Grove, 2", "\tlink south, BBB")
    targets: list[str] = list_texts(read, "target")
    need(targets == ["BBB"], f"read the links {targets}")


@expected_failure("a list without a head naming the map is unreadable, naming file and map")
def test_no_head_naming_the_map_is_unreadable() -> None:
    need_unreadable(lambda: read_links("\tmap_head Meadow, 1", "\tlink north, AAA"),
                    str(LINKS_PATH), str(MAP))


@expected_failure("two heads naming one map are refused, naming both lines")
def test_two_heads_naming_one_map_are_unreadable() -> None:
    blanks: tuple[str, ...] = ("",) * 10
    need_unreadable(lambda: read_links(*blanks, "\tmap_head Grove, 1", *blanks, "\tmap_head Grove, 2"),
                    str(LINKS_PATH), str(MAP), "11", "22")


@expected_failure("with a label to start after, the head is the first one after it")
def test_the_head_is_the_first_one_after_the_label() -> None:
    read: ReadList = read_things("\tdef_things", "\tthing_event 1, 1", "Grove_Events:",
                                 "\tdef_things", "\tthing_event 2, 2")
    xs: list[str] = list_texts(read, "x")
    need(xs == ["2"], f"read the rows {xs}")


@expected_failure("a head inside a macro definition after the label is not the list's head")
def test_a_head_inside_a_macro_after_the_label_is_not_taken() -> None:
    read: ReadList = read_things("Grove_Events:", "MACRO helper", "\tdef_things", "\tthing_event 9, 9",
                                 "ENDM", "\tdef_things", "\tthing_event 1, 1")
    xs: list[str] = list_texts(read, "x")
    need(xs == ["1"], f"read the rows {xs}")


@expected_failure("a head past the next global label belongs to another block and is not taken")
def test_a_head_past_the_next_label_is_not_taken() -> None:
    need_unreadable(lambda: read_things("Grove_Events:", "Meadow_Events:", "\tdef_things",
                                        "\tthing_event 1, 1"), str(LIST_PATH))


@expected_failure("a list whose start label is missing is unreadable")
def test_a_missing_label_is_unreadable() -> None:
    need_unreadable(lambda: read_things("\tdef_things", "\tthing_event 1, 1"), str(LIST_PATH))


@expected_failure("a list whose start label is defined twice is unreadable")
def test_a_duplicate_label_is_unreadable() -> None:
    need_unreadable(lambda: read_things(*LIST_START, *LIST_START), str(LIST_PATH))


@expected_failure("a label followed by no head is unreadable")
def test_a_label_with_no_head_after_it_is_unreadable() -> None:
    need_unreadable(lambda: read_things("Grove_Events:", ""), str(LIST_PATH))


@expected_failure("a head after the label that its pattern cannot read is unreadable, naming its line")
def test_a_head_the_pattern_cannot_read_is_unreadable() -> None:
    blanks: tuple[str, ...] = ("",) * 10
    need_unreadable(lambda: read_things(*blanks, "Grove_Events:", "\tdef_things 1, 2"),
                    str(LIST_PATH), "12")


# ------------------------------------------------------------------ the rows

@expected_failure("rows are read in file order, each with its values and where each was written")
def test_rows_are_read_in_file_order_with_their_spans() -> None:
    read: ReadList = read_things(*LIST_START, "\tthing_event  9,  8 ; far", "\tthing_event 1, 2")
    need(read.numbers() == [3, 4], f"read lines {read.numbers()}")
    found: list[dict[FieldName, SourceText]] = [dict(entry.values) for entry in read.entries]
    need(found == [named(x="9", y="8"), named(x="1", y="2")], f"read {found}")
    for entry in read.entries:
        code: str = read.asm_file.find_line(entry.line).code
        need((entry.map, entry.path, entry.variant, entry.problem) == (MAP, LIST_PATH, THING_ROW, ""),
             f"read {entry.map}, {entry.path}, {entry.variant}, {entry.problem!r}")
        need(set(entry.spans) == set(entry.values), f"spans for {sorted(entry.spans)}")
        for name, span in entry.spans.items():
            written: str = code[span.start:span.end]
            need((written, span.line, span.path) == (entry.values[name], entry.line, entry.path),
                 f"the span of {name} holds {written!r} on line {span.line} of {span.path}")


@expected_failure("a shorthand row carries the values it stands for, with no span for them")
def test_a_shorthand_row_carries_fixed_and_default_values_without_spans() -> None:
    read: ReadList = read_things(*LIST_START, "\tpost_event 5")
    need(len(read.entries) == 1, f"read {len(read.entries)} entries")
    entry: MappedFields = read.entries[0]
    need(dict(entry.values) == named(x="5", flag="-1", kind="POST"), f"read {dict(entry.values)}")
    need(sorted(entry.spans) == [FieldName("x")], f"spans for {sorted(entry.spans)}")
    need(entry.variant == POST_ROW, f"read as {entry.variant}")


@expected_failure("blank and comment-only lines inside the block are skipped")
def test_blank_and_comment_lines_are_skipped() -> None:
    read: ReadList = read_things(*LIST_START, "", "; a comment", "\t; another", "   ",
                                 "\tthing_event 1, 1")
    need(read.numbers() == [7], f"read lines {read.numbers()}")


@expected_failure("a kept line inside the block is skipped, whatever its arguments")
def test_an_allowed_line_is_skipped() -> None:
    read: ReadList = read_things(*LIST_START, "\tthing_event 1, 1", "\tDEF GROUP_X  EQU GROUP_Y",
                                 "\tthing_event 2, 2")
    xs: list[str] = list_texts(read, "x")
    need(xs == ["1", "2"], f"read the rows {xs}")


@expected_failure("any other line makes the list unreadable, naming it")
def test_another_line_makes_the_list_unreadable() -> None:
    need_unreadable(lambda: read_things(*LIST_START, "\tthing_event 1, 1", "\tstray_macro 4"),
                    f"{LIST_PATH}:4", "stray_macro 4")


@expected_failure("a row behind a local label is an entry, its spans still columns of the whole line")
def test_a_row_behind_a_local_label_is_an_entry() -> None:
    read: ReadList = read_things(*LIST_START, ".x: thing_event 3, 4")
    xs: list[str] = list_texts(read, "x")
    need(read.numbers() == [3] and xs == ["3"], f"read lines {read.numbers()}, rows {xs}")
    entry: MappedFields = read.entries[0]
    code: str = read.asm_file.find_line(entry.line).code
    written: dict[FieldName, str] = {n: code[s.start:s.end] for n, s in entry.spans.items()}
    need(written == named(x="3", y="4"), f"the spans hold {written}")


@expected_failure("a line holding only a local label is not a row and makes the list unreadable")
def test_a_line_holding_only_a_local_label_is_unreadable() -> None:
    need_unreadable(lambda: read_things(*LIST_START, ".alone:", "\tthing_event 1, 1"),
                    f"{LIST_PATH}:3", ".alone:")


@expected_failure("a row with a wrong argument count is a problem entry that keeps its place")
def test_a_wrong_argument_count_is_a_problem_entry_in_place() -> None:
    read: ReadList = read_things(*LIST_START, "\tthing_event 1, 1", "\tthing_event 2",
                                 "\tthing_event 3, 3")
    need(read.numbers() == [3, 4, 5], f"read lines {read.numbers()}")
    xs: list[str] = list_texts(read, "x")
    need(xs == ["1", "?", "3"], f"read the rows {xs}")
    need_problem_entry(read.entries[1], f"{LIST_PATH}:4")


@expected_failure("a row no shape can read is a problem entry that keeps its place")
def test_an_unreadable_row_name_is_a_problem_entry_in_place() -> None:
    read: ReadList = read_things(*LIST_START, "\todd_event 1, 2, 3", "\tthing_event 3, 3")
    need(read.numbers() == [3, 4], f"read lines {read.numbers()}")
    need_problem_entry(read.entries[0], f"{LIST_PATH}:3")


@expected_failure("a row two shapes read is a problem naming both, neither one chosen")
def test_two_candidate_shapes_are_a_problem() -> None:
    first: MacroLine = MacroLine("thing_event {x}, {y}")
    second: MacroLine = MacroLine("thing_event {left}, {top}")
    table: Table = Table(file="maps/{label}.asm", head=_THINGS_HEAD, rows=(first, second),
                         after_label="{label}_Events")
    read: ReadList = read_table(table, LIST_PATH, *LIST_START, "\tthing_event 1, 2")
    need(len(read.entries) == 1, f"read {len(read.entries)} entries")
    need_problem_entry(read.entries[0], f"{LIST_PATH}:3", first.pattern, second.pattern)


# ----------------------------------------------------------- where it ends

@expected_failure("a block ends at a line defining a global label")
def test_a_block_ends_at_a_global_label() -> None:
    read: ReadList = read_things(*LIST_START, "\tthing_event 1, 1", "GroveScript::",
                                 "\tthing_event 2, 2")
    xs: list[str] = list_texts(read, "x")
    need(xs == ["1"], f"read the rows {xs}")


@expected_failure("a block ends at the next head")
def test_a_block_ends_at_the_next_head() -> None:
    read: ReadList = read_links("\tmap_head Grove, 1", "\tlink north, AAA", "\tmap_head Meadow, 2",
                                "\tlink south, BBB")
    need(read.numbers() == [2], f"read lines {read.numbers()}")


@expected_failure("a block ends at a macro named as ending the list")
def test_a_block_ends_at_an_ending_macro() -> None:
    read: ReadList = read_things(*LIST_START, "\tthing_event 1, 1", "\tdef_others",
                                 "\tthing_event 2, 2")
    xs: list[str] = list_texts(read, "x")
    need(xs == ["1"], f"read the rows {xs}")


@expected_failure("the last block of a file ends where the file does")
def test_a_block_ends_at_the_end_of_the_file() -> None:
    read: ReadList = read_links("\tmap_head Grove, 1", "\tlink north, AAA", "\tlink south, BBB")
    need(read.numbers() == [2, 3], f"read lines {read.numbers()}")


@expected_failure("a head with no row under it gives no entry")
def test_an_empty_list_has_no_entry() -> None:
    read: ReadList = read_links("\tmap_head Grove, 1", "", "\tmap_head Meadow, 2")
    need(read.entries == [], f"read lines {read.numbers()}")


@expected_failure("lines of a macro definition are neither rows nor heads")
def test_lines_inside_a_macro_definition_are_not_read() -> None:
    read: ReadList = read_links("MACRO helper", "\tmap_head Grove, 9", "\tlink west, ZZZ", "ENDM",
                                "\tmap_head Grove, 1", "\tlink north, AAA", "MACRO inner",
                                "\tlink east, YYY", "ENDM", "\tlink south, BBB")
    need(read.numbers() == [6, 10], f"read lines {read.numbers()}")


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?:\.?\w+::?\s+)?(?P<word>\w+)\s*(?P<rest>.*)")
_VANILLA_ROW_WORDS: dict[EventList, tuple[str, ...]] = {
    "warp": ("warp_event",), "coord": ("coord_event",), "bg": ("bg_event",), "object": ("object_event",),
}
_UNREADABLE_WORDS: tuple[str, ...] = ("fruittree_event", "pokemon_event")
_POLISHED_ROW_WORDS: dict[EventList, tuple[str, ...]] = {
    **_VANILLA_ROW_WORDS,
    "object": ("object_event", "itemball_event", "keyitemball_event", "tmhmball_event", "cuttree_event",
               "strengthboulder_event", "smashrock_event", "pc_nurse_event", "mart_clerk_event",
               *_UNREADABLE_WORDS),
}


class RawCall(NamedTuple):
    number: int
    word: str
    arguments: list[str]


NumberedArguments = tuple[int, list[str]]
RowsByMap = dict[MapLabel, list[NumberedArguments]]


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


def list_written_texts(entry: MappedFields, asm_file: AsmFile) -> list[str]:
    """The text under each span of `entry`, left to right."""
    code: str = asm_file.find_line(entry.line).code
    return [code[span.start:span.end] for span in sorted(entry.spans.values(), key=lambda s: s.start)]


def list_raw_connections(source: Path, head_word: str) -> RowsByMap:
    """The number and arguments of each `connection` line, under the map its head names."""
    rows_by_map: RowsByMap = {}
    label: MapLabel | None = None
    for call in read_raw_calls(source):
        if call.word == head_word:
            label = MapLabel(call.arguments[0])
            rows_by_map[label] = []
        elif call.word == "connection":
            assert label is not None
            row: NumberedArguments = (call.number, call.arguments)
            rows_by_map[label].append(row)
    return rows_by_map


def need_connections_read(folder: str, table: Table, head_word: str, pinned_count: int) -> None:
    root: Path = require_tree_root(folder)
    expected: RowsByMap = list_raw_connections(root / table.file, head_word)
    started: float = time.perf_counter()
    tree: LoadedTree = LoadedTree(root)
    broken: list[str] = []
    total: int = 0
    path: AsmPath = AsmPath(table.file)
    for map_label, rows in expected.items():
        entries: list[MappedFields] = table.read_entries(tree, map_label)
        asm_file: AsmFile = tree.read_file(path)
        found: list[NumberedArguments] = [
            (asm_file.find_line(e.line).number, list_written_texts(e, asm_file)) for e in entries]
        total += len(entries)
        if found != rows or any(e.problem or e.map != map_label for e in entries):
            broken.append(f"{map_label}: read {found}, the file has {rows}")
    oracle_count: int = sum(len(rows) for rows in expected.values())
    print(f"  {folder}: {total} connections of {len(expected)} maps "
          f"in {time.perf_counter() - started:.1f}s")
    need(oracle_count > 0, f"{folder}: the oracle found no connection")
    need(not broken, f"{folder}: {len(broken)} maps differ, first {broken[:SAMPLE_SIZE]}")
    need(total == oracle_count == pinned_count, f"{folder}: {total} read, {oracle_count} in the file, "
                                                f"{pinned_count} expected")


@expected_failure("every connection of pokecrystal is read")
def test_every_connection_of_pokecrystal_is_read() -> None:
    need_connections_read("pokecrystal", VANILLA_CONNECTIONS, "map_attributes", 142)


@expected_failure("every connection of polishedcrystal is read, past the definitions kept in a block")
def test_every_connection_of_polishedcrystal_is_read() -> None:
    need_connections_read("polishedcrystal", POLISHED_CONNECTIONS, "map_attributes", 206)


@expected_failure("every connection of Prism is read")
def test_every_connection_of_prism_is_read() -> None:
    need_connections_read("pokeprism", PRISM_CONNECTIONS, "map_header_2", 86)


class ListTally(NamedTuple):
    rows: int
    problem_words: list[str]
    broken: list[str]


def read_event_list(tree: LoadedTree, sources: list[Path], table: Table,
                    words: tuple[str, ...]) -> ListTally:
    """Each map's list against every call of one of `words` in its file."""
    total: int = 0
    problem_words: list[str] = []
    broken: list[str] = []
    for source in sources:
        map_label: MapLabel = MapLabel(source.stem)
        calls: list[RawCall] = [c for c in read_raw_calls(source) if c.word in words]
        entries: list[MappedFields] = table.read_entries(tree, map_label)
        path: AsmPath = AsmPath(f"maps/{map_label}.asm")
        asm_file: AsmFile = tree.read_file(path)
        numbers: list[int] = [asm_file.find_line(e.line).number for e in entries]
        total += len(entries)
        if numbers != [c.number for c in calls]:
            broken.append(f"{map_label}: read lines {numbers}, the file has {[c.number for c in calls]}")
            continue
        for entry, call in zip(entries, calls):
            if entry.problem:
                problem_words.append(call.word)
            elif list_written_texts(entry, asm_file) != call.arguments:
                broken.append(f"{map_label}:{call.number}: read {list_written_texts(entry, asm_file)}")
    return ListTally(total, problem_words, broken)


def need_event_lists_read(folder: str, tables: dict[EventList, Table],
                          words: dict[EventList, tuple[str, ...]],
                          pinned_counts: dict[EventList, int], unreadable_count: int) -> None:
    root: Path = require_tree_root(folder)
    sources: list[Path] = sorted((root / "maps").glob("*.asm"))
    tree: LoadedTree = LoadedTree(root)
    problem_words: list[str] = []
    for name, table in tables.items():
        started: float = time.perf_counter()
        tally: ListTally = read_event_list(tree, sources, table, words[name])
        print(f"  {folder}: {tally.rows} {name} rows of {len(sources)} maps, "
              f"{len(tally.problem_words)} unreadable, in {time.perf_counter() - started:.1f}s")
        need(not tally.broken,
             f"{folder} {name}: {len(tally.broken)} differ, first {tally.broken[:SAMPLE_SIZE]}")
        need(tally.rows == pinned_counts[name] > 0,
             f"{folder} {name}: {tally.rows} rows, {pinned_counts[name]} expected")
        problem_words.extend(tally.problem_words)
    need(len(problem_words) == unreadable_count,
         f"{folder}: {len(problem_words)} problem entries, {unreadable_count} expected")
    strays: list[str] = [word for word in problem_words if word not in _UNREADABLE_WORDS]
    need(not strays, f"{folder}: problem entries of {sorted(set(strays))}")


@expected_failure("every event list of pokecrystal is read, no row unreadable")
def test_every_event_list_of_pokecrystal_is_read() -> None:
    counts: dict[EventList, int] = {"warp": 1312, "coord": 114, "bg": 792, "object": 1466}
    need_event_lists_read("pokecrystal", VANILLA_EVENT_LISTS, _VANILLA_ROW_WORDS, counts, 0)


@expected_failure("every event list of polishedcrystal is read, the computed shorthands unreadable")
def test_every_event_list_of_polishedcrystal_is_read() -> None:
    counts: dict[EventList, int] = {"warp": 2074, "coord": 279, "bg": 1378, "object": 2818}
    need_event_lists_read("polishedcrystal", POLISHED_EVENT_LISTS, _POLISHED_ROW_WORDS, counts, 121)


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
