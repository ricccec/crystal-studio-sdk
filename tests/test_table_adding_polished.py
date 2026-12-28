#!/usr/bin/env python3
"""The real half runs the check over the connection and event lists of polishedcrystal and counts
the entries it takes through a removal against the raw lines of the tree, split by a regular
expression that shares no code with `Table`. Patches are applied to the held versions only: no
pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_table_adding_polished.py
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    # Relative, so that the checker resolves it; a script has no package to import it from.
    from .table_declarations import EventList

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402
from table_adding_checks import (
    declarations,
    VANILLA_ROW_WORDS,
    need_connections_round_trip,
    need_event_lists_round_trip,
)  # noqa: E402


POLISHED_CONNECTIONS: Table = declarations.POLISHED_CONNECTIONS

POLISHED_EVENT_LISTS: dict[EventList, Table] = declarations.POLISHED_EVENT_LISTS

TestFn = Callable[[], None]

POLISHED_CONNECTION_COUNT: int = 206

_POLISHED_SHORTHANDS: tuple[str, ...] = (
    "itemball_event", "keyitemball_event", "tmhmball_event", "cuttree_event",
    "strengthboulder_event", "smashrock_event", "pc_nurse_event", "mart_clerk_event")


def test_every_connection_of_polishedcrystal_survives_the_round_trip() -> None:
    need_connections_round_trip("polishedcrystal", POLISHED_CONNECTIONS, "map_attributes",
                                POLISHED_CONNECTION_COUNT)


def test_every_readable_event_row_of_polishedcrystal_survives_the_round_trip() -> None:
    words: dict[EventList, tuple[str, ...]] = {
        name: (word,) for name, word in VANILLA_ROW_WORDS.items()}
    words["object"] = ("object_event", *_POLISHED_SHORTHANDS)
    counts: dict[EventList, int] = {"warp": 2074, "coord": 279, "bg": 1378, "object": 2697}
    need_event_lists_round_trip("polishedcrystal", POLISHED_EVENT_LISTS, words, counts)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main() -> int:
    failed: int = 0
    for name, fn in collect_tests():
        try:
            fn()
        except Exception as exc:
            detail: str = str(exc) or type(exc).__name__
            print(f"  FAIL {name}: {type(exc).__name__}: {detail}")
            failed += 1
            continue
        print(f"  ok   {name}")
    print(f"\n{'FAILURES: ' + str(failed) if failed else 'all ok'}")
    return 1 if failed else 0

if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
