#!/usr/bin/env python3
"""The real half reads, removes and round-trips every head of polishedcrystal and compares with the
raw lines of the tree, split by a regular expression that shares no code with `Table`. Patches
are applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_head_table_polished.py
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402
from head_table_checks import (
    declarations,
    PinnedHeads,
    CRYSTAL_FIELDS,
    need_every_head_read,
    need_removal_refused_for_heads_with_lines_below,
    need_map_round_trip,
)  # noqa: E402


POLISHED_HEADS: Table = declarations.POLISHED_HEADS

TestFn = Callable[[], None]

POLISHED_HEAD_COUNT: int = 607

POLISHED_HEADS_WITH_LINES_BELOW: int = 106

POLISHED: PinnedHeads = PinnedHeads("polishedcrystal", POLISHED_HEADS, "map_attributes",
                                    CRYSTAL_FIELDS, POLISHED_HEAD_COUNT,
                                    POLISHED_HEADS_WITH_LINES_BELOW)


def test_every_head_of_polishedcrystal_is_read() -> None:
    need_every_head_read(POLISHED)


def test_polishedcrystal_heads_with_lines_below_are_not_removed() -> None:
    need_removal_refused_for_heads_with_lines_below(POLISHED)


def test_every_head_of_polishedcrystal_survives_the_map_round_trip() -> None:
    need_map_round_trip(POLISHED)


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
