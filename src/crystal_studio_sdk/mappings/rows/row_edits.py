"""The steps of editing one row line: finding it, patching its arguments, refusing to lose it."""

from __future__ import annotations

from collections.abc import Collection, Sequence

from pret_toolkit.asmedit.linemodel.asm_file import AsmFile
from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, FieldValues, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.variants import MacroVariants, VariantRead
from pret_toolkit.asmedit.linemodel.patches import ReplaceColumns, TextPatch

from ..mapping import FilePatch, MappedFields, MappingRefused
from .row_lines import opens_with_label


def find_editable_line(asm_file: AsmFile, entry: MappedFields) -> Line:
    if entry.problem:
        raise MappingRefused(f"a row that cannot be read is not edited: {entry.problem}")
    try:
        return asm_file.find_line(entry.line)
    except KeyError as gone:
        raise MappingRefused(f"{entry.path}: the line of the row is no longer in the file") from gone


def patch_row_args(rows: tuple[MacroLine, ...], line: Line, entry: MappedFields,
                   changed: FieldValues) -> ReplaceColumns | None:
    """The patch that gives `line`, read as `entry`, the `changed` values; None when it holds
    them already."""
    assert entry.variant is not None, "an entry without a problem was read by a shape"
    variants: MacroVariants = MacroVariants(*rows)
    current: VariantRead = VariantRead(entry.variant, entry.spans, entry.values)
    return variants.patch_changed_args(line, current, changed)


def refuse_labelled_removal(path: AsmPath, line: Line) -> None:
    if opens_with_label(line.code):
        raise MappingRefused(f"{path}:{line.number}: removing the row would remove its label")


def find_indent(line: Line) -> str:
    return line.code[:len(line.code) - len(line.code.lstrip())]


def strip_values(values: FieldValues) -> dict[FieldName, SourceText]:
    return {name: SourceText(value.strip()) for name, value in values.items()}


def refuse_unknown_fields(values: FieldValues, fields: Collection[FieldName],
                          path: AsmPath) -> None:
    unknown: list[FieldName] = [name for name in values if name not in fields]
    if unknown:
        raise MappingRefused(f"{', '.join(unknown)}: no field of an entry of {path}")


def build_file_patches(path: AsmPath, patches: Sequence[TextPatch]) -> list[FilePatch]:
    return [FilePatch(path, patch) for patch in patches]
