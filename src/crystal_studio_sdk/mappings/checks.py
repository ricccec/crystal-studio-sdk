"""Checks that what a mapping reads can be written again without loss."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TypeAlias

from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText

from ..contract.files import LoadedTree, SavedFile, TreePath
from ..contract.names import MapLabel
from ..contract.reads import Unreadable
from .file_patches import apply_file_patches
from .mapping import MAP_FIELD, EntityFieldMapping, FilePatch, MappedFields


#: Put after a map's label to name the map an entry is added again for.
_COPY_SUFFIX: str = "Copy"
#: Put after a written text to change it: an expression of the same value.
_CHANGE_SUFFIX: str = " + 0"

#: Whether a check takes an entry.
_EntryFilter: TypeAlias = Callable[[MappedFields], bool]
#: What tells a row from every other: a line id is unique in its own file only.
_RowPlace: TypeAlias = tuple[AsmPath, LineId]


class _VersionsBefore:
    """What each file of a tree held before the first patch applied through here."""

    def __init__(self, files: LoadedTree) -> None:
        self._files: LoadedTree = files
        self._saved: dict[TreePath, SavedFile] = {}
        self._contents: dict[TreePath, bytes | None] = {}

    def apply_keeping_versions(self, patches: Sequence[FilePatch]) -> None:
        for file_patch in patches:
            path: TreePath = file_patch.path
            if path not in self._saved:
                self._saved[path] = self._files.save_file(path)
                self._contents[path] = self._files.read_content(path)
        apply_file_patches(self._files, patches)

    def list_changed_paths(self) -> list[TreePath]:
        return [path for path, content in self._contents.items()
                if self._files.read_content(path) != content]

    def restore_versions(self) -> None:
        for saved in self._saved.values():
            self._files.restore_file(saved)


#: What goes wrong when an entry is edited and then put back, patching through the last argument.
_LossFinder: TypeAlias = Callable[
    [EntityFieldMapping, LoadedTree, MappedFields, _VersionsBefore], str | None]


def check_round_trip(mapping: EntityFieldMapping, files: LoadedTree,
                     maps: Iterable[MapLabel]) -> list[str]:
    """One sentence per failure of an entry of `maps` to survive being read, added and
    removed again; empty when all do."""
    return _list_failures(mapping, files, maps, _reads_without_problem,
                          _find_loss_in_add_and_remove)


def check_map_round_trip(mapping: EntityFieldMapping, files: LoadedTree,
                         maps: Iterable[MapLabel]) -> list[str]:
    """As `check_round_trip`, for a mapping with one entry per map: the entry is added again
    under a new map's label."""
    return _list_failures(mapping, files, maps, _reads_without_problem,
                          _find_loss_in_copy_and_remove)


def check_change_round_trip(mapping: EntityFieldMapping, files: LoadedTree,
                            maps: Iterable[MapLabel]) -> list[str]:
    """One sentence per failure of an entry of `maps` to survive being changed and changed
    back; empty when all do. An entry that writes no field is passed over."""
    return _list_failures(mapping, files, maps, _writes_any_field, _find_loss_in_change_and_back)


def _reads_without_problem(entry: MappedFields) -> bool:
    return not entry.problem


def _find_row_place(entry: MappedFields) -> _RowPlace:
    return entry.path, entry.line


def _writes_any_field(entry: MappedFields) -> bool:
    return _reads_without_problem(entry) and bool(entry.spans)


def _list_failures(mapping: EntityFieldMapping, files: LoadedTree, maps: Iterable[MapLabel],
                   is_checked: _EntryFilter, find_loss: _LossFinder) -> list[str]:
    failures: list[str] = []
    for map in maps:
        for entry in mapping.read_entries(files, map):
            if is_checked(entry):
                of_entry: list[str] = _list_entry_failures(mapping, files, entry, find_loss)
                failures.extend(of_entry)
    return failures


def _list_entry_failures(mapping: EntityFieldMapping, files: LoadedTree, entry: MappedFields,
                         find_loss: _LossFinder) -> list[str]:
    """The failures of one entry. The files hold the versions they held before on return."""
    line: Line = files.read_file(entry.path).find_line(entry.line)
    place: str = f"{entry.path}:{line.number} (map {entry.map})"
    versions_before: _VersionsBefore = _VersionsBefore(files)
    found: list[str | None] = []
    try:
        rewrite: str | None = _find_rewrite_of_unchanged_values(mapping, files, entry)
        found.append(rewrite)
        loss: str | None = find_loss(mapping, files, entry, versions_before)
        found.append(loss)
    except ValueError as refusal:
        found.append(str(refusal))
    finally:
        versions_before.restore_versions()
    return [f"{place}: {failure}" for failure in found if failure is not None]


