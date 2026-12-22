#!/usr/bin/env python3
"""A parsed tree whose files are created, deleted and measured, and the round-trip check over
a mapping that does so.

Every case writes small files into a temporary directory. No tree method writes to disk: the
directory holds what it held when the case began.

A test of behaviour that is not built yet is a strict expected failure: it must fail on its
own assertion, and a marked test that passes fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_whole_file_patches.py              # markers honoured
    PYTHONDONTWRITEBYTECODE=1 python tests/test_whole_file_patches.py --runxfail   # markers ignored
"""

from __future__ import annotations

import sys
import tempfile
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar, cast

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
    PatchError,
    RemoveLine,
    ReplaceColumns,
)
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.contract.reads import Unreadable  # noqa: E402
from crystal_studio_sdk.mappings.checks import check_map_round_trip  # noqa: E402
from crystal_studio_sdk.mappings.file_patches import apply_file_patches  # noqa: E402
from crystal_studio_sdk.mappings.mapping import (  # noqa: E402
    MAP_FIELD,
    DeleteFile,
    EntityFieldMapping,
    FilePatch,
    MappedFields,
    MappingRefused,
    WriteFile,
)
from crystal_studio_sdk.mappings.parsed_tree import (  # noqa: E402
    DataPath,
    LoadedTree,
    ParsedTree,
    SavedFile,
    TreePath,
)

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

NOTES_PATH: AsmPath = AsmPath("data/notes.asm")
OTHER_PATH: AsmPath = AsmPath("data/other.asm")
NEW_ASM_PATH: AsmPath = AsmPath("data/new.asm")
GRID_PATH: DataPath = DataPath("maps/Grove.bin")
NEW_GRID_PATH: DataPath = DataPath("maps/Thicket.bin")
MISSING_PATH: DataPath = DataPath("maps/Nowhere.bin")
MISSING_ASM_PATH: AsmPath = AsmPath("data/nowhere.asm")

# The accented letter takes two bytes, so a count of characters is not a size.
NOTES: bytes = "Notes:\n\tdb 1 ; café\n\tdb 2\n".encode("utf-8")
OTHER: bytes = b"Other:\n\tdb 3\n"
# Not UTF-8, so these bytes cannot be read as asm.
GRID: bytes = b"\xff\x00\xfe\x01\x80"
NEW_GRID: bytes = b"\x00\x00\x00"
NEW_ASM: bytes = "New:\n\tdb 4 ; née\n".encode("utf-8")
ADDED_LINE: RawLine = RawLine("\tdb 9 ; né")

FILES: dict[TreePath, bytes] = {NOTES_PATH: NOTES, OTHER_PATH: OTHER, GRID_PATH: GRID}

DELETION: DeleteFile = DeleteFile()
NEW_GRID_WRITE: WriteFile = WriteFile(NEW_GRID)
NEW_ASM_WRITE: WriteFile = WriteFile(NEW_ASM)
#: A column past the end of every line of these files.
COLUMN_PAST_LINE_END: int = 999


# ------------------------------------------------------------------- helpers

@contextmanager
def make_folder(files: dict[TreePath, bytes] = FILES) -> Generator[Path]:
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        for path, content in files.items():
            target: Path = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        yield root


@contextmanager
def load_tree(files: dict[TreePath, bytes] = FILES) -> Generator[LoadedTree]:
    with make_folder(files) as root:
        yield LoadedTree(root)


def read_disk(root: Path) -> dict[str, bytes]:
    return {found.relative_to(root).as_posix(): found.read_bytes()
            for found in root.rglob("*") if found.is_file()}


def write(tree: LoadedTree, path: TreePath, content: bytes) -> None:
    need_done(lambda: tree.write_file(path, content), f"writing {path}")


def delete(tree: LoadedTree, path: TreePath) -> None:
    need_done(lambda: tree.delete_file(path), f"deleting {path}")


def save(tree: LoadedTree, path: TreePath) -> SavedFile:
    return need_done(lambda: tree.save_file(path), f"saving {path}")


def restore(tree: LoadedTree, saved: SavedFile) -> None:
    need_done(lambda: tree.restore_file(saved), f"restoring {saved.path}")


