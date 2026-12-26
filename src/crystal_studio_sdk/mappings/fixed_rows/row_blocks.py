"""The head that names a constant, across the files of a table, and the row lines under it.

Lines of a macro definition are never seen, neither as a head nor as part of a block.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, LineScope
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.files import ParsedTree
from ...contract.reads import Unreadable
from ..rows.row_lines import find_line_word
from ..tables.list_block import list_block_lines


class BlockHead(NamedTuple):
    asm_file: AsmFile
    line: Line


def find_block_head(files: ParsedTree, paths: Sequence[str], head: MacroLine,
                    constant: SourceText) -> BlockHead | None:
    """The one head of `paths` whose argument is `constant`, None when there is none. A line of
    the head's macro that `head` cannot read is refused: whose block it opens cannot be told."""
    found: list[BlockHead] = []
    for path in paths:
        asm_path: AsmPath = AsmPath(path)
        asm_file: AsmFile = files.read_file(asm_path)
        lines: list[Line] = _list_head_lines(asm_file, head, constant)
        heads: list[BlockHead] = [BlockHead(asm_file, line) for line in lines]
        found.extend(heads)
    if len(found) > 1:
        places: str = ", ".join(f"{each.asm_file.path}:{each.line.number}" for each in found)
        raise Unreadable(f"more than one block is of the constant {constant}: {places}")
    return found[0] if found else None


def list_row_lines(block_head: BlockHead, head: MacroLine, ends: tuple[str, ...],
                   end_line: MacroLine | None, skip: MacroLine | None) -> tuple[Line, ...]:
    """The lines with code under the head, up to where the block ends, less the line that `skip`
    must read first."""
    asm_file, head_line = block_head
    block: tuple[Line, ...] = list_block_lines(asm_file, head_line, head, ends)
    ended: tuple[Line, ...] = _cut_block_before_end_line(asm_file.path, block, end_line)
    code_lines: tuple[Line, ...] = tuple(line for line in ended if line.code.strip())
    if skip is None:
        return code_lines
    first: Line = code_lines[0] if code_lines else head_line
    if skip.read_args(asm_file.path, first) is None:
        raise Unreadable(f"{asm_file.path}:{first.number}: `{skip.pattern}` cannot read the line "
                         f"that stands between the head and the rows")
    return code_lines[1:]


def _list_head_lines(asm_file: AsmFile, head: MacroLine, constant: SourceText) -> list[Line]:
    head_name: str = parse_pattern(head.pattern).macro_name
    found: list[Line] = []
    for line in asm_file.get_lines(LineScope.OUTSIDE_MACROS):
        if find_line_word(line.code) != head_name:
            continue
        args: dict[FieldName, Span] | None = head.read_args(asm_file.path, line)
        if args is None:
            raise Unreadable(f"{asm_file.path}:{line.number}: `{head.pattern}` cannot read "
                             f"this head")
        (named,) = args.values()
        if named.text == constant:
            found.append(line)
    return found


def _cut_block_before_end_line(path: AsmPath, lines: tuple[Line, ...],
                               end_line: MacroLine | None) -> tuple[Line, ...]:
    if end_line is None:
        return lines
    for position, line in enumerate(lines):
        if end_line.read_args(path, line) is not None:
            return lines[:position]
    return lines
