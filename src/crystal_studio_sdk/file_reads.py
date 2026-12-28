"""The check that an adapter reads a tree's source files through the copy it is handed.

An adapter is built over a tree and its reader asked every question, and each source file
opened other than by the copy is reported. Only opens are seen: not a `stat`, a directory
listing, a subprocess, or data cached outside the installed family of packages.

Importing this module installs an audit hook, which cannot be removed and records nothing
outside a check.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.shared import caches, world

from .contract.files import LoadedTree, ParsedTree, TreePath
from .contract.hack import Hack
from .contract.names import MapLabel
from .contract.reads import Reads, Unreadable
from .contract.schema import EntitySchema

#: Where the hook puts the paths opened; None when they are not recorded.
_open_record: list[str] | None = None


def check_reads_through_files(root: Path,
                              build_hack: Callable[[Path, ParsedTree], Hack]) -> list[str]:
    """One sentence for each source file of the tree opened other than through `files`."""
    caches.clear()
    copy: LoadedTree = LoadedTree(root)
    files: ParsedTree = _UnrecordedTree(copy)
    opened: list[str] = []
    with _record_opens_into(opened):
        hack: Hack = build_hack(root, files)
        _ask_every_question(hack.reads)
    names: list[str] = _find_source_names(root, opened)
    return [f"{name}: opened other than through `files`" for name in names]


class _UnrecordedTree(ParsedTree):
    """The reads of a copy, with what the copy itself opens left unrecorded."""

    def __init__(self, tree: ParsedTree) -> None:
        self._tree: ParsedTree = tree

    def read_file(self, path: AsmPath) -> AsmFile:
        with _record_opens_into(None):
            return self._tree.read_file(path)

    def measure_file(self, path: TreePath) -> int:
        with _record_opens_into(None):
            return self._tree.measure_file(path)

    def has_file(self, path: TreePath) -> bool:
        with _record_opens_into(None):
            return self._tree.has_file(path)

    def read_content(self, path: TreePath) -> bytes | None:
        with _record_opens_into(None):
            return self._tree.read_content(path)


@contextmanager
def _record_opens_into(record: list[str] | None) -> Generator[None]:
    global _open_record
    previous: list[str] | None = _open_record
    _open_record = record
    try:
        yield
    finally:
        _open_record = previous


def _record_open(event: str, args: tuple[Any, ...]) -> None:
    if event != "open" or _open_record is None:
        return
    opened: str | bytes | os.PathLike[str] | os.PathLike[bytes] | int = args[0]
    if not isinstance(opened, int):
        path: str = os.fsdecode(opened)
        _open_record.append(os.path.realpath(path))


sys.addaudithook(_record_open)


def _ask_every_question(reads: Reads) -> None:
    labels: list[MapLabel] = list(reads.list_maps())
    schemas: tuple[EntitySchema, ...] = reads.list_schemas()
    for label in labels:
        _ask_about_map(reads, label, schemas)


def _ask_about_map(reads: Reads, label: MapLabel, schemas: tuple[EntitySchema, ...]) -> None:
    for schema in schemas:
        with suppress(Unreadable):
            reads.list_entities(label, schema.kind)
    with suppress(Unreadable):
        reads.read_blocks(label)
    with suppress(Unreadable):
        reads.texts(label)


def _find_source_names(root: Path, opened: list[str]) -> list[str]:
    """The source files of the tree among `opened`, once each, relative to `root`."""
    real_root: Path = Path(os.path.realpath(root))
    paths: set[Path] = {Path(path) for path in opened}
    inside: list[Path] = [path.relative_to(real_root) for path in paths
                          if path.is_relative_to(real_root)]
    return sorted(path.as_posix() for path in inside if _is_source(path))


def _is_source(path: Path) -> bool:
    """Whether a path relative to the root is one of the tree's source files."""
    return path.name.endswith(world.SOURCE) and world.SKIP.isdisjoint(path.parts[:-1])
