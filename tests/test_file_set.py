#!/usr/bin/env python3
"""One asm file per map, built by the `INCLUDE` line that names it: reading, adding, changing and
removing a map's file and line.

The hermetic half writes a small list and its map files into a temporary directory and pins which
line is read, which lines and files an edit writes and deletes, and which edits are refused.

The real half reads every map of the pinned trees against the raw lines of their list, split by a
regular expression that shares no code with the mapping, and takes each through an addition and a
removal. Patches are applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_file_set.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_file_set.py --runxfail   # markers ignored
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
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import (  # noqa: E402
    FieldName,
    FieldValues,
    SourceText,
)
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import (  # noqa: E402
    InsertLinesAfter,
    RemoveLine,
    ReplaceColumns,
    TextPatch,
)
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_map_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.includes.file_set import FileSet  # noqa: E402
from crystal_studio_sdk.mappings.includes.sections import SectionName  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    MAP_FIELD,
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import DataPath, LoadedTree, TreePath  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("include_declarations")
VANILLA_MAP_SCRIPTS: FileSet = _declarations.VANILLA_MAP_SCRIPTS
POLISHED_MAP_SCRIPTS: FileSet = _declarations.POLISHED_MAP_SCRIPTS
PRISM_MAP_SCRIPTS: FileSet = _declarations.PRISM_MAP_SCRIPTS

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

LISTING_PATH: AsmPath = AsmPath("data/scripts.asm")
SECTION_FIELD: FieldName = FieldName("script_section")
UNKNOWN_FIELD: FieldName = FieldName("script_colour")
FILE_FORM: str = "maps/{label}.asm"
#: A form that writes the word `Grid` before the map's own name.
PREFIXED_FILE_FORM: str = "maps/Grid_{label}.asm"
#: The map's name twice, and braces that are asm's own.
TEMPLATE: str = ('{label}_Script:\n\tdb "{STRING}", {d:COUNT}, {{x}\n'
                 '\tdw {label}_Text, {0}\n')

SCRIPTS: FileSet = FileSet(file=FILE_FORM, listing=LISTING_PATH, template=TEMPLATE,
                           section_field=SECTION_FIELD)
PREFIXED_SCRIPTS: FileSet = FileSet(file=PREFIXED_FILE_FORM, listing=LISTING_PATH,
                                    template=TEMPLATE, section_field=SECTION_FIELD)

GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
COPSE: MapLabel = MapLabel("Copse")
THICKET: MapLabel = MapLabel("Thicket")
HOLLOW: MapLabel = MapLabel("Hollow")
GRID: MapLabel = MapLabel("Grid")

SECTION_NAME: SectionName = SectionName("Script Data 1")
OTHER_SECTION_NAME: SectionName = SectionName("Script Data 2")
THIRD_SECTION_NAME: SectionName = SectionName("Script Data 3")
ABSENT_SECTION_NAME: SectionName = SectionName("Script Data 9")

SECTION_LINE: str = f'SECTION "{SECTION_NAME}", ROMX'
OTHER_SECTION_LINE: str = f'SECTION "{OTHER_SECTION_NAME}", ROMX'
THIRD_SECTION_LINE: str = f'SECTION "{THIRD_SECTION_NAME}", ROMX'
GROVE_LINE: str = 'INCLUDE "maps/Grove.asm"'
GLADE_LINE: str = 'INCLUDE "maps/Glade.asm"'
COPSE_LINE: str = 'INCLUDE "maps/Copse.asm"'
THICKET_LINE: str = 'INCLUDE "maps/Thicket.asm"'
BANNER_LINE: str = "; DO NOT ADD ANYTHING BELOW THIS LINE"

#: Lines that name the file of `Grove` without being the entry it is read from.
LOWERCASE_GROVE_LINE: str = 'include "maps/Grove.asm"'
LABELLED_GROVE_LINE: str = 'Grove_Part: INCLUDE "maps/Grove.asm"'
MACRO_GROVE_LINE: str = "\t\t" + GROVE_LINE
MACRO_GROVE_LINES: tuple[str, ...] = ("MACRO grove", MACRO_GROVE_LINE, "ENDM")

GROVE_FILE: DataPath = DataPath("maps/Grove.asm")
GLADE_FILE: DataPath = DataPath("maps/Glade.asm")
COPSE_FILE: DataPath = DataPath("maps/Copse.asm")
THICKET_FILE: DataPath = DataPath("maps/Thicket.asm")
PREFIXED_GRID_FILE: DataPath = DataPath("maps/Grid_Grid.asm")

GROVE_BYTES: bytes = b"Grove_Script:\n\tret\n"
#: What `TEMPLATE` gives a new `Grove`.
NEW_GROVE_BYTES: bytes = (b'Grove_Script:\n\tdb "{STRING}", {d:COUNT}, {{x}\n'
                          b'\tdw Grove_Text, {0}\n')

FILES_WITHOUT_GROVE: dict[DataPath, bytes] = {GLADE_FILE: b"Glade_Script:\n",
                                              COPSE_FILE: b"Copse_Script:\n",
                                              THICKET_FILE: b"Thicket_Script:\n"}
FILES: dict[DataPath, bytes] = {GROVE_FILE: GROVE_BYTES, **FILES_WITHOUT_GROVE}

#: `Grove` in the second of two sections.
LISTED_LINES: tuple[str, ...] = (SECTION_LINE, "", GLADE_LINE, "", OTHER_SECTION_LINE, "",
                                 GROVE_LINE, COPSE_LINE)
GROVE_NUMBER: int = LISTED_LINES.index(GROVE_LINE) + 1
#: Three sections, none of them including `Grove`.
SECTIONED_LINES: tuple[str, ...] = (SECTION_LINE, "", GLADE_LINE, "", "",
                                    OTHER_SECTION_LINE, "", COPSE_LINE, "", "",
                                    THIRD_SECTION_LINE, "", THICKET_LINE)
#: The same, the second section holding nothing.
EMPTY_SECTION_LINES: tuple[str, ...] = (*SECTIONED_LINES[:7], *SECTIONED_LINES[8:])
BANNER_LINES: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "", BANNER_LINE, "; (nor here)")
ENDED_LINES: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "", "ENDSECTION")


def build_values(map: MapLabel = GROVE,
                 section: SectionName | None = SECTION_NAME) -> dict[FieldName, SourceText]:
    """The values of `map`'s entry; no section field when `section` is None."""
    values: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(map)}
    if section is not None:
        values[SECTION_FIELD] = SourceText(section)
    return values


