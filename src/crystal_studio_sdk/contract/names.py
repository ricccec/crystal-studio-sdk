"""Distinct types for the strings that name things in a game tree."""

from __future__ import annotations

from typing import NewType

#: A map's file name, which is also the prefix of its asm labels.
MapLabel = NewType("MapLabel", str)
