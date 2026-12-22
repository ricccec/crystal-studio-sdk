"""Checks that what a mapping reads can be written again without loss."""

from __future__ import annotations

from collections.abc import Iterable

from ..contract.names import MapLabel
from .mapping import EntityFieldMapping
from .parsed_tree import LoadedTree


def check_round_trip(mapping: EntityFieldMapping, files: LoadedTree,
                     maps: Iterable[MapLabel]) -> list[str]:
    """One sentence per failure of an entry of `maps` to survive being read, added and
    removed again; empty when all do."""
    raise NotImplementedError
