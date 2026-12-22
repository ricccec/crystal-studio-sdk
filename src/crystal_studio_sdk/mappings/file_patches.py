"""Applying patches that reach several files of one tree.

Every file is patched before any version is replaced, so a patch that does not fit leaves
the tree as it was.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from pret_toolkit.asmedit.linemodel.apply import apply_patches
from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.patches import TextPatch

from .mapping import FilePatch
from .parsed_tree import LoadedTree


def apply_file_patches(files: LoadedTree, patches: Sequence[FilePatch]) -> None:
    patches_by_path: dict[AsmPath, list[TextPatch]] = defaultdict(list)
    for file_patch in patches:
        patches_by_path[file_patch.path].append(file_patch.patch)
    patched: list[AsmFile] = []
    for path, of_file in patches_by_path.items():
        held: AsmFile = files.read_file(path)
        result: AsmFile = apply_patches(held, of_file)
        patched.append(result)
    for asm_file in patched:
        files.replace_file(asm_file)
