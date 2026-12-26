#!/usr/bin/env python3
"""The copy of a tree's files, and the read-only view of it.

The copy holds one version of each file it has read, and says whether the disk has since
moved away from a version it holds. The view gives the copy's current versions and has no
way to change them. Every test makes its own small tree in a temporary folder.

Each test marked `expected_failure` must fail on its own assertion (a name that is not built
yet is asserted, not imported), and a test that passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_loaded_tree.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_loaded_tree.py --runxfail
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import crystal_studio_sdk  # noqa: E402
import crystal_studio_sdk.contract  # noqa: E402
from pret_toolkit.asmedit.linemodel.asm_file import LineScope  # noqa: E402
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.asmedit.linemodel.line import LineId  # noqa: E402

SDK: ModuleType = crystal_studio_sdk
CONTRACT: ModuleType = crystal_studio_sdk.contract
FILES_MODULE = "crystal_studio_sdk.contract.files"

SCRIPT: AsmPath = AsmPath("maps/Town.asm")
FIRST_TEXT = b"Town_MapScripts:\n\tdb 1\n"
#: The same length as `FIRST_TEXT`, so that only the bytes tell them apart.
EDITED_TEXT = b"Town_MapScripts:\n\tdb 2\n"
BLOCKS_NAME = "maps/Town.blk"
FIRST_BLOCKS = bytes([0, 255, 1, 128])
EDITED_BLOCKS = bytes([0, 255, 2, 128])
LONGER_BLOCKS = bytes([9, 9, 9, 9, 9, 9])

READ_METHODS: tuple[str, ...] = ("has_file", "measure_file", "read_content", "read_file")
CHANGE_METHODS: tuple[str, ...] = (
    "delete_file", "replace_file", "restore_file", "save_file", "write_file")

TestFn = Callable[[], None]

_EXPECTED_FAILURES: dict[str, str] = {}


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_equal(actual: object, expected: object, what: str) -> None:
    need(actual == expected, f"{what} is {actual!r}, not {expected!r}")


def fetch_files_name(name: str) -> Any:
    """`name` of the contract's module of files, asserted to exist."""
    need(importlib.util.find_spec(FILES_MODULE) is not None, f"{FILES_MODULE} is not built yet")
    loaded: ModuleType = importlib.import_module(FILES_MODULE)
    need(hasattr(loaded, name), f"{FILES_MODULE}.{name} is not built yet")
    return getattr(loaded, name)


def build_copy(root: Path) -> Any:
    loaded_tree: Any = fetch_files_name("LoadedTree")
    return loaded_tree(root)


def build_view(copy: Any) -> Any:
    read_only_tree: Any = fetch_files_name("ReadOnlyTree")
    return read_only_tree(copy)


def build_data_path(text: str) -> Any:
    data_path: Any = fetch_files_name("DataPath")
    return data_path(text)


def write_on_disk(root: Path, name: str, content: bytes) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(content)


