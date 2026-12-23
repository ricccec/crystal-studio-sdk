#!/usr/bin/env python3
"""Reading the entry of a map from a table of labels above the `INCBIN` of each file.

The hermetic half writes a small table and its files into a temporary directory and pins which
`INCBIN` a label stands above, what the entry holds, which entries are unreadable and why, which
section holds a label and which declarations are refused.

The real half reads every map of the pinned trees and compares with the raw lines of the tree,
split by a regular expression that shares no code with the mapping, and with the sizes of the
files on disk. No pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on its
own assertion, and a marked test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_include_reading.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_include_reading.py --runxfail   # markers ignored
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.includes.include_table import IncludeTable  # noqa: E402
from crystal_studio_sdk.mappings.includes.sections import SectionName  # noqa: E402
from crystal_studio_sdk.mappings.mapping import MAP_FIELD, MappedFields  # noqa: E402
from crystal_studio_sdk.mappings.parsed_tree import DataPath, LoadedTree, TreePath  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("include_declarations")
VANILLA_MAP_BLOCKS: IncludeTable = _declarations.VANILLA_MAP_BLOCKS
POLISHED_MAP_BLOCKS: IncludeTable = _declarations.POLISHED_MAP_BLOCKS
PRISM_MAP_BLOCKS: IncludeTable = _declarations.PRISM_MAP_BLOCKS

TestFn = Callable[[], None]
Result = TypeVar("Result")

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


# ----------------------------------------------------------------- test data

TABLE_PATH: AsmPath = AsmPath("data/grids.asm")
SIZE_FIELD: FieldName = FieldName("grid_size")
SECTION_FIELD: FieldName = FieldName("grid_section")
LABEL_FORM: str = "{label}_Grid"
NEW_FILE_FORM: str = "maps/{label}.bin"
PACKED_SUFFIX: str = ".lz"

GRIDS: IncludeTable = IncludeTable(file=TABLE_PATH, label=LABEL_FORM, provides=SIZE_FIELD,
                                   section_field=SECTION_FIELD, new_file=NEW_FILE_FORM)
PACKED_GRIDS: IncludeTable = IncludeTable(
    file=TABLE_PATH, label=LABEL_FORM, provides=SIZE_FIELD, section_field=SECTION_FIELD,
    new_file=NEW_FILE_FORM, built_suffix=PACKED_SUFFIX)
PREFIXED_GRIDS: IncludeTable = IncludeTable(
    file=TABLE_PATH, label="Grid_{label}_Data", provides=SIZE_FIELD,
    section_field=SECTION_FIELD, new_file=NEW_FILE_FORM)

GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
COPSE: MapLabel = MapLabel("Copse")
#: A map whose name is also in the text a template writes before it.
GRID: MapLabel = MapLabel("Grid")

SECTION_NAME: SectionName = SectionName("Grid Data 1")
OTHER_SECTION_NAME: SectionName = SectionName("Grid Data 2")
SECTION_LINE: str = f'SECTION "{SECTION_NAME}", ROMX'
OTHER_SECTION_LINE: str = f'SECTION "{OTHER_SECTION_NAME}", ROMX'
GROVE_LABEL_LINE: str = "Grove_Grid:"
GROVE_INCBIN_LINE: str = '\tINCBIN "maps/Grove.bin"'
PACKED_INCBIN_LINE: str = '\tINCBIN "maps/Grove.bin.lz"'

GROVE_FILE: DataPath = DataPath("maps/Grove.bin")
# Not UTF-8, so a file that is measured cannot have been read as text. The sizes differ.
GROVE_BYTES: bytes = b"\xff\x00\xfe\x01\x80\x02\x03\x04\x05\x06\x07\x08"
BUILT_BYTES: bytes = b"\x1f\x8b\x00"
REWRITTEN_BYTES: bytes = b"\x09\x09\x09\x09\x09"
BUILT_FILE: DataPath = DataPath(GROVE_FILE + PACKED_SUFFIX)
FILES: dict[DataPath, bytes] = {GROVE_FILE: GROVE_BYTES}


# ------------------------------------------------------------------- helpers

@contextmanager
def load_tree(lines: tuple[str, ...],
              files: Mapping[DataPath, bytes] = FILES) -> Generator[LoadedTree]:
    """A tree in a temporary directory: the table holding `lines`, and `files` beside it."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        table_content: bytes = ("\n".join(lines) + "\n").encode("utf-8")
        contents: dict[TreePath, bytes] = {TABLE_PATH: table_content, **files}
        for path, content in contents.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        yield LoadedTree(root)


