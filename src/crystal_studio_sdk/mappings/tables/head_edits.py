"""Adding, changing and removing the head line of a list that has no rows."""

from __future__ import annotations

from dataclasses import dataclass

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldValues

from ...contract.names import MapLabel
from ..mapping import FilePatch, MappedFields


@dataclass(frozen=True)
class HeadEditor:
    """What adding, changing or removing one map's head line takes."""

    file: AsmPath
    head: MacroLine
    after_label: str | None
    ends: tuple[str, ...]

    def patch_to_add(self, asm_file: AsmFile, map: MapLabel,
                     values: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_change(self, asm_file: AsmFile, entry: MappedFields,
                        changed: FieldValues) -> list[FilePatch]:
        raise NotImplementedError

    def patch_to_remove(self, asm_file: AsmFile, entry: MappedFields) -> list[FilePatch]:
        raise NotImplementedError
