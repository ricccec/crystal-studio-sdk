"""The parsed files of one asm tree, one held version of each."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath


class ParsedTree(Protocol):
    def read_file(self, path: AsmPath) -> AsmFile: ...


class LoadedTree(ParsedTree):
    """One version of each file it has read."""

    def __init__(self, root: Path) -> None:
        self._root: Path = root

    def read_file(self, path: AsmPath) -> AsmFile:
        raise NotImplementedError

    def replace_file(self, file: AsmFile) -> None:
        raise NotImplementedError
