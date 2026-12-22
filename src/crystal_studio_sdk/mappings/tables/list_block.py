"""Finding the head line of a list and the lines under it that belong to it.

Lines of a macro definition are never seen, neither as a head nor as part of a list.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.line import Line, LineId
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.names import MapLabel
from ...contract.reads import Unreadable
from ..mapping import MAP_FIELD
from ..rows.row_lines import find_label_id, find_line_word


class HeadLine(NamedTuple):
    """A head line and the arguments its pattern reads on it."""

    line: Line
    args: dict[FieldName, Span]


def find_head_line(asm_file: AsmFile, head: MacroLine, map: MapLabel,
                   after_label: str | None) -> Line:
    """The head of the list of `map`: the first one after `after_label`, where "{label}" stands
    for the map, or without it the one whose `label` argument is the map."""
    if after_label is None:
        return _find_head_naming_map(asm_file, head, map)
    label: str = after_label.format(label=map)
    return _find_head_after_label(asm_file, head, label)


def list_block_lines(asm_file: AsmFile, head_line: Line, head: MacroLine,
                     ends: tuple[str, ...]) -> tuple[Line, ...]:
    """The lines under `head_line`, up to a global label, another head or a macro of `ends`."""
    end_words: set[str] = {parse_pattern(head.pattern).macro_name, *ends}
    block: list[Line] = []
    for line in _list_lines_after(asm_file, head_line.id):
        if line.defined_labels or find_line_word(line.code) in end_words:
            break
        block.append(line)
    return tuple(block)


def _list_lines_after(asm_file: AsmFile, id: LineId) -> tuple[Line, ...]:
    start: Line = asm_file.find_line(id)
    lines: tuple[Line, ...] = asm_file.get_lines(LineScope.OUTSIDE_MACROS)
    return tuple(line for line in lines if line.number > start.number)


def _find_head_after_label(asm_file: AsmFile, head: MacroLine, label: str) -> Line:
    label_id: LineId = find_label_id(asm_file, label)
    head_name: str = parse_pattern(head.pattern).macro_name
    for line in _list_lines_after(asm_file, label_id):
        if line.defined_labels:
            break
        if find_line_word(line.code) != head_name:
            continue
        if head.read_args(asm_file.path, line) is None:
            raise Unreadable(f"{asm_file.path}:{line.number}: `{head.pattern}` cannot read this head")
        return line
    raise Unreadable(f"{asm_file.path}: no `{head_name}` follows the label {label}")


def read_head_lines(asm_file: AsmFile, head: MacroLine) -> list[HeadLine]:
    """The lines `head` reads, in file order."""
    heads: list[HeadLine] = []
    for line in asm_file.get_lines(LineScope.OUTSIDE_MACROS):
        args: dict[FieldName, Span] | None = head.read_args(asm_file.path, line)
        if args is not None:
            heads.append(HeadLine(line, args))
    return heads


def select_lines_naming_map(heads: Iterable[HeadLine], map: MapLabel) -> list[Line]:
    """The lines of the heads whose `label` argument is the map."""
    return [head.line for head in heads if head.args[MAP_FIELD].text == map]


def _find_head_naming_map(asm_file: AsmFile, head: MacroLine, map: MapLabel) -> Line:
    heads: list[HeadLine] = read_head_lines(asm_file, head)
    found: list[Line] = select_lines_naming_map(heads, map)
    if not found:
        raise Unreadable(f"{asm_file.path}: no `{head.pattern}` line names the map {map}")
    if len(found) > 1:
        numbers: str = ", ".join(str(line.number) for line in found)
        raise Unreadable(f"{asm_file.path}: the map {map} is named by the heads on lines {numbers}")
    return found[0]
