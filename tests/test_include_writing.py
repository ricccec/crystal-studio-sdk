#!/usr/bin/env python3
"""Adding, changing, removing and rewriting the entry of a map in a table of labels above the
`INCBIN` of each file.

The hermetic half writes a small table and its files into a temporary directory and pins which
lines and files an edit writes and deletes, and which edits are refused.

The real half takes every map of the pinned trees through an addition and a removal, and counts
the maps whose file can be rewritten or goes with them against the raw lines of the tree, split
by a regular expression that shares no code with the mapping. Patches are applied to the held
versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on its
own assertion, and a marked test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_include_writing.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_include_writing.py --runxfail   # markers ignored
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
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import (  # noqa: E402
    FieldName,
    FieldValues,
    SourceText,
)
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
from crystal_studio_sdk.mappings.includes.include_table import IncludeTable  # noqa: E402
from crystal_studio_sdk.mappings.includes.sections import SectionName  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    MAP_FIELD,
    DeleteFile,
    FilePatch,
    MappedFields,
    MappingRefused,
    WriteFile,
)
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
UNKNOWN_FIELD: FieldName = FieldName("grid_colour")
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
#: A table that may make a section of its own for a new map.
MINTING_GRIDS: IncludeTable = IncludeTable(
    file=TABLE_PATH, label=LABEL_FORM, provides=SIZE_FIELD, section_field=SECTION_FIELD,
    new_file=NEW_FILE_FORM, new_section="{label}_Cells")

GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
COPSE: MapLabel = MapLabel("Copse")
THICKET: MapLabel = MapLabel("Thicket")

SECTION_NAME: SectionName = SectionName("Grid Data 1")
OTHER_SECTION_NAME: SectionName = SectionName("Grid Data 2")
THIRD_SECTION_NAME: SectionName = SectionName("Grid Data 3")
GROVE_OWN_SECTION: SectionName = SectionName("Grove_Cells")
ABSENT_SECTION_NAME: SectionName = SectionName("Grid Data 9")

SECTION_LINE: str = f'SECTION "{SECTION_NAME}", ROMX'
OTHER_SECTION_LINE: str = f'SECTION "{OTHER_SECTION_NAME}", ROMX'
THIRD_SECTION_LINE: str = f'SECTION "{THIRD_SECTION_NAME}", ROMX'
OWN_SECTION_LINE: str = f'SECTION "{GROVE_OWN_SECTION}", ROMX'
GROVE_LABEL_LINE: str = "Grove_Grid:"
GLADE_LABEL_LINE: str = "Glade_Grid:"
COPSE_LABEL_LINE: str = "Copse_Grid:"
GROVE_INCBIN_LINE: str = '\tINCBIN "maps/Grove.bin"'
GLADE_INCBIN_LINE: str = '\tINCBIN "maps/Glade.bin"'
COPSE_INCBIN_LINE: str = '\tINCBIN "maps/Copse.bin"'
PACKED_GROVE_INCBIN_LINE: str = '\tINCBIN "maps/Grove.bin.lz"'
PACKED_GLADE_INCBIN_LINE: str = '\tINCBIN "maps/Glade.bin.lz"'

#: Lines that include the file of `Grove`, in part or in a spelling an entry is not read from.
PARTIAL_INCBIN_LINE: str = GROVE_INCBIN_LINE + ", 0, 4"
LOWERCASE_INCBIN_LINE: str = '\tincbin "maps/Grove.bin"'
LABELLED_INCBIN_LINE: str = 'Grove_Part: INCBIN "maps/Grove.bin"'

GROVE_FILE: DataPath = DataPath("maps/Grove.bin")
GLADE_FILE: DataPath = DataPath("maps/Glade.bin")
COPSE_FILE: DataPath = DataPath("maps/Copse.bin")
GROVE_BYTES: bytes = b"\xff\x00\xfe\x01\x80\x02\x03\x04\x05\x06\x07\x08"
NEW_BYTES: bytes = b"\x0b\x0a\x09\x08\x07\x06\x05\x04\x03\x02\x01\x00"
GLADE_BYTES: bytes = b"\x01\x01\x01\x01"
COPSE_BYTES: bytes = b"\x02\x02"
NEW_SIZE: int = len(GROVE_BYTES)
ZERO_BYTES: bytes = bytes(NEW_SIZE)

#: The files of the maps that are in the tables.
FILES: dict[DataPath, bytes] = {GROVE_FILE: GROVE_BYTES, GLADE_FILE: GLADE_BYTES,
                                COPSE_FILE: COPSE_BYTES}
#: The same before `Grove` is added.
FILES_WITHOUT_GROVE: dict[DataPath, bytes] = {GLADE_FILE: GLADE_BYTES, COPSE_FILE: COPSE_BYTES}

#: `Grove` alone above its `INCBIN`, a blank line above it.
SOLE_LINES: tuple[str, ...] = (SECTION_LINE, "", GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                               GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
#: Three labels above one `INCBIN`.
STACKED_LINES: tuple[str, ...] = (SECTION_LINE, "", GLADE_LABEL_LINE, GROVE_LABEL_LINE,
                                  COPSE_LABEL_LINE, GROVE_INCBIN_LINE)


#: `Grove` as in `SOLE_LINES`, its `INCBIN` writing the built path.
PACKED_SOLE_LINES: tuple[str, ...] = (*SOLE_LINES[:3], PACKED_GLADE_INCBIN_LINE,
                                      *SOLE_LINES[4:6], PACKED_GROVE_INCBIN_LINE)


def build_addition(map: MapLabel = GROVE,
                   section: SectionName | None = SECTION_NAME) -> dict[FieldName, SourceText]:
    """The values `map` is added with; no section field when `section` is None."""
    size_text: SourceText = SourceText(str(NEW_SIZE))
    values: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(map), SIZE_FIELD: size_text}
    if section is not None:
        values[SECTION_FIELD] = SourceText(section)
    return values


def build_change(name: FieldName, text: str) -> dict[FieldName, SourceText]:
    return {name: SourceText(text)}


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


def apply_edit(tree: LoadedTree, call: Callable[[], list[FilePatch]], action: str) -> None:
    patches: list[FilePatch] = need_done(call, action)
    need_done(lambda: apply_file_patches(tree, patches), f"applying the patches of {action}")


def need_table(tree: LoadedTree, wanted: Sequence[str]) -> None:
    """The table holds the `wanted` lines, its last line break included."""
    table_file: AsmFile = tree.read_file(TABLE_PATH)
    found: list[str] = table_file.render_text().split("\n")
    expected: list[str] = [*wanted, ""]
    need(found == expected, f"the table holds {found}, expected {expected}")


def need_files(tree: LoadedTree, wanted: Mapping[DataPath, bytes]) -> None:
    """Of the grid files, the tree holds exactly `wanted`."""
    for path in (GROVE_FILE, GLADE_FILE, COPSE_FILE):
        content: bytes | None = tree.read_content(path)
        need(content == wanted.get(path),
             f"{path} holds {content!r}, expected {wanted.get(path)!r}")


def need_refused(call: Callable[[], object]) -> MappingRefused:
    error: BaseException | None = raised_by(call)
    need(isinstance(error, MappingRefused), f"raised {error!r}, not MappingRefused")
    return cast(MappingRefused, error)


def need_line_named(refusal: MappingRefused, number: int) -> None:
    place: str = rf"{re.escape(TABLE_PATH)}:{number}(?!\d)"
    need(re.search(place, str(refusal)) is not None,
         f"the refusal does not name {TABLE_PATH}:{number}: {refusal}")


def change_entry(table: IncludeTable, lines: tuple[str, ...], changed: FieldValues,
                 wanted: tuple[str, ...]) -> None:
    """Changing the entry of `Grove` gives the `wanted` table and leaves the files."""
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        apply_edit(tree, lambda: table.patch_to_change(tree, entry, changed), "the change")
        need_table(tree, wanted)
        need_files(tree, FILES)


def need_change_patching_nothing(table: IncludeTable, lines: tuple[str, ...],
                                 changed: FieldValues) -> None:
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        patches: list[FilePatch] = need_done(
            lambda: table.patch_to_change(tree, entry, changed), "the change")
        need(patches == [], f"the patches are {patches}, expected none")


def need_change_refused(changed: FieldValues) -> None:
    with load_tree((*SOLE_LINES, OTHER_SECTION_LINE)) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        need_refused(lambda: GRIDS.patch_to_change(tree, entry, changed))


def need_removal(table: IncludeTable, lines: tuple[str, ...], wanted: tuple[str, ...],
                 files_left: Mapping[DataPath, bytes]) -> None:
    """Removing the entry of `Grove` gives the `wanted` table and leaves `files_left`."""
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        apply_edit(tree, lambda: table.patch_to_remove(tree, entry), "the removal")
        need_table(tree, wanted)
        need_files(tree, files_left)


def need_file_kept_by_removal(other_line: str, table: IncludeTable = GRIDS,
                              sole_lines: tuple[str, ...] = SOLE_LINES) -> None:
    """`Grove`, the only label of its `INCBIN`, is removed beside `other_line`, which still
    includes its file."""
    lines: tuple[str, ...] = (*sole_lines, COPSE_LABEL_LINE, other_line)
    wanted: tuple[str, ...] = (*sole_lines[:4], COPSE_LABEL_LINE, other_line)
    need_removal(table, lines, wanted, FILES)


def need_rewrite(table: IncludeTable, lines: tuple[str, ...], written_path: DataPath,
                 content: bytes = NEW_BYTES) -> None:
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        patches: list[FilePatch] = need_done(
            lambda: table.patch_to_rewrite_file(tree, entry, content), "the rewrite")
        written: WriteFile = WriteFile(content)
        wanted: list[FilePatch] = [FilePatch(written_path, written)]
        need(patches == wanted, f"the patches are {patches}, expected {wanted}")


def need_rewrite_refused_for_second_incbin(
        other_line: str, table: IncludeTable = GRIDS,
        sole_lines: tuple[str, ...] = SOLE_LINES, content: bytes = NEW_BYTES) -> None:
    lines: tuple[str, ...] = (*sole_lines, COPSE_LABEL_LINE, other_line)
    other_number: int = len(lines)
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(table, tree, GROVE)
        refusal: MappingRefused = need_refused(
            lambda: table.patch_to_rewrite_file(tree, entry, content))
        need_line_named(refusal, other_number)


def need_every_edit_refused(tree: LoadedTree, entry: MappedFields) -> None:
    """Change, removal and rewrite of `entry` are all refused."""
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, THICKET)
    need_refused(lambda: GRIDS.patch_to_change(tree, entry, renaming))
    need_refused(lambda: GRIDS.patch_to_remove(tree, entry))
    need_refused(lambda: GRIDS.patch_to_rewrite_file(tree, entry, NEW_BYTES))


def patch_table(tree: LoadedTree, patch: TextPatch) -> None:
    """A later edit of the table, made to the version the tree holds."""
    file_patch: FilePatch = FilePatch(TABLE_PATH, patch)
    apply_file_patches(tree, [file_patch])


def find_id(tree: LoadedTree, number: int) -> LineId:
    """The id of the table's line `number`, counted from 1."""
    table_file: AsmFile = tree.read_file(TABLE_PATH)
    return table_file.lines[number - 1].id


