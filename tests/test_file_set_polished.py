#!/usr/bin/env python3
"""The real half reads every map of polishedcrystal against the raw lines of its list, split by a
regular expression that shares no code with the mapping, and takes each through an addition and
a removal. Patches are applied to the held versions only: no pinned tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_file_set_polished.py
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crystal_studio_sdk.mappings.includes.file_set import FileSet  # noqa: E402
from file_set_checks import (
    declarations,
    PinnedScripts,
    CRYSTAL_ROWS_PATH,
    need_every_map_read,
    need_every_map_round_trip,
)  # noqa: E402


POLISHED_MAP_SCRIPTS: FileSet = declarations.POLISHED_MAP_SCRIPTS

TestFn = Callable[[], None]

POLISHED: PinnedScripts = PinnedScripts(
    "polishedcrystal", POLISHED_MAP_SCRIPTS, CRYSTAL_ROWS_PATH, "map", 607)


def test_every_map_of_polishedcrystal_is_read_with_its_section() -> None:
    need_every_map_read(POLISHED)


def test_every_map_of_polishedcrystal_survives_addition_and_removal() -> None:
    need_every_map_round_trip(POLISHED)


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
