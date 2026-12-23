"""A map's name as part of a label or a path, and the labels a map cannot be given."""

from __future__ import annotations

import re

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import LineId
from pret_toolkit.asmedit.linemodel.macro_calls.names import SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.names import MapLabel
from ..mapping import MappingRefused

LABEL_PLACEHOLDER: str = "{label}"

_ASM_WORD: re.Pattern[str] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def fill_map_template(template: str, map: MapLabel) -> str:
    return template.replace(LABEL_PLACEHOLDER, map)


def build_map_name_span(path: AsmPath, line: LineId, template: str, filled_start: int,
                        map: MapLabel) -> Span:
    """The span of the map's name in the filled `template` that opens at column `filled_start`
    of the line."""
    start: int = filled_start + template.index(LABEL_PLACEHOLDER)
    name_text: SourceText = SourceText(map)
    return Span(path, line, start, start + len(map), name_text)


def refuse_unwritable_label(label: MapLabel) -> None:
    if _ASM_WORD.fullmatch(label) is None:
        raise MappingRefused(f"`{label}` is not one asm word: a label holds ASCII letters, "
                             "digits and _, and does not open with a digit")


def refuse_taken_label(asm_file: AsmFile, label: str) -> None:
    for line in asm_file.lines:
        if label in line.defined_labels:
            raise MappingRefused(f"{asm_file.path}:{line.number}: {label} is already defined")
