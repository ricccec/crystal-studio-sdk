#!/usr/bin/env python3
"""A `Table` with no rows, whose head line is the one entry of a map, and the check that an
entry of one per map survives being written again under a new map's label.

The hermetic half writes small asm files into a temporary directory and pins what the entry
holds, which columns and lines an edit touches, which edits and declarations are refused, and
what `check_map_round_trip` reports and leaves behind. Its faulty mappings are subclasses of
`Table` that break one method each.

The real half reads, removes and round-trips every head of the pinned trees and compares with
the raw lines of the tree, split by a regular expression that shares no code with `Table`.
Patches are applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

A test of behaviour that is not built yet is a strict expected failure: it must fail on its
own assertion, and a marked test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_head_table.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_head_table.py --runxfail   # markers ignored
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
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, TypeVar, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath, RawLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import Line, LineId  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span  # noqa: E402
from pret_toolkit.asmedit.linemodel.patches import InsertLinesAfter, RemoveLine  # noqa: E402
from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings import checks  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
)
from crystal_studio_sdk.mappings.parsed_tree import LoadedTree, ParsedTree  # noqa: E402
from crystal_studio_sdk.mappings.tables.head_values import HeadValue, join_direction_flags  # noqa: E402
from crystal_studio_sdk.mappings.tables.row_order import RowOrder  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402

# Imported by name: a type checker whose project root is elsewhere cannot resolve a sibling script.
_declarations: ModuleType = importlib.import_module("map_declarations")
VANILLA_HEADS: Table = _declarations.VANILLA_HEADS
POLISHED_HEADS: Table = _declarations.POLISHED_HEADS
PRISM_HEADS: Table = _declarations.PRISM_HEADS

TestFn = Callable[[], None]
Result = TypeVar("Result")

_EXPECTED_FAILURES: dict[str, str] = {}

SAMPLE_SIZE: int = 3

VANILLA_HEAD_COUNT: int = 388
POLISHED_HEAD_COUNT: int = 607
PRISM_HEAD_COUNT: int = 450

VANILLA_HEADS_WITH_LINES_BELOW: int = 68
POLISHED_HEADS_WITH_LINES_BELOW: int = 106
PRISM_HEADS_WITH_LINES_BELOW: int = 57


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


def need_refused(call: Callable[[], object]) -> str:
    """The message of the `MappingRefused` that `call` raises."""
    error: BaseException | None = raised_by(call)
    need(isinstance(error, MappingRefused), f"raised {error!r}, not MappingRefused")
    return str(error)


def named(**texts: str) -> dict[FieldName, SourceText]:
    return {FieldName(name): SourceText(text) for name, text in texts.items()}


# ----------------------------------------------------------------- test data

GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
COPSE: MapLabel = MapLabel("Copse")
HEADS_PATH: AsmPath = AsmPath("data/heads.asm")
GONE_LINE: LineId = LineId(10_000)          # an id no line of a test file has

_HEAD: MacroLine = MacroLine("map_head {label}, {const}, {border}")
HEADS: Table = Table(file=HEADS_PATH, head=_HEAD, rows=())

GROVE_HEAD: str = "\tmap_head Grove, GROVE, $01"
GLADE_HEAD: str = "\tmap_head Glade, GLADE, $02"
COPSE_HEAD: str = "\tmap_head Copse, COPSE, $03"
COPSE_VALUES: dict[FieldName, SourceText] = named(label="Copse", const="COPSE", border="$03")


# ------------------------------------------------------------------- helpers

@contextmanager
def load_heads(*lines: str) -> Generator[LoadedTree]:
    """A tree in a temporary directory whose heads file holds `lines`."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        target: Path = root / HEADS_PATH
        target.parent.mkdir(parents=True)
        target.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        yield LoadedTree(root)


def read_text_lines(tree: LoadedTree) -> list[str]:
    return tree.read_file(HEADS_PATH).render_text().split("\n")


def need_lines(found: list[str], *expected: str) -> None:
    """`found` is the text of a file of the `expected` lines, its last line break included."""
    wanted: list[str] = [*expected, ""]
    need(found == wanted, f"the file holds {found}, expected {wanted}")


def read_head(table: Table, tree: LoadedTree, map: MapLabel) -> MappedFields:
    entries: list[MappedFields] = need_done(lambda: table.read_entries(tree, map), "reading")
    need(len(entries) == 1, f"{len(entries)} entries read for {map}, not one")
    return entries[0]


