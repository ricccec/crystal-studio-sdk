"""Applying patches that reach several files of one tree."""

from __future__ import annotations

from collections.abc import Sequence

from .mapping import FilePatch
from .parsed_tree import LoadedTree


def apply_file_patches(files: LoadedTree, patches: Sequence[FilePatch]) -> None:
    raise NotImplementedError