def need_addition(table: IncludeTable, lines: tuple[str, ...], wanted: tuple[str, ...],
                  values: FieldValues | None = None) -> None:
    """Adding `Grove` gives the `wanted` table and a new file of zeros."""
    added: FieldValues = values if values is not None else build_addition()
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        apply_edit(tree, lambda: table.patch_to_add(tree, GROVE, added), "the addition")
        need_table(tree, wanted)
        need_files(tree, {**FILES_WITHOUT_GROVE, GROVE_FILE: ZERO_BYTES})


def need_addition_then_removal_changes_nothing(
        table: IncludeTable, lines: tuple[str, ...],
        section: SectionName | None = SECTION_NAME) -> None:
    values: dict[FieldName, SourceText] = build_addition(section=section)
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        before: bytes | None = tree.read_content(TABLE_PATH)
        apply_edit(tree, lambda: table.patch_to_add(tree, GROVE, values), "the addition")
        entry: MappedFields = read_entry(table, tree, GROVE)
        apply_edit(tree, lambda: table.patch_to_remove(tree, entry), "the removal")
        after: bytes | None = tree.read_content(TABLE_PATH)
        need(after == before, f"the table holds {after!r}, expected {before!r}")
        need_files(tree, FILES_WITHOUT_GROVE)


def need_addition_refused(values: FieldValues, table: IncludeTable = GRIDS,
                          map: MapLabel = GROVE,
                          lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE,
                                                    GLADE_INCBIN_LINE),
                          files: Mapping[DataPath, bytes] = FILES_WITHOUT_GROVE) -> None:
    with load_tree(lines, files) as tree:
        need_refused(lambda: table.patch_to_add(tree, map, values))


def need_addition_refused_for_included_path(table: IncludeTable, other_line: str) -> None:
    """The file a new `Grove` would get is there with the right size, and `other_line`
    includes it."""
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              COPSE_LABEL_LINE, other_line)
    other_number: int = len(lines)
    values: dict[FieldName, SourceText] = build_addition()
    with load_tree(lines) as tree:
        refusal: MappingRefused = need_refused(
            lambda: table.patch_to_add(tree, GROVE, values))
        need_line_named(refusal, other_number)


def need_readable_addition(lines: tuple[str, ...], wanted: tuple[str, ...],
                           section: SectionName) -> None:
    """Adding `Grove` to `section` gives the `wanted` table, and its entry then reads."""
    values: dict[FieldName, SourceText] = build_addition(section=section)
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        apply_edit(tree, lambda: GRIDS.patch_to_add(tree, GROVE, values), "the addition")
        need_table(tree, wanted)
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        need(entry.problem == "", f"the added entry has the problem {entry.problem!r}")


# ------------------------------------------------------------------- change

@expected_failure("a new label replaces only the map's part of the label line")
def test_a_rename_keeps_the_colons_and_the_comment() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "Grove_Grid::   ; unreferenced", GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE, "Copse_Grid::   ; unreferenced", GROVE_INCBIN_LINE)
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, COPSE)
    change_entry(GRIDS, lines, renaming, wanted)


@expected_failure("the text a label form writes before the map stays in a rename")
def test_a_rename_keeps_the_text_of_the_label_form() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "Grid_Grove_Data:", GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE, "Grid_Copse_Data:", GROVE_INCBIN_LINE)
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, COPSE)
    change_entry(PREFIXED_GRIDS, lines, renaming, wanted)


@expected_failure("a rename touches no other label of the stack")
def test_a_rename_in_a_stack_changes_its_own_label_line_alone() -> None:
    wanted: tuple[str, ...] = (*STACKED_LINES[:3], "Thicket_Grid:", *STACKED_LINES[4:])
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, THICKET)
    change_entry(GRIDS, STACKED_LINES, renaming, wanted)


@expected_failure("a new label is written without the spaces around it")
def test_a_padded_new_label_is_written_stripped() -> None:
    wanted: tuple[str, ...] = (*SOLE_LINES[:5], "Copse_Grid:", GROVE_INCBIN_LINE)
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, "  Copse  ")
    change_entry(GRIDS, SOLE_LINES, renaming, wanted)


@expected_failure("a word with an underscore first and a digit later is a label")
def test_a_label_with_an_underscore_and_a_digit_is_taken() -> None:
    wanted: tuple[str, ...] = (*SOLE_LINES[:5], "_Copse2_Grid:", GROVE_INCBIN_LINE)
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, "_Copse2")
    change_entry(GRIDS, SOLE_LINES, renaming, wanted)


@expected_failure("a new label sent beside the other values as they are is a rename")
def test_a_rename_sent_with_the_other_values_is_made() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[MAP_FIELD] = SourceText(COPSE)
    wanted: tuple[str, ...] = (*SOLE_LINES[:5], COPSE_LABEL_LINE, GROVE_INCBIN_LINE)
    change_entry(GRIDS, SOLE_LINES, values, wanted)


@expected_failure("an entry's own values patch nothing")
def test_the_current_values_patch_nothing() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    need_change_patching_nothing(GRIDS, SOLE_LINES, values)


@expected_failure("values are compared without the spaces around them")
def test_the_current_values_padded_patch_nothing() -> None:
    values: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(" Grove "),
                                           SIZE_FIELD: SourceText(f" {NEW_SIZE} "),
                                           SECTION_FIELD: SourceText(f" {SECTION_NAME} ")}
    need_change_patching_nothing(GRIDS, SOLE_LINES, values)


