"""The lines that open the counted lists after a label, and the lines under each of them.

Lines of a macro definition are never seen. The lists end at the first global label that follows
a line with code other than a bare global label, so a second label directly under the first one
does not end them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine

from ...contract.reads import Unreadable
from ..rows.row_lines import (
    find_label_id,
    holds_only_label,
    holds_only_local_label,
    list_lines_after,
)


class CountedBlock(NamedTuple):
    count_line: Line
    lines: tuple[Line, ...]                   # up to the next count line, or where the lists end


def find_counted_block(asm_file: AsmFile, label: str, count: MacroLine, ordinal: int,
                       filler: MacroLine | None) -> CountedBlock:
    """The list at `ordinal`, from 0, of those that follow `label`. `filler` reads a line that
    may stand before the first count line."""
    label_id: LineId = find_label_id(asm_file, label)
    label_line: Line = asm_file.find_line(label_id)
    area: tuple[Line, ...] = _list_lines_of_lists(asm_file, label_line)
    positions: list[int] = [position for position, line in enumerate(area)
                            if count.read_args(asm_file.path, line) is not None]
    first: int = positions[0] if positions else len(area)
    lines_before_lists: tuple[Line, ...] = (label_line, *area[:first])
    _refuse_unknown_lines(asm_file.path, lines_before_lists, filler)
    if ordinal >= len(positions):
        raise Unreadable(f"{asm_file.path}: {len(positions)} count lines follow the label "
                         f"{label}, so there is no list at ordinal {ordinal}")
    start: int = positions[ordinal]
    ends: list[int] = [*positions[1:], len(area)]
    return CountedBlock(area[start], area[start + 1:ends[ordinal]])


def _list_lines_of_lists(asm_file: AsmFile, label_line: Line) -> tuple[Line, ...]:
    code_seen: bool = _holds_code_beside_global_label(label_line)
    area: list[Line] = []
    for line in list_lines_after(asm_file, label_line.id):
        if line.defined_labels and code_seen:
            break
        area.append(line)
        code_seen = code_seen or _holds_code_beside_global_label(line)
    return tuple(area)


def _holds_code_beside_global_label(line: Line) -> bool:
    return bool(line.code.strip()) and not holds_only_label(line)


def _refuse_unknown_lines(path: AsmPath, lines: Iterable[Line],
                          filler: MacroLine | None) -> None:
    """Refuse a line that could be a count line written wrong: every later list would be taken
    for the one before it."""
    for line in lines:
        if not line.code.strip() or holds_only_label(line) or holds_only_local_label(line):
            continue
        if filler is None or filler.read_args(path, line) is None:
            raise Unreadable(f"{path}:{line.number}: not a line that may stand before the first "
                             f"count line: {line.code.strip()}")
