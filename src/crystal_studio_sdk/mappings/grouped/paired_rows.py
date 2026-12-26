"""Finding the row of each of two paired lists that stands for one map."""

from __future__ import annotations

from dataclasses import replace
from typing import NamedTuple

from pret_toolkit.asmedit.linemodel.file_text import AsmPath
from pret_toolkit.asmedit.linemodel.line import Line
from pret_toolkit.asmedit.linemodel.macro_calls.macro_line import MacroLine
from pret_toolkit.asmedit.linemodel.macro_calls.names import FieldName, SourceText
from pret_toolkit.asmedit.linemodel.macro_calls.pattern import parse_pattern
from pret_toolkit.asmedit.linemodel.macro_calls.span import Span

from ...contract.files import ParsedTree
from ...contract.names import MapLabel
from ...contract.reads import Unreadable
from ..mapping import MAP_FIELD, MappedFields
from ..rows.row_reader import RowReader
from .row_groups import RowGroup, RowGroups

#: The field that holds the number of a map's group, counted from 1.
GROUP_FIELD: FieldName = FieldName("group")


class GroupCountsDiffer(Unreadable):
    """The two lists do not have the same number of groups, so no group has its pair."""


class GroupPair(NamedTuple):
    """The two groups standing at one place in their lists."""

    number: int                               # from 1
    by_position: RowGroup
    by_label: RowGroup


class NamedRow(NamedTuple):
    """The row that names a map, and where it stands."""

    pair: GroupPair
    row_index: int                            # among the rows of its group, from 0
    line: Line
    entry: MappedFields


class RowsNamingMap(NamedTuple):
    """What a search of the lists matched by label finds for one map."""

    found: list[NamedRow]                     # the rows that name the map
    unread_problems: list[str]                # of the rows that cannot be read, so name none


def build_row_reader(listing: RowGroups, map: MapLabel) -> RowReader:
    """The reader of one row of `listing`, as a row of `map`."""
    path: AsmPath = AsmPath(listing.file)
    return RowReader(path, map, (listing.row,), (), ())


def pair_groups(files: ParsedTree, by_position: RowGroups,
                by_label: RowGroups) -> tuple[GroupPair, ...]:
    position_groups: tuple[RowGroup, ...] = by_position.read_groups(files)
    label_groups: tuple[RowGroup, ...] = by_label.read_groups(files)
    if len(position_groups) != len(label_groups):
        raise GroupCountsDiffer(f"{by_position.file} has {len(position_groups)} groups and "
                                f"{by_label.file} has {len(label_groups)}")
    groups: zip[tuple[RowGroup, RowGroup]] = zip(position_groups, label_groups)
    return tuple(GroupPair(number, *both) for number, both in enumerate(groups, start=1))


def find_named_row(reader: RowReader, pairs: tuple[GroupPair, ...]) -> NamedRow:
    """The one row of the lists matched by label that names the reader's map."""
    naming: RowsNamingMap = search_rows_naming_map(reader, pairs)
    if not naming.found:
        unread_note: str = "".join(f"; {problem}" for problem in naming.unread_problems)
        raise Unreadable(f"{reader.path}: no row names the map {reader.map}{unread_note}")
    if len(naming.found) > 1:
        places: str = ", ".join(f"{reader.path}:{row.line.number}" for row in naming.found)
        raise Unreadable(f"the map {reader.map} is named by the rows {places}")
    return naming.found[0]


def search_rows_naming_map(reader: RowReader, pairs: tuple[GroupPair, ...]) -> RowsNamingMap:
    """The rows of the lists matched by label, read one by one, that name the reader's map."""
    found: list[NamedRow] = []
    unread: list[str] = []
    for pair in pairs:
        for row_index, line in enumerate(pair.by_label.rows):
            entry: MappedFields = reader.read_row(line)
            if entry.problem:
                unread.append(entry.problem)
            elif entry.values[MAP_FIELD] == reader.map:
                found.append(NamedRow(pair, row_index, line, entry))
    return RowsNamingMap(found, unread)


def describe_length_mismatch(pair: GroupPair, position_row: MacroLine,
                             label_row: MacroLine) -> str:
    """How the lengths of the two groups differ, empty when they do not."""
    positions: int = len(pair.by_position.rows)
    labels: int = len(pair.by_label.rows)
    if positions == labels:
        return ""
    position_word: str = parse_pattern(position_row.pattern).macro_name
    label_word: str = parse_pattern(label_row.pattern).macro_name
    return f"group {pair.number}: {positions} {position_word}, {labels} {label_word} rows"


def build_pair_entry(position_reader: RowReader, named: NamedRow) -> MappedFields:
    """The entry of the map: what its row and the row at the same place in the other list hold."""
    assert named.entry.variant is not None, "a row that names a map was read by a shape"
    mismatch: str = describe_length_mismatch(
        named.pair, position_reader.rows[0], named.entry.variant)
    if mismatch:
        return _build_unpaired_entry(named.entry, mismatch)
    positions: tuple[Line, ...] = named.pair.by_position.rows
    position: MappedFields = position_reader.read_row(positions[named.row_index])
    if position.problem:
        return _build_unpaired_entry(named.entry, position.problem)
    group_number: SourceText = SourceText(str(named.pair.number))
    values: dict[FieldName, SourceText] = {
        **position.values, **named.entry.values, GROUP_FIELD: group_number}
    spans: dict[FieldName, Span] = {**position.spans, **named.entry.spans}
    return replace(named.entry, values=values, spans=spans)


def _build_unpaired_entry(entry: MappedFields, problem: str) -> MappedFields:
    return replace(entry, values={}, spans={}, variant=None, problem=problem)