def apply_patches_of(tree: LoadedTree, patch: Callable[[], list[FilePatch]], action: str) -> None:
    patches: list[FilePatch] = need_done(patch, action)
    apply_file_patches(tree, patches)


def add_head(values: FieldValues, *lines: str, map: MapLabel = COPSE,
             table: Table = HEADS) -> list[str]:
    """The lines of the file once the head of `map` has been added with `values`."""
    with load_heads(*lines) as tree:
        apply_patches_of(tree, lambda: table.patch_to_add(tree, map, values), "adding")
        return read_text_lines(tree)


def change_head(map: MapLabel, changed: FieldValues, *lines: str) -> list[str]:
    with load_heads(*lines) as tree:
        entry: MappedFields = read_head(HEADS, tree, map)
        apply_patches_of(tree, lambda: HEADS.patch_to_change(tree, entry, changed), "changing")
        return read_text_lines(tree)


def remove_head(map: MapLabel, *lines: str, table: Table = HEADS) -> list[str]:
    with load_heads(*lines) as tree:
        entry: MappedFields = read_head(table, tree, map)
        apply_patches_of(tree, lambda: table.patch_to_remove(tree, entry), "removing")
        return read_text_lines(tree)


def need_addition_refused(values: FieldValues, *lines: str, map: MapLabel = COPSE,
                          table: Table = HEADS) -> None:
    with load_heads(*lines) as tree:
        need_refused(lambda: table.patch_to_add(tree, map, values))


def need_removal_refused_naming_a_line(map: MapLabel, numbers: tuple[int, ...],
                                       *lines: str) -> None:
    """Removing the head of `map` is refused by a message naming one of the lines `numbers`."""
    with load_heads(*lines) as tree:
        entry: MappedFields = read_head(HEADS, tree, map)
        message: str = need_refused(lambda: HEADS.patch_to_remove(tree, entry))
    places: list[str] = [f"{HEADS_PATH}:{number}" for number in numbers]
    need(any(place in message for place in places), f"{message!r} names none of {places}")


# ------------------------------------------------------- what the entry holds

@expected_failure("a list with no rows maps the fields of its head, the fixed ones included")
def test_a_list_with_no_rows_maps_the_fields_of_its_head() -> None:
    fixed: dict[FieldName, SourceText] = named(kind="PLAIN")
    head: MacroLine = MacroLine("map_head {label}, {border}", fixed=fixed)
    table: Table = Table(file=HEADS_PATH, head=head, rows=())
    found: frozenset[FieldName] = table.list_mapped_fields()
    wanted: frozenset[FieldName] = frozenset(named(label="", border="", kind=""))
    need(found == wanted, f"mapped fields {sorted(found)}, expected {sorted(wanted)}")


@expected_failure("the head line is the one entry, with its values, spans and pattern")
def test_the_head_is_the_one_entry_with_its_values_and_spans() -> None:
    lines: tuple[str, ...] = (GLADE_HEAD, "\tlink north, AAA", "",
                              "\tmap_head Grove, GROVE,  $01 ; the grove", "\tlink south, BBB")
    with load_heads(*lines) as tree:
        entry: MappedFields = read_head(HEADS, tree, GROVE)
        line: Line = tree.read_file(HEADS_PATH).find_line(entry.line)
    wanted: dict[FieldName, SourceText] = named(label="Grove", const="GROVE", border="$01")
    need(line.number == 4, f"the entry is on line {line.number}, not 4")
    need(entry.map == GROVE and entry.path == HEADS_PATH and not entry.problem,
         f"read as {entry.map} in {entry.path}, problem {entry.problem!r}")
    need(entry.values == wanted, f"values {dict(entry.values)}")
    need(entry.variant == _HEAD, f"read by {entry.variant}, not the head's pattern")
    spanned: dict[FieldName, str] = {name: line.code[span.start:span.end]
                                     for name, span in entry.spans.items()}
    need(spanned == wanted, f"the spans cover {spanned}")
    elsewhere: list[Span] = [span for span in entry.spans.values()
                             if (span.path, span.line) != (HEADS_PATH, entry.line)]
    need(not elsewhere, f"spans off the entry's line: {elsewhere}")


@expected_failure("a list found after a label reads the head there, whatever map it names")
def test_the_entry_of_a_list_found_after_a_label_is_the_head_after_it() -> None:
    table: Table = replace(HEADS, after_label="{label}_Heads")
    with load_heads(GROVE_HEAD, "Grove_Heads:", GLADE_HEAD) as tree:
        entry: MappedFields = read_head(table, tree, GROVE)
    wanted: dict[FieldName, SourceText] = named(label="Glade", const="GLADE", border="$02")
    need(entry.values == wanted, f"values {dict(entry.values)}, not those of the head after the label")