def read_entry(table: IncludeTable, tree: LoadedTree, map: MapLabel) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: table.read_entries(tree, map),
                                            f"reading the entry of {map}")
    need(len(entries) == 1, f"{map}: {len(entries)} entries, expected one")
    return entries[0]


def find_id(tree: LoadedTree, number: int) -> LineId:
    """The id of the table's line `number`, counted from 1."""
    asm_file: AsmFile = tree.read_file(TABLE_PATH)
    return asm_file.lines[number - 1].id


def build_values(map: MapLabel, size: int, section: SectionName) -> dict[FieldName, SourceText]:
    return {MAP_FIELD: SourceText(map), SIZE_FIELD: SourceText(str(size)),
            SECTION_FIELD: SourceText(section)}


def need_entry(tree: LoadedTree, entry: MappedFields, map: MapLabel, label_number: int,
               size: int = len(GROVE_BYTES), section: SectionName = SECTION_NAME) -> None:
    """The readable entry of `map`, whose label is on the table's line `label_number`."""
    need(entry.problem == "", f"{map}: has the problem {entry.problem!r}")
    wanted: dict[FieldName, SourceText] = build_values(map, size, section)
    need(dict(entry.values) == wanted, f"{map}: values {dict(entry.values)}, expected {wanted}")
    need(entry.map == map, f"{map}: the entry is of {entry.map}")
    need(entry.path == TABLE_PATH, f"{map}: the path is {entry.path}")
    need(entry.variant is None, f"{map}: the variant is {entry.variant}")
    label_id: LineId = find_id(tree, label_number)
    need(entry.line == label_id, f"{map}: the line is not the label's line {label_number}")


def need_reading(table: IncludeTable, lines: tuple[str, ...], label_number: int,
                 size: int = len(GROVE_BYTES), section: SectionName = SECTION_NAME,
                 files: Mapping[DataPath, bytes] = FILES) -> None:
    """The map `Grove` of the table holding `lines` reads as given."""
    with load_tree(lines, files) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        need_entry(tree, entry, GROVE, label_number, size, section)


def need_problem(table: IncludeTable, lines: tuple[str, ...], numbers: tuple[int, ...],
                 files: Mapping[DataPath, bytes] = FILES) -> None:
    """The map `Grove` reads as an entry holding only a problem, which gives the table's path
    and one of the line `numbers`. The first number is the label's line."""
    with load_tree(lines, files) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        need(entry.problem != "", f"no problem, the values are {dict(entry.values)}")
        places: str = "|".join(str(number) for number in numbers)
        place: str = rf"{re.escape(TABLE_PATH)}:(?:{places})(?!\d)"
        need(re.search(place, entry.problem) is not None,
             f"the problem does not give {TABLE_PATH} and a line of {numbers}: {entry.problem!r}")
        need(dict(entry.values) == {}, f"a problem entry holds {dict(entry.values)}")
        need(dict(entry.spans) == {}, f"a problem entry has the spans {dict(entry.spans)}")
        need(entry.variant is None, f"a problem entry has the variant {entry.variant}")
        need((entry.map, entry.path) == (GROVE, TABLE_PATH),
             f"the entry is of {entry.map} in {entry.path}")
        label_id: LineId = find_id(tree, numbers[0])
        need(entry.line == label_id, f"the line is not the label's line {numbers[0]}")


def need_unreadable_label(lines: tuple[str, ...]) -> None:
    with load_tree(lines) as tree:
        error: BaseException | None = raised_by(lambda: GRIDS.read_entries(tree, GROVE))
        need(isinstance(error, Unreadable), f"raised {error!r}, not Unreadable")
        for name in (TABLE_PATH, "Grove_Grid"):
            need(name in str(error), f"the refusal does not name {name}: {error}")


def need_refused_declaration(label: str = LABEL_FORM, new_file: str = NEW_FILE_FORM,
                             provides: FieldName = SIZE_FIELD,
                             section_field: FieldName = SECTION_FIELD) -> None:
    error: BaseException | None = raised_by(lambda: IncludeTable(
        file=TABLE_PATH, label=label, provides=provides, section_field=section_field,
        new_file=new_file))
    need(isinstance(error, ValueError), f"the declaration raised {error!r}, not ValueError")


