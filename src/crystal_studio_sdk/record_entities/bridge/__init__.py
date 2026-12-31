"""Forms and actions of the contract, answered with class-built record actions.

A record action declares its fields and computes its edits from the tree on
disk. Here that is told as a form and as an action, and an intent is turned into
the question a writer's own methods answer.
"""

from .action import BridgedAction
from .forms import BridgedDeletion, BridgedForm
from .writes import BridgedWrites

__all__ = ["BridgedAction", "BridgedDeletion", "BridgedForm", "BridgedWrites"]