def _find_rewrite_of_unchanged_values(mapping: EntityFieldMapping, files: LoadedTree,
                                      entry: MappedFields) -> str | None:
    patches: list[FilePatch] = mapping.patch_to_change(files, entry, entry.values)
    if not patches:
        return None
    return f"changing nothing gives {len(patches)} patches"


def _find_loss_in_add_and_remove(mapping: EntityFieldMapping, files: LoadedTree,
                                 entry: MappedFields,
                                 versions_before: _VersionsBefore) -> str | None:
    """What goes wrong when a row of the entry's values is added and then removed. The version
    of each file patched is kept in `versions_before`."""
    rows_before: list[MappedFields] = mapping.read_entries(files, entry.map)
    places_before: set[_RowPlace] = {_find_row_place(row) for row in rows_before}
    additions: list[FilePatch] = mapping.patch_to_add(files, entry.map, entry.values)
    versions_before.apply_keeping_versions(additions)
    added: list[MappedFields] = [row for row in mapping.read_entries(files, entry.map)
                                 if _find_row_place(row) not in places_before]
    if len(added) != 1:
        return f"adding its values gives {len(added)} new rows, not one"
    if added[0].values != entry.values:
        return f"the row added with its values reads as {dict(added[0].values)}"
    return _find_change_left_by_removal(mapping, files, added[0], versions_before)


def _find_loss_in_copy_and_remove(mapping: EntityFieldMapping, files: LoadedTree,
                                  entry: MappedFields,
                                  versions_before: _VersionsBefore) -> str | None:
    """What goes wrong when an entry of the entry's values is added for a copy of its map and
    then removed. The version of each file patched is kept in `versions_before`."""
    copy: MapLabel = MapLabel(entry.map + _COPY_SUFFIX)
    values: FieldValues = {**entry.values, MAP_FIELD: SourceText(copy)}
    additions: list[FilePatch] = mapping.patch_to_add(files, copy, values)
    versions_before.apply_keeping_versions(additions)
    try:
        added: list[MappedFields] = mapping.read_entries(files, copy)
    except Unreadable as unread:
        return f"the entry added for {copy} cannot be read: {unread}"
    if len(added) != 1:
        return f"adding its values for {copy} gives {len(added)} entries, not one"
    if added[0].problem or added[0].values != values:
        return f"the entry added for {copy} reads as {_describe_reading(added[0])}"
    return _find_change_left_by_removal(mapping, files, added[0], versions_before)


def _find_change_left_by_removal(mapping: EntityFieldMapping, files: LoadedTree,
                                 added: MappedFields,
                                 versions_before: _VersionsBefore) -> str | None:
    """What differs from `versions_before` once the added entry is removed."""
    removals: list[FilePatch] = mapping.patch_to_remove(files, added)
    versions_before.apply_keeping_versions(removals)
    return _find_files_left_changed(versions_before, "adding and removing it")


def _find_loss_in_change_and_back(mapping: EntityFieldMapping, files: LoadedTree,
                                  entry: MappedFields,
                                  versions_before: _VersionsBefore) -> str | None:
    """What goes wrong when every written field of the entry is changed at once and then changed
    back. The version of each file patched is kept in `versions_before`."""
    changed: dict[FieldName, SourceText] = {
        name: SourceText(entry.values[name] + _CHANGE_SUFFIX) for name in entry.spans}
    changes: list[FilePatch] = mapping.patch_to_change(files, entry, changed)
    versions_before.apply_keeping_versions(changes)
    rows: list[MappedFields] = mapping.read_entries(files, entry.map)
    place: _RowPlace = _find_row_place(entry)
    reread: MappedFields | None = next(
        (row for row in rows if _find_row_place(row) == place), None)
    if reread is None:
        return "changing it leaves no entry on its line"
    expected: FieldValues = {**entry.values, **changed}
    if reread.problem or reread.values != expected:
        return f"changed to {changed}, it reads as {_describe_reading(reread)}"
    held: FieldValues = {name: entry.values[name] for name in entry.spans}
    reversals: list[FilePatch] = mapping.patch_to_change(files, reread, held)
    versions_before.apply_keeping_versions(reversals)
    return _find_files_left_changed(versions_before, "changing it and changing it back")


def _describe_reading(entry: MappedFields) -> str:
    return f"{dict(entry.values)} {entry.problem}".rstrip()


def _find_files_left_changed(versions_before: _VersionsBefore, edits: str) -> str | None:
    changed: list[TreePath] = versions_before.list_changed_paths()
    if changed:
        return f"{edits} leaves changed: {', '.join(changed)}"
    return None
