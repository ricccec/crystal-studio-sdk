"""The blocks files of the three pinned trees, each declared as an `IncludeTable`, and their map
scripts, each declared as a `FileSet`."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName  # noqa: E402
from crystal_studio_sdk.mappings.includes.file_set import FileSet  # noqa: E402
from crystal_studio_sdk.mappings.includes.include_table import IncludeTable  # noqa: E402

_SIZE_FIELD: FieldName = FieldName("blk_bytes")
_SECTION_FIELD: FieldName = FieldName("blk_section")
_CRYSTAL_BLOCKS_PATH: str = "data/maps/blocks.asm"
_BLOCK_DATA_LABEL: str = "{label}_BlockData"
_SCRIPT_SECTION_FIELD: FieldName = FieldName("script_section")
_SCRIPT_FILE: str = "maps/{label}.asm"
_CRYSTAL_SCRIPTS_PATH: str = "data/maps/scripts.asm"
_SCRIPT_HEADER_TEMPLATE: str = "{label}_MapScriptHeader:\n"

VANILLA_MAP_BLOCKS: IncludeTable = IncludeTable(
    file=_CRYSTAL_BLOCKS_PATH, label="{label}_Blocks", provides=_SIZE_FIELD,
    section_field=_SECTION_FIELD, new_file="maps/{label}.blk")
POLISHED_MAP_BLOCKS: IncludeTable = IncludeTable(
    file=_CRYSTAL_BLOCKS_PATH, label=_BLOCK_DATA_LABEL, provides=_SIZE_FIELD,
    section_field=_SECTION_FIELD, new_file="maps/{label}.ablk", built_suffix=".lzp",
    new_section=_BLOCK_DATA_LABEL)
PRISM_MAP_BLOCKS: IncludeTable = IncludeTable(
    file="maps/blockdata.asm", label=_BLOCK_DATA_LABEL, provides=_SIZE_FIELD,
    section_field=_SECTION_FIELD, new_file="maps/blk/{label}.ablk", built_suffix=".lz")

VANILLA_MAP_SCRIPTS: FileSet = FileSet(
    file=_SCRIPT_FILE, listing=_CRYSTAL_SCRIPTS_PATH, template="{label}_MapScripts:\n",
    section_field=_SCRIPT_SECTION_FIELD)
POLISHED_MAP_SCRIPTS: FileSet = FileSet(
    file=_SCRIPT_FILE, listing=_CRYSTAL_SCRIPTS_PATH, template=_SCRIPT_HEADER_TEMPLATE,
    section_field=_SCRIPT_SECTION_FIELD)
PRISM_MAP_SCRIPTS: FileSet = FileSet(
    file=_SCRIPT_FILE, listing="maps/map_scripts.asm", template=_SCRIPT_HEADER_TEMPLATE,
    section_field=_SCRIPT_SECTION_FIELD)