@contextmanager
def small_tree() -> Generator[Path]:
    """A folder holding one script and one block file."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder)
        write_on_disk(root, SCRIPT, FIRST_TEXT)
        write_on_disk(root, BLOCKS_NAME, FIRST_BLOCKS)
        yield root


def read_text(tree: Any, path: AsmPath) -> bytes:
    text: str = tree.read_file(path).render_text()
    return text.encode("utf-8")


def read_line_ids(tree: Any, path: AsmPath) -> list[LineId]:
    return [line.id for line in tree.read_file(path).get_lines(LineScope.OUTSIDE_MACROS)]


# --------------------------------------------------------------------------- where the types are

@expected_failure("the copy, its view and the types they speak in are exported by the contract"
                  " and at the top of the SDK")
def test_the_copy_types_are_exported_at_the_contract_and_the_sdk_top() -> None:
    for name in ("ParsedTree", "LoadedTree", "ReadOnlyTree", "TreePath", "DataPath",
                 "SavedFile"):
        defined: object = fetch_files_name(name)
        for package in (CONTRACT, SDK):
            need(getattr(package, name, None) is defined,
                 f"{package.__name__}.{name} is not the one of {FILES_MODULE}")
            need(name in package.__all__, f"{name} is not in {package.__name__}.__all__")


@expected_failure("the copy and its view both declare the read protocol they implement")
def test_the_copy_and_the_view_declare_the_read_protocol() -> None:
    protocol: Any = fetch_files_name("ParsedTree")
    for name in ("LoadedTree", "ReadOnlyTree"):
        declared: Any = fetch_files_name(name)
        need(protocol in declared.__mro__, f"{name} does not declare ParsedTree")


# --------------------------------------------------------------------------- one version a file

@expected_failure("bytes read once are held: a change on disk does not change what the copy"
                  " answers")
def test_a_second_read_of_the_bytes_gives_the_version_first_read() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        blocks: Any = build_data_path(BLOCKS_NAME)
        first: bytes | None = copy.read_content(blocks)
        need_equal(first, FIRST_BLOCKS, "the first read")
        write_on_disk(root, BLOCKS_NAME, EDITED_BLOCKS)
        second: bytes | None = copy.read_content(blocks)
        need_equal(second, FIRST_BLOCKS, "the second read, after the file changed on disk")


@expected_failure("the lines of a file whose bytes were read come from the bytes held")
def test_reading_the_lines_after_the_bytes_gives_the_version_first_read() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        copy.read_content(SCRIPT)
        write_on_disk(root, SCRIPT, EDITED_TEXT)
        lines: bytes = read_text(copy, SCRIPT)
        need_equal(lines, FIRST_TEXT, "the text parsed after the file changed on disk")


@expected_failure("measuring a file holds the version measured")
def test_measuring_a_file_holds_its_version() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        blocks: Any = build_data_path(BLOCKS_NAME)
        need_equal(copy.measure_file(blocks), len(FIRST_BLOCKS), "the first size")
        write_on_disk(root, BLOCKS_NAME, LONGER_BLOCKS)
        need_equal(copy.measure_file(blocks), len(FIRST_BLOCKS),
                   "the size after the file grew on disk")
        need_equal(copy.read_content(blocks), FIRST_BLOCKS, "the bytes after measuring")


@expected_failure("a file that is missing is not held: it is read once it appears")
def test_a_file_missing_when_asked_for_is_read_once_it_appears() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        late: Any = build_data_path("maps/Late.blk")
        need_equal(copy.read_content(late), None, "the bytes of a file not there yet")
        write_on_disk(root, late, FIRST_BLOCKS)
        need(copy.has_file(late), "a file that appeared on disk is still reported missing")
        need_equal(copy.read_content(late), FIRST_BLOCKS, "the bytes once the file appeared")


# --------------------------------------------------------------------------- the disk moving on

@expected_failure("a held file edited on disk is reported as changed, its size the same or not")
def test_a_held_file_edited_on_disk_is_reported_changed() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        blocks: Any = build_data_path(BLOCKS_NAME)
        copy.read_content(blocks)
        copy.read_file(SCRIPT)
        write_on_disk(root, BLOCKS_NAME, EDITED_BLOCKS)
        write_on_disk(root, SCRIPT, EDITED_TEXT)
        need_equal(copy.has_changed_on_disk(blocks), True, "the edited bytes reported changed")
        need_equal(copy.has_changed_on_disk(SCRIPT), True, "the edited script reported changed")


@expected_failure("a held file deleted on disk is reported as changed")
def test_a_held_file_deleted_on_disk_is_reported_changed() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        copy.read_file(SCRIPT)
        (root / SCRIPT).unlink()
        need_equal(copy.has_changed_on_disk(SCRIPT), True, "the deleted file reported changed")


@expected_failure("a file the copy holds as deleted, made again on disk, is reported as changed")
def test_a_file_recreated_on_disk_after_the_copy_deleted_it_is_reported_changed() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        (root / SCRIPT).unlink()
        copy.delete_file(SCRIPT)
        write_on_disk(root, SCRIPT, FIRST_TEXT)
        need_equal(copy.has_changed_on_disk(SCRIPT), True, "the recreated file reported changed")


@expected_failure("a held file is not reported as changed while the disk agrees with it, however"
                  " the copy came to hold it")
def test_a_held_file_the_disk_still_agrees_with_is_not_reported_changed() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        blocks: Any = build_data_path(BLOCKS_NAME)
        gone: Any = build_data_path("maps/Gone.blk")
        copy.read_file(SCRIPT)
        copy.read_content(blocks)
        copy.delete_file(gone)
        need_equal(copy.has_changed_on_disk(SCRIPT), False, "a parsed file reported changed")
        need_equal(copy.has_changed_on_disk(blocks), False, "read bytes reported changed")
        need_equal(copy.has_changed_on_disk(gone), False,
                   "a file deleted in both reported changed")
        write_on_disk(root, BLOCKS_NAME, EDITED_BLOCKS)
        copy.write_file(blocks, EDITED_BLOCKS)
        need_equal(copy.has_changed_on_disk(blocks), False,
                   "bytes written to disk and copy alike reported changed")


@expected_failure("a file the copy does not hold is never reported as changed, and asking does"
                  " not make the copy hold it")
def test_a_file_the_copy_does_not_hold_is_not_reported_changed() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        blocks: Any = build_data_path(BLOCKS_NAME)
        absent: Any = build_data_path("maps/Absent.blk")
        need_equal(copy.has_changed_on_disk(blocks), False, "an unread file reported changed")
        need_equal(copy.has_changed_on_disk(absent), False, "a missing file reported changed")
        write_on_disk(root, BLOCKS_NAME, EDITED_BLOCKS)
        write_on_disk(root, absent, FIRST_BLOCKS)
        need_equal(copy.has_changed_on_disk(blocks), False,
                   "a file only ever asked about, then edited, reported changed")
        need_equal(copy.has_changed_on_disk(absent), False,
                   "a file only ever asked about, then made, reported changed")


# --------------------------------------------------------------------------- the view

@expected_failure("the view has the four read methods and no method that changes the copy")
def test_the_view_has_the_four_read_methods_and_no_method_that_changes_the_copy() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        view: Any = build_view(copy)
        offered: list[str] = [name for name in CHANGE_METHODS if hasattr(view, name)]
        need_equal(offered, [], "the methods of the view that change the copy")
        public: list[str] = sorted(name for name in dir(view) if not name.startswith("_"))
        need_equal(public, list(READ_METHODS), "the public names of the view")


@expected_failure("what is written to the copy is what the view reads")
def test_a_write_to_the_copy_is_read_through_the_view() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        view: Any = build_view(copy)
        blocks: Any = build_data_path(BLOCKS_NAME)
        made: Any = build_data_path("maps/Made.blk")
        view.read_file(SCRIPT)
        view.read_content(blocks)
        copy.write_file(SCRIPT, EDITED_TEXT)
        copy.write_file(blocks, LONGER_BLOCKS)
        copy.write_file(made, FIRST_BLOCKS)
        script: bytes = read_text(view, SCRIPT)
        need_equal(script, EDITED_TEXT, "the script the view reads")
        need_equal(view.read_content(blocks), LONGER_BLOCKS, "the bytes the view reads")
        need_equal(view.measure_file(blocks), len(LONGER_BLOCKS), "the size the view reads")
        need(view.has_file(made), "the view does not see a file the copy made")


@expected_failure("what is deleted in the copy is gone from the view")
def test_a_deletion_in_the_copy_is_seen_through_the_view() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        view: Any = build_view(copy)
        blocks: Any = build_data_path(BLOCKS_NAME)
        copy.delete_file(blocks)
        need(not view.has_file(blocks), "the view still has a file the copy deleted")
        need_equal(view.read_content(blocks), None, "the bytes of a deleted file in the view")


@expected_failure("what the view reads first is the version the copy holds, line ids included")
def test_a_file_read_through_the_view_is_the_version_the_copy_holds() -> None:
    with small_tree() as root:
        copy: Any = build_copy(root)
        view: Any = build_view(copy)
        seen: list[LineId] = read_line_ids(view, SCRIPT)
        write_on_disk(root, SCRIPT, EDITED_TEXT)
        held_ids: list[LineId] = read_line_ids(copy, SCRIPT)
        need_equal(held_ids, seen, "the line ids in the copy")
        held_text: bytes = read_text(copy, SCRIPT)
        need_equal(held_text, FIRST_TEXT, "the text in the copy")
        need_equal(copy.has_changed_on_disk(SCRIPT), True,
                   "a file read through the view, then edited, reported changed")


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
            print(f"  [{'XFAIL' if marked else 'FAIL'}] {name}: {exc}")
            unexpected += 0 if marked else 1
        except Exception as exc:  # an error that is not an assertion is never expected
            print(f"  [FAIL] {name}: {type(exc).__name__}: {exc}")
            unexpected += 1
        else:
            if marked:
                print(f"  [FAIL] {name}: passes while marked: {reason}")
                unexpected += 1
            else:
                print(f"  [OK  ] {name}")
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    sys.exit(exit_code)