# -------------------------------------------------------------- declarations

@expected_failure("a label pattern that does not stand for the map is refused")
def test_a_label_pattern_without_the_map_is_refused() -> None:
    need_refused_declaration(label="All_Grids")


@expected_failure("a new file's path that does not stand for the map is refused")
def test_a_new_file_path_without_the_map_is_refused() -> None:
    need_refused_declaration(new_file="maps/grid.bin")


@expected_failure("the size and the section cannot share a field name")
def test_one_name_for_the_size_and_the_section_is_refused() -> None:
    need_refused_declaration(section_field=SIZE_FIELD)


@expected_failure("the size cannot take the name of the map's field")
def test_a_size_field_named_as_the_map_field_is_refused() -> None:
    need_refused_declaration(provides=MAP_FIELD)


@expected_failure("the section cannot take the name of the map's field")
def test_a_section_field_named_as_the_map_field_is_refused() -> None:
    need_refused_declaration(section_field=MAP_FIELD)


@expected_failure("the mapped fields are the map's, the size and the section")
def test_the_mapped_fields_are_the_label_the_size_and_the_section() -> None:
    fields: frozenset[FieldName] = need_done(GRIDS.list_mapped_fields, "listing the fields")
    wanted: frozenset[FieldName] = frozenset({MAP_FIELD, SIZE_FIELD, SECTION_FIELD})
    need(fields == wanted, f"the fields are {set(fields)}")


# ---------------------------------------------------------------- the entry

@expected_failure("an entry holds the map, the file's size and the section's name")
def test_an_entry_holds_the_map_the_file_size_and_the_section() -> None:
    need_reading(GRIDS, (SECTION_LINE, "", GROVE_LABEL_LINE, GROVE_INCBIN_LINE), 3)


@expected_failure("the written spans are the map in the label and the name of the section")
def test_the_spans_cover_the_map_in_the_label_and_the_section_name() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "  Grid_Grove_Data:", GROVE_INCBIN_LINE)
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(PREFIXED_GRIDS, tree, GROVE)
        need_entry(tree, entry, GROVE, 2)
        label_start: int = lines[1].index(GROVE)
        name_start: int = SECTION_LINE.index(SECTION_NAME)
        label_id: LineId = find_id(tree, 2)
        section_id: LineId = find_id(tree, 1)
        label_text: SourceText = SourceText(GROVE)
        name_text: SourceText = SourceText(SECTION_NAME)
        label_span: Span = Span(TABLE_PATH, label_id, label_start,
                                label_start + len(GROVE), label_text)
        section_span: Span = Span(TABLE_PATH, section_id, name_start,
                                  name_start + len(SECTION_NAME), name_text)
        wanted: dict[FieldName, Span] = {MAP_FIELD: label_span, SECTION_FIELD: section_span}
        need(dict(entry.spans) == wanted, f"the spans are {dict(entry.spans)}")


@expected_failure("the label's span is past the template's text, though that holds the name too")
def test_the_span_of_a_name_the_template_also_holds_is_past_its_text() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "Grid_Grid_Data:", GROVE_INCBIN_LINE)
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(PREFIXED_GRIDS, tree, GRID)
        need_entry(tree, entry, GRID, 2)
        label_start: int = len("Grid_")
        label_id: LineId = find_id(tree, 2)
        label_text: SourceText = SourceText(GRID)
        label_span: Span = Span(TABLE_PATH, label_id, label_start, label_start + len(GRID),
                                label_text)
        need(entry.spans.get(MAP_FIELD) == label_span, f"the spans are {dict(entry.spans)}")


@expected_failure("an exported label with a comment stands above its INCBIN")
def test_an_exported_label_with_a_comment_is_read() -> None:
    need_reading(GRIDS, (SECTION_LINE, "Grove_Grid:: ; unreferenced", GROVE_INCBIN_LINE), 2)


@expected_failure("every label stacked above one INCBIN reads that file")
def test_labels_stacked_above_one_incbin_all_read_its_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, "Glade_Grid::", "Copse_Grid:",
                              GROVE_INCBIN_LINE)
    with load_tree(lines) as tree:
        for number, map in enumerate((GROVE, GLADE, COPSE), start=2):
            entry: MappedFields = read_entry(GRIDS, tree, map)
            need_entry(tree, entry, map, number)


