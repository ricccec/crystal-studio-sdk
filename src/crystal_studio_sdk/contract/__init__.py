"""What an IDE and a hack adapter must agree on before either can be written.

The noun list, the question list, and the copy of a tree's files that one side
holds and the other reads (:mod:`.files`), which is the one thing here that
reads a tree's files. Nothing here writes to disk or draws anything: it exists
to be *pointed at*, so that the two sides depend on it instead of on each other.
Read it in one sitting — that is the size it is meant to be.

Besides the copy there are two halves. The **nouns** are what a Gen-2 map is
made of: the six lists of things standing on it (:mod:`.events`), the header,
its edges and its roof (:mod:`.attributes`), its shape (:mod:`.blocks`), its
encounters (:mod:`.wild`), its dialogue (:mod:`.dialogue`), and the opaque handle
that names any one of them (:mod:`.ref`). Any one of those can also be told as an
**entity**: its kind and its field values (:mod:`.entity`), under a schema that
says which fields a kind has (:mod:`.schema`). Writing is said the same way:
what someone means to do (:mod:`.intent`), the form for it (:mod:`.form`) and
the change it submits (:mod:`.action`). The **questions** are the capabilities
an adapter declares.

A capability an adapter does not implement degrades to *absence* on the other
side — no lint panel, no boot key, no edit forms. Never a crash, and never an
`if <hack name>`.

Beyond the standard library this package imports only `pret_toolkit.shared`,
where facts such as a coordinate tile and a colour already live because they are
Gen-2's, and the toolkit's line model: what a parsed file, its lines and a macro
line's names are. That library cannot depend on this one without turning the
arrow round.
"""

from __future__ import annotations

from .action import Action, ActionError, Result
from .attributes import UNSAID, Attributes, Link, Roof
from .blocks import Blocks, Rgb, Sketch, Swatch
from .choices import (BLOCK_SECTIONS, BLOCKS, CLASSES, DIRECTIONS,
                      FACINGS, FISHGROUPS, FLAGS, GROUPS, ITEMS,
                      LANDMARKS, MAPS, MOVEMENTS, MUSIC, PALETTES,
                      PARTIES, PERMISSIONS, SCRIPT_SECTIONS, SIGNS,
                      SPRITES, TILESETS, TIMES, TMHMS, TREES)
from .diagnostic import Diagnostic, Severity
from .dialogue import Measured, TextPreview, TextRef
from .entity import Entity
from .events import MapTables, Npc, Prop, Signpost, Trainer, Trigger, Warp
from .files import (DataPath, LoadedTree, ParsedTree, ReadOnlyTree,
                    SavedFile, TreePath)
from .form import Form
from .hack import Hack
from .intent import AddEntity, DeleteEntity, EditEntity, Intent, ResizeMap
from .lints import Lints
from .names import (EntityKind, FieldName, FieldValues, MapConst, MapLabel,
                    SourceText)
from .plays import PlayError, Plays
from .reads import Measures, Reads, Sketches, Unreadable
from .ref import ADD, Ref, add_ref
from .schema import EntitySchema, Field, FieldType
from .wild import WildMon
from .writes import KeepsCaches, Refused, Writes

__all__ = ["ADD", "Action", "ActionError", "AddEntity", "Attributes", "BLOCKS",
           "BLOCK_SECTIONS", "Blocks", "CLASSES", "DIRECTIONS", "DataPath",
           "DeleteEntity", "Diagnostic", "EditEntity", "Entity", "EntityKind",
           "EntitySchema", "FACINGS", "FISHGROUPS", "FLAGS", "Field",
           "FieldName", "FieldType", "FieldValues", "Form", "GROUPS", "Hack",
           "ITEMS", "Intent", "KeepsCaches", "LANDMARKS", "Link", "Lints",
           "LoadedTree", "MAPS", "MOVEMENTS", "MUSIC", "MapConst", "MapLabel",
           "MapTables", "Measured", "Measures", "Npc", "PALETTES", "PARTIES",
           "PERMISSIONS", "ParsedTree", "PlayError", "Plays", "Prop",
           "ReadOnlyTree", "Reads", "Ref", "Refused", "ResizeMap", "Result",
           "Rgb", "Roof", "SCRIPT_SECTIONS", "SIGNS", "SPRITES", "SavedFile",
           "Severity", "Signpost", "Sketch", "Sketches", "SourceText",
           "Swatch", "TILESETS", "TIMES", "TMHMS", "TREES", "TextPreview",
           "TextRef", "Trainer", "TreePath", "Trigger", "UNSAID", "Unreadable",
           "Warp", "WildMon", "Writes", "add_ref"]
