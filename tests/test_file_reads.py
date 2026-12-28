#!/usr/bin/env python3
"""The check that an adapter reads a tree's source files through the copy it is handed.

The check builds an adapter over a tree, asks it every question of its reader, and answers
one sentence for each source file that was opened other than by the copy. Every test makes
its own small tree in a temporary folder and a made-up adapter that reads it.

Each test marked `expected_failure` must fail on its own assertion (a name that is not built
yet is asserted, not imported), and a test that passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_file_reads.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_file_reads.py --runxfail
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crystal_studio_sdk.contract import (  # noqa: E402
    Blocks, DataPath, Entity, EntityKind, EntitySchema, Hack, MapConst, MapLabel,
    ParsedTree, Reads, TextRef, Unreadable)
from pret_toolkit.asmedit.linemodel.file_text import AsmPath  # noqa: E402
from pret_toolkit.shared import caches, world  # noqa: E402

CHECK_MODULE = "crystal_studio_sdk.file_reads"
CHECK_NAME = "check_reads_through_files"

SCRIPT: AsmPath = AsmPath("maps/Town.asm")
CONSTANTS: AsmPath = AsmPath("constants/maps.asm")
BLOCKS_FILE: DataPath = DataPath("maps/Town.blk")
ROOF_FILE: DataPath = DataPath("gfx/roofs.pal")
SCRIPT_TEXT = "Town_MapScripts:\n\tdb 1\n"
MAPS: dict[MapLabel, MapConst] = {MapLabel("Town"): MapConst("TOWN"),
                                  MapLabel("Route"): MapConst("ROUTE")}
LISTED_KINDS: tuple[EntityKind, ...] = (EntityKind.NPC, EntityKind.SIGN)


@dataclass(frozen=True)
class Asked:
    """One question put to the reader. `map` and `kind` are empty where it takes none."""

    question: str
    map: str = ""
    kind: str = ""


AtBuild = Callable[[Path, ParsedTree], None]
AtQuestion = Callable[[Path, ParsedTree, Asked], None]
BuildHack = Callable[[Path, ParsedTree], Hack]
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


def need_one_sentence_for_each(sentences: list[str], paths: list[str]) -> None:
    for path in paths:
        naming: list[str] = [sentence for sentence in sentences if path in sentence]
        need(len(naming) == 1, f"{len(naming)} sentences name {path}, not 1: {sentences}")
    need(len(sentences) == len(paths),
         f"{len(sentences)} sentences for {len(paths)} files read past the copy: {sentences}")


def check_reads(root: Path, build_hack: BuildHack) -> list[str]:
    """What the check answers, the check asserted to exist."""
    need(importlib.util.find_spec(CHECK_MODULE) is not None, f"{CHECK_MODULE} is not built yet")
    loaded: ModuleType = importlib.import_module(CHECK_MODULE)
    need(hasattr(loaded, CHECK_NAME), f"{CHECK_MODULE}.{CHECK_NAME} is not built yet")
    check: Any = getattr(loaded, CHECK_NAME)
    return check(root, build_hack)


# --------------------------------------------------------------------------- the made-up adapter

def do_nothing_at_build(root: Path, files: ParsedTree) -> None:
    pass


def do_nothing_at_question(root: Path, files: ParsedTree, asked: Asked) -> None:
    pass


class MadeUpReads(Reads):
    """Two maps and two kinds. It runs `at_question` for every question it is asked."""

    def __init__(self, root: Path, files: ParsedTree, at_question: AtQuestion) -> None:
        self._root: Path = root
        self._files: ParsedTree = files
        self._at_question: AtQuestion = at_question

    def _answer(self, asked: Asked) -> None:
        self._at_question(self._root, self._files, asked)

    def list_maps(self) -> dict[MapLabel, MapConst]:
        self._answer(Asked("list_maps"))
        return dict(MAPS)

    def list_schemas(self) -> tuple[EntitySchema, ...]:
        self._answer(Asked("list_schemas"))
        return tuple(EntitySchema(kind, (), has_position=True) for kind in LISTED_KINDS)

    def list_entities(self, map: MapLabel, kind: EntityKind) -> list[Entity]:
        self._answer(Asked("list_entities", map, kind))
        return []

    def read_blocks(self, map: MapLabel) -> Blocks:
        self._answer(Asked("read_blocks", map))
        return Blocks(b"\x00", 1, 1, ())

    def texts(self, label: str) -> list[TextRef]:
        self._answer(Asked("texts", label))
        return []


def make_builder(at_question: AtQuestion = do_nothing_at_question,
                 at_build: AtBuild = do_nothing_at_build) -> BuildHack:
    def build_hack(root: Path, files: ParsedTree) -> Hack:
        at_build(root, files)
        reads: MadeUpReads = MadeUpReads(root, files, at_question)
        return Hack("made-up", reads)
    return build_hack


def make_builder_reading_past(*names: str) -> BuildHack:
    """An adapter that opens these files of the tree itself when asked for blocks."""
    def read_past(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question == "read_blocks":
            for name in names:
                (root / name).read_bytes()
    return make_builder(read_past)


def write_on_disk(root: Path, name: str, content: str = SCRIPT_TEXT) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(content, encoding="utf-8")


@contextmanager
def small_tree(*names: str) -> Generator[Path]:
    """A folder holding the two scripts, a block file, a palette and `names`."""
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder) / "tree"
        for name in (SCRIPT, CONSTANTS, BLOCKS_FILE, ROOF_FILE, *names):
            write_on_disk(root, name)
        yield root


# --------------------------------------------------------------------------- through the copy

@expected_failure("a file read through the copy, by any of its reads, is not reported")
def test_an_adapter_that_reads_through_the_copy_passes() -> None:
    contents: list[object] = []

    def read_at_build(root: Path, files: ParsedTree) -> None:
        contents.append(files.read_file(CONSTANTS).render_text())

    def read_at_question(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question == "read_blocks":
            files.has_file(SCRIPT)
            contents.append(files.read_file(SCRIPT).render_text())
            contents.append(files.read_content(BLOCKS_FILE))
            contents.append(files.measure_file(ROOF_FILE))

    with small_tree() as root:
        builder: BuildHack = make_builder(read_at_question, read_at_build)
        sentences: list[str] = check_reads(root, builder)
        need_equal(sentences, [], "what the check reports")
        encoded: bytes = SCRIPT_TEXT.encode("utf-8")
        need_equal(contents[:4], [SCRIPT_TEXT, SCRIPT_TEXT, encoded, len(encoded)],
                   "what the adapter read through the copy")


# --------------------------------------------------------------------------- past the copy

@expected_failure("a source file the adapter opens itself is reported by its path")
def test_a_source_file_read_past_the_copy_is_reported_with_its_path() -> None:
    def read_past(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question == "read_blocks":
            (root / SCRIPT).read_text(encoding="utf-8")

    with small_tree() as root:
        builder: BuildHack = make_builder(read_past)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT])


@expected_failure("every suffix of a hand-written source file is watched")
def test_a_source_file_of_every_suffix_is_reported() -> None:
    names: list[str] = [f"data/file{suffix}" for suffix in world.SOURCE]
    with small_tree(*names) as root:
        builder: BuildHack = make_builder_reading_past(*names)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, names)


@expected_failure("a source file is reported however it is opened")
def test_a_source_file_opened_any_way_is_reported() -> None:
    names: list[str] = ["ways/path.asm", "ways/text.asm", "ways/bytes.asm",
                        "ways/descriptor.asm"]

    def open_each_way(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question != "read_blocks":
            return
        (root / names[0]).read_bytes()
        with open(str(root / names[1]), encoding="utf-8") as text_handle:
            text_handle.read()
        with open(os.fsencode(root / names[2]), "rb") as bytes_handle:
            bytes_handle.read()
        descriptor: int = os.open(root / names[3], os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as descriptor_handle:
            descriptor_handle.read()

    with small_tree(*names) as root:
        builder: BuildHack = make_builder(open_each_way)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, names)


@expected_failure("a file is reported once, however often it is opened")
def test_each_file_read_past_the_copy_gets_one_sentence() -> None:
    def read_at_every_question(root: Path, files: ParsedTree, asked: Asked) -> None:
        (root / SCRIPT).read_bytes()
        (root / SCRIPT).read_bytes()
        (root / BLOCKS_FILE).read_bytes()

    with small_tree() as root:
        builder: BuildHack = make_builder(read_at_every_question)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT, BLOCKS_FILE])


@expected_failure("a file the adapter opens while it is being built is reported")
def test_a_read_at_build_time_is_reported() -> None:
    def read_past(root: Path, files: ParsedTree) -> None:
        (root / CONSTANTS).read_text(encoding="utf-8")

    with small_tree() as root:
        builder: BuildHack = make_builder(at_build=read_past)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [CONSTANTS])


@expected_failure("every question of the reader is asked, for every map and listed kind")
def test_a_read_in_any_question_for_any_map_is_reported() -> None:
    questions: list[Asked] = [Asked("list_maps"), Asked("list_schemas")]
    for map_label in MAPS:
        questions += [Asked("list_entities", map_label, kind) for kind in LISTED_KINDS]
        questions += [Asked("read_blocks", map_label), Asked("texts", map_label)]
    name_by_question: dict[Asked, str] = {
        asked: f"asked/{asked.question}-{asked.map}-{asked.kind}.asm" for asked in questions}

    def read_own_file(root: Path, files: ParsedTree, asked: Asked) -> None:
        name: str | None = name_by_question.get(asked)
        if name is not None:
            (root / name).read_bytes()

    names: list[str] = list(name_by_question.values())
    with small_tree(*names) as root:
        builder: BuildHack = make_builder(read_own_file)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, names)


@expected_failure("a question answered Unreadable does not end the check")
def test_an_unreadable_answer_leaves_the_other_questions_asked() -> None:
    def refuse_town_read_past_for_route(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.map == "Town":
            raise Unreadable(f"{asked.question}: the made-up adapter cannot read Town")
        if asked.map == "Route":
            (root / "asked" / f"{asked.question}.asm").read_bytes()

    names: list[str] = [f"asked/{question}.asm"
                        for question in ("list_entities", "read_blocks", "texts")]
    with small_tree(*names) as root:
        builder: BuildHack = make_builder(refuse_town_read_past_for_route)
        try:
            sentences: list[str] = check_reads(root, builder)
        except Unreadable as refusal:
            raise AssertionError(f"the check let an unreadable answer out: {refusal}")
        need_one_sentence_for_each(sentences, names)


@expected_failure("reading a file through the copy does not excuse opening it as well")
def test_a_file_read_through_the_copy_and_past_it_is_reported() -> None:
    def read_both_ways(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question != "read_blocks":
            return
        files.read_file(SCRIPT)
        (root / SCRIPT).read_bytes()
        (root / BLOCKS_FILE).read_bytes()
        files.read_content(BLOCKS_FILE)

    with small_tree() as root:
        builder: BuildHack = make_builder(read_both_ways)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT, BLOCKS_FILE])


@expected_failure("a read the copy refuses does not stop later opens being seen")
def test_a_failed_read_through_the_copy_leaves_the_check_watching() -> None:
    broken: AsmPath = AsmPath("maps/Broken.asm")
    refusals: list[Unreadable] = []

    def fail_then_read_past(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question != "read_blocks":
            return
        try:
            files.read_file(broken)
        except Unreadable as refusal:
            refusals.append(refusal)
        (root / SCRIPT).read_bytes()

    with small_tree() as root:
        (root / broken).write_bytes(b"\xff\xfe not text")
        builder: BuildHack = make_builder(fail_then_read_past)
        sentences: list[str] = check_reads(root, builder)
        need(bool(refusals), "the copy did not refuse a file that is not text")
        need_one_sentence_for_each(sentences, [SCRIPT])


@expected_failure("a read cached before the check does not hide the adapter's read")
def test_a_read_cached_before_the_check_is_still_reported() -> None:
    @lru_cache(maxsize=None)
    def read_cached(path: Path) -> str:
        return path.read_text(encoding="utf-8")

    # Only the caches of modules of the installed family of packages are found.
    need("crystal_studio_sdk" in caches.find_family_packages(),
         "crystal_studio_sdk is not installed, so no cache of its modules is found")
    module_name: str = "crystal_studio_sdk._reader_with_a_cache"
    reader: ModuleType = ModuleType(module_name)
    setattr(reader, "read_cached", read_cached)

    def read_through_cache(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question == "read_blocks":
            read_cached(root / SCRIPT)

    with small_tree() as root:
        sys.modules[module_name] = reader
        try:
            read_cached(root / SCRIPT)
            builder: BuildHack = make_builder(read_through_cache)
            sentences: list[str] = check_reads(root, builder)
        finally:
            del sys.modules[module_name]
        need_one_sentence_for_each(sentences, [SCRIPT])


@expected_failure("a file of the tree is reported when the root was given through a link")
def test_a_source_file_opened_by_its_resolved_path_is_reported() -> None:
    def read_resolved(root: Path, files: ParsedTree, asked: Asked) -> None:
        if asked.question == "read_blocks":
            (root.resolve() / SCRIPT).read_bytes()

    with small_tree() as root:
        link: Path = root.parent / "link"
        link.symlink_to(root, target_is_directory=True)
        builder: BuildHack = make_builder(read_resolved)
        sentences: list[str] = check_reads(link, builder)
        need_one_sentence_for_each(sentences, [SCRIPT])


# --------------------------------------------------------------------------- what is not source

@expected_failure("a built ROM, a save and a symbol file may be read from the tree")
def test_a_file_that_is_not_source_may_be_read_from_the_tree() -> None:
    built: list[str] = ["game.sym", "game.gbc", "game.sav"]
    with small_tree(*built) as root:
        builder: BuildHack = make_builder_reading_past(*built, SCRIPT)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT])


@expected_failure("a folder that is never source is not watched")
def test_a_file_in_a_folder_that_holds_no_source_may_be_read() -> None:
    skipped: list[str] = [f"{folder}/made{world.SOURCE[0]}" for folder in sorted(world.SKIP)]
    skipped.append("maps/build/made.asm")
    with small_tree(*skipped) as root:
        builder: BuildHack = make_builder_reading_past(*skipped, SCRIPT)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT])


@expected_failure("only the folders under the root decide what is not source")
def test_a_tree_inside_a_folder_named_build_is_still_watched() -> None:
    with tempfile.TemporaryDirectory() as folder:
        root: Path = Path(folder) / "build" / "tree"
        write_on_disk(root, SCRIPT)
        builder: BuildHack = make_builder_reading_past(SCRIPT)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT])


@expected_failure("a source file outside the tree is not one of the tree's")
def test_a_source_file_outside_the_tree_may_be_read() -> None:
    with small_tree() as root:
        write_on_disk(root.parent, "tree-beside/outside.asm")

        def read_outside_and_inside(tree: Path, files: ParsedTree, asked: Asked) -> None:
            if asked.question == "read_blocks":
                (tree.parent / "tree-beside" / "outside.asm").read_bytes()
                (tree / SCRIPT).read_bytes()

        builder: BuildHack = make_builder(read_outside_and_inside)
        sentences: list[str] = check_reads(root, builder)
        need_one_sentence_for_each(sentences, [SCRIPT])


# --------------------------------------------------------------------------- one check, one answer

@expected_failure("each check answers for the opens made while it ran, and no others")
def test_each_check_reports_its_own_reads_only() -> None:
    with small_tree() as root:
        first_builder: BuildHack = make_builder_reading_past(SCRIPT)
        first: list[str] = check_reads(root, first_builder)
        (root / CONSTANTS).read_bytes()
        second_builder: BuildHack = make_builder_reading_past(BLOCKS_FILE)
        second: list[str] = check_reads(root, second_builder)
        (root / ROOF_FILE).read_bytes()
        third_builder: BuildHack = make_builder()
        third: list[str] = check_reads(root, third_builder)
        need_one_sentence_for_each(first, [SCRIPT])
        need_one_sentence_for_each(second, [BLOCKS_FILE])
        need_equal(third, [], "what the check of an adapter that opens nothing reports")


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