def apply(tree: LoadedTree, patches: Sequence[FilePatch]) -> None:
    need_done(lambda: apply_file_patches(tree, patches), "applying the patches")


def read_asm(tree: LoadedTree, path: AsmPath) -> AsmFile:
    return need_done(lambda: tree.read_file(path), f"reading {path}")


def list_ids(tree: LoadedTree, path: AsmPath) -> list[LineId]:
    asm_file: AsmFile = read_asm(tree, path)
    return [line.id for line in asm_file.lines]


def need_file(tree: LoadedTree, path: TreePath, expected: bytes) -> None:
    """The tree has the file, with this content and its size."""
    there: bool = need_done(lambda: tree.has_file(path), f"looking for {path}")
    need(there, f"{path} is not found")
    content: bytes | None = need_done(lambda: tree.read_content(path), f"taking {path}")
    need(content == expected, f"{path} holds {content!r}, expected {expected!r}")
    size: int = need_done(lambda: tree.measure_file(path), f"measuring {path}")
    need(size == len(expected), f"{path} measures {size}, expected {len(expected)}")


def need_no_file(tree: LoadedTree, path: TreePath) -> None:
    there: bool = need_done(lambda: tree.has_file(path), f"looking for {path}")
    need(not there, f"{path} is found")
    content: bytes | None = need_done(lambda: tree.read_content(path), f"taking {path}")
    need(content is None, f"{path} holds {content!r}, expected no file")
    error: BaseException | None = raised_by(lambda: tree.measure_file(path))
    need(isinstance(error, Unreadable), f"measuring {path} raised {error!r}, not Unreadable")
    need(path in str(error), f"the refusal to measure does not name {path}: {error}")


def need_unreadable(tree: LoadedTree, path: AsmPath) -> None:
    error: BaseException | None = raised_by(lambda: tree.read_file(path))
    need(isinstance(error, Unreadable), f"reading {path} raised {error!r}, not Unreadable")
    need(path in str(error), f"the refusal to read does not name {path}: {error}")


def build_insertion(tree: LoadedTree, path: AsmPath) -> FilePatch:
    """A line added below the first line of the file."""
    first: LineId = read_asm(tree, path).lines[0].id
    insertion: InsertLinesAfter = InsertLinesAfter(first, (ADDED_LINE,))
    return FilePatch(path, insertion)


def add_line(content: bytes) -> bytes:
    """`content` as `build_insertion` leaves it."""
    first, rest = content.split(b"\n", 1)
    return first + b"\n" + ADDED_LINE.encode("utf-8") + b"\n" + rest


# ---------------------------------------------------- what the tree holds

@expected_failure("a written file that was not there is found, read and measured")
def test_a_written_file_is_found_read_and_measured() -> None:
    with load_tree() as tree:
        write(tree, NEW_ASM_PATH, NEW_ASM)
        need_file(tree, NEW_ASM_PATH, NEW_ASM)
        text: str = read_asm(tree, NEW_ASM_PATH).render_text()
        need(text.encode("utf-8") == NEW_ASM, f"the written file reads as {text!r}")


@expected_failure("a written file answers in place of the one on disk")
def test_a_written_file_answers_in_place_of_the_disk() -> None:
    with load_tree() as tree:
        write(tree, GRID_PATH, NEW_GRID)
        need_file(tree, GRID_PATH, NEW_GRID)


@expected_failure("a file written with no bytes is there, and measures nothing")
def test_a_file_written_with_no_bytes_is_there() -> None:
    with load_tree() as tree:
        write(tree, GRID_PATH, b"")
        need_file(tree, GRID_PATH, b"")


@expected_failure("writing a file already read replaces what was parsed")
def test_writing_a_file_already_read_replaces_what_was_parsed() -> None:
    with load_tree() as tree:
        tree.read_file(NOTES_PATH)
        write(tree, NOTES_PATH, NEW_ASM)
        text: str = read_asm(tree, NOTES_PATH).render_text()
        need(text.encode("utf-8") == NEW_ASM, f"the written file reads as {text!r}")
        need_file(tree, NOTES_PATH, NEW_ASM)


@expected_failure("a deleted file is not found, read or measured")
def test_a_deleted_file_is_not_found_read_or_measured() -> None:
    with load_tree() as tree:
        delete(tree, OTHER_PATH)
        need_no_file(tree, OTHER_PATH)
        need_unreadable(tree, OTHER_PATH)