# ----------------------------------------------------------- changing a head

@expected_failure("changing one field replaces that argument and keeps the rest of the line")
def test_a_change_replaces_one_argument_and_keeps_the_comment() -> None:
    changed: dict[FieldName, SourceText] = named(border="$07")
    found: list[str] = change_head(GROVE, changed, "\tmap_head Grove, GROVE,  $01 ; the grove",
                                   "\tlink north, AAA", GLADE_HEAD)
    need_lines(found, "\tmap_head Grove, GROVE,  $07 ; the grove", "\tlink north, AAA", GLADE_HEAD)


@expected_failure("changing a head to the values it holds gives no patch")
def test_a_change_to_the_same_values_gives_no_patch() -> None:
    with load_heads(GROVE_HEAD, GLADE_HEAD) as tree:
        entry: MappedFields = read_head(HEADS, tree, GROVE)
        patches: list[FilePatch] = need_done(
            lambda: HEADS.patch_to_change(tree, entry, entry.values), "changing")
    need(patches == [], f"patches {patches}")


@expected_failure("a map is renamed to a label no head names")
def test_a_head_is_renamed_to_a_free_label() -> None:
    changed: dict[FieldName, SourceText] = named(label="Copse")
    found: list[str] = change_head(GROVE, changed, GROVE_HEAD, GLADE_HEAD)
    need_lines(found, "\tmap_head Copse, GROVE, $01", GLADE_HEAD)


@expected_failure("renaming a map onto the label of another head is refused")
def test_renaming_onto_a_taken_label_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(label="Glade")
    with load_heads(GROVE_HEAD, GLADE_HEAD) as tree:
        entry: MappedFields = read_head(HEADS, tree, GROVE)
        need_refused(lambda: HEADS.patch_to_change(tree, entry, changed))


@expected_failure("renaming onto a taken label given with spaces around it is refused")
def test_renaming_onto_a_taken_label_given_with_spaces_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(label=" Glade ")
    with load_heads(GROVE_HEAD, GLADE_HEAD) as tree:
        entry: MappedFields = read_head(HEADS, tree, GROVE)
        need_refused(lambda: HEADS.patch_to_change(tree, entry, changed))


@expected_failure("changing an entry whose line is gone is refused")
def test_a_change_of_a_head_that_is_gone_is_refused() -> None:
    changed: dict[FieldName, SourceText] = named(border="$07")
    with load_heads(GROVE_HEAD) as tree:
        entry: MappedFields = read_head(HEADS, tree, GROVE)
        gone: MappedFields = replace(entry, line=GONE_LINE)
        need_refused(lambda: HEADS.patch_to_change(tree, gone, changed))


# ------------------------------------------------------------- adding a head

@expected_failure("a new head goes after the last head's rows, before blank and comment lines")
def test_a_new_head_goes_after_the_rows_of_the_last_head() -> None:
    lines: tuple[str, ...] = (GROVE_HEAD, "\tlink north, AAA", "", GLADE_HEAD, "\tlink south, BBB",
                              "\tlink west, CCC")
    rest: tuple[str, ...] = ("", "; the end")
    found: list[str] = add_head(COPSE_VALUES, *lines, *rest)
    need_lines(found, *lines, COPSE_HEAD, *rest)


@expected_failure("a new head follows a last head that has nothing under it")
def test_a_new_head_follows_a_last_head_with_no_rows() -> None:
    lines: tuple[str, ...] = (GROVE_HEAD, "\tlink north, AAA", GLADE_HEAD)
    found: list[str] = add_head(COPSE_VALUES, *lines, "", "; the end")
    need_lines(found, *lines, COPSE_HEAD, "", "; the end")


@expected_failure("a new head stays before the global label that closes the last head's block")
def test_a_new_head_goes_before_a_label_that_follows_the_last_head() -> None:
    lines: tuple[str, ...] = (GROVE_HEAD, "\tlink north, AAA")
    rest: tuple[str, ...] = ("Other_Data:", "\tdb 1")
    found: list[str] = add_head(COPSE_VALUES, *lines, *rest)
    need_lines(found, *lines, COPSE_HEAD, *rest)