def build_listed_values() -> dict[FieldName, SourceText]:
    """What `Grove` reads as in `LISTED_LINES`."""
    return build_values(section=OTHER_SECTION_NAME)


# ------------------------------------------------------------------- helpers

@contextmanager
def load_tree(lines: tuple[str, ...],
              files: Mapping[DataPath, bytes] = FILES) -> Generator[LoadedTree]:
    """A tree in a temporary directory: the list holding `lines`, and `files` beside it."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        listing_content: bytes = ("\n".join(lines) + "\n").encode("utf-8")
        contents: dict[TreePath, bytes] = {LISTING_PATH: listing_content, **files}
        for path, content in contents.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        yield LoadedTree(root)


def read_entry(mapping: EntityFieldMapping, tree: LoadedTree, map: MapLabel) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: mapping.read_entries(tree, map),
                                            f"reading the entry of {map}")
    need(len(entries) == 1, f"{map}: {len(entries)} entries, expected one")
    return entries[0]


def apply_edit(tree: LoadedTree, call: Callable[[], list[FilePatch]], action: str) -> None:
    patches: list[FilePatch] = need_done(call, action)
    need_done(lambda: apply_file_patches(tree, patches), f"applying the patches of {action}")


def patch_listing(tree: LoadedTree, patch: TextPatch) -> None:
    """A later edit of the list, made to the version the tree holds."""
    file_patch: FilePatch = FilePatch(LISTING_PATH, patch)
    apply_file_patches(tree, [file_patch])


def find_id(tree: LoadedTree, number: int) -> LineId:
    """The id of the list's line `number`, counted from 1."""
    listing: AsmFile = tree.read_file(LISTING_PATH)
    return listing.lines[number - 1].id


def need_listing(tree: LoadedTree, wanted: tuple[str, ...]) -> None:
    """The list holds the `wanted` lines, its last line break included."""
    listing: AsmFile = tree.read_file(LISTING_PATH)
    found: list[str] = listing.render_text().split("\n")
    expected: list[str] = [*wanted, ""]
    need(found == expected, f"the list holds {found}, expected {expected}")


def need_files(tree: LoadedTree, wanted: Mapping[DataPath, bytes]) -> None:
    """Of the map files, the tree holds exactly `wanted`."""
    for path in (GROVE_FILE, GLADE_FILE, COPSE_FILE, THICKET_FILE):
        content: bytes | None = tree.read_content(path)
        need(content == wanted.get(path),
             f"{path} holds {content!r}, expected {wanted.get(path)!r}")


def need_refused(call: Callable[[], object]) -> MappingRefused:
    error: BaseException | None = raised_by(call)
    need(isinstance(error, MappingRefused), f"raised {error!r}, not MappingRefused")
    return cast(MappingRefused, error)


def names_line(text: str, number: int) -> bool:
    place: str = rf"{re.escape(LISTING_PATH)}:{number}(?!\d)"
    return re.search(place, text) is not None


def need_section_read(lines: tuple[str, ...], section: SectionName) -> None:
    """`Grove` reads without a problem, its line in `section`."""
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        need(entry.problem == "", f"the entry has the problem {entry.problem!r}")
        wanted: dict[FieldName, SourceText] = build_values(section=section)
        need(entry.values == wanted, f"the values are {dict(entry.values)}, expected {wanted}")


def need_unreadable(lines: tuple[str, ...]) -> str:
    """The message of the `Unreadable` that reading `Grove` raises."""
    with load_tree(lines) as tree:
        error: BaseException | None = raised_by(lambda: SCRIPTS.read_entries(tree, GROVE))
        need(isinstance(error, Unreadable), f"raised {error!r}, not Unreadable")
        return str(error)


def need_problem(lines: tuple[str, ...], named: tuple[str, ...] = (GROVE_LINE,),
                 files: Mapping[DataPath, bytes] = FILES) -> None:
    """`Grove` reads with a problem naming the place of one of the `named` lines, and with no
    values or spans."""
    with load_tree(lines, files) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        numbers: list[int] = [lines.index(line) + 1 for line in named]
        need(any(names_line(entry.problem, number) for number in numbers),
             f"the problem {entry.problem!r} names none of the lines {numbers}")
        need(entry.values == {} and entry.spans == {},
             f"a problem entry holds {dict(entry.values)} and {dict(entry.spans)}")
        include_number: int = lines.index(GROVE_LINE) + 1
        include_id: LineId = find_id(tree, include_number)
        need(entry.line == include_id, "the problem entry is not on the INCLUDE line")


def need_change_patching_nothing(changed: FieldValues) -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        patches: list[FilePatch] = need_done(
            lambda: SCRIPTS.patch_to_change(tree, entry, changed), "the change")
        need(patches == [], f"the patches are {patches}, expected none")


def need_change_refused(changed: FieldValues) -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        need_refused(lambda: SCRIPTS.patch_to_change(tree, entry, changed))


def need_every_edit_refused(tree: LoadedTree, entry: MappedFields) -> None:
    """Removal of `entry` is refused, and so is a change that changes nothing."""
    unchanged: dict[FieldName, SourceText] = build_listed_values()
    need_refused(lambda: SCRIPTS.patch_to_change(tree, entry, unchanged))
    need_refused(lambda: SCRIPTS.patch_to_remove(tree, entry))


def need_removal(lines: tuple[str, ...], wanted: tuple[str, ...]) -> None:
    """Removing `Grove` gives the `wanted` list and takes its file alone."""
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        apply_edit(tree, lambda: SCRIPTS.patch_to_remove(tree, entry), "the removal")
        need_listing(tree, wanted)
        need_files(tree, FILES_WITHOUT_GROVE)