@expected_failure("deleting a file already read drops what was parsed")
def test_deleting_a_file_already_read_drops_what_was_parsed() -> None:
    with load_tree() as tree:
        tree.read_file(NOTES_PATH)
        delete(tree, NOTES_PATH)
        need_no_file(tree, NOTES_PATH)
        need_unreadable(tree, NOTES_PATH)


@expected_failure("deleting a written file leaves no file")
def test_deleting_a_written_file_leaves_no_file() -> None:
    with load_tree() as tree:
        write(tree, NEW_GRID_PATH, NEW_GRID)
        delete(tree, NEW_GRID_PATH)
        need_no_file(tree, NEW_GRID_PATH)


@expected_failure("a deleted file that is written again is there")
def test_a_deleted_file_that_is_written_again_is_there() -> None:
    with load_tree() as tree:
        delete(tree, NOTES_PATH)
        write(tree, NOTES_PATH, NEW_ASM)
        need_file(tree, NOTES_PATH, NEW_ASM)


@expected_failure("a parsed version put into the tree replaces a deletion")
def test_a_parsed_version_put_in_replaces_a_deletion() -> None:
    with load_tree() as tree:
        parsed: AsmFile = tree.read_file(NOTES_PATH)
        delete(tree, NOTES_PATH)
        tree.replace_file(parsed)
        need_file(tree, NOTES_PATH, NOTES)


@expected_failure("a file that was never there is not found, read or measured")
def test_a_missing_file_is_not_found_or_measured() -> None:
    with load_tree() as tree:
        need_no_file(tree, MISSING_PATH)
        need_no_file(tree, MISSING_ASM_PATH)
        need_unreadable(tree, MISSING_ASM_PATH)


@expected_failure("a file on disk is found and measured without being read as text")
def test_a_file_on_disk_is_measured_without_being_parsed() -> None:
    with load_tree() as tree:
        need_file(tree, GRID_PATH, GRID)


@expected_failure("a file already read answers from what was parsed, not from the disk")
def test_a_file_already_read_answers_from_what_was_parsed() -> None:
    with make_folder() as root:
        tree: LoadedTree = LoadedTree(root)
        tree.read_file(NOTES_PATH)
        (root / NOTES_PATH).unlink()
        need_file(tree, NOTES_PATH, NOTES)


@expected_failure("a patched file is measured by the bytes of its new text")
def test_a_patched_file_is_measured_by_the_bytes_of_its_new_text() -> None:
    with load_tree() as tree:
        insertion: FilePatch = build_insertion(tree, NOTES_PATH)
        apply(tree, [insertion])
        patched: bytes = add_line(NOTES)
        need_file(tree, NOTES_PATH, patched)


@expected_failure("a written file takes a text patch")
def test_a_written_file_takes_a_text_patch() -> None:
    with load_tree() as tree:
        write(tree, NEW_ASM_PATH, NEW_ASM)
        insertion: FilePatch = build_insertion(tree, NEW_ASM_PATH)
        apply(tree, [insertion])
        patched: bytes = add_line(NEW_ASM)
        need_file(tree, NEW_ASM_PATH, patched)


@expected_failure("a written file keeps its line ids from one read to the next")
def test_a_written_file_has_the_same_ids_on_a_second_read() -> None:
    with load_tree() as tree:
        write(tree, NEW_ASM_PATH, NEW_ASM)
        first: list[LineId] = list_ids(tree, NEW_ASM_PATH)
        second: list[LineId] = list_ids(tree, NEW_ASM_PATH)
        need(first == second, f"the ids were {first}, then {second}")


@expected_failure("written text takes ids that no line of the file has had")
def test_written_text_takes_ids_no_line_of_the_file_has_had() -> None:
    with load_tree() as tree:
        before: list[LineId] = list_ids(tree, NOTES_PATH)
        write(tree, NOTES_PATH, NOTES)
        after: list[LineId] = list_ids(tree, NOTES_PATH)
        reused: set[LineId] = set(before) & set(after)
        need(not reused, f"ids {before} came back as {after}")
        distinct: set[LineId] = set(after)
        need(len(distinct) == len(before), f"the {len(before)} lines have ids {after}")


