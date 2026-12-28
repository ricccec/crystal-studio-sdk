#!/usr/bin/env python3
"""The wild tables of every map of polishedcrystal, through `check_change_round_trip`: each row is
changed and changed back.

The rows changed are compared with the rows a regular expression finds in the raw files of the
pinned tree. Patches are applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_fixed_rows_writing_polished.py
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fixed_rows_writing_checks import need_every_row_changed_back  # noqa: E402


TestFn = Callable[[], None]


def test_every_grass_row_of_polished_survives_a_change() -> None:
    need_every_row_changed_back("polished", "grass")


def test_every_water_row_of_polished_survives_a_change() -> None:
    need_every_row_changed_back("polished", "water")


def test_every_swarm_row_of_polished_survives_a_change() -> None:
    need_every_row_changed_back("polished", "swarm")


# ------------------------------------------------------------------ runner

def collect_tests() -> list[tuple[str, TestFn]]:
    return [(name, fn) for name, fn in globals().items() if name.startswith("test_")]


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
    raise SystemExit(exit_code)