def need_addition(lines: tuple[str, ...], wanted: tuple[str, ...],
                  section: SectionName = SECTION_NAME,
                  values: FieldValues | None = None) -> None:
    """Adding `Grove` to `section` gives the `wanted` list and a new file from the template."""
    added: FieldValues = values if values is not None else build_values(section=section)
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        apply_edit(tree, lambda: SCRIPTS.patch_to_add(tree, GROVE, added), "the addition")
        need_listing(tree, wanted)
        wanted_files: dict[DataPath, bytes] = {**FILES_WITHOUT_GROVE,
                                               GROVE_FILE: NEW_GROVE_BYTES}
        need_files(tree, wanted_files)


def need_addition_then_removal_changes_nothing(
        lines: tuple[str, ...], section: SectionName = SECTION_NAME) -> None:
    values: dict[FieldName, SourceText] = build_values(section=section)
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        before: bytes | None = tree.read_content(LISTING_PATH)
        apply_edit(tree, lambda: SCRIPTS.patch_to_add(tree, GROVE, values), "the addition")
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        apply_edit(tree, lambda: SCRIPTS.patch_to_remove(tree, entry), "the removal")
        after: bytes | None = tree.read_content(LISTING_PATH)
        need(after == before, f"the list holds {after!r}, expected {before!r}")
        need_files(tree, FILES_WITHOUT_GROVE)


def need_addition_refused(values: FieldValues, map: MapLabel = GROVE,
                          lines: tuple[str, ...] = SECTIONED_LINES,
                          files: Mapping[DataPath, bytes] = FILES_WITHOUT_GROVE) -> None:
    with load_tree(lines, files) as tree:
        need_refused(lambda: SCRIPTS.patch_to_add(tree, map, values))


def need_line_named(refusal: MappingRefused, number: int) -> None:
    message: str = str(refusal)
    named: bool = names_line(message, number)
    need(named, f"the refusal does not name {LISTING_PATH}:{number}: {message}")


def need_removal_refused_for(other_lines: tuple[str, ...], naming_line: str) -> None:
    """Removing `Grove` beside `other_lines` is refused, naming the place of `naming_line`."""
    lines: tuple[str, ...] = (*LISTED_LINES, *other_lines)
    number: int = len(LISTED_LINES) + other_lines.index(naming_line) + 1
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        refusal: MappingRefused = need_refused(lambda: SCRIPTS.patch_to_remove(tree, entry))
        need_line_named(refusal, number)
        need_listing(tree, lines)
        need_files(tree, FILES)


def need_addition_refused_for(other_lines: tuple[str, ...], naming_line: str) -> None:
    """Adding `Grove` beside `other_lines` is refused, naming the place of `naming_line`."""
    lines: tuple[str, ...] = (*SECTIONED_LINES, *other_lines)
    number: int = len(SECTIONED_LINES) + other_lines.index(naming_line) + 1
    values: dict[FieldName, SourceText] = build_values()
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        refusal: MappingRefused = need_refused(
            lambda: SCRIPTS.patch_to_add(tree, GROVE, values))
        need_line_named(refusal, number)


def need_indent_of_plain_line(later_lines: tuple[str, ...]) -> None:
    """With `later_lines` below the last plain `INCLUDE`, an added line has that one's indent."""
    lines: tuple[str, ...] = (SECTION_LINE, "\t" + GLADE_LINE, OTHER_SECTION_LINE, *later_lines)
    wanted: tuple[str, ...] = (*lines[:2], "\t" + GROVE_LINE, *lines[2:])
    need_addition(lines, wanted)


def need_label_refused(label: MapLabel) -> None:
    values: dict[FieldName, SourceText] = build_values(label)
    need_addition_refused(values, map=label)


# -------------------------------------------------------------- declarations

@expected_failure("a file form that names no map is no file set")
def test_a_file_form_without_the_label_is_rejected() -> None:
    error: BaseException | None = raised_by(
        lambda: FileSet("maps/script.asm", LISTING_PATH, TEMPLATE, SECTION_FIELD))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


@expected_failure("the section and the label cannot be one field")
def test_a_section_field_named_as_the_label_is_rejected() -> None:
    error: BaseException | None = raised_by(
        lambda: FileSet(FILE_FORM, LISTING_PATH, TEMPLATE, MAP_FIELD))
    need(isinstance(error, ValueError), f"raised {error!r}, not ValueError")


@expected_failure("a file set maps the label and the section")
def test_the_mapped_fields_are_the_label_and_the_section() -> None:
    fields: frozenset[FieldName] = need_done(SCRIPTS.list_mapped_fields, "listing the fields")
    wanted: frozenset[FieldName] = frozenset({MAP_FIELD, SECTION_FIELD})
    need(fields == wanted, f"the fields are {set(fields)}")


# ------------------------------------------------------------------- reading

@expected_failure("a map's entry is the INCLUDE line of its file, in the list")
def test_a_map_is_read_from_the_line_that_includes_its_file() -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        need(entry.problem == "", f"the entry has the problem {entry.problem!r}")
        wanted: dict[FieldName, SourceText] = build_listed_values()
        need(entry.values == wanted, f"the values are {dict(entry.values)}, expected {wanted}")
        need(entry.map == GROVE, f"the entry is of {entry.map}")
        need(entry.path == LISTING_PATH, f"the entry is in {entry.path}")
        include_id: LineId = find_id(tree, GROVE_NUMBER)
        need(entry.line == include_id, "the entry is not on the INCLUDE line")
        need(entry.variant is None, f"the entry has the variant {entry.variant}")


def need_label_span(mapping: EntityFieldMapping, lines: tuple[str, ...], map: MapLabel,
                    start: int, files: Mapping[DataPath, bytes] = FILES) -> None:
    """The label's span of `map`, included on the second line, opens at column `start`."""
    with load_tree(lines, files) as tree:
        entry: MappedFields = read_entry(mapping, tree, map)
        include_id: LineId = find_id(tree, 2)
        name_text: SourceText = SourceText(map)
        wanted: Span = Span(LISTING_PATH, include_id, start, start + len(map), name_text)
        found: Span | None = entry.spans.get(MAP_FIELD)
        need(found == wanted, f"the label's span is {found}, expected {wanted}")