@expected_failure("written bytes that are not UTF-8 cannot be read as asm")
def test_written_bytes_that_are_not_utf_8_cannot_be_read() -> None:
    with load_tree() as tree:
        write(tree, NEW_ASM_PATH, GRID)
        need_unreadable(tree, NEW_ASM_PATH)
        need_file(tree, NEW_ASM_PATH, GRID)


@expected_failure("writing, deleting, patching and restoring leave the disk as it was")
def test_nothing_is_written_to_disk() -> None:
    with make_folder() as root:
        before: dict[str, bytes] = read_disk(root)
        tree: LoadedTree = LoadedTree(root)
        saved: SavedFile = save(tree, OTHER_PATH)
        insertion: FilePatch = build_insertion(tree, NOTES_PATH)
        written: FilePatch = FilePatch(NEW_GRID_PATH, NEW_GRID_WRITE)
        deleted: FilePatch = FilePatch(GRID_PATH, DELETION)
        apply(tree, [insertion, written, deleted])
        write(tree, OTHER_PATH, NEW_ASM)
        read_asm(tree, OTHER_PATH)
        delete(tree, OTHER_PATH)
        restore(tree, saved)
        after: dict[str, bytes] = read_disk(root)
        need(after == before, f"the disk holds {after}, expected {before}")


# --------------------------------------------------------- whole-file patches

@expected_failure("a whole-file patch makes a missing file and replaces an existing one")
def test_a_write_patch_makes_and_replaces_files() -> None:
    with load_tree() as tree:
        made: FilePatch = FilePatch(NEW_GRID_PATH, NEW_GRID_WRITE)
        other_grid: WriteFile = WriteFile(b"\x07")
        replaced: FilePatch = FilePatch(GRID_PATH, other_grid)
        apply(tree, [made, replaced])
        need_file(tree, NEW_GRID_PATH, NEW_GRID)
        need_file(tree, GRID_PATH, b"\x07")


@expected_failure("a deletion patch removes a file on disk and a file written before")
def test_a_delete_patch_removes_a_file() -> None:
    with load_tree() as tree:
        write(tree, NEW_GRID_PATH, NEW_GRID)
        on_disk: FilePatch = FilePatch(GRID_PATH, DELETION)
        written: FilePatch = FilePatch(NEW_GRID_PATH, DELETION)
        apply(tree, [on_disk, written])
        need_no_file(tree, GRID_PATH)
        need_no_file(tree, NEW_GRID_PATH)


def need_patches_refused(refused: Sequence[FilePatch], tree: LoadedTree) -> None:
    """A list ending in `refused` raises `PatchError`, and the patches of other files before
    them are not applied."""
    ids: list[LineId] = list_ids(tree, OTHER_PATH)
    insertion: FilePatch = build_insertion(tree, OTHER_PATH)
    made: FilePatch = FilePatch(NEW_GRID_PATH, NEW_GRID_WRITE)
    deleted: FilePatch = FilePatch(GRID_PATH, DELETION)
    patches: list[FilePatch] = [insertion, made, deleted, *refused]
    error: BaseException | None = raised_by(lambda: apply_file_patches(tree, patches))
    need(isinstance(error, PatchError), f"raised {error!r}, not PatchError")
    need_file(tree, OTHER_PATH, OTHER)
    ids_after: list[LineId] = list_ids(tree, OTHER_PATH)
    need(ids_after == ids, "the other file's ids changed")
    need_no_file(tree, NEW_GRID_PATH)
    need_file(tree, GRID_PATH, GRID)


def need_refused_in_either_order(first: FilePatch, second: FilePatch,
                                 tree: LoadedTree) -> None:
    for refused in ((first, second), (second, first)):
        need_patches_refused(refused, tree)
    need_file(tree, NOTES_PATH, NOTES)


@expected_failure("a whole-file write beside a text patch of its file is refused")
def test_a_write_beside_a_text_patch_of_its_file_is_refused() -> None:
    with load_tree() as tree:
        insertion: FilePatch = build_insertion(tree, NOTES_PATH)
        written: FilePatch = FilePatch(NOTES_PATH, NEW_ASM_WRITE)
        need_refused_in_either_order(written, insertion, tree)