@expected_failure("a new label that the file defines is refused")
def test_a_rename_to_a_taken_label_is_refused() -> None:
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, GLADE)
    need_change_refused(renaming)


@expected_failure("a label with code beside it is taken")
def test_a_rename_to_a_label_defined_beside_code_is_refused() -> None:
    lines: tuple[str, ...] = (*SOLE_LINES, "Copse_Grid: " + COPSE_INCBIN_LINE.strip())
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, COPSE)
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        need_refused(lambda: GRIDS.patch_to_change(tree, entry, renaming))


@expected_failure("a label holding a path is refused by a rename")
def test_a_rename_to_a_path_is_refused() -> None:
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, "../x")
    need_change_refused(renaming)


@expected_failure("a label of two words is refused by a rename")
def test_a_rename_to_two_words_is_refused() -> None:
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, "My Map")
    need_change_refused(renaming)


@expected_failure("a label opening with a digit is refused by a rename")
def test_a_rename_to_a_label_opening_with_a_digit_is_refused() -> None:
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, "9Grid")
    need_change_refused(renaming)


@expected_failure("a label of letters outside ASCII is refused by a rename")
def test_a_rename_to_a_label_outside_ascii_is_refused() -> None:
    renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, "Caf\u00e9")
    need_change_refused(renaming)


@expected_failure("a size is not edited as a field")
def test_another_size_is_refused() -> None:
    changed: dict[FieldName, SourceText] = build_change(SIZE_FIELD, str(NEW_SIZE + 1))
    need_change_refused(changed)


@expected_failure("an entry is not moved to another section, even one that is there")
def test_another_section_is_refused() -> None:
    changed: dict[FieldName, SourceText] = build_change(SECTION_FIELD, OTHER_SECTION_NAME)
    need_change_refused(changed)


@expected_failure("a key that is no field of the mapping is refused")
def test_a_change_of_an_unknown_key_is_refused() -> None:
    changed: dict[FieldName, SourceText] = build_change(UNKNOWN_FIELD, "green")
    need_change_refused(changed)


# ------------------------------------------------- an entry that is not current

@expected_failure("an entry read with a problem is not edited, though its lines read now")
def test_a_problem_entry_is_not_edited() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, "\tdb 1", GROVE_INCBIN_LINE)
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        data_id: LineId = find_id(tree, 3)
        removal: RemoveLine = RemoveLine(data_id)
        patch_table(tree, removal)
        need_every_edit_refused(tree, entry)


@expected_failure("an entry whose line is gone is not edited, though its label is defined again")
def test_an_entry_whose_line_is_gone_is_not_edited() -> None:
    with load_tree(SOLE_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        above_id: LineId = find_id(tree, 5)
        label_id: LineId = find_id(tree, 6)
        new_label: RawLine = RawLine(GROVE_LABEL_LINE)
        insertion: InsertLinesAfter = InsertLinesAfter(above_id, (new_label,))
        patch_table(tree, insertion)
        removal: RemoveLine = RemoveLine(label_id)
        patch_table(tree, removal)
        need_every_edit_refused(tree, entry)


@expected_failure("a line whose label names another map now is not edited")
def test_an_entry_whose_line_names_another_map_is_not_edited() -> None:
    with load_tree(SOLE_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        label_id: LineId = find_id(tree, 6)
        renaming: ReplaceColumns = ReplaceColumns(label_id, 0, len(GROVE), THICKET)
        patch_table(tree, renaming)
        incbin_id: LineId = find_id(tree, 7)
        added: tuple[RawLine, ...] = (RawLine(GROVE_LABEL_LINE), RawLine(GROVE_INCBIN_LINE))
        insertion: InsertLinesAfter = InsertLinesAfter(incbin_id, added)
        patch_table(tree, insertion)
        need_every_edit_refused(tree, entry)


@expected_failure("an entry that now reads with a problem is not edited")
def test_an_entry_that_now_has_a_problem_is_not_edited() -> None:
    with load_tree(SOLE_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        tree.delete_file(GROVE_FILE)
        need_every_edit_refused(tree, entry)


@expected_failure("a rename is patched where the label stands now")
def test_a_rename_follows_a_label_that_moved_on_its_line() -> None:
    with load_tree(SOLE_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        label_id: LineId = find_id(tree, 6)
        indenting: ReplaceColumns = ReplaceColumns(label_id, 0, 0, "  ")
        patch_table(tree, indenting)
        renaming: dict[FieldName, SourceText] = build_change(MAP_FIELD, COPSE)
        apply_edit(tree, lambda: GRIDS.patch_to_change(tree, entry, renaming), "the rename")
        wanted: tuple[str, ...] = (*SOLE_LINES[:5], "  Copse_Grid:", GROVE_INCBIN_LINE)
        need_table(tree, wanted)


@expected_failure("a removal sees the labels that stand above the INCBIN now")
def test_a_removal_follows_a_stack_that_has_grown() -> None:
    with load_tree(SOLE_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        label_id: LineId = find_id(tree, 6)
        joining: tuple[RawLine, ...] = (RawLine(COPSE_LABEL_LINE),)
        insertion: InsertLinesAfter = InsertLinesAfter(label_id, joining)
        patch_table(tree, insertion)
        apply_edit(tree, lambda: GRIDS.patch_to_remove(tree, entry), "the removal")
        wanted: tuple[str, ...] = (*SOLE_LINES[:5], COPSE_LABEL_LINE, GROVE_INCBIN_LINE)
        need_table(tree, wanted)
        need_files(tree, FILES)


@expected_failure("a rewrite writes the file the entry includes now")
def test_a_rewrite_follows_an_incbin_that_names_another_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    with load_tree(lines) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        incbin_id: LineId = find_id(tree, 3)
        start: int = GROVE_INCBIN_LINE.index(GROVE)
        repointing: ReplaceColumns = ReplaceColumns(incbin_id, start, start + len(GROVE), COPSE)
        patch_table(tree, repointing)
        patches: list[FilePatch] = need_done(
            lambda: GRIDS.patch_to_rewrite_file(tree, entry, NEW_BYTES), "the rewrite")
        written: WriteFile = WriteFile(NEW_BYTES)
        wanted: list[FilePatch] = [FilePatch(COPSE_FILE, written)]
        need(patches == wanted, f"the patches are {patches}, expected {wanted}")


# ------------------------------------------------------------ removing a label

@expected_failure("removing the first of stacked labels takes its line alone")
def test_removing_the_first_label_of_a_stack_takes_its_line_alone() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", GROVE_LABEL_LINE, GLADE_LABEL_LINE,
                              COPSE_LABEL_LINE, GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:2], *lines[3:])
    need_removal(GRIDS, lines, wanted, FILES)


@expected_failure("removing a middle label of a stack takes its line alone")
def test_removing_a_middle_label_of_a_stack_takes_its_line_alone() -> None:
    wanted: tuple[str, ...] = (*STACKED_LINES[:3], *STACKED_LINES[4:])
    need_removal(GRIDS, STACKED_LINES, wanted, FILES)


@expected_failure("removing the last of stacked labels leaves the INCBIN to the others")
def test_removing_the_last_label_of_a_stack_takes_its_line_alone() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", GLADE_LABEL_LINE, COPSE_LABEL_LINE,
                              GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:4], GROVE_INCBIN_LINE)
    need_removal(GRIDS, lines, wanted, FILES)


@expected_failure("a label above, past blank and comment lines, is of the same stack")
def test_a_label_above_blank_and_comment_lines_shares_the_incbin() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, "", "; shared", "",
                              GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:5], GROVE_INCBIN_LINE)
    need_removal(GRIDS, lines, wanted, FILES)


@expected_failure("a label below, past blank and comment lines, is of the same stack")
def test_a_label_below_blank_and_comment_lines_shares_the_incbin() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, "", "; shared", "Glade_Grid::",
                              GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE, *lines[2:])
    need_removal(GRIDS, lines, wanted, FILES)


@expected_failure("the stack ends at a labelled line of data")
def test_a_label_above_a_line_of_data_is_of_no_stack() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, "\tdb 1", GROVE_LABEL_LINE,
                              GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = lines[:3]
    files_left: dict[DataPath, bytes] = FILES_WITHOUT_GROVE
    need_removal(GRIDS, lines, wanted, files_left)


