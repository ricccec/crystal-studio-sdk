"""A map's name as part of a label or a path, and the labels a map cannot be given."""

from __future__ import annotations

import re

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile

from ...contract.names import MapLabel
from ..mapping import MappingRefused

LABEL_PLACEHOLDER: str = "{label}"

_ASM_WORD: re.Pattern[str] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def fill_map_template(template: str, map: MapLabel) -> str:
    return template.replace(LABEL_PLACEHOLDER, map)


def refuse_unwritable_label(label: MapLabel) -> None:
    if _ASM_WORD.fullmatch(label) is None:
        raise MappingRefused(f"`{label}` is not one asm word: a label holds ASCII letters, "
                             "digits and _, and does not open with a digit")


def refuse_taken_label(asm_file: AsmFile, label: str) -> None:
    for line in asm_file.lines:
        if label in line.defined_labels:
            raise MappingRefused(f"{asm_file.path}:{line.number}: {label} is already defined")