@expected_failure("a deletion beside a text patch of its file is refused")
def test_a_deletion_beside_a_text_patch_of_its_file_is_refused() -> None:
    with load_tree() as tree:
        insertion: FilePatch = build_insertion(tree, NOTES_PATH)
        deleted: FilePatch = FilePatch(NOTES_PATH, DELETION)
        need_refused_in_either_order(deleted, insertion, tree)


@expected_failure("a deletion beside a write of its file is refused")
def test_a_deletion_beside_a_write_of_its_file_is_refused() -> None:
    with load_tree() as tree:
        written: FilePatch = FilePatch(NOTES_PATH, NEW_ASM_WRITE)
        deleted: FilePatch = FilePatch(NOTES_PATH, DELETION)
        need_refused_in_either_order(deleted, written, tree)


@expected_failure("two writes of one file are refused")
def test_two_writes_of_one_file_are_refused() -> None:
    with load_tree() as tree:
        written: FilePatch = FilePatch(NOTES_PATH, NEW_ASM_WRITE)
        need_patches_refused([written, written], tree)
        need_file(tree, NOTES_PATH, NOTES)


@expected_failure("two deletions of one file are refused")
def test_two_deletions_of_one_file_are_refused() -> None:
    with load_tree() as tree:
        deleted: FilePatch = FilePatch(NOTES_PATH, DELETION)
        need_patches_refused([deleted, deleted], tree)
        need_file(tree, NOTES_PATH, NOTES)


@expected_failure("the deletion of a missing file is refused")
def test_a_deletion_of_a_missing_file_is_refused() -> None:
    with load_tree() as tree:
        deleted: FilePatch = FilePatch(MISSING_PATH, DELETION)
        need_patches_refused([deleted], tree)


@expected_failure("the deletion of a file already deleted is refused")
def test_a_deletion_of_a_deleted_file_is_refused() -> None:
    with load_tree() as tree:
        delete(tree, NOTES_PATH)
        deleted: FilePatch = FilePatch(NOTES_PATH, DELETION)
        need_patches_refused([deleted], tree)
        need_no_file(tree, NOTES_PATH)


@expected_failure("a text patch that does not fit leaves the whole-file patches unapplied")
def test_a_text_patch_that_does_not_fit_leaves_whole_files_unapplied() -> None:
    with load_tree() as tree:
        first: LineId = tree.read_file(NOTES_PATH).lines[0].id
        too_wide: ReplaceColumns = ReplaceColumns(first, 0, COLUMN_PAST_LINE_END, "x")
        unfit: FilePatch = FilePatch(NOTES_PATH, too_wide)
        need_patches_refused([unfit], tree)
        need_file(tree, NOTES_PATH, NOTES)


# ---------------------------------------------------------- saved versions

@expected_failure("a restored parsed file is the version saved, ids included")
def test_a_restored_parsed_file_is_the_version_saved() -> None:
    with load_tree() as tree:
        insertion: FilePatch = build_insertion(tree, NOTES_PATH)
        apply(tree, [insertion])
        ids: list[LineId] = list_ids(tree, NOTES_PATH)
        saved: SavedFile = save(tree, NOTES_PATH)
        write(tree, NOTES_PATH, NEW_ASM)
        restore(tree, saved)
        patched: bytes = add_line(NOTES)
        need_file(tree, NOTES_PATH, patched)
        restored: list[LineId] = list_ids(tree, NOTES_PATH)
        need(restored == ids, "the restored file has other ids")


@expected_failure("a restored written file holds the bytes saved")
def test_a_restored_written_file_holds_the_bytes_saved() -> None:
    with load_tree() as tree:
        write(tree, NEW_GRID_PATH, GRID)
        saved: SavedFile = save(tree, NEW_GRID_PATH)
        delete(tree, NEW_GRID_PATH)
        restore(tree, saved)
        need_file(tree, NEW_GRID_PATH, GRID)


