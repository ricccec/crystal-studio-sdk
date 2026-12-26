"""Applying patches that reach several files of one tree.

Every refusal and every text patch is computed before any file changes, so a list that is
refused or does not fit leaves the tree as it was. A patch that writes or deletes a whole
file is the only patch of that file.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.apply import apply_patches
from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.patches import PatchError, TextPatch

from ..contract.files import LoadedTree, ParsedTree, TreePath
from .mapping import DeleteFile, FilePatch, WriteFile

_WholeFilePatch: TypeAlias = WriteFile | DeleteFile
_WholeFilePatches: TypeAlias = dict[TreePath, _WholeFilePatch]
_TextPatches: TypeAlias = dict[AsmPath, list[TextPatch]]


def apply_file_patches(files: LoadedTree, patches: Sequence[FilePatch]) -> None:
    _refuse_unfit_whole_file_patches(files, patches)
    whole_patches: _WholeFilePatches = _collect_whole_file_patches(patches)
    text_patches: _TextPatches = _collect_text_patches(patches)
    patched: list[AsmFile] = _patch_texts(files, text_patches)
    for asm_file in patched:
        files.replace_file(asm_file)
    for path, patch in whole_patches.items():
        if isinstance(patch, WriteFile):
            files.write_file(path, patch.content)
        else:
            files.delete_file(path)


def _refuse_unfit_whole_file_patches(files: ParsedTree, patches: Sequence[FilePatch]) -> None:
    """Raise `PatchError` for a patch of a whole file that shares its file with another
    patch, or that deletes a file that is not there."""
    patches_per_path: Counter[TreePath] = Counter(file_patch.path for file_patch in patches)
    for file_patch in patches:
        path: TreePath = file_patch.path
        patch: TextPatch | _WholeFilePatch = file_patch.patch
        if isinstance(patch, (WriteFile, DeleteFile)) and patches_per_path[path] > 1:
            raise PatchError(f"{path}: a patch of the whole file must be its only patch")
        if isinstance(patch, DeleteFile) and not files.has_file(path):
            raise PatchError(f"{path}: there is no file to delete")


def _collect_whole_file_patches(patches: Sequence[FilePatch]) -> _WholeFilePatches:
    return {file_patch.path: file_patch.patch for file_patch in patches
            if isinstance(file_patch.patch, (WriteFile, DeleteFile))}


def _collect_text_patches(patches: Sequence[FilePatch]) -> _TextPatches:
    text_patches: _TextPatches = defaultdict(list)
    for file_patch in patches:
        patch: TextPatch | _WholeFilePatch = file_patch.patch
        if not isinstance(patch, (WriteFile, DeleteFile)):
            path: AsmPath = AsmPath(file_patch.path)
            text_patches[path].append(patch)
    return text_patches


def _patch_texts(files: ParsedTree, text_patches: _TextPatches) -> list[AsmFile]:
    """The new version of each patched file; the tree keeps the old ones."""
    patched: list[AsmFile] = []
    for path, of_file in text_patches.items():
        held: AsmFile = files.read_file(path)
        result: AsmFile = apply_patches(held, of_file)
        patched.append(result)
    return patched