@expected_failure("the label's span covers the map's part of the path")
def test_the_label_span_covers_the_maps_part_of_the_path() -> None:
    indented: str = "    " + GROVE_LINE
    lines: tuple[str, ...] = (SECTION_LINE, indented)
    start: int = indented.index(GROVE)
    need_label_span(SCRIPTS, lines, GROVE, start)


@expected_failure("the label's span is past the text the file form writes before the map")
def test_the_label_span_passes_the_same_word_earlier_in_the_path() -> None:
    included: str = 'INCLUDE "maps/Grid_Grid.asm"'
    lines: tuple[str, ...] = (SECTION_LINE, included)
    start: int = included.rindex(GRID)
    files: dict[DataPath, bytes] = {PREFIXED_GRID_FILE: GROVE_BYTES}
    need_label_span(PREFIXED_SCRIPTS, lines, GRID, start, files)


@expected_failure("the section's span covers its name inside the quotes")
def test_the_section_span_covers_the_name_on_the_section_line() -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        section_number: int = LISTED_LINES.index(OTHER_SECTION_LINE) + 1
        section_id: LineId = find_id(tree, section_number)
        start: int = OTHER_SECTION_LINE.index(OTHER_SECTION_NAME)
        end: int = start + len(OTHER_SECTION_NAME)
        name_text: SourceText = SourceText(OTHER_SECTION_NAME)
        wanted: Span = Span(LISTING_PATH, section_id, start, end, name_text)
        found: Span | None = entry.spans.get(SECTION_FIELD)
        need(found == wanted, f"the section's span is {found}, expected {wanted}")


@expected_failure("an indented line with a comment is read")
def test_an_indented_line_with_a_comment_is_read() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "\t" + GROVE_LINE + " ; shares text")
    need_section_read(lines, SECTION_NAME)


@expected_failure("only the whole path of the map's file names it")
def test_a_line_including_a_path_alike_is_not_the_maps() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, 'INCLUDE "more/maps/Grove.asm"',
                              'INCLUDE "maps/Grove.asm.bak"', 'INCLUDE "maps/GroveAnnex.asm"',
                              OTHER_SECTION_LINE, GROVE_LINE)
    need_section_read(lines, OTHER_SECTION_NAME)


@expected_failure("a path in a comment names nothing")
def test_a_path_in_a_comment_is_no_second_line() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "; " + GROVE_LINE,
                              COPSE_LINE + ' ; was INCLUDE "maps/Grove.asm"',
                              OTHER_SECTION_LINE, GROVE_LINE)
    need_section_read(lines, OTHER_SECTION_NAME)


@expected_failure("a line inside a macro definition is not the map's")
def test_a_line_in_a_macro_definition_is_no_second_line() -> None:
    lines: tuple[str, ...] = ("MACRO grove", GROVE_LINE, "ENDM", SECTION_LINE, GROVE_LINE)
    need_section_read(lines, SECTION_NAME)


@expected_failure("a SECTION inside a macro definition holds no line outside it")
def test_a_section_in_a_macro_definition_is_passed_over() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "MACRO open", OTHER_SECTION_LINE, "ENDM",
                              GROVE_LINE)
    need_section_read(lines, SECTION_NAME)


@expected_failure("a map that no line includes cannot be read")
def test_a_map_no_line_includes_is_unreadable_naming_the_list_and_the_map() -> None:
    message: str = need_unreadable((SECTION_LINE, GLADE_LINE))
    need(LISTING_PATH in message and GROVE in message,
         f"the message names not both {LISTING_PATH} and {GROVE}: {message}")


@expected_failure("a line inside a macro definition alone includes no map")
def test_a_map_included_in_a_macro_definition_alone_is_unreadable() -> None:
    need_unreadable((SECTION_LINE, "MACRO grove", GROVE_LINE, "ENDM"))


@expected_failure("a path in a comment alone includes no map")
def test_a_map_named_in_a_comment_alone_is_unreadable() -> None:
    need_unreadable((SECTION_LINE, "; " + GROVE_LINE))


@expected_failure("a line with a label before the INCLUDE is no entry")
def test_a_map_included_behind_a_label_alone_is_unreadable() -> None:
    need_unreadable((SECTION_LINE, GLADE_LINE, LABELLED_GROVE_LINE))


@expected_failure("a lowercase include is no entry")
def test_a_map_included_in_lowercase_alone_is_unreadable() -> None:
    need_unreadable((SECTION_LINE, GLADE_LINE, LOWERCASE_GROVE_LINE))


@expected_failure("a labelled line beside the entry leaves the reading as it is")
def test_a_labelled_line_is_no_second_entry() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, LABELLED_GROVE_LINE, OTHER_SECTION_LINE, GROVE_LINE)
    need_section_read(lines, OTHER_SECTION_NAME)


@expected_failure("a lowercase line beside the entry leaves the reading as it is")
def test_a_lowercase_line_is_no_second_entry() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, LOWERCASE_GROVE_LINE, OTHER_SECTION_LINE,
                              GROVE_LINE)
    need_section_read(lines, OTHER_SECTION_NAME)


@expected_failure("two lines that include one map's file are not one entry")
def test_a_map_included_twice_is_unreadable_naming_both_places() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LINE, GLADE_LINE, OTHER_SECTION_LINE,
                              GROVE_LINE)
    message: str = need_unreadable(lines)
    need(names_line(message, 2) and names_line(message, 5),
         f"the message does not name lines 2 and 5: {message}")


@expected_failure("a map whose file is missing has a problem")
def test_a_missing_map_file_is_a_problem() -> None:
    need_problem(LISTED_LINES, files=FILES_WITHOUT_GROVE)


@expected_failure("a line that no SECTION holds has a problem")
def test_a_line_above_every_section_is_a_problem() -> None:
    need_problem((GROVE_LINE, SECTION_LINE, GLADE_LINE))


@expected_failure("a section ends at ENDSECTION")
def test_a_line_below_endsection_is_a_problem() -> None:
    need_problem((SECTION_LINE, "ENDSECTION", GROVE_LINE), (GROVE_LINE, "ENDSECTION"))