@expected_failure("a written file that was read is restored with its ids")
def test_a_written_file_that_was_read_is_restored_with_its_ids() -> None:
    with load_tree() as tree:
        write(tree, NEW_ASM_PATH, NEW_ASM)
        ids: list[LineId] = list_ids(tree, NEW_ASM_PATH)
        saved: SavedFile = save(tree, NEW_ASM_PATH)
        write(tree, NEW_ASM_PATH, OTHER)
        restore(tree, saved)
        need_file(tree, NEW_ASM_PATH, NEW_ASM)
        restored: list[LineId] = list_ids(tree, NEW_ASM_PATH)
        need(restored == ids, "the restored file has other ids")


@expected_failure("a restored deletion leaves no file")
def test_a_restored_deletion_leaves_no_file() -> None:
    with load_tree() as tree:
        delete(tree, NOTES_PATH)
        saved: SavedFile = save(tree, NOTES_PATH)
        write(tree, NOTES_PATH, NEW_ASM)
        restore(tree, saved)
        need_no_file(tree, NOTES_PATH)


@expected_failure("restoring a file that was not held lets the disk answer again")
def test_restoring_a_file_that_was_not_held_lets_the_disk_answer() -> None:
    with make_folder() as root:
        tree: LoadedTree = LoadedTree(root)
        saved: SavedFile = save(tree, NOTES_PATH)
        write(tree, NOTES_PATH, NEW_ASM)
        read_asm(tree, NOTES_PATH)
        restore(tree, saved)
        (root / NOTES_PATH).write_bytes(OTHER)
        need_file(tree, NOTES_PATH, OTHER)


@expected_failure("restoring a path that had no file leaves none")
def test_restoring_a_path_that_had_no_file_leaves_none() -> None:
    with load_tree() as tree:
        saved: SavedFile = save(tree, NEW_GRID_PATH)
        write(tree, NEW_GRID_PATH, NEW_GRID)
        restore(tree, saved)
        need_no_file(tree, NEW_GRID_PATH)


# ------------------------------------------------- the round-trip check

THINGS_PATH: AsmPath = AsmPath("data/things.asm")
SHARED_PATH: DataPath = DataPath("maps/shared.bin")
GROVE: MapLabel = MapLabel("Grove")
GLADE: MapLabel = MapLabel("Glade")
MAPS: tuple[MapLabel, ...] = (GROVE, GLADE)
THINGS: bytes = b"Things:\n\tthing Grove\n\tthing Glade\n"
SHARED: bytes = b"\x05\x06"
MAP_FILE_CONTENT: bytes = b"\x00\x00"
THING_FILES: dict[TreePath, bytes] = {
    THINGS_PATH: THINGS,
    DataPath("maps/Grove.bin"): MAP_FILE_CONTENT,
    DataPath("maps/Glade.bin"): MAP_FILE_CONTENT,
    SHARED_PATH: SHARED,
}


def name_map_file(map: MapLabel) -> DataPath:
    return DataPath(f"maps/{map}.bin")


def format_thing_line(map: MapLabel) -> RawLine:
    return RawLine(f"\tthing {map}")


@dataclass(frozen=True)
class ThingFiles(EntityFieldMapping):
    """A `thing` line per map, and a file per map that is made and deleted with the line.
    `list_file_removals` says what a removal does to files."""

    list_file_removals: Callable[[MapLabel], list[FilePatch]]

    def list_mapped_fields(self) -> frozenset[FieldName]:
        return frozenset({MAP_FIELD})

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]:
        asm_file: AsmFile = files.read_file(THINGS_PATH)
        values: FieldValues = {MAP_FIELD: SourceText(map)}
        thing_line: RawLine = format_thing_line(map)
        return [MappedFields(map, THINGS_PATH, line.id, values, {}, None)
                for line in asm_file.lines if line.code == thing_line]

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        asm_file: AsmFile = files.read_file(THINGS_PATH)
        heading: LineId = asm_file.lines[0].id
        thing_line: RawLine = format_thing_line(map)
        insertion: InsertLinesAfter = InsertLinesAfter(heading, (thing_line,))
        made: WriteFile = WriteFile(MAP_FILE_CONTENT)
        map_file: DataPath = name_map_file(map)
        return [FilePatch(THINGS_PATH, insertion), FilePatch(map_file, made)]

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        return []

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]:
        removal: RemoveLine = RemoveLine(entry.line)
        return [FilePatch(THINGS_PATH, removal), *self.list_file_removals(entry.map)]