@expected_failure("blank and comment lines stand between a label and its INCBIN")
def test_blank_and_comment_lines_before_the_incbin_are_passed_over() -> None:
    need_reading(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, "", "; the grid", "\t; indented",
                         "Glade_Grid: ; unreferenced", "   ", GROVE_INCBIN_LINE), 2)


@expected_failure("an INCBIN of a macro definition is not the label's")
def test_an_incbin_inside_a_macro_definition_is_passed_over() -> None:
    need_reading(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, "MACRO grid",
                         '\tINCBIN "maps/Absent.bin"', "ENDM", GROVE_INCBIN_LINE), 2)


@expected_failure("a label written in a macro definition is not the map's entry")
def test_a_label_inside_a_macro_definition_is_not_the_entry() -> None:
    need_reading(GRIDS, ("MACRO grid", GROVE_LABEL_LINE, "ENDM", SECTION_LINE,
                         GROVE_LABEL_LINE, GROVE_INCBIN_LINE), 5)


@expected_failure("the size is the source file's when its built file is not there")
def test_the_size_is_the_source_file_when_the_built_file_is_absent() -> None:
    need_reading(PACKED_GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, PACKED_INCBIN_LINE), 2)


@expected_failure("the size is the source file's when its built file is there too")
def test_the_size_is_not_the_built_file_that_is_there() -> None:
    files: dict[DataPath, bytes] = {**FILES, BUILT_FILE: BUILT_BYTES}
    need_reading(PACKED_GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, PACKED_INCBIN_LINE), 2,
                 files=files)


@expected_failure("the size is that of the file the tree holds")
def test_the_size_follows_a_file_written_to_the_tree() -> None:
    with load_tree((SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)) as tree:
        tree.write_file(GROVE_FILE, REWRITTEN_BYTES)
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        need_entry(tree, entry, GROVE, 2, size=len(REWRITTEN_BYTES))


@expected_failure("a label that is not defined makes the entry unreadable")
def test_a_missing_label_is_unreadable() -> None:
    need_unreadable_label((SECTION_LINE, "Glade_Grid:", GROVE_INCBIN_LINE))


@expected_failure("a label defined twice makes the entry unreadable")
def test_a_label_defined_twice_is_unreadable() -> None:
    need_unreadable_label((SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                           GROVE_LABEL_LINE, GROVE_INCBIN_LINE))


# ----------------------------------------------------------------- problems

@expected_failure("a label line that holds more than the label is a problem")
def test_a_label_line_holding_more_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, "Grove_Grid: db 1", GROVE_INCBIN_LINE), (2,))


@expected_failure("a label with no line below it is a problem")
def test_a_label_with_nothing_below_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_INCBIN_LINE, GROVE_LABEL_LINE, "; end"), (3,))


@expected_failure("data between a label and an INCBIN is not passed over")
def test_data_between_the_label_and_the_incbin_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, "\tdb 1", GROVE_INCBIN_LINE), (2, 3))


@expected_failure("a label line holding data is not passed over on the way to an INCBIN")
def test_a_lower_label_line_holding_data_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, "Glade_Grid: db 1",
                         GROVE_INCBIN_LINE), (2, 3))


@expected_failure("a lower label with an INCBIN beside it is not a bare label, nor the INCBIN")
def test_a_lower_label_line_holding_the_incbin_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE,
                         'Glade_Grid: INCBIN "maps/Grove.bin"'), (2, 3))


@expected_failure("a local label between a label and its INCBIN is not passed over")
def test_a_local_label_before_the_incbin_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, ".part:", GROVE_INCBIN_LINE), (2, 3))


@expected_failure("an INCBIN of part of a file is a problem")
def test_an_incbin_of_part_of_a_file_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE + ", 0, 4"), (2, 3))


@expected_failure("an INCBIN whose path is not quoted is a problem")
def test_an_unquoted_path_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, "\tINCBIN maps/Grove.bin"), (2, 3))


@expected_failure("a path without the built suffix is a problem, not measured as it is")
def test_a_path_without_the_built_suffix_is_a_problem() -> None:
    need_problem(PACKED_GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE), (2, 3))


@expected_failure("a source file that is missing is a problem, though the built one is there")
def test_a_missing_source_file_is_a_problem() -> None:
    files: dict[DataPath, bytes] = {BUILT_FILE: BUILT_BYTES}
    need_problem(PACKED_GRIDS, (SECTION_LINE, GROVE_LABEL_LINE, PACKED_INCBIN_LINE), (2, 3),
                 files=files)