@expected_failure("which section is open past PUSHS is not read")
def test_a_line_below_pushs_is_a_problem() -> None:
    need_problem((SECTION_LINE, "PUSHS", GROVE_LINE), (GROVE_LINE, "PUSHS"))


@expected_failure("a SECTION line without a quoted name after the word is not read")
def test_a_line_in_a_fragment_section_is_a_problem() -> None:
    fragment: str = f'SECTION FRAGMENT "{OTHER_SECTION_NAME}", ROMX'
    need_problem((SECTION_LINE, fragment, GROVE_LINE), (GROVE_LINE, fragment))


@expected_failure("a SECTION inside a macro definition alone holds no line")
def test_a_line_under_a_section_of_a_macro_definition_alone_is_a_problem() -> None:
    need_problem(("MACRO open", SECTION_LINE, "ENDM", GROVE_LINE))


# ------------------------------------------------------------------- change

@expected_failure("an entry's own values patch nothing")
def test_the_current_values_patch_nothing() -> None:
    values: dict[FieldName, SourceText] = build_listed_values()
    need_change_patching_nothing(values)


@expected_failure("values are compared without the spaces around them")
def test_the_current_values_padded_patch_nothing() -> None:
    values: dict[FieldName, SourceText] = {
        MAP_FIELD: SourceText("  Grove "),
        SECTION_FIELD: SourceText(f" {OTHER_SECTION_NAME}  ")}
    need_change_patching_nothing(values)


@expected_failure("renaming a map's file is not a field edit")
def test_another_label_is_refused() -> None:
    changed: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(HOLLOW)}
    need_change_refused(changed)


@expected_failure("another label sent beside the unchanged section is refused")
def test_another_label_beside_the_current_section_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values(HOLLOW, OTHER_SECTION_NAME)
    need_change_refused(values)


@expected_failure("moving a line to another section is not a field edit")
def test_another_section_is_refused() -> None:
    changed: dict[FieldName, SourceText] = {SECTION_FIELD: SourceText(SECTION_NAME)}
    need_change_refused(changed)


@expected_failure("another section sent beside the unchanged label is refused")
def test_another_section_beside_the_current_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values(section=SECTION_NAME)
    need_change_refused(values)


@expected_failure("a key that is no field of the mapping is refused")
def test_an_unknown_key_beside_the_current_values_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_listed_values()
    values[UNKNOWN_FIELD] = SourceText("green")
    need_change_refused(values)


# ------------------------------------------------- an entry that is not current

@expected_failure("an entry read with a problem is not edited, though it reads now")
def test_a_problem_entry_is_not_edited() -> None:
    with load_tree(LISTED_LINES, FILES_WITHOUT_GROVE) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        tree.write_file(GROVE_FILE, GROVE_BYTES)
        need_every_edit_refused(tree, entry)


@expected_failure("an entry whose line is gone is not edited, though its file is included")
def test_an_entry_whose_line_is_gone_is_not_edited() -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        above_id: LineId = find_id(tree, GROVE_NUMBER - 1)
        old_id: LineId = find_id(tree, GROVE_NUMBER)
        new_line: RawLine = RawLine(GROVE_LINE)
        insertion: InsertLinesAfter = InsertLinesAfter(above_id, (new_line,))
        patch_listing(tree, insertion)
        removal: RemoveLine = RemoveLine(old_id)
        patch_listing(tree, removal)
        need_every_edit_refused(tree, entry)


@expected_failure("a line that includes another file now is not edited")
def test_an_entry_whose_line_includes_another_file_is_not_edited() -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        include_id: LineId = find_id(tree, GROVE_NUMBER)
        other_line: SourceText = SourceText('INCLUDE "maps/Thicket.asm" ; maps/Grove.asm')
        rewriting: ReplaceColumns = ReplaceColumns(include_id, 0, len(GROVE_LINE), other_line)
        patch_listing(tree, rewriting)
        last_id: LineId = find_id(tree, len(LISTED_LINES))
        added: RawLine = RawLine(GROVE_LINE)
        insertion: InsertLinesAfter = InsertLinesAfter(last_id, (added,))
        patch_listing(tree, insertion)
        need_every_edit_refused(tree, entry)


@expected_failure("an entry that now reads with a problem is not edited")
def test_an_entry_whose_file_is_gone_now_is_not_edited() -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        tree.delete_file(GROVE_FILE)
        need_every_edit_refused(tree, entry)


@expected_failure("an entry that two lines include now cannot be read, and is not edited")
def test_an_entry_included_twice_now_is_not_edited() -> None:
    with load_tree(LISTED_LINES) as tree:
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        last_id: LineId = find_id(tree, len(LISTED_LINES))
        added: RawLine = RawLine(GROVE_LINE)
        insertion: InsertLinesAfter = InsertLinesAfter(last_id, (added,))
        patch_listing(tree, insertion)
        unchanged: dict[FieldName, SourceText] = build_listed_values()
        change_error: BaseException | None = raised_by(
            lambda: SCRIPTS.patch_to_change(tree, entry, unchanged))
        need(isinstance(change_error, Unreadable),
             f"the change raised {change_error!r}, not Unreadable")
        removal_error: BaseException | None = raised_by(
            lambda: SCRIPTS.patch_to_remove(tree, entry))
        need(isinstance(removal_error, Unreadable),
             f"the removal raised {removal_error!r}, not Unreadable")


# ------------------------------------------------------------------- removal

@expected_failure("a removal takes the INCLUDE line and the map's file")
def test_a_removal_takes_the_line_and_the_file() -> None:
    wanted: tuple[str, ...] = (*LISTED_LINES[:6], COPSE_LINE)
    need_removal(LISTED_LINES, wanted)


@expected_failure("a removal takes its own line, comment included, and nothing else")
def test_a_removal_takes_a_line_with_its_comment() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "; Grove", "\t" + GROVE_LINE + " ; old", GLADE_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE, "; Grove", GLADE_LINE)
    need_removal(lines, wanted)