@expected_failure("a new head stays before the word that ends the last head's block")
def test_a_new_head_goes_before_an_ending_word() -> None:
    table: Table = replace(HEADS, ends=("ENDSECTION",))
    lines: tuple[str, ...] = (GROVE_HEAD, "\tlink north, AAA")
    found: list[str] = add_head(COPSE_VALUES, *lines, "\tENDSECTION", table=table)
    need_lines(found, *lines, COPSE_HEAD, "\tENDSECTION")


@expected_failure("a new head takes the indent of the last head")
def test_a_new_head_takes_the_indent_of_the_last_head() -> None:
    lines: tuple[str, ...] = (GROVE_HEAD, "    map_head Glade, GLADE, $02", "\tlink north, AAA")
    found: list[str] = add_head(COPSE_VALUES, *lines)
    need_lines(found, *lines, "    map_head Copse, COPSE, $03")


@expected_failure("a head inside a macro definition is not the last head")
def test_a_new_head_is_not_put_after_a_head_in_a_macro() -> None:
    macro: tuple[str, ...] = ("MACRO stray", "\tmap_head Stray, STRAY, $09", "ENDM")
    found: list[str] = add_head(COPSE_VALUES, GROVE_HEAD, "Other_Data:", *macro)
    need_lines(found, GROVE_HEAD, COPSE_HEAD, "Other_Data:", *macro)


@expected_failure("a head inside a macro definition does not take its label")
def test_a_label_named_only_in_a_macro_is_free() -> None:
    macro: tuple[str, ...] = ("MACRO stray", COPSE_HEAD, "ENDM")
    found: list[str] = add_head(COPSE_VALUES, *macro, GROVE_HEAD)
    need_lines(found, *macro, GROVE_HEAD, COPSE_HEAD)


@expected_failure("a line of the head's macro that its pattern cannot read is not a head")
def test_a_line_the_head_cannot_read_is_not_the_last_head() -> None:
    odd: str = "\tmap_head Odd, ODD"
    found: list[str] = add_head(COPSE_VALUES, GROVE_HEAD, odd)
    need_lines(found, GROVE_HEAD, COPSE_HEAD, odd)


@expected_failure("a label given with spaces around it names the map it is added for")
def test_a_new_head_is_added_for_a_label_given_with_spaces() -> None:
    values: dict[FieldName, SourceText] = {**COPSE_VALUES, **named(label=" Copse ")}
    found: list[str] = add_head(values, GROVE_HEAD)
    need_lines(found, GROVE_HEAD, COPSE_HEAD)


@expected_failure("adding a head with no label is refused")
def test_a_head_with_no_label_is_refused() -> None:
    values: dict[FieldName, SourceText] = named(const="COPSE", border="$03")
    need_addition_refused(values, GROVE_HEAD)


@expected_failure("adding a head whose label is not the map's is refused")
def test_a_head_for_another_label_than_the_map_is_refused() -> None:
    need_addition_refused(COPSE_VALUES, GROVE_HEAD, map=GLADE)


@expected_failure("adding a second head for a map is refused")
def test_a_second_head_for_a_map_is_refused() -> None:
    need_addition_refused(COPSE_VALUES, COPSE_HEAD, GROVE_HEAD)


@expected_failure("a taken label is refused when it is given with spaces around it")
def test_a_second_head_is_refused_for_a_label_given_with_spaces() -> None:
    values: dict[FieldName, SourceText] = {**COPSE_VALUES, **named(label=" Copse ")}
    need_addition_refused(values, COPSE_HEAD)


@expected_failure("adding a head to a file that has none is refused")
def test_a_head_is_not_added_to_a_file_with_no_head() -> None:
    need_addition_refused(COPSE_VALUES, "; no heads here", "")


@expected_failure("a list found after a label takes no new head")
def test_a_head_is_not_added_to_a_list_found_after_a_label() -> None:
    table: Table = replace(HEADS, after_label="{label}_Heads")
    need_addition_refused(COPSE_VALUES, "Copse_Heads:", GLADE_HEAD, table=table)


# ---------------------------------------------------------- removing a head

@expected_failure("removing a head deletes its line alone")
def test_removing_a_head_deletes_one_line() -> None:
    found: list[str] = remove_head(GLADE, GROVE_HEAD, GLADE_HEAD, COPSE_HEAD)
    need_lines(found, GROVE_HEAD, COPSE_HEAD)


