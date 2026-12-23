"""The four counted event lists of the pinned Prism tree, each declared as a `CountedTable`."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine  # noqa: E402
from crystal_studio_sdk.mappings.counted.counted_table import CountedTable  # noqa: E402

EventList = Literal["warp", "coord", "bg", "object"]

_EVENT_FILE: str = "maps/{label}.asm"
_EVENT_HEADER: str = "{label}_MapEventHeader"
_COUNT_LINE: MacroLine = MacroLine("db {count}")
_FILLER_LINE: MacroLine = MacroLine("db {first}, {second}")


def _declare_event_list(ordinal: int, *rows: str) -> CountedTable:
    shapes: tuple[MacroLine, ...] = tuple(MacroLine(pattern) for pattern in rows)
    return CountedTable(file=_EVENT_FILE, after_label=_EVENT_HEADER, count=_COUNT_LINE,
                        ordinal=ordinal, rows=shapes, filler=_FILLER_LINE)


PRISM_EVENT_LISTS: dict[EventList, CountedTable] = {
    "warp": _declare_event_list(0, "warp_def {y}, {x}, {warp_to}, {target}", "dummy_warp {y}, {x}"),
    "coord": _declare_event_list(1, "xy_trigger {scene}, {y}, {x}, {script}, {event?}"),
    "bg": _declare_event_list(2, "signpost {y}, {x}, {function}, {script}, {extra?}"),
    "object": _declare_event_list(
        3, "person_event {sprite}, {y}, {x}, {movement}, {ry}, {rx}, {hour}, {daytime}, {color}, "
           "{type}, {sight}, {arg12}, {arg13}, {arg14?}"),
}