@expected_failure("a label above every SECTION is a problem")
def test_a_label_above_every_section_is_a_problem() -> None:
    need_problem(GRIDS, (GROVE_LABEL_LINE, GROVE_INCBIN_LINE, SECTION_LINE), (1,))


@expected_failure("a section ends at ENDSECTION")
def test_a_label_after_the_end_of_a_section_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, "ENDSECTION", GROVE_LABEL_LINE, GROVE_INCBIN_LINE), (3,))


@expected_failure("a SECTION line that cannot be read is a problem, not passed over")
def test_a_label_under_an_unread_section_line_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, f'SECTION "{OTHER_SECTION_NAME}"', GROVE_LABEL_LINE,
                         GROVE_INCBIN_LINE), (3, 2))


@expected_failure("a UNION section is not read, nor passed over")
def test_a_label_under_a_union_section_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, f'SECTION UNION "{OTHER_SECTION_NAME}", WRAM0',
                         GROVE_LABEL_LINE, GROVE_INCBIN_LINE), (3, 2))


@expected_failure("a FRAGMENT section is not read, nor passed over")
def test_a_label_under_a_fragment_section_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, f'SECTION FRAGMENT "{OTHER_SECTION_NAME}", ROMX',
                         GROVE_LABEL_LINE, GROVE_INCBIN_LINE), (3, 2))


@expected_failure("a section whose name is not quoted is not read, nor passed over")
def test_a_label_under_a_section_with_an_unquoted_name_is_a_problem() -> None:
    need_problem(GRIDS, (SECTION_LINE, "SECTION Grid, ROMX", GROVE_LABEL_LINE,
                         GROVE_INCBIN_LINE), (3, 2))


# ----------------------------------------------------------------- sections

@expected_failure("the section is the one of the last SECTION above the label")
def test_the_section_is_the_nearest_one_above_the_label() -> None:
    need_reading(GRIDS, (SECTION_LINE, OTHER_SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                         'SECTION "Below", ROMX'), 3, section=OTHER_SECTION_NAME)


@expected_failure("a SECTION after an ENDSECTION holds the labels below it")
def test_a_section_opened_after_an_end_holds_the_label() -> None:
    need_reading(GRIDS, (SECTION_LINE, "ENDSECTION", OTHER_SECTION_LINE, GROVE_LABEL_LINE,
                         GROVE_INCBIN_LINE), 4, section=OTHER_SECTION_NAME)


@expected_failure("a SECTION of a macro definition holds no label")
def test_a_section_inside_a_macro_definition_is_not_read() -> None:
    need_reading(GRIDS, (SECTION_LINE, "MACRO open", OTHER_SECTION_LINE, "ENDM",
                         GROVE_LABEL_LINE, GROVE_INCBIN_LINE), 5)


@expected_failure("an ENDSECTION of a macro definition ends no section")
def test_an_end_of_section_inside_a_macro_definition_is_not_read() -> None:
    need_reading(GRIDS, (SECTION_LINE, "MACRO close", "ENDSECTION", "ENDM", GROVE_LABEL_LINE,
                         GROVE_INCBIN_LINE), 5)


# --------------------------------------------------------------- real trees

_SECTION_LINE: re.Pattern[str] = re.compile(r'\s*SECTION\s+"(?P<name>[^"]*)"')
_LABEL_LINE: re.Pattern[str] = re.compile(r"(?P<label>[A-Za-z_]\w*)::?\s*$")
_INCBIN_LINE: re.Pattern[str] = re.compile(r'\s*INCBIN\s+"(?P<path>[^"]*)"\s*$')
_SAMPLE_SIZE: int = 3


class PinnedBlocks(NamedTuple):
    folder: str
    table: IncludeTable
    label_suffix: str                         # what the map's block label adds to its own
    built_suffix: str                         # what the `INCBIN` adds to the source file
    rows_path: AsmPath                        # the list that names every map
    row_word: str
    heads_path: AsmPath
    head_word: str
    consts_path: AsmPath
    const_word: str
    map_count: int
    sharing_count: int                        # maps whose `INCBIN` has another label
    oversize_count: int                       # maps whose file is larger than width x height


