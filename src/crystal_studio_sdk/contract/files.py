"""The files of one asm tree, one held version of each: parsed, bytes, or deleted.

A file is held from the first time it is read, written or deleted. The disk answers for a file
that is not held, and is never written to.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NewType, Protocol, TypeAlias

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import LINE_BREAK, AsmPath, RawLine
from pret_toolkit.asmedit.linemodel.line import LineId
from pret_toolkit.asmedit.linemodel.parse import build_file, mint_line_ids, parse_asm_file

from .reads import Unreadable

#: A file of the tree that is not read as asm.
DataPath = NewType("DataPath", str)
TreePath: TypeAlias = AsmPath | DataPath
#: A parsed file, the bytes read or written, or None when it is deleted.
_HeldVersion: TypeAlias = AsmFile | bytes | None


@dataclass(frozen=True)
class SavedFile:
    """What a `LoadedTree` held for one file."""

    path: TreePath
    held: _HeldVersion
    was_held: bool


class ParsedTree(Protocol):
    def read_file(self, path: AsmPath) -> AsmFile: ...

    def measure_file(self, path: TreePath) -> int: ...

    def has_file(self, path: TreePath) -> bool: ...

    def read_content(self, path: TreePath) -> bytes | None:
        """The bytes of the file, or None when there is none."""
        ...


class LoadedTree(ParsedTree):
    """One version of each file it has read, written or deleted."""

    def __init__(self, root: Path) -> None:
        self._root: Path = root
        self._versions: dict[TreePath, _HeldVersion] = {}

    def read_file(self, path: AsmPath) -> AsmFile:
        if path not in self._versions:
            self._versions[path] = self._parse_file(path)
        version: _HeldVersion = self._versions[path]
        if version is None:
            raise Unreadable(f"{path}: cannot be read: the file is deleted")
        if isinstance(version, bytes):
            version = _parse_content(path, version)
            self._versions[path] = version
        return version

    def replace_file(self, file: AsmFile) -> None:
        self._versions[file.path] = file

    def measure_file(self, path: TreePath) -> int:
        content: bytes | None = self.read_content(path)
        if content is None:
            raise Unreadable(f"{path}: cannot be measured: there is no such file")
        return len(content)

    def has_file(self, path: TreePath) -> bool:
        if path in self._versions:
            return self._versions[path] is not None
        return (self._root / path).is_file()

    def read_content(self, path: TreePath) -> bytes | None:
        """The bytes of the file, or None when there is none."""
        if path not in self._versions:
            found: bytes | None = self._read_disk(path)
            if found is not None:
                self._versions[path] = found
            return found
        version: _HeldVersion = self._versions[path]
        if isinstance(version, AsmFile):
            return version.render_text().encode("utf-8")
        return version

    def has_changed_on_disk(self, path: TreePath) -> bool:
        """Whether the disk disagrees with the version held. False when none is held."""
        if path not in self._versions:
            return False
        held: bytes | None = self.read_content(path)
        on_disk: bytes | None = self._read_disk(path)
        return on_disk != held

    def write_file(self, path: TreePath, content: bytes) -> None:
        self._versions[path] = content

    def delete_file(self, path: TreePath) -> None:
        self._versions[path] = None

    def save_file(self, path: TreePath) -> SavedFile:
        return SavedFile(path, self._versions.get(path), path in self._versions)

    def restore_file(self, saved: SavedFile) -> None:
        if saved.was_held:
            self._versions[saved.path] = saved.held
        else:
            self._versions.pop(saved.path, None)

    def _parse_file(self, path: AsmPath) -> AsmFile:
        try:
            return parse_asm_file(self._root, path)
        except (OSError, UnicodeDecodeError) as unread:
            raise Unreadable(f"{path}: cannot be read: {unread}") from unread

    def _read_disk(self, path: TreePath) -> bytes | None:
        if not (self._root / path).is_file():
            return None
        try:
            return (self._root / path).read_bytes()
        except OSError as unread:
            raise Unreadable(f"{path}: cannot be read: {unread}") from unread


class ReadOnlyTree(ParsedTree):
    """The reads of another tree, at its current versions, and no way to change it."""

    def __init__(self, tree: ParsedTree) -> None:
        self._tree: ParsedTree = tree

    def read_file(self, path: AsmPath) -> AsmFile:
        return self._tree.read_file(path)

    def measure_file(self, path: TreePath) -> int:
        return self._tree.measure_file(path)

    def has_file(self, path: TreePath) -> bool:
        return self._tree.has_file(path)

    def read_content(self, path: TreePath) -> bytes | None:
        return self._tree.read_content(path)


def _parse_content(path: AsmPath, content: bytes) -> AsmFile:
    """The lines of `content`, under ids that no line of `path` has had."""
    try:
        text: str = content.decode("utf-8")
    except UnicodeDecodeError as unread:
        raise Unreadable(f"{path}: cannot be read: {unread}") from unread
    raw_lines: list[RawLine] = [RawLine(part) for part in text.split(LINE_BREAK)]
    ids: tuple[LineId, ...] = mint_line_ids(path, len(raw_lines))
    return build_file(path, raw_lines, ids)
