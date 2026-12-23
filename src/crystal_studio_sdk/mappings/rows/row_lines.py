"""What a line of a list opens with, and which line a label names."""

from __future__ import annotations

import re

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile, DuplicateLabel, LineScope
from pret_toolkit.asmedit.linemodel.line import Line, LineId

from ...contract.reads import Unreadable

_LABEL_NAME: str = r"[A-Za-z_][A-Za-z0-9_#@$]*"
#: The indent of a line and the label it may open with: `Label:`, `Label::` or `.local:`.
_LEADING_LABEL: re.Pattern[str] = re.compile(rf"\s*(?P<label>\.?{_LABEL_NAME}::?\s+)?")
#: A local label with nothing else: `.local`, `.local:` or `.local::`.
_LOCAL_LABEL_ALONE: re.Pattern[str] = re.compile(rf"\s*\.{_LABEL_NAME}(::?)?\s*")


def find_line_word(code: str) -> str:
    """The first word of `code` past a leading label, empty when there is none."""
    opening: re.Match[str] = _match_leading_label(code)
    words: list[str] = code[opening.end():].split(maxsplit=1)
    return words[0] if words else ""


def opens_with_label(code: str) -> bool:
    """Whether a label stands before the rest of the line."""
    opening: re.Match[str] = _match_leading_label(code)
    return opening.group("label") is not None


def _match_leading_label(code: str) -> re.Match[str]:
    opening: re.Match[str] | None = _LEADING_LABEL.match(code)
    assert opening is not None, "every part of the pattern is optional, so it matches any text"
    return opening


def holds_only_label(line: Line) -> bool:
    """Whether `line` defines a global label and has no other code."""
    return line.code.strip().rstrip(":") in line.defined_labels


def holds_only_local_label(line: Line) -> bool:
    """Whether the code of `line` is a local label and no more."""
    return _LOCAL_LABEL_ALONE.fullmatch(line.code) is not None


def find_label_id(asm_file: AsmFile, label: str) -> LineId:
    try:
        return asm_file.find_label_line(label)
    except KeyError as missing:
        raise Unreadable(f"{asm_file.path}: the label {label} is not defined") from missing
    except DuplicateLabel as duplicate:
        raise Unreadable(str(duplicate)) from duplicate


def list_lines_after(asm_file: AsmFile, id: LineId) -> tuple[Line, ...]:
    """The lines below the line `id`, those of macro definitions left out."""
    start: Line = asm_file.find_line(id)
    lines: tuple[Line, ...] = asm_file.get_lines(LineScope.OUTSIDE_MACROS)
    return tuple(line for line in lines if line.number > start.number)


def find_blank_line_above(asm_file: AsmFile, line: Line) -> Line | None:
    """The line directly above `line` when it holds no code and no comment, else None."""
    above: list[Line] = [each for each in asm_file.lines if each.number == line.number - 1]
    blank: list[Line] = [each for each in above if not each.code.strip() and not each.comment]
    return blank[0] if blank else None