_CRYSTAL_ROWS_PATH: AsmPath = AsmPath("data/maps/maps.asm")
_CRYSTAL_HEADS_PATH: AsmPath = AsmPath("data/maps/attributes.asm")
_CRYSTAL_CONSTS_PATH: AsmPath = AsmPath("constants/map_constants.asm")
_PRISM_ROWS_PATH: AsmPath = AsmPath("maps/map_headers.asm")
_PRISM_HEADS_PATH: AsmPath = AsmPath("maps/second_map_headers.asm")
_PRISM_CONSTS_PATH: AsmPath = AsmPath("constants/map_dimension_constants.asm")

VANILLA: PinnedBlocks = PinnedBlocks(
    "pokecrystal", VANILLA_MAP_BLOCKS, "_Blocks", "",
    _CRYSTAL_ROWS_PATH, "map", _CRYSTAL_HEADS_PATH, "map_attributes",
    _CRYSTAL_CONSTS_PATH, "map_const", 388, 157, 0)
POLISHED: PinnedBlocks = PinnedBlocks(
    "polishedcrystal", POLISHED_MAP_BLOCKS, "_BlockData", ".lzp",
    _CRYSTAL_ROWS_PATH, "map", _CRYSTAL_HEADS_PATH, "map_attributes",
    _CRYSTAL_CONSTS_PATH, "map_const", 607, 191, 0)
PRISM: PinnedBlocks = PinnedBlocks(
    "pokeprism", PRISM_MAP_BLOCKS, "_BlockData", ".lz",
    _PRISM_ROWS_PATH, "map_header", _PRISM_HEADS_PATH, "map_header_2",
    _PRISM_CONSTS_PATH, "mapgroup", 448, 102, 7)


class RawEntry(NamedTuple):
    """One label of a blocks file, as the raw lines of the tree hold it."""

    label_number: int
    section: SectionName
    written_path: str


class NumberedLine(NamedTuple):
    number: int
    code: str


class WaitingLabel(NamedTuple):
    """A label whose `INCBIN` is not reached yet."""

    name: str
    number: int
    section: SectionName


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def list_numbered_code(source: Path) -> list[NumberedLine]:
    """The lines of `source` that hold code, with their numbers, macro definitions left out."""
    lines: list[NumberedLine] = []
    inside_definition: bool = False
    for number, raw in enumerate(source.read_text("utf-8").split("\n"), start=1):
        code: str = raw.split(";", 1)[0].rstrip()
        words: list[str] = code.split()
        inside_definition = inside_definition or words[:1] == ["MACRO"]
        if words and not inside_definition:
            line: NumberedLine = NumberedLine(number, code)
            lines.append(line)
        inside_definition = inside_definition and words[:1] != ["ENDM"]
    return lines


def list_call_arguments(source: Path, word: str) -> list[list[str]]:
    """The arguments of every call of `word` in `source`."""
    call: re.Pattern[str] = re.compile(rf"\s*{word}\s+(?P<arguments>\S.*)")
    found: list[re.Match[str] | None] = [call.match(code)
                                         for _, code in list_numbered_code(source)]
    return [[argument.strip() for argument in match.group("arguments").split(",")]
            for match in found if match is not None]


def read_raw_entries(source: Path) -> dict[str, RawEntry]:
    """Every label of a blocks file that stands above an `INCBIN`."""
    entries: dict[str, RawEntry] = {}
    section: SectionName = SectionName("")
    waiting: list[WaitingLabel] = []
    for number, code in list_numbered_code(source):
        opened: re.Match[str] | None = _SECTION_LINE.match(code)
        label: re.Match[str] | None = _LABEL_LINE.match(code)
        included: re.Match[str] | None = _INCBIN_LINE.match(code)
        if opened is not None:
            section = SectionName(opened.group("name"))
        elif code.strip() == "ENDSECTION":
            section = SectionName("")
        elif label is not None:
            found: WaitingLabel = WaitingLabel(label.group("label"), number, section)
            waiting.append(found)
        elif included is not None:
            for held in waiting:
                entry: RawEntry = RawEntry(held.number, held.section, included.group("path"))
                entries[held.name] = entry
            waiting = []
    return entries


def read_raw_areas(pinned: PinnedBlocks, root: Path) -> dict[MapLabel, int]:
    """Each map's width times height, by the constant its head names."""
    consts: list[list[str]] = list_call_arguments(root / pinned.consts_path, pinned.const_word)
    const_areas: dict[str, int] = {const: int(first) * int(second)
                                   for const, first, second, *_ in consts}
    heads: list[list[str]] = list_call_arguments(root / pinned.heads_path, pinned.head_word)
    return {MapLabel(label): const_areas[const] for label, const, *_ in heads}