@expected_failure("blank and comment lines under a head do not keep it from being removed")
def test_blank_and_comment_lines_below_do_not_refuse_a_removal() -> None:
    found: list[str] = remove_head(GROVE, GROVE_HEAD, "", "; about the glade", GLADE_HEAD)
    need_lines(found, "", "; about the glade", GLADE_HEAD)


@expected_failure("code after the word that ends a head's block does not keep it from being removed")
def test_code_after_an_ending_word_does_not_refuse_a_removal() -> None:
    table: Table = replace(HEADS, ends=("ENDSECTION",))
    found: list[str] = remove_head(GLADE, GROVE_HEAD, GLADE_HEAD, "\tENDSECTION", "\tdb 1",
                                   table=table)
    need_lines(found, GROVE_HEAD, "\tENDSECTION", "\tdb 1")


@expected_failure("a head with a row under it is not removed")
def test_a_head_with_a_row_below_is_not_removed() -> None:
    need_removal_refused_naming_a_line(GLADE, (2, 4), GROVE_HEAD, GLADE_HEAD, "",
                                       "\tlink north, AAA")


@expected_failure("a head with a definition under it is not removed")
def test_a_head_with_a_definition_below_is_not_removed() -> None:
    need_removal_refused_naming_a_line(GLADE, (2, 3), GROVE_HEAD, GLADE_HEAD, "\tDEF SIDE = 1",
                                       COPSE_HEAD)


@expected_failure("a head that carries a label is not removed")
def test_a_labelled_head_is_not_removed() -> None:
    need_removal_refused_naming_a_line(GLADE, (2,), GROVE_HEAD,
                                       "Glade_Head: map_head Glade, GLADE, $02")


@expected_failure("removing an entry whose line is gone is refused")
def test_a_removal_of_a_head_that_is_gone_is_refused() -> None:
    with load_heads(GROVE_HEAD) as tree:
        entry: MappedFields = read_head(HEADS, tree, GROVE)
        gone: MappedFields = replace(entry, line=GONE_LINE)
        need_refused(lambda: HEADS.patch_to_remove(tree, gone))


# -------------------------------------------- settings a list with no rows has

def need_declaration_refused(build: Callable[[], Table]) -> None:
    error: BaseException | None = raised_by(build)
    need(type(error) is ValueError, f"raised {error!r}, not ValueError")


@expected_failure("a list with no rows does not take a row order")
def test_a_list_with_no_rows_refuses_a_row_order() -> None:
    field_name: FieldName = FieldName("border")
    first: SourceText = SourceText("$00")
    order: RowOrder = RowOrder(field_name, (first,))
    need_declaration_refused(lambda: Table(file=HEADS_PATH, head=_HEAD, rows=(), order=order))


@expected_failure("a list with no rows does not take computed head arguments")
def test_a_list_with_no_rows_refuses_computed_head_arguments() -> None:
    flags: HeadValue = join_direction_flags(" | ", upper=True, empty="0")
    derived: dict[FieldName, HeadValue] = {FieldName("border"): flags}
    need_declaration_refused(
        lambda: Table(file=HEADS_PATH, head=_HEAD, rows=(), derived_head_args=derived))


@expected_failure("a list with no rows does not take kept lines")
def test_a_list_with_no_rows_refuses_allowed_lines() -> None:
    need_declaration_refused(
        lambda: Table(file=HEADS_PATH, head=_HEAD, rows=(), allow=("DEF",)))


@expected_failure("a list with no rows does not take unreadable rows")
def test_a_list_with_no_rows_refuses_unreadable_rows() -> None:
    need_declaration_refused(
        lambda: Table(file=HEADS_PATH, head=_HEAD, rows=(), unreadable_rows=("odd_event",)))


def test_a_list_with_no_rows_takes_ending_words() -> None:
    table: Table = Table(file=HEADS_PATH, head=_HEAD, rows=(), ends=("ENDSECTION",))
    need(table.ends == ("ENDSECTION",), f"ends {table.ends}")


# ----------------------------------------------------------- mappings at fault

def build_faulty_heads(faulty: type[Table]) -> Table:
    """`HEADS` as an instance of the subclass `faulty`."""
    return faulty(file=HEADS.file, head=HEADS.head, rows=HEADS.rows)


class RemovesNothing(Table):
    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        return []


class PatchesUnchangedValues(Table):
    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        comment: RawLine = RawLine("; touched")
        insertion: InsertLinesAfter = InsertLinesAfter(entry.line, (comment,))
        return [FilePatch(entry.path, insertion)]


