"""Answers the contract for adapters that hold records and class-built actions:
entities for a reader, forms for a writer."""

from .action import RecordAction, RecordField
from .bridge import BridgedForm, BridgedWrites
from .reads import RecordEntityReads
from .sketchable import Sketchable

__all__ = ["BridgedForm", "BridgedWrites", "RecordAction", "RecordEntityReads",
           "RecordField", "Sketchable"]