@expected_failure("the stack ends at a local label")
def test_a_label_above_a_local_label_is_of_no_stack() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, ".part:", GROVE_LABEL_LINE,
                              GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = lines[:3]
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a sole entry goes with the blank line above it and its file")
def test_removing_a_sole_entry_takes_the_blank_line_above_and_the_file() -> None:
    lines: tuple[str, ...] = (*SOLE_LINES, "", COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*SOLE_LINES[:4], "", COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a line of spaces above a sole entry is blank")
def test_removing_a_sole_entry_takes_a_line_of_spaces_above() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "  \t", GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE,)
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("one blank line goes with an entry, not every one above it")
def test_removing_a_sole_entry_takes_one_blank_line() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", "", GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = lines[:2]
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("an entry adjoining others takes no other line with it")
def test_removing_an_adjoining_entry_takes_its_two_lines() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              GROVE_LABEL_LINE, GROVE_INCBIN_LINE, COPSE_LABEL_LINE,
                              COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:3], *lines[5:])
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a comment above a sole entry stays")
def test_removing_a_sole_entry_keeps_a_comment_above() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", "; the grove", GROVE_LABEL_LINE,
                              GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = lines[:3]
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("lines between a label and its INCBIN stay")
def test_removing_a_sole_entry_keeps_the_lines_between_label_and_incbin() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, "; its grid", GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE, "; its grid")
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("the source file goes, not the built path the INCBIN writes")
def test_removing_a_packed_grid_deletes_the_source_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, PACKED_GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE,)
    need_removal(PACKED_GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a file named after something else is not deleted")
def test_removing_an_entry_of_a_file_named_after_another_keeps_the_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE,)
    need_removal(GRIDS, lines, wanted, FILES)


@expected_failure("a file that a second INCBIN names is kept")
def test_a_file_included_twice_is_kept_by_removal() -> None:
    need_file_kept_by_removal(GROVE_INCBIN_LINE)


@expected_failure("a file that another line includes in part is kept")
def test_a_file_included_in_part_elsewhere_is_kept_by_removal() -> None:
    need_file_kept_by_removal(PARTIAL_INCBIN_LINE)


@expected_failure("a lowercase incbin names its file")
def test_a_file_named_by_a_lowercase_incbin_is_kept_by_removal() -> None:
    need_file_kept_by_removal(LOWERCASE_INCBIN_LINE)


@expected_failure("an incbin behind a label names its file")
def test_a_file_named_behind_a_label_is_kept_by_removal() -> None:
    need_file_kept_by_removal(LABELLED_INCBIN_LINE)


@expected_failure("a file whose source another line includes is kept")
def test_a_packed_grid_whose_source_is_included_is_kept_by_removal() -> None:
    need_file_kept_by_removal(GROVE_INCBIN_LINE, PACKED_GRIDS, PACKED_SOLE_LINES)


@expected_failure("a file whose built path another line includes is kept")
def test_a_packed_grid_included_twice_is_kept_by_removal() -> None:
    need_file_kept_by_removal(PACKED_GROVE_INCBIN_LINE, PACKED_GRIDS, PACKED_SOLE_LINES)


@expected_failure("a path in a comment names no file")
def test_a_path_in_a_comment_does_not_keep_the_file() -> None:
    comment: str = "; was " + GROVE_INCBIN_LINE.strip()
    lines: tuple[str, ...] = (*SOLE_LINES, comment)
    wanted: tuple[str, ...] = (*SOLE_LINES[:4], comment)
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


# ---------------------------------------------------- removing a made section

@expected_failure("a section made for a map goes with its last entry and the blank above it")
def test_the_maps_own_section_is_removed_with_its_entry() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                              OWN_SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                              "ENDSECTION")
    wanted: tuple[str, ...] = (*lines[:3], "ENDSECTION")
    need_removal(MINTING_GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("the blank above the label and the blank above its removed section both go")
def test_the_maps_own_section_is_removed_across_the_blank_above_its_entry() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                              OWN_SECTION_LINE, "", GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                              OTHER_SECTION_LINE, COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:3], *lines[8:])
    need_removal(MINTING_GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a section left with comments alone holds no line with code")
def test_the_maps_own_section_holding_only_a_comment_is_removed() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              OWN_SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE, "; end")
    wanted: tuple[str, ...] = (*lines[:3], "; end")
    need_removal(MINTING_GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a section that holds another line stays")
def test_the_maps_own_section_holding_another_entry_is_kept() -> None:
    lines: tuple[str, ...] = (OWN_SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                              COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (OWN_SECTION_LINE, *lines[3:])
    need_removal(MINTING_GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a table that makes no section removes none")
def test_a_table_that_makes_no_section_keeps_an_emptied_one() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", OWN_SECTION_LINE, GROVE_LABEL_LINE,
                              GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = lines[:3]
    need_removal(GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("a section not named after the map is never removed")
def test_an_emptied_section_named_otherwise_is_kept() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", OTHER_SECTION_LINE, GROVE_LABEL_LINE,
                              GROVE_INCBIN_LINE)
    wanted: tuple[str, ...] = lines[:3]
    need_removal(MINTING_GRIDS, lines, wanted, FILES_WITHOUT_GROVE)


@expected_failure("an empty section named after the map goes with the map that joined it")
def test_an_empty_section_of_the_maps_own_goes_with_the_map() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              OWN_SECTION_LINE, OTHER_SECTION_LINE, COPSE_LABEL_LINE,
                              COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:3], *lines[4:])
    values: dict[FieldName, SourceText] = build_addition(section=None)
    with load_tree(lines, FILES_WITHOUT_GROVE) as tree:
        apply_edit(tree, lambda: MINTING_GRIDS.patch_to_add(tree, GROVE, values), "the addition")
        entry: MappedFields = read_entry(MINTING_GRIDS, tree, GROVE)
        apply_edit(tree, lambda: MINTING_GRIDS.patch_to_remove(tree, entry), "the removal")
        need_table(tree, wanted)
        need_files(tree, FILES_WITHOUT_GROVE)


# ------------------------------------------------------------------- rewriting

@expected_failure("a grid of one map is written to its file")
def test_a_rewrite_writes_the_included_file() -> None:
    need_rewrite(GRIDS, SOLE_LINES, GROVE_FILE)


@expected_failure("a rewrite writes the source file, not the built path")
def test_a_rewrite_of_a_packed_grid_writes_the_source_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, PACKED_GROVE_INCBIN_LINE)
    need_rewrite(PACKED_GRIDS, lines, GROVE_FILE)


@expected_failure("a grid of one map is rewritten whatever its file is named")
def test_a_rewrite_writes_a_file_named_after_another() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, COPSE_INCBIN_LINE)
    need_rewrite(GRIDS, lines, COPSE_FILE)