class AddsAnotherValue(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        other: FieldValues = {**values, FieldName("border"): SourceText("$77")}
        return super().patch_to_add(files, map, other)


class AddsNothing(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        return []


class AddsOnlyAComment(Table):
    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        first: Line = files.read_file(HEADS_PATH).lines[0]
        comment: RawLine = RawLine("; no head")
        insertion: InsertLinesAfter = InsertLinesAfter(first.id, (comment,))
        return [FilePatch(HEADS_PATH, insertion)]


class BrokenMapping(RuntimeError):
    """An error that is not a refusal of the change."""


class BreaksOnRemove(Table):
    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        raise BrokenMapping("broken")


# ------------------------------------------------------- the round-trip check

TWO_HEADS: tuple[str, ...] = (GROVE_HEAD, "\tlink north, AAA", "", GLADE_HEAD, "")
TWO_MAPS: tuple[MapLabel, ...] = (GROVE, GLADE)


class Checked(NamedTuple):
    failures: list[str]
    lines: list[str]                          # the heads file as it is held afterwards
    is_version_kept: bool


def check_heads(mapping: EntityFieldMapping, maps: tuple[MapLabel, ...], *lines: str) -> Checked:
    with load_heads(*lines) as tree:
        held: AsmFile = tree.read_file(HEADS_PATH)
        failures: list[str] = need_done(
            lambda: checks.check_map_round_trip(mapping, tree, maps), "checking")
        is_kept: bool = tree.read_file(HEADS_PATH) is held
        held_lines: list[str] = read_text_lines(tree)
        return Checked(failures, held_lines, is_kept)


def need_failures(mapping: EntityFieldMapping, maps: tuple[MapLabel, ...], count: int,
                  *lines: str) -> None:
    """The check reports `count` failures and leaves the file as it was."""
    result: Checked = check_heads(mapping, maps, *lines)
    need(len(result.failures) == count and all(result.failures),
         f"{len(result.failures)} failures, {count} expected: {result.failures}")
    need_lines(result.lines, *lines)
    need(result.is_version_kept, "the version held before the check is not held after it")


def need_every_map_reported(faulty: type[Table]) -> None:
    mapping: Table = build_faulty_heads(faulty)
    need_failures(mapping, TWO_MAPS, len(TWO_MAPS), *TWO_HEADS)


@expected_failure("a sound mapping with one entry per map has no failure")
def test_the_check_finds_no_failure_in_a_sound_mapping() -> None:
    need_failures(HEADS, TWO_MAPS, 0, *TWO_HEADS)


@expected_failure("a removal that removes nothing is reported for every map, and undone")
def test_the_check_reports_a_removal_that_removes_nothing() -> None:
    need_every_map_reported(RemovesNothing)


@expected_failure("patches for unchanged values are reported")
def test_the_check_reports_a_patch_for_unchanged_values() -> None:
    need_every_map_reported(PatchesUnchangedValues)


@expected_failure("an added entry that reads back with other values is reported")
def test_the_check_reports_an_added_head_with_other_values() -> None:
    need_every_map_reported(AddsAnotherValue)


@expected_failure("an addition that adds nothing is reported for every map")
def test_the_check_reports_an_addition_that_adds_nothing() -> None:
    need_every_map_reported(AddsNothing)


@expected_failure("an addition that writes no entry is reported, and undone")
def test_the_check_undoes_an_addition_that_writes_no_head() -> None:
    need_every_map_reported(AddsOnlyAComment)


@expected_failure("the entry is added under the map's label with Copy after it")
def test_the_check_adds_under_the_label_of_a_copy() -> None:
    need_failures(HEADS, (GROVE,), 1, GROVE_HEAD, "\tmap_head GroveCopy, GROVE, $01")


@expected_failure("an error that is no refusal is raised and leaves the tree as it was")
def test_the_check_puts_the_tree_back_after_an_error_that_is_no_refusal() -> None:
    mapping: Table = build_faulty_heads(BreaksOnRemove)
    with load_heads(*TWO_HEADS) as tree:
        held: AsmFile = tree.read_file(HEADS_PATH)
        error: BaseException | None = raised_by(
            lambda: checks.check_map_round_trip(mapping, tree, TWO_MAPS))
        after: AsmFile = tree.read_file(HEADS_PATH)
    need(isinstance(error, BrokenMapping), f"raised {error!r}, not BrokenMapping")
    need(after is held, f"the file is left as {after.render_text()!r}")


# ------------------------------------------------------------- real trees

_CALL: re.Pattern[str] = re.compile(r"\s*(?:\.?\w+::?\s+)?(?P<word>\w+)\s*(?P<rest>.*)")
_GLOBAL_LABEL: re.Pattern[str] = re.compile(r"[A-Za-z_]\w*:")


class RawHead(NamedTuple):
    arguments: tuple[SourceText, ...]
    has_lines_below: bool


def require_tree_root(folder: str) -> Path:
    """The pinned tree `folder`; a missing one fails, naming the path looked for."""
    root: Path = paths.find_checkout(folder)
    if not (root / "Makefile").exists():
        raise FileNotFoundError(f"{folder}: no pinned checkout at {root}")
    return root


def list_raw_code_lines(source: Path) -> list[str]:
    """The lines of `source` that hold code, those of macro definitions left out."""
    lines: list[str] = []
    inside_definition: bool = False
    for raw in source.read_text("utf-8").split("\n"):
        code: str = raw.split(";", 1)[0].rstrip()
        words: list[str] = code.split()
        inside_definition = inside_definition or words[:1] == ["MACRO"]
        if words and not inside_definition:
            lines.append(code)
        inside_definition = inside_definition and words[:1] != ["ENDM"]
    return lines


def read_raw_heads(source: Path, head_word: str) -> dict[MapLabel, RawHead]:
    """The head of each map, and whether code stands under it before the next head or label."""
    heads: dict[MapLabel, RawHead] = {}
    open_head: MapLabel | None = None
    for code in list_raw_code_lines(source):
        found: re.Match[str] | None = _CALL.match(code)
        if found is not None and found.group("word") == head_word:
            arguments: tuple[SourceText, ...] = tuple(
                SourceText(argument.strip()) for argument in found.group("rest").split(","))
            open_head = MapLabel(arguments[0])
            heads[open_head] = RawHead(arguments, False)
        elif _GLOBAL_LABEL.match(code):
            open_head = None
        elif open_head is not None:
            heads[open_head] = heads[open_head]._replace(has_lines_below=True)
    return heads


class PinnedHeads(NamedTuple):
    folder: str
    table: Table
    head_word: str
    fields: tuple[FieldName, ...]             # the fields of the head's arguments, in order
    head_count: int
    with_lines_below: int


_CRYSTAL_FIELDS: tuple[FieldName, ...] = (FieldName("label"), FieldName("const"), FieldName("border"))

VANILLA: PinnedHeads = PinnedHeads("pokecrystal", VANILLA_HEADS, "map_attributes", _CRYSTAL_FIELDS,
                                   VANILLA_HEAD_COUNT, VANILLA_HEADS_WITH_LINES_BELOW)
POLISHED: PinnedHeads = PinnedHeads("polishedcrystal", POLISHED_HEADS, "map_attributes",
                                    _CRYSTAL_FIELDS, POLISHED_HEAD_COUNT,
                                    POLISHED_HEADS_WITH_LINES_BELOW)
PRISM: PinnedHeads = PinnedHeads("pokeprism", PRISM_HEADS, "map_header_2",
                                 (*_CRYSTAL_FIELDS, FieldName("dirs")), PRISM_HEAD_COUNT,
                                 PRISM_HEADS_WITH_LINES_BELOW)


class LoadedHeads(NamedTuple):
    tree: LoadedTree
    heads: dict[MapLabel, RawHead]            # as the raw lines of the tree hold them


def load_pinned_heads(pinned: PinnedHeads) -> LoadedHeads:
    root: Path = require_tree_root(pinned.folder)
    heads: dict[MapLabel, RawHead] = read_raw_heads(root / pinned.table.file, pinned.head_word)
    need(len(heads) == pinned.head_count,
         f"{pinned.folder}: the oracle finds {len(heads)} heads, {pinned.head_count} expected")
    tree: LoadedTree = LoadedTree(root)
    return LoadedHeads(tree, heads)


def need_every_head_read(pinned: PinnedHeads) -> None:
    loaded: LoadedHeads = load_pinned_heads(pinned)
    wrong: list[str] = []
    started: float = time.perf_counter()
    for map, head in loaded.heads.items():
        entry: MappedFields = read_head(pinned.table, loaded.tree, map)
        wanted: dict[FieldName, SourceText] = dict(zip(pinned.fields, head.arguments))
        if entry.problem or entry.values != wanted:
            wrong.append(f"{map}: {dict(entry.values)} {entry.problem}")
    print(f"  {pinned.folder}: {len(loaded.heads)} heads read in "
          f"{time.perf_counter() - started:.1f}s")
    need(not wrong, f"{pinned.folder}: {len(wrong)} heads read wrong, first {wrong[:SAMPLE_SIZE]}")


def need_removal_refused_for_heads_with_lines_below(pinned: PinnedHeads) -> None:
    loaded: LoadedHeads = load_pinned_heads(pinned)
    wanted: set[MapLabel] = {map for map, head in loaded.heads.items() if head.has_lines_below}
    refused: set[MapLabel] = set()
    for map in loaded.heads:
        entry: MappedFields = read_head(pinned.table, loaded.tree, map)
        try:
            patches: list[FilePatch] = pinned.table.patch_to_remove(loaded.tree, entry)
        except MappingRefused:
            refused.add(map)
            continue
        removal: RemoveLine = RemoveLine(entry.line)
        expected: FilePatch = FilePatch(entry.path, removal)
        need(patches == [expected], f"{map}: removed by {patches}")
    need(refused == wanted and len(refused) == pinned.with_lines_below,
         f"{pinned.folder}: {len(refused)} removals refused, {pinned.with_lines_below} expected; "
         f"differing: {sorted(refused ^ wanted)[:SAMPLE_SIZE]}")


class RecordingMapping(EntityFieldMapping):
    """`table`, counting the additions and removals it is asked for."""

    def __init__(self, table: Table) -> None:
        self.table: Table = table
        self.additions: int = 0
        self.removals: int = 0

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return self.table.list_mapped_fields()

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        return self.table.read_entries(files, map)

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        self.additions += 1
        return self.table.patch_to_add(files, map, values)

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        return self.table.patch_to_change(files, entry, changed)

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        self.removals += 1
        return self.table.patch_to_remove(files, entry)


def need_map_round_trip(pinned: PinnedHeads) -> None:
    loaded: LoadedHeads = load_pinned_heads(pinned)
    path: AsmPath = AsmPath(pinned.table.file)
    held: AsmFile = loaded.tree.read_file(path)
    mapping: RecordingMapping = RecordingMapping(pinned.table)
    started: float = time.perf_counter()
    failures: list[str] = need_done(
        lambda: checks.check_map_round_trip(mapping, loaded.tree, list(loaded.heads)), "checking")
    print(f"  {pinned.folder}: {mapping.removals} heads checked in "
          f"{time.perf_counter() - started:.1f}s")
    need(not failures, f"{pinned.folder}: {len(failures)} failures, first {failures[:SAMPLE_SIZE]}")
    need(mapping.additions == mapping.removals == pinned.head_count,
         f"{pinned.folder}: {mapping.additions} added, {mapping.removals} removed")
    need(loaded.tree.read_file(path) is held, f"{pinned.folder}: {path} is not put back")


@expected_failure("every head of pokecrystal is read with the arguments of its line")
def test_every_head_of_pokecrystal_is_read() -> None:
    need_every_head_read(VANILLA)


@expected_failure("every head of polishedcrystal is read with the arguments of its line")
def test_every_head_of_polishedcrystal_is_read() -> None:
    need_every_head_read(POLISHED)


@expected_failure("every head of Prism is read with the arguments of its line")
def test_every_head_of_prism_is_read() -> None:
    need_every_head_read(PRISM)


@expected_failure("removal is refused for exactly the pokecrystal heads with lines below")
def test_pokecrystal_heads_with_lines_below_are_not_removed() -> None:
    need_removal_refused_for_heads_with_lines_below(VANILLA)


@expected_failure("removal is refused for exactly the polishedcrystal heads with lines below")
def test_polishedcrystal_heads_with_lines_below_are_not_removed() -> None:
    need_removal_refused_for_heads_with_lines_below(POLISHED)


@expected_failure("removal is refused for exactly the Prism heads with lines below")
def test_prism_heads_with_lines_below_are_not_removed() -> None:
    need_removal_refused_for_heads_with_lines_below(PRISM)


@expected_failure("every head of pokecrystal survives the map round trip")
def test_every_head_of_pokecrystal_survives_the_map_round_trip() -> None:
    need_map_round_trip(VANILLA)


@expected_failure("every head of polishedcrystal survives the map round trip")
def test_every_head_of_polishedcrystal_survives_the_map_round_trip() -> None:
    need_map_round_trip(POLISHED)


@expected_failure("every head of Prism survives the map round trip")
def test_every_head_of_prism_survives_the_map_round_trip() -> None:
    need_map_round_trip(PRISM)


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
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