def delete_own_file(map: MapLabel) -> list[FilePatch]:
    map_file: DataPath = name_map_file(map)
    return [FilePatch(map_file, DELETION)]


def keep_own_file(map: MapLabel) -> list[FilePatch]:
    return []


def delete_shared_file_too(map: MapLabel) -> list[FilePatch]:
    own: list[FilePatch] = delete_own_file(map)
    return [*own, FilePatch(SHARED_PATH, DELETION)]


def rewrite_shared_file_too(map: MapLabel) -> list[FilePatch]:
    own: list[FilePatch] = delete_own_file(map)
    other_content: WriteFile = WriteFile(b"\x09\x09")
    return [*own, FilePatch(SHARED_PATH, other_content)]


def refuse_removal(map: MapLabel) -> list[FilePatch]:
    raise MappingRefused(f"{map} is not removed")


def check_things(tree: LoadedTree,
                 list_file_removals: Callable[[MapLabel], list[FilePatch]]) -> list[str]:
    mapping: ThingFiles = ThingFiles(list_file_removals)
    return need_done(lambda: check_map_round_trip(mapping, tree, MAPS),
                     "checking the round trip")


def need_tree_as_before(tree: LoadedTree, ids: list[LineId]) -> None:
    for path, content in THING_FILES.items():
        need_file(tree, path, content)
    ids_after: list[LineId] = list_ids(tree, THINGS_PATH)
    need(ids_after == ids, f"{THINGS_PATH} has other ids")
    for map in MAPS:
        copy: MapLabel = MapLabel(map + "Copy")
        made: DataPath = name_map_file(copy)
        need_no_file(tree, made)


def need_failure_of_each_map(failures: list[str], words: Sequence[str]) -> None:
    """One failure per map, each holding `words` and the words made of its map."""
    need(len(failures) == len(MAPS), f"expected a failure per map, got {failures}")
    for map, failure in zip(MAPS, failures):
        for word in (f"(map {map})", *words):
            need(word in failure, f"the failure does not say {word!r}: {failure}")


@expected_failure("a mapping that makes a file and deletes it again round-trips")
def test_a_mapping_that_makes_and_deletes_a_file_round_trips() -> None:
    with load_tree(THING_FILES) as tree:
        ids: list[LineId] = list_ids(tree, THINGS_PATH)
        failures: list[str] = check_things(tree, delete_own_file)
        need(failures == [], f"failures: {failures}")
        need_tree_as_before(tree, ids)


@expected_failure("a removal that leaves the made file behind is a failure")
def test_a_removal_that_leaves_the_file_is_reported() -> None:
    with load_tree(THING_FILES) as tree:
        ids: list[LineId] = list_ids(tree, THINGS_PATH)
        failures: list[str] = check_things(tree, keep_own_file)
        need_failure_of_each_map(failures, ["leaves changed", "Copy.bin"])
        need_tree_as_before(tree, ids)


@expected_failure("a removal that deletes a file that was there is a failure")
def test_a_removal_that_deletes_another_file_is_reported() -> None:
    with load_tree(THING_FILES) as tree:
        ids: list[LineId] = list_ids(tree, THINGS_PATH)
        failures: list[str] = check_things(tree, delete_shared_file_too)
        need_failure_of_each_map(failures, ["leaves changed", SHARED_PATH])
        need_tree_as_before(tree, ids)


@expected_failure("a removal that rewrites a file that was there is a failure")
def test_a_removal_that_rewrites_another_file_is_reported() -> None:
    with load_tree(THING_FILES) as tree:
        ids: list[LineId] = list_ids(tree, THINGS_PATH)
        failures: list[str] = check_things(tree, rewrite_shared_file_too)
        need_failure_of_each_map(failures, ["leaves changed", SHARED_PATH])
        need_tree_as_before(tree, ids)


@expected_failure("a refused removal leaves no made file behind")
def test_a_refused_removal_leaves_the_tree_as_it_was() -> None:
    with load_tree(THING_FILES) as tree:
        ids: list[LineId] = list_ids(tree, THINGS_PATH)
        failures: list[str] = check_things(tree, refuse_removal)
        need_failure_of_each_map(failures, ["is not removed"])
        need_tree_as_before(tree, ids)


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