@expected_failure("a shared grid is not rewritten, and the other labels are named")
def test_a_rewrite_of_a_stacked_grid_is_refused_naming_the_other_labels() -> None:
    with load_tree(STACKED_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        refusal: MappingRefused = need_refused(
            lambda: GRIDS.patch_to_rewrite_file(tree, entry, NEW_BYTES))
        for label in ("Glade_Grid", "Copse_Grid"):
            need(label in str(refusal), f"the refusal does not name {label}: {refusal}")


@expected_failure("a file that a second INCBIN names is not rewritten")
def test_a_rewrite_of_a_file_included_twice_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(GROVE_INCBIN_LINE)


@expected_failure("a file that another line includes in part is not rewritten")
def test_a_rewrite_of_a_file_included_in_part_elsewhere_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(PARTIAL_INCBIN_LINE)


@expected_failure("a file that a lowercase incbin names is not rewritten")
def test_a_rewrite_of_a_file_named_by_a_lowercase_incbin_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(LOWERCASE_INCBIN_LINE)


@expected_failure("a file named behind a label is not rewritten")
def test_a_rewrite_of_a_file_named_behind_a_label_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(LABELLED_INCBIN_LINE)


@expected_failure("the content a file holds patches nothing")
def test_a_rewrite_with_the_same_content_patches_nothing() -> None:
    with load_tree(SOLE_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        patches: list[FilePatch] = need_done(
            lambda: GRIDS.patch_to_rewrite_file(tree, entry, GROVE_BYTES), "the rewrite")
        need(patches == [], f"the patches are {patches}, expected none")


@expected_failure("the content compared is the one the tree holds, not the disk's")
def test_a_rewrite_with_the_content_written_before_patches_nothing() -> None:
    with load_tree(SOLE_LINES) as tree:
        tree.write_file(GROVE_FILE, NEW_BYTES)
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        patches: list[FilePatch] = need_done(
            lambda: GRIDS.patch_to_rewrite_file(tree, entry, NEW_BYTES), "the rewrite")
        need(patches == [], f"the patches are {patches}, expected none")


@expected_failure("a file whose source another line includes is not rewritten")
def test_a_rewrite_of_a_packed_grid_whose_source_is_included_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(GROVE_INCBIN_LINE, PACKED_GRIDS, PACKED_SOLE_LINES)


@expected_failure("a file whose built path another line includes is not rewritten")
def test_a_rewrite_of_a_packed_grid_included_twice_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(PACKED_GROVE_INCBIN_LINE, PACKED_GRIDS,
                                           PACKED_SOLE_LINES)


@expected_failure("a shared grid is refused before its content is compared")
def test_a_rewrite_of_a_stacked_grid_with_its_own_content_is_refused() -> None:
    with load_tree(STACKED_LINES) as tree:
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        need_refused(lambda: GRIDS.patch_to_rewrite_file(tree, entry, GROVE_BYTES))


@expected_failure("a file included twice is refused before its content is compared")
def test_a_rewrite_of_a_file_included_twice_with_its_own_content_is_refused() -> None:
    need_rewrite_refused_for_second_incbin(GROVE_INCBIN_LINE, content=GROVE_BYTES)


@expected_failure("content of another size is written")
def test_a_rewrite_writes_content_of_another_size() -> None:
    need_rewrite(GRIDS, SOLE_LINES, GROVE_FILE, content=GLADE_BYTES)


# ------------------------------------------------------- where an entry is put

@expected_failure("an entry joins blank-separated ones with a blank line")
def test_an_addition_to_blank_separated_entries_adds_a_blank_line() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, "", GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("an entry joins adjoining ones without a blank line")
def test_an_addition_to_adjoining_entries_adds_no_blank_line() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("the last stack of the section says whether a blank line comes first")
def test_a_blank_line_above_an_earlier_stack_alone_adds_none() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "", GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("a blank line above the first label of the last stack is repeated")
def test_a_blank_line_above_the_last_stack_is_repeated() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                              "Thicket_Grid:", COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, "", GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("a blank line inside the last stack is not one above it")
def test_a_blank_line_inside_the_last_stack_adds_none() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, "", COPSE_LABEL_LINE,
                              COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("an empty section takes the entry right after its line")
def test_an_addition_to_an_empty_section_follows_the_section_line() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "; nothing yet", "", OTHER_SECTION_LINE, "",
                              GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[1:])
    need_addition(GRIDS, lines, wanted)


@expected_failure("the section asked for gets the entry, above what trails its last code")
def test_an_addition_goes_to_the_middle_section_of_three() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              OTHER_SECTION_LINE, COPSE_LABEL_LINE, COPSE_INCBIN_LINE, "",
                              "; the third", THIRD_SECTION_LINE, "Thicket_Grid:",
                              '\tINCBIN "maps/Thicket.bin"')
    wanted: tuple[str, ...] = (*lines[:6], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[6:])
    values: dict[FieldName, SourceText] = build_addition(section=OTHER_SECTION_NAME)
    need_addition(GRIDS, lines, wanted, values)


@expected_failure("the entry follows the section's last line with code, data included")
def test_an_addition_follows_data_at_the_end_of_the_section() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "\tdb 1")
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("a section ends at ENDSECTION")
def test_an_addition_goes_before_the_end_of_its_section() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "ENDSECTION",
                              "DEF GRIDS_END EQU 1")
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[3:])
    need_addition(GRIDS, lines, wanted)


@expected_failure("a section ends at PUSHS, and the entry added above it can be read")
def test_an_addition_goes_above_a_pushs() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "PUSHS",
                              OTHER_SECTION_LINE, COPSE_LABEL_LINE, COPSE_INCBIN_LINE, "POPS")
    need_readable_addition(lines, (*lines[:3], GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                                   *lines[3:]), SECTION_NAME)


@expected_failure("a section ends at pops, and the entry added above it can be read")
def test_an_addition_goes_above_a_lowercase_pops() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "pushs", OTHER_SECTION_LINE, COPSE_LABEL_LINE,
                              COPSE_INCBIN_LINE, "pops", GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    need_readable_addition(lines, (*lines[:5], GROVE_LABEL_LINE, GROVE_INCBIN_LINE,
                                   *lines[5:]), OTHER_SECTION_NAME)


@expected_failure("a lowercase endsection ends a section")
def test_an_addition_goes_before_a_lowercase_endsection() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "endsection",
                              "DEF GRIDS_END EQU 1")
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[3:])
    need_addition(GRIDS, lines, wanted)


@expected_failure("a lowercase section line opens the next section")
def test_an_addition_goes_before_a_lowercase_section_line() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              f'section "{OTHER_SECTION_NAME}", ROMX', COPSE_LABEL_LINE,
                              COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[3:])
    need_addition(GRIDS, lines, wanted)


@expected_failure("a section line that is not read still ends the section above")
def test_an_addition_goes_before_a_union_section() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              f'SECTION UNION "{OTHER_SECTION_NAME}", WRAM0', "wGrid: ds 1")
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[3:])
    need_addition(GRIDS, lines, wanted)


@expected_failure("a section line inside a macro definition ends no section")
def test_an_addition_reads_past_a_section_inside_a_macro_definition() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "MACRO open",
                              OTHER_SECTION_LINE, "ENDM", COPSE_LABEL_LINE, COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(GRIDS, lines, wanted)


@expected_failure("the entry takes the indent of the file's last INCBIN")
def test_an_addition_takes_the_indent_of_the_last_incbin() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              OTHER_SECTION_LINE, COPSE_LABEL_LINE,
                              '    INCBIN "maps/Copse.bin"')
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LABEL_LINE, '    INCBIN "maps/Grove.bin"',
                               *lines[3:])
    need_addition(GRIDS, lines, wanted)


@expected_failure("the INCBIN adds the built suffix, the file written is the source")
def test_an_addition_writes_the_built_suffix_and_makes_the_source_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, PACKED_GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, PACKED_GROVE_INCBIN_LINE)
    need_addition(PACKED_GRIDS, lines, wanted)


@expected_failure("a new label has the form of the table's labels")
def test_an_addition_writes_the_label_form() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "Grid_Glade_Data:", GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, "Grid_Grove_Data:", GROVE_INCBIN_LINE)
    need_addition(PREFIXED_GRIDS, lines, wanted)


@expected_failure("a padded label of the added map is written without its spaces")
def test_an_addition_takes_a_padded_label() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    values: dict[FieldName, SourceText] = build_addition()
    values[MAP_FIELD] = SourceText("  Grove  ")
    need_addition(GRIDS, lines, wanted, values)


@expected_failure("a padded size makes a file of that size")
def test_an_addition_takes_a_padded_size() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    values: dict[FieldName, SourceText] = build_addition()
    values[SIZE_FIELD] = SourceText(f" {NEW_SIZE} ")
    need_addition(GRIDS, lines, wanted, values)


@expected_failure("a file of the right size at the new path is kept as it is")
def test_an_addition_keeps_a_file_of_the_right_size() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    values: dict[FieldName, SourceText] = build_addition()
    with load_tree(lines) as tree:
        patches: list[FilePatch] = need_done(
            lambda: GRIDS.patch_to_add(tree, GROVE, values), "the addition")
        patched: list[TreePath] = [file_patch.path for file_patch in patches]
        need(patched == [TABLE_PATH], f"the patched files are {patched}")
        apply_edit(tree, lambda: patches, "the addition")
        need_table(tree, (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE))
        need_files(tree, FILES)


# ------------------------------------------------------------ a new section

@expected_failure("a new section goes before ENDSECTION, a blank line first")
def test_a_new_section_is_made_before_the_end_of_section() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "ENDSECTION")
    wanted: tuple[str, ...] = (*lines[:3], "", OWN_SECTION_LINE, GROVE_LABEL_LINE,
                               GROVE_INCBIN_LINE, "ENDSECTION")
    values: dict[FieldName, SourceText] = build_addition(section=None)
    need_addition(MINTING_GRIDS, lines, wanted, values)


