#!/usr/bin/env python3
"""The real half of polishedcrystal adds and removes a copy of every map of the tree, and changes
one field of each file of one map and back. The maps are found in the raw lines of the tree by a
regular expression that shares no code with the mappings. No pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_writing_polished.py
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from parallel_writing_checks import (
    declarations,
    PinnedMaps,
    need_every_map_round_tripped,
    need_one_map_changed_and_back,
)  # noqa: E402


POLISHED_MAP_HEADERS: Parallel = declarations.POLISHED_MAP_HEADERS

TestFn = Callable[[], None]

POLISHED_MAP_COUNT: int = 607

POLISHED: PinnedMaps = PinnedMaps(
    "polishedcrystal", POLISHED_MAP_HEADERS, "map_const", "map", POLISHED_MAP_COUNT)


def test_every_map_of_polishedcrystal_round_trips() -> None:
    need_every_map_round_tripped(POLISHED)


def test_a_map_of_polishedcrystal_is_changed_and_changed_back() -> None:
    need_one_map_changed_and_back(POLISHED)


# --------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main() -> int:
    failed: int = 0
    started: float = time.perf_counter()
    for name, fn in collect_tests():
        try:
            fn()
        except Exception as exc:
            detail: str = str(exc) or type(exc).__name__
            print(f"  FAIL {name}: {type(exc).__name__}: {detail}")
            failed += 1
            continue
        print(f"  ok   {name}")
    print(f"\nrun time {time.perf_counter() - started:.1f}s")
    print(f"{'FAILURES: ' + str(failed) if failed else 'all ok'}")
    return 1 if failed else 0

if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
