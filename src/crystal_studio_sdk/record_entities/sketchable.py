"""The shape of a change that can draw itself."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class Sketchable(Protocol):
    # Untyped on purpose: the value is the adapter's own record, so naming its
    # type here would be importing an adapter.
    def sketch(self, root: Path) -> Any: ...