@expected_failure("a new section goes before an endsection in lowercase")
def test_a_new_section_is_made_before_a_lowercase_endsection() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "endsection")
    wanted: tuple[str, ...] = (*lines[:3], "", OWN_SECTION_LINE, GROVE_LABEL_LINE,
                               GROVE_INCBIN_LINE, "endsection")
    values: dict[FieldName, SourceText] = build_addition(section=None)
    need_addition(MINTING_GRIDS, lines, wanted, values)


@expected_failure("a new section follows the last code, above the comments that end the file")
def test_a_new_section_is_made_after_the_last_code_of_the_file() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                              "; add nothing below")
    wanted: tuple[str, ...] = (*lines[:3], "", OWN_SECTION_LINE, GROVE_LABEL_LINE,
                               GROVE_INCBIN_LINE, *lines[3:])
    values: dict[FieldName, SourceText] = build_addition(section=None)
    need_addition(MINTING_GRIDS, lines, wanted, values)


@expected_failure("the map's own section is made when it is asked for by name")
def test_the_maps_own_section_is_made_when_named() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, "", OWN_SECTION_LINE, GROVE_LABEL_LINE,
                               GROVE_INCBIN_LINE)
    values: dict[FieldName, SourceText] = build_addition(section=GROVE_OWN_SECTION)
    need_addition(MINTING_GRIDS, lines, wanted, values)


@expected_failure("the map's own section is joined when it is there")
def test_the_maps_own_section_is_joined_when_it_is_there() -> None:
    lines: tuple[str, ...] = (OWN_SECTION_LINE, COPSE_LABEL_LINE, COPSE_INCBIN_LINE,
                              SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:3], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[3:])
    values: dict[FieldName, SourceText] = build_addition(section=None)
    need_addition(MINTING_GRIDS, lines, wanted, values)


@expected_failure("an empty section named after the map is joined, not made again")
def test_an_empty_section_of_the_maps_own_is_joined() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                              OWN_SECTION_LINE, OTHER_SECTION_LINE, COPSE_LABEL_LINE,
                              COPSE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines[:5], GROVE_LABEL_LINE, GROVE_INCBIN_LINE, *lines[5:])
    values: dict[FieldName, SourceText] = build_addition(section=None)
    need_addition(MINTING_GRIDS, lines, wanted, values)


@expected_failure("a table that may make sections joins the one asked for")
def test_a_table_that_makes_sections_joins_a_named_one() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)
    wanted: tuple[str, ...] = (*lines, GROVE_LABEL_LINE, GROVE_INCBIN_LINE)
    need_addition(MINTING_GRIDS, lines, wanted)


# ------------------------------------------------- an addition and its removal

@expected_failure("adding to blank-separated entries and removing changes nothing")
def test_an_addition_after_a_blank_line_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(
        GRIDS, (SECTION_LINE, "", GLADE_LABEL_LINE, GLADE_INCBIN_LINE))


@expected_failure("adding to adjoining entries and removing changes nothing")
def test_an_addition_to_adjoining_entries_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(
        GRIDS, (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "", "; end"))


@expected_failure("adding to an empty section and removing changes nothing")
def test_an_addition_to_an_empty_section_is_undone_by_removal() -> None:
    need_addition_then_removal_changes_nothing(
        GRIDS, (SECTION_LINE, "", OTHER_SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE))


@expected_failure("adding to a section between others and removing changes nothing")
def test_an_addition_to_a_middle_section_is_undone_by_removal() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE,
                              OTHER_SECTION_LINE, "", COPSE_LABEL_LINE, COPSE_INCBIN_LINE, "",
                              THIRD_SECTION_LINE)
    need_addition_then_removal_changes_nothing(GRIDS, lines, OTHER_SECTION_NAME)


@expected_failure("making a section before ENDSECTION and removing changes nothing")
def test_a_new_section_before_the_end_is_undone_by_removal() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "ENDSECTION")
    need_addition_then_removal_changes_nothing(MINTING_GRIDS, lines, None)


@expected_failure("making a section above the last comments and removing changes nothing")
def test_a_new_section_above_comments_is_undone_by_removal() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "",
                              "; add nothing below")
    need_addition_then_removal_changes_nothing(MINTING_GRIDS, lines, None)


@expected_failure("a map removed takes its grid, though its addition found the file there")
def test_removing_an_added_map_deletes_the_file_its_addition_kept() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    with load_tree((SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE)) as tree:
        apply_edit(tree, lambda: GRIDS.patch_to_add(tree, GROVE, values), "the addition")
        entry: MappedFields = read_entry(GRIDS, tree, GROVE)
        apply_edit(tree, lambda: GRIDS.patch_to_remove(tree, entry), "the removal")
        need_files(tree, FILES_WITHOUT_GROVE)


# ----------------------------------------------------------- refused additions

@expected_failure("a map is not added without its label")
def test_an_addition_without_a_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    del values[MAP_FIELD]
    need_addition_refused(values)


@expected_failure("a map is not added with another map's label")
def test_an_addition_with_another_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[MAP_FIELD] = SourceText(COPSE)
    need_addition_refused(values)


@expected_failure("a label holding a path is refused by an addition")
def test_an_addition_of_a_path_as_label_is_refused() -> None:
    label: MapLabel = MapLabel("../x")
    values: dict[FieldName, SourceText] = build_addition(label)
    need_addition_refused(values, map=label)


@expected_failure("a label of two words is refused by an addition")
def test_an_addition_of_two_words_as_label_is_refused() -> None:
    label: MapLabel = MapLabel("My Map")
    values: dict[FieldName, SourceText] = build_addition(label)
    need_addition_refused(values, map=label)


@expected_failure("a label opening with a digit is refused by an addition")
def test_an_addition_of_a_label_opening_with_a_digit_is_refused() -> None:
    label: MapLabel = MapLabel("9Grid")
    values: dict[FieldName, SourceText] = build_addition(label)
    need_addition_refused(values, map=label)


@expected_failure("a label of letters outside ASCII is refused by an addition")
def test_an_addition_of_a_label_outside_ascii_is_refused() -> None:
    label: MapLabel = MapLabel("Caf\u00e9")
    values: dict[FieldName, SourceText] = build_addition(label)
    need_addition_refused(values, map=label)


@expected_failure("a key that is no field of the mapping is refused")
def test_an_addition_with_an_unknown_key_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[UNKNOWN_FIELD] = SourceText("green")
    need_addition_refused(values)


@expected_failure("a new file needs a size")
def test_an_addition_without_a_size_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    del values[SIZE_FIELD]
    need_addition_refused(values)


@expected_failure("a size of nothing is refused")
def test_an_addition_of_size_zero_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[SIZE_FIELD] = SourceText("0")
    need_addition_refused(values)


@expected_failure("a size below zero is refused")
def test_an_addition_of_a_negative_size_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[SIZE_FIELD] = SourceText("-1")
    need_addition_refused(values)


@expected_failure("a size that is no whole number is refused")
def test_an_addition_of_a_fractional_size_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[SIZE_FIELD] = SourceText("1.5")
    need_addition_refused(values)


@expected_failure("a size with a separator between its digits is refused")
def test_an_addition_of_a_size_with_a_separator_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[SIZE_FIELD] = SourceText("1_000")
    need_addition_refused(values)


@expected_failure("a size of digits outside ASCII is refused")
def test_an_addition_of_a_size_outside_ascii_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    values[SIZE_FIELD] = SourceText("\u0661\u0662")
    need_addition_refused(values)


@expected_failure("a map whose label is defined is not added")
def test_an_addition_of_a_defined_label_is_refused() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GROVE_LABEL_LINE, GLADE_INCBIN_LINE)
    values: dict[FieldName, SourceText] = build_addition()
    need_addition_refused(values, lines=lines)


@expected_failure("a map whose label is defined beside code is not added")
def test_an_addition_of_a_label_defined_beside_code_is_refused() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, "Grove_Grid: db 1", GLADE_LABEL_LINE,
                              GLADE_INCBIN_LINE)
    values: dict[FieldName, SourceText] = build_addition()
    need_addition_refused(values, lines=lines)


@expected_failure("a table that makes no section needs one named")
def test_an_addition_without_a_section_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition(section=None)
    need_addition_refused(values)