@expected_failure("a section that a removal empties stays, with the blank lines around")
def test_a_removal_keeps_the_section_it_empties() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "", OTHER_SECTION_LINE, "", GROVE_LINE,
                              "", THIRD_SECTION_LINE, COPSE_LINE)
    wanted: tuple[str, ...] = (*lines[:5], *lines[6:])
    need_removal(lines, wanted)


@expected_failure("a file that a lowercase include names is not deleted")
def test_a_removal_beside_a_lowercase_include_is_refused() -> None:
    need_removal_refused_for((LOWERCASE_GROVE_LINE,), LOWERCASE_GROVE_LINE)


@expected_failure("a file that a labelled INCLUDE names is not deleted")
def test_a_removal_beside_a_labelled_include_is_refused() -> None:
    need_removal_refused_for((LABELLED_GROVE_LINE,), LABELLED_GROVE_LINE)


@expected_failure("a file that a macro definition includes is not deleted")
def test_a_removal_beside_an_include_in_a_macro_definition_is_refused() -> None:
    need_removal_refused_for(MACRO_GROVE_LINES, MACRO_GROVE_LINE)


@expected_failure("a path in a comment does not stand in the way of a removal")
def test_a_removal_is_made_beside_a_comment_naming_the_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "; " + GROVE_LINE, GROVE_LINE,
                              GLADE_LINE + " ; after maps/Grove.asm")
    wanted: tuple[str, ...] = (*lines[:2], lines[3])
    need_removal(lines, wanted)


# ------------------------------------------------------------------ addition

@expected_failure("an addition goes into the first section, when that one is asked for")
def test_an_addition_goes_into_the_first_section() -> None:
    wanted: tuple[str, ...] = (*SECTIONED_LINES[:3], GROVE_LINE, *SECTIONED_LINES[3:])
    need_addition(SECTIONED_LINES, wanted, SECTION_NAME)


@expected_failure("an addition goes into a middle section, when that one is asked for")
def test_an_addition_goes_into_a_middle_section() -> None:
    wanted: tuple[str, ...] = (*SECTIONED_LINES[:8], GROVE_LINE, *SECTIONED_LINES[8:])
    need_addition(SECTIONED_LINES, wanted, OTHER_SECTION_NAME)


@expected_failure("an addition goes into the last section, when that one is asked for")
def test_an_addition_goes_into_the_last_section() -> None:
    wanted: tuple[str, ...] = (*SECTIONED_LINES, GROVE_LINE)
    need_addition(SECTIONED_LINES, wanted, THIRD_SECTION_NAME)


@expected_failure("an addition to an empty section goes right below its SECTION line")
def test_an_addition_to_an_empty_section_goes_below_its_section_line() -> None:
    wanted: tuple[str, ...] = (*EMPTY_SECTION_LINES[:6], GROVE_LINE, *EMPTY_SECTION_LINES[6:])
    need_addition(EMPTY_SECTION_LINES, wanted, OTHER_SECTION_NAME)


@expected_failure("an addition goes above the comments that close the list")
def test_an_addition_goes_above_trailing_comments() -> None:
    wanted: tuple[str, ...] = (*BANNER_LINES[:2], GROVE_LINE, *BANNER_LINES[2:])
    need_addition(BANNER_LINES, wanted)


@expected_failure("an addition stays in its section, above ENDSECTION")
def test_an_addition_goes_above_endsection() -> None:
    wanted: tuple[str, ...] = (*ENDED_LINES[:2], GROVE_LINE, *ENDED_LINES[2:])
    need_addition(ENDED_LINES, wanted)


@expected_failure("a lowercase endsection ends a section too")
def test_an_addition_goes_above_a_lowercase_endsection() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "", "endsection")
    wanted: tuple[str, ...] = (*lines[:2], GROVE_LINE, *lines[2:])
    need_addition(lines, wanted)


@expected_failure("an addition stays in its section, above PUSHS")
def test_an_addition_goes_above_pushs() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "PUSHS", "POPS")
    wanted: tuple[str, ...] = (*lines[:2], GROVE_LINE, *lines[2:])
    need_addition(lines, wanted)


@expected_failure("an addition goes below the section's last code, whatever that line is")
def test_an_addition_goes_below_code_that_includes_nothing() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "Spare:: ds 2 ; kept", "",
                              OTHER_SECTION_LINE, COPSE_LINE)
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LINE, *lines[3:])
    need_addition(lines, wanted)


@expected_failure("the new line has the indent of the list's last INCLUDE")
def test_an_addition_takes_the_indent_of_the_last_include() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "\t" + GLADE_LINE, OTHER_SECTION_LINE,
                              "    " + COPSE_LINE, "; end")
    wanted: tuple[str, ...] = (*lines[:2], "    " + GROVE_LINE, *lines[2:])
    need_addition(lines, wanted)


@expected_failure("a lowercase include below gives no indent")
def test_the_indent_is_not_a_lowercase_includes() -> None:
    need_indent_of_plain_line(('    include "maps/Copse.asm"',))


@expected_failure("a labelled INCLUDE below gives no indent")
def test_the_indent_is_not_a_labelled_includes() -> None:
    need_indent_of_plain_line(('Spare: INCLUDE "maps/Copse.asm"',))


@expected_failure("an INCLUDE in a macro definition below gives no indent")
def test_the_indent_is_not_an_include_of_a_macro_definition() -> None:
    need_indent_of_plain_line(("MACRO copse", "        " + COPSE_LINE, "ENDM"))


@expected_failure("a section name is used without the spaces around it")
def test_a_padded_section_is_found() -> None:
    values: dict[FieldName, SourceText] = build_values()
    values[SECTION_FIELD] = SourceText(f"  {OTHER_SECTION_NAME} ")
    wanted: tuple[str, ...] = (*SECTIONED_LINES[:8], GROVE_LINE, *SECTIONED_LINES[8:])
    need_addition(SECTIONED_LINES, wanted, values=values)


