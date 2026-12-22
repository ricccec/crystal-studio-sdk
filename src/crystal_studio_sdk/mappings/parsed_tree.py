"""The parsed files of one asm tree, one held version of each."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import NewType, Protocol, TypeAlias

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.parse import parse_asm_file

from ..contract.reads import Unreadable

#: A file of the tree that is not read as asm.
DataPath = NewType("DataPath", str)
TreePath: TypeAlias = AsmPath | DataPath


@dataclass(frozen=True)
class SavedFile:
    """What a `LoadedTree` held for one file."""

    path: TreePath
    held: AsmFile | bytes | None
    was_held: bool


class ParsedTree(Protocol):
    def read_file(self, path: AsmPath) -> AsmFile: ...

    def measure_file(self, path: TreePath) -> int: ...

    def has_file(self, path: TreePath) -> bool: ...


class LoadedTree(ParsedTree):
    """One version of each file it has read."""

    def __init__(self, root: Path) -> None:
        self._root: Path = root
        self._files: dict[AsmPath, AsmFile] = {}

    def read_file(self, path: AsmPath) -> AsmFile:
        held: AsmFile | None = self._files.get(path)
        if held is None:
            held = self._parse_file(path)
            self._files[path] = held
        return held

    def replace_file(self, file: AsmFile) -> None:
        self._files[file.path] = file

    def measure_file(self, path: TreePath) -> int:
        raise NotImplementedError

    def has_file(self, path: TreePath) -> bool:
        raise NotImplementedError

    def read_content(self, path: TreePath) -> bytes | None:
        raise NotImplementedError

    def write_file(self, path: TreePath, content: bytes) -> None:
        raise NotImplementedError

    def delete_file(self, path: TreePath) -> None:
        raise NotImplementedError

    def save_file(self, path: TreePath) -> SavedFile:
        raise NotImplementedError

    def restore_file(self, saved: SavedFile) -> None:
        raise NotImplementedError

    def _parse_file(self, path: AsmPath) -> AsmFile:
        try:
            return parse_asm_file(self._root, path)
        except (OSError, UnicodeDecodeError) as unread:
            raise Unreadable(f"{path}: cannot be read: {unread}") from unread
