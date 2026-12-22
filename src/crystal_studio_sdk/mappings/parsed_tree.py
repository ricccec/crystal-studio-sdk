"""The parsed files of one asm tree, one held version of each."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.parse import parse_asm_file

from ..contract.reads import Unreadable


class ParsedTree(Protocol):
    def read_file(self, path: AsmPath) -> AsmFile: ...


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

    def _parse_file(self, path: AsmPath) -> AsmFile:
        try:
            return parse_asm_file(self._root, path)
        except (OSError, UnicodeDecodeError) as unread:
            raise Unreadable(f"{path}: cannot be read: {unread}") from unread
