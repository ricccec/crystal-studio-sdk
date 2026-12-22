"""Reading each line of a list's block into the entry it stands for.

A row that cannot be read is an entry that holds its problem, so the rows after it keep their
positions. A line that is no row and is not named as kept makes the whole list unreadable.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern
from pret_toolkit.asmedit.linemodel.macro_calls.variants import MacroVariants, VariantRead

from ...contract.names import MapLabel
from ...contract.reads import Unreadable
from ..mapping import MappedFields
from .row_lines import find_line_word


def list_shape_fields(shape: MacroLine) -> frozenset[FieldName]:
    """The fields a row of `shape` holds: those its pattern writes and those it fixes."""
    written: set[FieldName] = {placed.name for placed in parse_pattern(shape.pattern).fields}
    return frozenset(written | set(shape.fixed))


@dataclass(frozen=True)
class RowReader:
    """What reading the rows of one map's list takes."""

    path: AsmPath
    map: MapLabel
    rows: tuple[MacroLine, ...]
    allow: tuple[str, ...]
    unreadable_rows: tuple[str, ...]

    def read_block(self, lines: Sequence[Line]) -> list[MappedFields]:
        """The entries of `lines`, in their order."""
        row_names: set[str] = {parse_pattern(row.pattern).macro_name for row in self.rows}
        entries: list[MappedFields] = []
        for line in lines:
            if not line.code.strip():
                continue
            word: str = find_line_word(line.code)
            if word in row_names:
                entry: MappedFields = self.read_row(line)
                entries.append(entry)
            elif word in self.unreadable_rows:
                refused: MappedFields = self._build_problem_entry(line, f"{word} cannot be read")
                entries.append(refused)
            elif word not in self.allow:
                raise Unreadable(f"{self.path}:{line.number}: not a line of the list: "
                                 f"{line.code.strip()}")
        return entries

    def read_row(self, line: Line) -> MappedFields:
        variants: MacroVariants = MacroVariants(*self.rows)
        candidates: tuple[VariantRead, ...] = variants.read_candidates(self.path, line)
        if len(candidates) != 1:
            reason: str = _explain_unread_row(candidates)
            return self._build_problem_entry(line, reason)
        read: VariantRead = candidates[0]
        return MappedFields(self.map, self.path, line.id, read.values, read.spans, read.variant)

    def _build_problem_entry(self, line: Line, reason: str) -> MappedFields:
        problem: str = f"{self.path}:{line.number}: {reason}"
        return MappedFields(self.map, self.path, line.id, {}, {}, None, problem)


def _explain_unread_row(candidates: tuple[VariantRead, ...]) -> str:
    """Why a row read by none or by several of its shapes is not read."""
    if not candidates:
        return "no shape of the row reads this line"
    patterns: str = ", ".join(f"`{read.variant.pattern}`" for read in candidates)
    return f"more than one shape reads this line: {patterns}"