@expected_failure("a section that is not there is not made by a table that makes none")
def test_an_addition_to_an_unknown_section_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition(section=ABSENT_SECTION_NAME)
    need_addition_refused(values)


@expected_failure("a table that makes no section does not make one named after the map")
def test_a_table_that_makes_no_section_refuses_the_maps_own() -> None:
    values: dict[FieldName, SourceText] = build_addition(section=GROVE_OWN_SECTION)
    need_addition_refused(values)


@expected_failure("only the map's own section is made")
def test_a_section_named_otherwise_is_not_made() -> None:
    values: dict[FieldName, SourceText] = build_addition(section=ABSENT_SECTION_NAME)
    need_addition_refused(values, table=MINTING_GRIDS)


@expected_failure("a section inside a macro definition is not in the file")
def test_an_addition_to_a_section_inside_a_macro_definition_is_refused() -> None:
    lines: tuple[str, ...] = (SECTION_LINE, GLADE_LABEL_LINE, GLADE_INCBIN_LINE, "MACRO open",
                              OTHER_SECTION_LINE, "ENDM")
    values: dict[FieldName, SourceText] = build_addition(section=OTHER_SECTION_NAME)
    need_addition_refused(values, lines=lines)


@expected_failure("a file with no INCBIN gives no indent")
def test_an_addition_to_a_file_without_an_incbin_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    need_addition_refused(values, lines=(SECTION_LINE, "; none yet"))


@expected_failure("a file of another size at the new path is not overwritten")
def test_an_addition_over_a_file_of_another_size_is_refused() -> None:
    values: dict[FieldName, SourceText] = build_addition()
    files: dict[DataPath, bytes] = {**FILES_WITHOUT_GROVE, GROVE_FILE: GLADE_BYTES}
    need_addition_refused(values, files=files)


@expected_failure("a new map shares no grid with an INCBIN that is there")
def test_an_addition_of_an_included_path_is_refused() -> None:
    need_addition_refused_for_included_path(GRIDS, GROVE_INCBIN_LINE)


@expected_failure("the path checked is the one the new INCBIN would write")
def test_an_addition_of_an_included_packed_path_is_refused() -> None:
    need_addition_refused_for_included_path(PACKED_GRIDS, PACKED_GROVE_INCBIN_LINE)


@expected_failure("a new map shares no grid that another line includes in part")
def test_an_addition_of_a_path_included_in_part_is_refused() -> None:
    need_addition_refused_for_included_path(GRIDS, PARTIAL_INCBIN_LINE)


@expected_failure("a new map shares no grid that a lowercase incbin names")
def test_an_addition_of_a_path_named_by_a_lowercase_incbin_is_refused() -> None:
    need_addition_refused_for_included_path(GRIDS, LOWERCASE_INCBIN_LINE)


@expected_failure("a new map shares no grid named behind a label")
def test_an_addition_of_a_path_named_behind_a_label_is_refused() -> None:
    need_addition_refused_for_included_path(GRIDS, LABELLED_INCBIN_LINE)


@expected_failure("a new map shares no grid whose source another line includes")
def test_an_addition_of_a_packed_path_whose_source_is_included_is_refused() -> None:
    need_addition_refused_for_included_path(PACKED_GRIDS, GROVE_INCBIN_LINE)


# --------------------------------------------------------------- real trees

_LABEL_LINE: re.Pattern[str] = re.compile(r"(?P<label>[A-Za-z_]\w*)::?\s*$")
_INCBIN_LINE: re.Pattern[str] = re.compile(r'\s*INCBIN\s+"(?P<path>[^"]*)"\s*$')
_SAMPLE_SIZE: int = 3
_COPY_SUFFIX: str = "Copy"


class PinnedBlocks(NamedTuple):
    folder: str
    table: IncludeTable
    label_suffix: str                         # what the map's block label adds to its own
    new_file_form: str                        # the file named after a map
    built_suffix: str                         # what the `INCBIN` adds to the source file
    rows_path: AsmPath                        # the list that names every map
    row_word: str
    map_count: int
    sharing_count: int                        # maps whose `INCBIN` has another label
    own_file_count: int                       # maps alone above an `INCBIN` of their own file


_CRYSTAL_ROWS_PATH: AsmPath = AsmPath("data/maps/maps.asm")
_PRISM_ROWS_PATH: AsmPath = AsmPath("maps/map_headers.asm")

VANILLA: PinnedBlocks = PinnedBlocks(
    "pokecrystal", VANILLA_MAP_BLOCKS, "_Blocks", "maps/{label}.blk", "",
    _CRYSTAL_ROWS_PATH, "map", 388, 157, 231)
POLISHED: PinnedBlocks = PinnedBlocks(
    "polishedcrystal", POLISHED_MAP_BLOCKS, "_BlockData", "maps/{label}.ablk", ".lzp",
    _CRYSTAL_ROWS_PATH, "map", 607, 191, 414)
PRISM: PinnedBlocks = PinnedBlocks(
    "pokeprism", PRISM_MAP_BLOCKS, "_BlockData", "maps/blk/{label}.ablk", ".lz",
    _PRISM_ROWS_PATH, "map_header", 448, 102, 346)


class SharedAddition(NamedTuple):
    """A name no map has, whose new file the tree already includes."""

    map: MapLabel
    included_on: int                          # the line of the `INCBIN` that names the file


_JOHTO_CENTER_1F: MapLabel = MapLabel("JohtoPokeCenter1F")
_JOHTO_CENTER_2F: MapLabel = MapLabel("JohtoPokeCenter2F")
_KANTO_GATE_1F: MapLabel = MapLabel("KantoNorthSouthGate1F")

_POLISHED_SHARED_ADDITIONS: tuple[SharedAddition, ...] = (
    SharedAddition(_JOHTO_CENTER_1F, 15),
    SharedAddition(_JOHTO_CENTER_2F, 18),
    SharedAddition(_KANTO_GATE_1F, 74))


class RawStack(NamedTuple):
    """An `INCBIN` and the labels standing above it."""

    written_path: str
    labels: tuple[str, ...]


class RawGrid(NamedTuple):
    """What the raw lines of a tree say of the file of one map."""

    source: DataPath
    shared: bool                              # another label stands above its `INCBIN`
    own: bool                                 # alone there, and the file is named after it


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


def list_maps(pinned: PinnedBlocks, root: Path) -> list[MapLabel]:
    call: re.Pattern[str] = re.compile(rf"\s*{pinned.row_word}\s+(?P<label>\w+)\s*,")
    lines: list[str] = list_code_lines(root / pinned.rows_path)
    found: list[re.Match[str] | None] = [call.match(code) for code in lines]
    maps: list[MapLabel] = [MapLabel(match.group("label")) for match in found if match]
    need(len(set(maps)) == pinned.map_count,
         f"{pinned.folder}: the oracle finds {len(maps)} maps")
    return maps


def read_raw_stacks(source: Path) -> dict[str, RawStack]:
    """For each label above an `INCBIN`, what that `INCBIN` writes and every label above it."""
    stacks: dict[str, RawStack] = {}
    waiting: list[str] = []
    lines: list[str] = list_code_lines(source)
    for code in lines:
        label: re.Match[str] | None = _LABEL_LINE.match(code)
        included: re.Match[str] | None = _INCBIN_LINE.match(code)
        if label is not None:
            waiting.append(label.group("label"))
            continue
        if included is not None:
            labels: tuple[str, ...] = tuple(waiting)
            stack: RawStack = RawStack(included.group("path"), labels)
            stacks.update(dict.fromkeys(waiting, stack))
        waiting = []
    return stacks


def read_raw_grids(pinned: PinnedBlocks, root: Path) -> dict[MapLabel, RawGrid]:
    stacks: dict[str, RawStack] = read_raw_stacks(root / pinned.table.file)
    maps: list[MapLabel] = list_maps(pinned, root)
    grids: dict[MapLabel, RawGrid] = {}
    for map in maps:
        stack: RawStack = stacks[map + pinned.label_suffix]
        source: DataPath = DataPath(stack.written_path.removesuffix(pinned.built_suffix))
        shared: bool = len(stack.labels) > 1
        own: bool = not shared and source == pinned.new_file_form.replace("{label}", map)
        grids[map] = RawGrid(source, shared, own)
    return grids