def need_no_wrong(folder: str, what: str, wrong: Sequence[str]) -> None:
    need(not wrong, f"{folder}: {len(wrong)} maps {what}, such as {wrong[:_SAMPLE_SIZE]}")


def read_every_map(pinned: PinnedBlocks, root: Path,
                   maps: list[MapLabel]) -> dict[MapLabel, MappedFields]:
    tree: LoadedTree = LoadedTree(root)
    entries: dict[MapLabel, MappedFields] = {}
    for map in maps:
        entry: MappedFields = read_entry(pinned.table, tree, map)
        entries[map] = entry
    troubled: list[str] = [entry.problem for entry in entries.values() if entry.problem]
    need_no_wrong(pinned.folder, "have a problem", troubled)
    table_path: AsmPath = AsmPath(pinned.table.file)
    held: AsmFile = tree.read_file(table_path)
    numbers: dict[LineId, int] = {line.id: line.number for line in held.lines}
    raw: dict[str, RawEntry] = read_raw_entries(root / pinned.table.file)
    misplaced: list[MapLabel] = [
        map for map, entry in entries.items()
        if numbers[entry.line] != raw[map + pinned.label_suffix].label_number]
    need_no_wrong(pinned.folder, "are not on their label's line", misplaced)
    return entries


def need_every_map_read(pinned: PinnedBlocks) -> None:
    root: Path = require_tree_root(pinned.folder)
    rows: list[list[str]] = list_call_arguments(root / pinned.rows_path, pinned.row_word)
    maps: list[MapLabel] = [MapLabel(row[0]) for row in rows]
    need(len(set(maps)) == pinned.map_count, f"{pinned.folder}: the oracle finds {len(maps)} maps")
    raw: dict[str, RawEntry] = read_raw_entries(root / pinned.table.file)
    own: dict[MapLabel, RawEntry] = {map: raw[map + pinned.label_suffix] for map in maps}
    written: list[str] = [entry.written_path for entry in raw.values()]
    sharing: int = sum(written.count(entry.written_path) > 1 for entry in own.values())
    need(sharing == pinned.sharing_count,
         f"{pinned.folder}: the oracle finds {sharing} maps sharing an INCBIN")
    sizes: dict[MapLabel, int] = {
        map: (root / entry.written_path.removesuffix(pinned.built_suffix)).stat().st_size
        for map, entry in own.items()}

    entries: dict[MapLabel, MappedFields] = read_every_map(pinned, root, maps)
    wrong: list[MapLabel] = []
    misread: list[MapLabel] = []
    for map, entry in entries.items():
        wanted_spans: dict[FieldName, str] = {MAP_FIELD: map,
                                              pinned.table.section_field: own[map].section}
        wanted_values: dict[FieldName, str] = {**wanted_spans,
                                               pinned.table.provides: str(sizes[map])}
        span_texts: dict[FieldName, str] = {name: span.text for name, span in entry.spans.items()}
        if dict(entry.values) != wanted_values:
            wrong.append(map)
        if span_texts != wanted_spans:
            misread.append(map)
    need_no_wrong(pinned.folder, "read other values", wrong)
    need_no_wrong(pinned.folder, "have other spans", misread)

    areas: dict[MapLabel, int] = read_raw_areas(pinned, root)
    measured: dict[MapLabel, int] = {
        map: int(entry.values[pinned.table.provides]) for map, entry in entries.items()}
    larger: int = sum(size > areas[map] for map, size in measured.items())
    exact: int = sum(size == areas[map] for map, size in measured.items())
    need((exact, larger) == (pinned.map_count - pinned.oversize_count, pinned.oversize_count),
         f"{pinned.folder}: {exact} files are width x height and {larger} are larger")


@expected_failure("every map of pokecrystal reads its file's size and its section")
def test_every_map_of_pokecrystal_is_read() -> None:
    need_every_map_read(VANILLA)


@expected_failure("every map of polishedcrystal reads its source file's size and its section")
def test_every_map_of_polishedcrystal_is_read() -> None:
    need_every_map_read(POLISHED)


@expected_failure("every map of pokeprism reads its source file's size and its section")
def test_every_map_of_prism_is_read() -> None:
    need_every_map_read(PRISM)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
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
