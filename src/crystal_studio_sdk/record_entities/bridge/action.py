"""A record action, told as the contract's action."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ...contract import Action, MapLabel, ParsedTree, Result
from ..action import RecordAction
from ..sketchable import Sketchable


class BridgedAction(Action, Sketchable):
    def __init__(self, action: RecordAction, root: Path) -> None:
        self._action = action
        self._root = root

    def describe_change(self) -> str:
        return self._action.describe()

    def compute_edits(self, tree: ParsedTree) -> Result:
        """Computed from the files under the root, whatever `tree` holds."""
        result: Result = self._action.run(self._root)
        selected: str | None = self._action.selects()
        if selected is None:
            return result
        return replace(result, select_map=MapLabel(selected))

    def sketch(self, root: Path) -> Any:
        return self._action.sketch(root)
