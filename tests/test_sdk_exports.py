#!/usr/bin/env python3
"""The SDK's top re-exports the contract and the toolkit's macro line, whole.

Two questions, each on its own: is every name the contract exports also at the
top, and is the top's list exactly the contract's plus `MacroLine`, so a name
added to the contract without its re-export fails here.

    python tests/test_sdk_exports.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import crystal_studio_sdk  # noqa: E402
import crystal_studio_sdk.contract  # noqa: E402
import pret_toolkit.asmedit.linemodel.macro_calls.macro_line  # noqa: E402

SDK: ModuleType = crystal_studio_sdk
CONTRACT: ModuleType = crystal_studio_sdk.contract
MACROLINE_MODULE: ModuleType = pret_toolkit.asmedit.linemodel.macro_calls.macro_line

_failures: int = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global _failures
    print(f"  [{'OK  ' if condition else 'FAIL'}] {label}")
    if not condition:
        _failures += 1
        if detail:
            print(f"         {detail}")


def test_every_contract_name_is_the_same_object_at_the_top() -> None:
    print("\nevery contract name is the same object at the top")
    missing: list[str] = [n for n in CONTRACT.__all__ if not hasattr(SDK, n)]
    check("the top has every name in the contract's __all__", not missing,
          ", ".join(missing))
    different: list[str] = [n for n in CONTRACT.__all__ if hasattr(SDK, n)
                            and getattr(SDK, n) is not getattr(CONTRACT, n)]
    check("each one is the contract's own object, not a copy", not different,
          ", ".join(different))
    check("MacroLine is the toolkit's own class",
          getattr(SDK, "MacroLine", None) is MACROLINE_MODULE.MacroLine)


def test_sdk_all_is_the_contracts_plus_macroline() -> None:
    print("\nthe top's __all__ is the contract's plus MacroLine")
    expected: list[str] = sorted([*CONTRACT.__all__, "MacroLine"])
    check("no name missing and none extra", sorted(SDK.__all__) == expected,
          f"only in the top: {sorted(set(SDK.__all__) - set(expected))}; "
          f"only in the contract: {sorted(set(expected) - set(SDK.__all__))}")


def main() -> int:
    test_every_contract_name_is_the_same_object_at_the_top()
    test_sdk_all_is_the_contracts_plus_macroline()
    print(f"\n{'FAILURES: ' + str(_failures) if _failures else 'all checks passed'}")
    return 1 if _failures else 0


if __name__ == "__main__":
    exit_code: int = main()
    sys.exit(exit_code)