@expected_failure("an addition goes into the first readable section of the name")
def test_an_addition_goes_into_the_first_readable_section_of_its_name() -> None:
    unread: str = f'SECTION FRAGMENT "{SECTION_NAME}", ROMX'
    lines: tuple[str, ...] = (unread, COPSE_LINE, SECTION_LINE, GLADE_LINE, SECTION_LINE,
                              THICKET_LINE)
    wanted: tuple[str, ...] = (*lines[:4], GROVE_LINE, *lines[4:])
    need_addition(lines, wanted)


@expected_failure("an added map reads without a problem, in the section asked for")
def test_an_added_map_reads_without_a_problem() -> None:
    values: dict[FieldName, SourceText] = build_values(section=OTHER_SECTION_NAME)
    with load_tree(SECTIONED_LINES, FILES_WITHOUT_GROVE) as tree:
        apply_edit(tree, lambda: SCRIPTS.patch_to_add(tree, GROVE, values), "the addition")
        entry: MappedFields = read_entry(SCRIPTS, tree, GROVE)
        need(entry.problem == "", f"the added entry has the problem {entry.problem!r}")
        need(entry.values == values, f"the added entry reads as {dict(entry.values)}")


@expected_failure("a label is compared without the spaces around it")
def test_a_padded_label_is_added_as_the_map() -> None:
    values: dict[FieldName, SourceText] = build_values()
    values[MAP_FIELD] = SourceText("  Grove  ")
    wanted: tuple[str, ...] = (*SECTIONED_LINES[:3], GROVE_LINE, *SECTIONED_LINES[3:])
    need_addition(SECTIONED_LINES, wanted, values=values)


@expected_failure("a path in a comment does not stand in the way of an addition")
def test_an_addition_is_made_beside_a_comment_naming_the_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "; " + GROVE_LINE,
                              GLADE_LINE + " ; after maps/Grove.asm")
    wanted: tuple[str, ...] = (*lines, GROVE_LINE)
    need_addition(lines, wanted)


@expected_failure("adding to the first section and removing leaves every file as it was")
def test_an_addition_to_the_first_section_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(SECTIONED_LINES)


@expected_failure("adding to the last section and removing leaves every file as it was")
def test_an_addition_to_the_last_section_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(SECTIONED_LINES, THIRD_SECTION_NAME)


@expected_failure("adding to an empty section and removing leaves every file as it was")
def test_an_addition_to_an_empty_section_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(EMPTY_SECTION_LINES, OTHER_SECTION_NAME)


@expected_failure("adding above closing comments and removing leaves every file as it was")
def test_an_addition_above_comments_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(BANNER_LINES)


# ----------------------------------------------------------- refused additions

@expected_failure("a map is not added without its label")
def test_an_addition_without_a_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values()
    del values[MAP_FIELD]
    need_addition_refused(values)


@expected_failure("a map is not added under another label")
def test_an_addition_with_another_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values()
    values[MAP_FIELD] = SourceText(HOLLOW)
    need_addition_refused(values)


@expected_failure("a label holding a path is refused")
def test_an_addition_of_a_path_as_label_is_refused() -> None:
    label: MapLabel = MapLabel("../x")
    need_label_refused(label)


@expected_failure("a label of two words is refused")
def test_an_addition_of_two_words_as_label_is_refused() -> None:
    label: MapLabel = MapLabel("My Map")
    need_label_refused(label)


@expected_failure("a label opening with a digit is refused")
def test_an_addition_of_a_label_opening_with_a_digit_is_refused() -> None:
    label: MapLabel = MapLabel("9Grid")
    need_label_refused(label)


@expected_failure("a label of letters outside ASCII is refused")
def test_an_addition_of_a_label_outside_ascii_is_refused() -> None:
    label: MapLabel = MapLabel("Caf\u00e9")
    need_label_refused(label)


@expected_failure("a key that is no field of the mapping is refused")
def test_an_addition_with_an_unknown_key_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values()
    values[UNKNOWN_FIELD] = SourceText("green")
    need_addition_refused(values)


@expected_failure("a map is not added without a section")
def test_an_addition_without_a_section_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values(section=None)
    need_addition_refused(values)


@expected_failure("no section is made for an addition")
def test_an_addition_to_an_unknown_section_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values(section=ABSENT_SECTION_NAME)
    need_addition_refused(values)


@expected_failure("a SECTION inside a macro definition is no section of the list")
def test_an_addition_to_a_section_inside_a_macro_definition_is_refused() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, "MACRO open", OTHER_SECTION_LINE,
                              "ENDM")
    values: dict[FieldName, SourceText] = build_values(section=OTHER_SECTION_NAME)
    need_addition_refused(values, lines=lines)


@expected_failure("a file that is there is not overwritten")
def test_an_addition_over_an_existing_file_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values()
    need_addition_refused(values, files=FILES)


@expected_failure("a file that a line includes is not included twice")
def test_an_addition_of_an_included_file_is_refused() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, OTHER_SECTION_LINE,
                              "\t" + GROVE_LINE + " ; to be written")
    values: dict[FieldName, SourceText] = build_values()
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        refusal: MappingRefused = need_refused(
            lambda: SCRIPTS.patch_to_add(tree, GROVE, values))
        need_line_named(refusal, len(lines))


@expected_failure("a file that a lowercase include names is not included again")
def test_an_addition_beside_a_lowercase_include_is_refused() -> None:
    need_addition_refused_for((LOWERCASE_GROVE_LINE,), LOWERCASE_GROVE_LINE)


@expected_failure("a file that a labelled INCLUDE names is not included again")
def test_an_addition_beside_a_labelled_include_is_refused() -> None:
    need_addition_refused_for((LABELLED_GROVE_LINE,), LABELLED_GROVE_LINE)


@expected_failure("a file that a macro definition includes is not included again")
def test_an_addition_beside_an_include_in_a_macro_definition_is_refused() -> None:
    need_addition_refused_for(MACRO_GROVE_LINES, MACRO_GROVE_LINE)


@expected_failure("a SECTION line that cannot be read is no section of the list")
def test_an_addition_to_a_section_whose_line_is_not_read_is_refused() -> None:
    unread: str = f'SECTION FRAGMENT "{OTHER_SECTION_NAME}", ROMX'
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LINE, unread, COPSE_LINE)
    values: dict[FieldName, SourceText] = build_values(section=OTHER_SECTION_NAME)
    need_addition_refused(values, lines=lines)


