"""Everything an adapter author imports, from one package.

`crystal_studio_sdk` re-exports the whole contract (`crystal_studio_sdk.contract`)
and the toolkit's `MacroLine`, so an adapter written with the SDK imports its
names from here. An adapter written without the SDK depends on
`crystal_studio_sdk.contract` alone, which imports only the toolkit and the
standard library.
"""

from __future__ import annotations

from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine

from .contract import (
    ADD, Action, ActionError, AddEntity, Attributes, BLOCKS, BLOCK_SECTIONS,
    Blocks, CLASSES, DIRECTIONS, DataPath, DeleteEntity, Diagnostic,
    EditEntity, Entity, EntityKind, EntitySchema, FACINGS, FISHGROUPS, FLAGS,
    Field, FieldName, FieldType, FieldValues, Form, GROUPS, Hack, ITEMS,
    Intent, KeepsCaches, LANDMARKS, Link, Lints, LoadedTree, MAPS, MOVEMENTS,
    MUSIC, MapConst, MapLabel, MapTables, Measured, Measures, Npc, PALETTES,
    PARTIES, PERMISSIONS, ParsedTree, PlayError, Plays, Prop, ReadOnlyTree,
    Reads, Ref, Refused, ResizeMap, Result, Rgb, Roof, SCRIPT_SECTIONS, SIGNS,
    SPRITES, SavedFile, Severity, Signpost, Sketch, Sketches, SourceText,
    Swatch, TILESETS, TIMES, TMHMS, TREES, TextPreview, TextRef, Trainer,
    TreePath, Trigger, UNSAID, Unreadable, Warp, WildMon, Writes, add_ref)

__all__ = ["ADD", "Action", "ActionError", "AddEntity", "Attributes", "BLOCKS",
           "BLOCK_SECTIONS", "Blocks", "CLASSES", "DIRECTIONS", "DataPath",
           "DeleteEntity", "Diagnostic", "EditEntity", "Entity", "EntityKind",
           "EntitySchema", "FACINGS", "FISHGROUPS", "FLAGS", "Field",
           "FieldName", "FieldType", "FieldValues", "Form", "GROUPS", "Hack",
           "ITEMS", "Intent", "KeepsCaches", "LANDMARKS", "Link", "Lints",
           "LoadedTree", "MAPS", "MOVEMENTS", "MUSIC", "MacroLine", "MapConst",
           "MapLabel", "MapTables", "Measured", "Measures", "Npc", "PALETTES",
           "PARTIES", "PERMISSIONS", "ParsedTree", "PlayError", "Plays",
           "Prop", "ReadOnlyTree", "Reads", "Ref", "Refused", "ResizeMap",
           "Result", "Rgb", "Roof", "SCRIPT_SECTIONS", "SIGNS", "SPRITES",
           "SavedFile", "Severity", "Signpost", "Sketch", "Sketches",
           "SourceText", "Swatch", "TILESETS", "TIMES", "TMHMS", "TREES",
           "TextPreview", "TextRef", "Trainer", "TreePath", "Trigger",
           "UNSAID", "Unreadable", "Warp", "WildMon", "Writes", "add_ref"]
