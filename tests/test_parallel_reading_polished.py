#!/usr/bin/env python3
"""Reading every group and every map of polishedcrystal, and pairing all but one of its maps with
the constant of their heads, against the raw lines of the tree.

The raw lines are split by a regular expression that shares no code with the mappings. No pinned
tree is written to.

A pinned tree that is missing fails the tests that read it, naming the path looked for.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_parallel_reading_polished.py
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName  # noqa: E402
from crystal_studio_sdk.contract import MapLabel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.grouped_list import GroupedList  # noqa: E402
from crystal_studio_sdk.mappings.grouped.parallel import Parallel  # noqa: E402
from crystal_studio_sdk.mappings.grouped.pointer_table import PointerTable  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402
from parallel_reading_checks import (
    declarations,
    PinnedMaps,
    CRYSTAL_CONST_FIELDS,
    need_both_lists_read,
    need_every_map_read,
    need_paired_consts_of_heads,
)  # noqa: E402


POLISHED_MAP_HEADERS: Parallel = declarations.POLISHED_MAP_HEADERS

POLISHED_MAP_CONSTS: GroupedList = declarations.POLISHED_MAP_CONSTS

POLISHED_MAP_ROWS: PointerTable = declarations.POLISHED_MAP_ROWS

POLISHED_HEADS: Table = declarations.POLISHED_HEADS

TestFn = Callable[[], None]

POLISHED_GROUP_COUNT: int = 37

POLISHED_MAP_COUNT: int = 607

_POLISHED_ROW_FIELDS: tuple[FieldName, ...] = tuple(FieldName(name) for name in (
    "label", "tileset", "environment", "sign", "location", "music", "phone", "palette"))

POLISHED: PinnedMaps = PinnedMaps(
    "polishedcrystal", POLISHED_MAP_HEADERS, POLISHED_MAP_CONSTS, POLISHED_MAP_ROWS,
    POLISHED_HEADS, "map_const", "map", CRYSTAL_CONST_FIELDS, _POLISHED_ROW_FIELDS,
    POLISHED_GROUP_COUNT, POLISHED_MAP_COUNT, (), frozenset({MapLabel("LavRadioTower4F")}))


def test_every_group_of_polishedcrystal_is_read() -> None:
    need_both_lists_read(POLISHED)


def test_every_map_of_polishedcrystal_is_read() -> None:
    need_every_map_read(POLISHED)


def test_polishedcrystal_pairs_all_but_one_map_with_the_const_of_its_head() -> None:
    need_paired_consts_of_heads(POLISHED)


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
