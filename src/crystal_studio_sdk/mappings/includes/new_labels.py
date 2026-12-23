"""Refusing a label that is not one asm word."""

from __future__ import annotations

from ...contract.names import MapLabel


def refuse_unwritable_label(label: MapLabel) -> None:
    raise NotImplementedError