@expected_failure("a list with no INCLUDE gives a new line no indent")
def test_an_addition_to_a_list_without_an_include_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_values()
    need_addition_refused(values, lines=(SECTION_LINE, "; " + GLADE_LINE))


# --------------------------------------------------------------- real trees

_SECTION_LINE: re.Pattern[str] = re.compile(r'\s*SECTION\s+"(?P<name>[^"]*)"')
_MAP_INCLUDE_LINE: re.Pattern[str] = re.compile(r'\s*INCLUDE\s+"maps/(?P<label>\w+)\.asm"')
_SAMPLE_SIZE: int = 3


class PinnedScripts(NamedTuple):
    folder: str
    mapping: FileSet
    rows_path: AsmPath                        # the list that names every map
    row_word: str
    map_count: int


_CRYSTAL_ROWS_PATH: AsmPath = AsmPath("data/maps/maps.asm")
_PRISM_ROWS_PATH: AsmPath = AsmPath("maps/map_headers.asm")

VANILLA: PinnedScripts = PinnedScripts(
    "pokecrystal", VANILLA_MAP_SCRIPTS, _CRYSTAL_ROWS_PATH, "map", 388)
POLISHED: PinnedScripts = PinnedScripts(
    "polishedcrystal", POLISHED_MAP_SCRIPTS, _CRYSTAL_ROWS_PATH, "map", 607)
PRISM: PinnedScripts = PinnedScripts(
    "pokeprism", PRISM_MAP_SCRIPTS, _PRISM_ROWS_PATH, "map_header", 448)


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def list_code_lines(source: Path) -> list[str]:
    """The lines of `source` that hold code, without their comments, macro definitions left
    out."""
    lines: list[str] = []
    inside_definition: bool = False
    text: str = source.read_text("utf-8")
    for raw in text.split("\n"):
        code: str = raw.split(";", 1)[0].rstrip()
        words: list[str] = code.split()
        inside_definition = inside_definition or words[:1] == ["MACRO"]
        if words and not inside_definition:
            lines.append(code)
        inside_definition = inside_definition and words[:1] != ["ENDM"]
    return lines


def list_maps(pinned: PinnedScripts, root: Path) -> list[MapLabel]:
    call: re.Pattern[str] = re.compile(rf"\s*{pinned.row_word}\s+(?P<label>\w+)\s*,")
    lines: list[str] = list_code_lines(root / pinned.rows_path)
    found: list[re.Match[str] | None] = [call.match(code) for code in lines]
    maps: list[MapLabel] = [MapLabel(match.group("label")) for match in found if match]
    need(len(set(maps)) == pinned.map_count,
         f"{pinned.folder}: the oracle finds {len(maps)} maps")
    return maps


def read_raw_sections(source: Path) -> dict[MapLabel, SectionName]:
    """For each map file that `source` includes, the `SECTION` above its line."""
    sections: dict[MapLabel, SectionName] = {}
    current: SectionName | None = None
    lines: list[str] = list_code_lines(source)
    for code in lines:
        opened: re.Match[str] | None = _SECTION_LINE.match(code)
        if opened is not None:
            current = SectionName(opened.group("name"))
        included: re.Match[str] | None = _MAP_INCLUDE_LINE.match(code)
        if included is not None and current is not None:
            sections[MapLabel(included.group("label"))] = current
    return sections


def need_every_map_read(pinned: PinnedScripts) -> None:
    root: Path = require_tree_root(pinned.folder)
    maps: list[MapLabel] = list_maps(pinned, root)
    sections: dict[MapLabel, SectionName] = read_raw_sections(root / pinned.mapping.listing)
    tree: LoadedTree = LoadedTree(root)
    wrong: list[str] = []
    for map in maps:
        entry: MappedFields = read_entry(pinned.mapping, tree, map)
        wanted: dict[FieldName, SourceText] = build_values(map, sections[map])
        if entry.problem or entry.values != wanted:
            wrong.append(f"{map}: {entry.problem or dict(entry.values)}")
    need(not wrong, f"{pinned.folder}: {len(wrong)} maps read otherwise than the oracle, "
                    f"such as {wrong[:_SAMPLE_SIZE]}")


def need_every_map_round_trip(pinned: PinnedScripts) -> None:
    root: Path = require_tree_root(pinned.folder)
    maps: list[MapLabel] = list_maps(pinned, root)
    tree: LoadedTree = LoadedTree(root)
    problems: list[str] = [read_entry(pinned.mapping, tree, map).problem for map in maps]
    troubled: list[str] = [problem for problem in problems if problem]
    need(not troubled, f"{pinned.folder}: {len(troubled)} maps have a problem")
    failures: list[str] = need_done(lambda: check_map_round_trip(pinned.mapping, tree, maps),
                                    f"{pinned.folder}: the round trip")
    need(failures == [], f"{pinned.folder}: {len(failures)} failures, "
                         f"such as {failures[:_SAMPLE_SIZE]}")


@expected_failure("every map of pokecrystal is read with its section")
def test_every_map_of_pokecrystal_is_read_with_its_section() -> None:
    need_every_map_read(VANILLA)


@expected_failure("every map of polishedcrystal is read with its section")
def test_every_map_of_polishedcrystal_is_read_with_its_section() -> None:
    need_every_map_read(POLISHED)


@expected_failure("every map of Prism is read with its section")
def test_every_map_of_prism_is_read_with_its_section() -> None:
    need_every_map_read(PRISM)


@expected_failure("every map of pokecrystal is added again and removed without loss")
def test_every_map_of_pokecrystal_survives_addition_and_removal() -> None:
    need_every_map_round_trip(VANILLA)


@expected_failure("every map of polishedcrystal is added again and removed without loss")
def test_every_map_of_polishedcrystal_survives_addition_and_removal() -> None:
    need_every_map_round_trip(POLISHED)


@expected_failure("every map of Prism is added again and removed without loss")
def test_every_map_of_prism_survives_addition_and_removal() -> None:
    need_every_map_round_trip(PRISM)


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
