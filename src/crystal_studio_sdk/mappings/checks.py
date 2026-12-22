"""Checks that what a mapping reads can be written again without loss."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldValues, SourceText

from ..contract.names import MapLabel
from ..contract.reads import Unreadable
from .file_patches import apply_file_patches
from .mapping import MAP_FIELD, EntityFieldMapping, FilePatch, MappedFields
from .parsed_tree import LoadedTree


#: Put after a map's label to name the map an entry is added again for.
_COPY_SUFFIX: str = "Copy"

#: What goes wrong when an entry is added and then removed, keeping in the last argument the
#: version of each file patched.
_LossFinder: TypeAlias = Callable[
    [EntityFieldMapping, LoadedTree, MappedFields, dict[AsmPath, AsmFile]], str | None]


def check_round_trip(mapping: EntityFieldMapping, files: LoadedTree,
                     maps: Iterable[MapLabel]) -> list[str]:
    """One sentence per failure of an entry of `maps` to survive being read, added and
    removed again; empty when all do."""
    return _list_failures(mapping, files, maps, _find_loss_in_add_and_remove)


def check_map_round_trip(mapping: EntityFieldMapping, files: LoadedTree,
                         maps: Iterable[MapLabel]) -> list[str]:
    """As `check_round_trip`, for a mapping with one entry per map: the entry is added again
    under a new map's label."""
    return _list_failures(mapping, files, maps, _find_loss_in_copy_and_remove)


def _list_failures(mapping: EntityFieldMapping, files: LoadedTree, maps: Iterable[MapLabel],
                   find_loss: _LossFinder) -> list[str]:
    failures: list[str] = []
    for map in maps:
        for entry in mapping.read_entries(files, map):
            if not entry.problem:
                of_entry: list[str] = _list_entry_failures(mapping, files, entry, find_loss)
                failures.extend(of_entry)
    return failures


def _list_entry_failures(mapping: EntityFieldMapping, files: LoadedTree, entry: MappedFields,
                         find_loss: _LossFinder) -> list[str]:
    """The failures of one entry. The files hold the versions they held before on return."""
    line: Line = files.read_file(entry.path).find_line(entry.line)
    place: str = f"{entry.path}:{line.number} (map {entry.map})"
    versions_before: dict[AsmPath, AsmFile] = {}
    found: list[str | None] = []
    try:
        rewrite: str | None = _find_rewrite_of_unchanged_values(mapping, files, entry)
        found.append(rewrite)
        loss: str | None = find_loss(mapping, files, entry, versions_before)
        found.append(loss)
    except ValueError as refusal:
        found.append(str(refusal))
    finally:
        for version in versions_before.values():
            files.replace_file(version)
    return [f"{place}: {failure}" for failure in found if failure is not None]


def _find_rewrite_of_unchanged_values(mapping: EntityFieldMapping, files: LoadedTree,
                                      entry: MappedFields) -> str | None:
    patches: list[FilePatch] = mapping.patch_to_change(files, entry, entry.values)
    if not patches:
        return None
    return f"changing nothing gives {len(patches)} patches"


def _find_loss_in_add_and_remove(mapping: EntityFieldMapping, files: LoadedTree,
                                 entry: MappedFields,
                                 versions_before: dict[AsmPath, AsmFile]) -> str | None:
    """What goes wrong when a row of the entry's values is added and then removed. The version
    of each file patched is put in `versions_before`."""
    lines_before: set[LineId] = {row.line for row in mapping.read_entries(files, entry.map)}
    additions: list[FilePatch] = mapping.patch_to_add(files, entry.map, entry.values)
    _apply_keeping_versions(files, additions, versions_before)
    added: list[MappedFields] = [row for row in mapping.read_entries(files, entry.map)
                                 if row.line not in lines_before]
    if len(added) != 1:
        return f"adding its values gives {len(added)} new rows, not one"
    if added[0].values != entry.values:
        return f"the row added with its values reads as {dict(added[0].values)}"
    return _find_change_left_by_removal(mapping, files, added[0], versions_before)


def _find_loss_in_copy_and_remove(mapping: EntityFieldMapping, files: LoadedTree,
                                  entry: MappedFields,
                                  versions_before: dict[AsmPath, AsmFile]) -> str | None:
    """What goes wrong when an entry of the entry's values is added for a copy of its map and
    then removed. The version of each file patched is put in `versions_before`."""
    copy: MapLabel = MapLabel(entry.map + _COPY_SUFFIX)
    values: FieldValues = {**entry.values, MAP_FIELD: SourceText(copy)}
    additions: list[FilePatch] = mapping.patch_to_add(files, copy, values)
    _apply_keeping_versions(files, additions, versions_before)
    try:
        added: list[MappedFields] = mapping.read_entries(files, copy)
    except Unreadable as unread:
        return f"the entry added for {copy} cannot be read: {unread}"
    if len(added) != 1:
        return f"adding its values for {copy} gives {len(added)} entries, not one"
    if added[0].problem or added[0].values != values:
        read_as: str = f"{dict(added[0].values)} {added[0].problem}".rstrip()
        return f"the entry added for {copy} reads as {read_as}"
    return _find_change_left_by_removal(mapping, files, added[0], versions_before)


def _find_change_left_by_removal(mapping: EntityFieldMapping, files: LoadedTree,
                                 added: MappedFields,
                                 versions_before: dict[AsmPath, AsmFile]) -> str | None:
    """What differs from `versions_before` once the added entry is removed."""
    removals: list[FilePatch] = mapping.patch_to_remove(files, added)
    _apply_keeping_versions(files, removals, versions_before)
    changed: list[AsmPath] = [path for path, version in versions_before.items()
                              if files.read_file(path).render_text() != version.render_text()]
    if changed:
        return f"adding and removing it leaves changed: {', '.join(changed)}"
    return None


def _apply_keeping_versions(files: LoadedTree, patches: Sequence[FilePatch],
                            versions_before: dict[AsmPath, AsmFile]) -> None:
    """Apply `patches`, first keeping the version of each file not yet in `versions_before`."""
    for file_patch in patches:
        if file_patch.path not in versions_before:
            versions_before[file_patch.path] = files.read_file(file_patch.path)
    apply_file_patches(files, patches)
