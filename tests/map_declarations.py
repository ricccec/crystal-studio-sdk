"""The map catalog of the three pinned trees, declared as mappings."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from crystal_studio_sdk.mappings.tables.table import Table  # noqa: E402


# --------------------------------------------------------------- map headers

_CRYSTAL_HEAD: MacroLine = MacroLine("map_attributes {label}, {const}, {border}")
_PRISM_HEAD: MacroLine = MacroLine("map_header_2 {label}, {const}, {border}, {dirs}")

VANILLA_HEADS: Table = Table(file="data/maps/attributes.asm", head=_CRYSTAL_HEAD, rows=())
POLISHED_HEADS: Table = Table(file="data/maps/attributes.asm", head=_CRYSTAL_HEAD, rows=())
PRISM_HEADS: Table = Table(file="maps/second_map_headers.asm", head=_PRISM_HEAD, rows=())
