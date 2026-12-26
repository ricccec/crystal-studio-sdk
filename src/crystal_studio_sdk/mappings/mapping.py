"""What a mapping reads for one entity, and what it must offer to read and write it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span
from pret_toolkit.asmedit.linemodel.patches import TextPatch

from ..contract.files import ParsedTree, TreePath
from ..contract.names import MapLabel

#: The field that says which map a line belongs to.
MAP_FIELD: FieldName = FieldName("label")


@dataclass(frozen=True)
class MappedFields:
    """One entity's share of one mapping."""

    map: MapLabel
    path: AsmPath
    line: LineId                              # the entry's line: its identity
    values: FieldValues                       # what it stands for: written, fixed and default
    spans: Mapping[FieldName, Span]           # the written ones
    variant: MacroLine | None                 # the shape it was read as
    problem: str = ""                         # non-empty: unreadable, values and spans empty


def build_problem_entry(map: MapLabel, path: AsmPath, line: Line, reason: str) -> MappedFields:
    """The entry of a line that cannot be read: its problem, and no values or spans."""
    problem: str = f"{path}:{line.number}: {reason}"
    return MappedFields(map, path, line.id, {}, {}, None, problem)


@dataclass(frozen=True)
class WriteFile:
    """The whole file, made when it is missing."""

    content: bytes


@dataclass(frozen=True)
class DeleteFile:
    pass


@dataclass(frozen=True)
class FilePatch:
    path: TreePath
    patch: TextPatch | WriteFile | DeleteFile


class MappingRefused(ValueError):
    """A change a mapping will not make."""


class EntityFieldMapping(Protocol):
    def list_mapped_fields(self) -> frozenset[FieldName]: ...

    def read_entries(self, files: ParsedTree, map: MapLabel) -> list[MappedFields]: ...

    def patch_to_add(self, files: ParsedTree, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]: ...

    def patch_to_change(self, files: ParsedTree, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]: ...

    def patch_to_remove(self, files: ParsedTree, entry: MappedFields) -> list[FilePatch]: ...