def need_same_maps(folder: str, what: str, found: set[MapLabel], wanted: set[MapLabel]) -> None:
    wrong: list[MapLabel] = sorted(found ^ wanted)
    need(not wrong, f"{folder}: {len(wrong)} maps {what} against the oracle, "
                    f"such as {wrong[:_SAMPLE_SIZE]}")


def need_every_map_round_trip(pinned: PinnedBlocks) -> None:
    root: Path = require_tree_root(pinned.folder)
    maps: list[MapLabel] = list_maps(pinned, root)
    tree: LoadedTree = LoadedTree(root)
    problems: list[str] = [read_entry(pinned.table, tree, map).problem for map in maps]
    troubled: list[str] = [problem for problem in problems if problem]
    need(not troubled, f"{pinned.folder}: {len(troubled)} maps have a problem")
    failures: list[str] = need_done(lambda: check_map_round_trip(pinned.table, tree, maps),
                                    f"{pinned.folder}: the round trip")
    need(failures == [], f"{pinned.folder}: {len(failures)} failures, "
                         f"such as {failures[:_SAMPLE_SIZE]}")


def need_shared_grids_refused(pinned: PinnedBlocks) -> None:
    """A rewrite is refused for the maps sharing an `INCBIN`, and writes the file of each
    other map."""
    root: Path = require_tree_root(pinned.folder)
    grids: dict[MapLabel, RawGrid] = read_raw_grids(pinned, root)
    shared: set[MapLabel] = {map for map, grid in grids.items() if grid.shared}
    need(len(shared) == pinned.sharing_count,
         f"{pinned.folder}: the oracle finds {len(shared)} maps sharing an INCBIN")
    tree: LoadedTree = LoadedTree(root)
    refused: set[MapLabel] = set()
    misdirected: set[MapLabel] = set()
    for map, grid in grids.items():
        entry: MappedFields = read_entry(pinned.table, tree, map)
        current: bytes = (root / grid.source).read_bytes()
        content: bytes = bytes(byte ^ 0xFF for byte in current)
        try:
            patches: list[FilePatch] = pinned.table.patch_to_rewrite_file(tree, entry, content)
        except MappingRefused:
            refused.add(map)
            continue
        except NotImplementedError as error:
            raise AssertionError(f"{map}: the rewrite is not implemented") from error
        written: WriteFile = WriteFile(content)
        wanted: list[FilePatch] = [FilePatch(grid.source, written)]
        if patches != wanted:
            misdirected.add(map)
    need_same_maps(pinned.folder, "are refused a rewrite", refused, shared)
    need_same_maps(pinned.folder, "write something else", misdirected, set())


def need_own_files_deleted(pinned: PinnedBlocks) -> None:
    root: Path = require_tree_root(pinned.folder)
    grids: dict[MapLabel, RawGrid] = read_raw_grids(pinned, root)
    own: set[MapLabel] = {map for map, grid in grids.items() if grid.own}
    need(len(own) == pinned.own_file_count,
         f"{pinned.folder}: the oracle finds {len(own)} maps with a file of their own")
    tree: LoadedTree = LoadedTree(root)
    deleting: set[MapLabel] = set()
    misdirected: set[MapLabel] = set()
    for map, grid in grids.items():
        entry: MappedFields = read_entry(pinned.table, tree, map)
        patches: list[FilePatch] = need_done(
            lambda: pinned.table.patch_to_remove(tree, entry), f"removing {map}")
        deleted: list[TreePath] = [file_patch.path for file_patch in patches
                                   if isinstance(file_patch.patch, DeleteFile)]
        if deleted:
            deleting.add(map)
            if deleted != [grid.source]:
                misdirected.add(map)
    need_same_maps(pinned.folder, "delete a file", deleting, own)
    need_same_maps(pinned.folder, "delete another file", misdirected, set())


@expected_failure("every map of pokecrystal survives being added again and removed")
def test_every_map_of_pokecrystal_survives_addition_and_removal() -> None:
    need_every_map_round_trip(VANILLA)


@expected_failure("every map of polishedcrystal survives being added again and removed")
def test_every_map_of_polishedcrystal_survives_addition_and_removal() -> None:
    need_every_map_round_trip(POLISHED)


@expected_failure("every map of pokeprism survives being added again and removed")
def test_every_map_of_prism_survives_addition_and_removal() -> None:
    need_every_map_round_trip(PRISM)


@expected_failure("the shared grids of pokecrystal are the ones not rewritten")
def test_the_shared_grids_of_pokecrystal_are_not_rewritten() -> None:
    need_shared_grids_refused(VANILLA)


@expected_failure("the shared grids of polishedcrystal are the ones not rewritten")
def test_the_shared_grids_of_polishedcrystal_are_not_rewritten() -> None:
    need_shared_grids_refused(POLISHED)


@expected_failure("the shared grids of pokeprism are the ones not rewritten")
def test_the_shared_grids_of_prism_are_not_rewritten() -> None:
    need_shared_grids_refused(PRISM)


@expected_failure("a map of pokecrystal takes its file with it only when it is its own")
def test_removing_a_map_of_pokecrystal_deletes_only_its_own_file() -> None:
    need_own_files_deleted(VANILLA)


@expected_failure("a map of polishedcrystal takes its file with it only when it is its own")
def test_removing_a_map_of_polishedcrystal_deletes_only_its_own_file() -> None:
    need_own_files_deleted(POLISHED)


@expected_failure("a map of pokeprism takes its file with it only when it is its own")
def test_removing_a_map_of_prism_deletes_only_its_own_file() -> None:
    need_own_files_deleted(PRISM)


@expected_failure("a name no map has is not given a grid that polishedcrystal includes")
def test_no_addition_takes_a_grid_polishedcrystal_includes() -> None:
    root: Path = require_tree_root(POLISHED.folder)
    maps: list[MapLabel] = list_maps(POLISHED, root)
    stacks: dict[str, RawStack] = read_raw_stacks(root / POLISHED.table.file)
    tree: LoadedTree = LoadedTree(root)
    for addition in _POLISHED_SHARED_ADDITIONS:
        label: str = addition.map + POLISHED.label_suffix
        need(addition.map not in maps and label not in stacks,
             f"{addition.map}: the oracle finds the name taken")
        source: DataPath = DataPath(POLISHED.new_file_form.replace("{label}", addition.map))
        size: int = (root / source).stat().st_size
        size_text: SourceText = SourceText(str(size))
        values: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(addition.map),
                                               POLISHED.table.provides: size_text}
        refusal: MappingRefused = need_refused(
            lambda: POLISHED.table.patch_to_add(tree, addition.map, values))
        place: str = rf"{re.escape(POLISHED.table.file)}:{addition.included_on}(?!\d)"
        need(re.search(place, str(refusal)) is not None,
             f"{addition.map}: the refusal does not name line {addition.included_on}: {refusal}")


@expected_failure("every map of polishedcrystal can get a section of its own and lose it")
def test_every_new_section_of_polishedcrystal_leaves_with_its_entry() -> None:
    root: Path = require_tree_root(POLISHED.folder)
    maps: list[MapLabel] = list_maps(POLISHED, root)
    table_path: AsmPath = AsmPath(POLISHED.table.file)
    text: bytes = (root / table_path).read_bytes()
    tree: LoadedTree = LoadedTree(root)
    for map in maps:
        own: MappedFields = read_entry(POLISHED.table, tree, map)
        copy: MapLabel = MapLabel(map + _COPY_SUFFIX)
        size_text: SourceText = own.values[POLISHED.table.provides]
        values: dict[FieldName, SourceText] = {MAP_FIELD: SourceText(copy),
                                               POLISHED.table.provides: size_text}
        apply_edit(tree, lambda: POLISHED.table.patch_to_add(tree, copy, values),
                   f"adding {copy}")
        added: MappedFields = read_entry(POLISHED.table, tree, copy)
        section: SourceText | None = added.values.get(POLISHED.table.section_field)
        need(section == copy + POLISHED.label_suffix, f"{copy}: added into {section}")
        apply_edit(tree, lambda: POLISHED.table.patch_to_remove(tree, added), f"removing {copy}")
        left: bytes | None = tree.read_content(table_path)
        need(left == text, f"{copy}: the text is not as before")
        new_file: DataPath = DataPath(POLISHED.new_file_form.replace("{label}", copy))
        need(not tree.has_file(new_file), f"{copy}: {new_file} is left behind")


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
