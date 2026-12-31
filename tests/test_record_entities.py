#!/usr/bin/env python3
"""How a reader that answers with records answers with entities: each conversion rule.

The reader under test is `RecordEntityReads` over a fake that hands it records written here,
so every rule is asked of one record that shows it. An entity's values are read by the labels
of its schema's fields, and the expected strings are the ones the studio's tables show, with
an empty string where a table shows a dash for a missing value.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_record_entities.py
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import crystal_studio_sdk  # noqa: E402
import crystal_studio_sdk.contract as contract  # noqa: E402
from crystal_studio_sdk.contract import conformance  # noqa: E402
from crystal_studio_sdk.contract import (UNSAID, Attributes, Blocks, Entity,  # noqa: E402
                                         EntityKind, EntitySchema,
                                         FieldName, Link, MapConst, MapLabel, MapTables,
                                         Npc, Prop, Reads, Ref,
                                         Roof, Signpost, TextRef, Trainer, Trigger, Unreadable,
                                         Warp, WildMon)
from crystal_studio_sdk.contract.schema import Field  # noqa: E402

TestFn = Callable[[], None]
#: A kind's fields, each as its label and type.
FieldColumns = tuple[tuple[str, str], ...]
#: An entity's values under the labels of its schema's fields.
LabelledValues = dict[str, str]
#: One table's mons by time of day.
MonsByTime = dict[str, list[WildMon]]
#: A map's encounters as a record reader answers them, by table.
WildTables = dict[str, MonsByTime]

MAP_LABEL: MapLabel = MapLabel("TownA")
MAP_CONST: MapConst = MapConst("TOWN_A")
PAST_COUNT = "past the count byte"
FLOATING = "floating — not pinned to a bank"

#: Every kind the reader lists, in tab order: each field's label and type, in column order.
SCHEMAS: dict[str, FieldColumns] = {
    "map": tuple((label, "fixed") for label in (
        "Label", "Map id", "Group", "Size", "Blocks", "Tileset", "Permission", "Landmark",
        "Music", "Palette", "Fish group", "Phone service", "Border block",
        "Section: block data", "Section: script", "Section: secondary header")),
    "npc": (("#", "fixed"), ("y", "int"), ("x", "int"), ("sprite", "text"),
            ("movement", "text"), ("says", "text"), ("event flag", "text")),
    "trainer": (("#", "fixed"), ("y", "int"), ("x", "int"), ("sprite", "text"),
                ("class", "text"), ("party", "text"), ("sight", "int"),
                ("event flag", "text")),
    "prop": (("#", "fixed"), ("y", "int"), ("x", "int"), ("kind", "text"), ("what", "text"),
             ("qty", "int"), ("event flag", "text")),
    "warp": (("#", "fixed"), ("y", "int"), ("x", "int"), ("to map", "text"),
             ("their warp #", "text")),
    "sign": (("#", "fixed"), ("y", "int"), ("x", "int"), ("kind", "text"),
             ("points at", "text")),
    "trigger": (("#", "fixed"), ("scene", "text"), ("y", "int"), ("x", "int"),
                ("runs", "text")),
    "connection": (("direction", "text"), ("to map", "text"), ("coord", "int"),
                   ("offset", "int"), ("strip", "int"), ("delta", "fixed")),
    "roof": tuple((label, "fixed") for label in (
        "Group", "Roof", "Roof tiles", "Morn / day", "Nite", "⚠ source")),
    "wild_slot": tuple((label, "fixed") for label in (
        "table", "time", "#", "level", "species", "form")),
    "text": (("label", "fixed"), ("text", "lines")),
}

#: The fields an entity may be without. Every other field is required.
OPTIONAL: dict[str, set[str]] = {
    "map": {"Section: block data", "Section: script", "Section: secondary header"},
    "connection": {"coord", "strip", "delta"},
    "roof": {"Roof", "Roof tiles", "Morn / day", "Nite", "⚠ source"},
    "wild_slot": {"form"},
}

READ_ONLY = {"roof", "wild_slot"}
POSITIONED = ("npc", "trainer", "prop", "warp", "sign", "trigger")


_EXPECTED_FAILURES: dict[str, str] = {}


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_equal(actual: object, expected: object, what: str) -> None:
    need(actual == expected, f"{what} is {actual!r}, not {expected!r}")


# --------------------------------------------------------------------------- the fake

def build_tables(npcs: list[Npc] | None = None, trainers: list[Trainer] | None = None,
                 props: list[Prop] | None = None, signposts: list[Signpost] | None = None,
                 warps: list[Warp] | None = None,
                 triggers: list[Trigger] | None = None) -> MapTables:
    return MapTables(npcs=npcs or [], trainers=trainers or [], props=props or [],
                     signposts=signposts or [], warps=warps or [], triggers=triggers or [])


def build_attributes(**facts: Any) -> Attributes:
    return Attributes(label=MAP_LABEL, const=MAP_CONST, group=3, map_id=7, height=9,
                      width=10, **facts)


def build_blocks() -> Blocks:
    return Blocks(blocks=bytes(4), height=2, width=2, swatches=())


@dataclass
class Records:
    """What the fake knows of its one map."""
    tables: MapTables = field(default_factory=build_tables)
    attributes: Attributes = field(default_factory=build_attributes)
    connections: list[Link] = field(default_factory=list[Link])
    wild: WildTables = field(default_factory=dict[str, MonsByTime])
    roof: Roof | None = None
    geometry: Blocks = field(default_factory=build_blocks)
    texts: list[TextRef] = field(default_factory=list[TextRef])
    #: Why the event lists cannot be read, or "" when they can.
    tables_refusal: str = ""
    geometry_refusal: str = ""


class FakeRecords:
    """The record reads, over records written by a test."""

    def __init__(self, records: Records) -> None:
        self.records = records

    def maps(self) -> dict[str, str]:
        return {MAP_LABEL: MAP_CONST}

    def tables(self, label: str) -> MapTables:
        need_equal(label, MAP_LABEL, "the label `tables` was asked")
        if self.records.tables_refusal:
            raise Unreadable(self.records.tables_refusal)
        return self.records.tables

    def attributes(self, label: str, const: str) -> Attributes:
        need_equal((label, const), (MAP_LABEL, MAP_CONST), "what `attributes` was asked")
        return self.records.attributes

    def connections(self, const: str) -> list[Link]:
        need_equal(const, MAP_CONST, "the constant `connections` was asked")
        return self.records.connections

    def wild(self, const: str) -> WildTables:
        need_equal(const, MAP_CONST, "the constant `wild` was asked")
        return self.records.wild

    def roof(self, const: str) -> Roof | None:
        need_equal(const, MAP_CONST, "the constant `roof` was asked")
        return self.records.roof

    def texts(self, label: str) -> list[TextRef]:
        need_equal(label, MAP_LABEL, "the label `texts` was asked")
        return self.records.texts

    def geometry(self, label: str) -> Blocks:
        need_equal(label, MAP_LABEL, "the label `geometry` was asked")
        if self.records.geometry_refusal:
            raise Unreadable(self.records.geometry_refusal)
        return self.records.geometry


def fetch_record_entity_reads() -> type:
    package: str = "crystal_studio_sdk.record_entities"
    need(importlib.util.find_spec(package) is not None, f"{package} is not built yet")
    loaded: ModuleType = importlib.import_module(package)
    need(hasattr(loaded, "RecordEntityReads"),
         f"{package}.RecordEntityReads is not built yet")
    return cast(type, getattr(loaded, "RecordEntityReads"))


def build_reader(records: Records) -> Reads:
    bases: tuple[type, ...] = (FakeRecords, fetch_record_entity_reads())
    reader_class: Any = type("FakeReader", bases, {})
    return reader_class(records)


def list_entities(reader: Reads, kind: str) -> list[Entity]:
    return reader.list_entities(MAP_LABEL, EntityKind(kind))


def read_schema(reader: Reads, kind: str) -> EntitySchema:
    found: dict[str, EntitySchema] = {str(s.kind): s for s in reader.list_schemas()}
    need(kind in found, f"list_schemas has no schema for {kind!r}")
    return found[kind]


def label_values(reader: Reads, entity: Entity) -> LabelledValues:
    """The entity's values by field label, after checking they fit its schema."""
    kind: str = str(entity.kind)
    schema: EntitySchema = read_schema(reader, kind)
    names: set[FieldName] = {f.name for f in schema.fields}
    stray: set[FieldName] = set(entity.values) - names
    need(not stray, f"a {kind} entity holds fields its schema lacks: {stray}")
    missing: list[str] = [f.label for f in schema.fields
                          if f.required and f.name not in entity.values]
    need(not missing, f"a {kind} entity lacks required fields: {missing}")
    return {f.label: entity.values[f.name] for f in schema.fields if f.name in entity.values}


def show_entities(reader: Reads, kind: str) -> list[tuple[str, Ref, LabelledValues, str]]:
    """Each entity of the kind: its kind, ref, labelled values and warning."""
    return [(str(e.kind), e.ref, label_values(reader, e), e.warning)
            for e in list_entities(reader, kind)]


def list_values(reader: Reads, kind: str) -> list[LabelledValues]:
    return [values for _, _, values, _ in show_entities(reader, kind)]


# --------------------------------------------------------------------------- the reader

def test_a_record_reader_is_an_entity_reader() -> None:
    reader: object = cast(object, build_reader(Records()))
    need(isinstance(reader, Reads),
         "RecordEntityReads does not answer every question of Reads")


def test_the_maps_listed_are_the_catalog() -> None:
    reader: Reads = build_reader(Records())
    need_equal(reader.list_maps(), {MAP_LABEL: MAP_CONST}, "list_maps()")


def test_the_blocks_are_the_geometry_and_its_refusal_comes_out() -> None:
    records: Records = Records()
    need_equal(build_reader(records).read_blocks(MAP_LABEL), records.geometry,
               "read_blocks()")
    refusing: Reads = build_reader(Records(geometry_refusal="TownA.blk does not exist."))
    try:
        refusing.read_blocks(MAP_LABEL)
    except Unreadable as exc:
        need_equal(str(exc), "TownA.blk does not exist.", "the reason")
        return
    raise AssertionError("read_blocks answered for blocks that cannot be read")


# --------------------------------------------------------------------------- the schemas

@expected_failure("text is listed with the other kinds, last")
def test_eleven_kinds_are_listed_in_tab_order() -> None:
    schemas: tuple[EntitySchema, ...] = build_reader(Records()).list_schemas()
    answered: object = cast(object, schemas)
    need(isinstance(answered, tuple), f"list_schemas() is a {type(answered).__name__}")
    need_equal([str(s.kind) for s in schemas], list(SCHEMAS), "the kinds listed")


@expected_failure("text is listed with the other kinds, last")
def test_fields_are_labelled_and_ordered_as_the_studios_columns() -> None:
    reader: Reads = build_reader(Records())
    for kind, expected in SCHEMAS.items():
        fields: tuple[Field, ...] = read_schema(reader, kind).fields
        need_equal([f.label for f in fields], [label for label, _ in expected],
                   f"the labels of {kind}")
        need_equal(len({f.name for f in fields}), len(fields),
                   f"the number of distinct field names of {kind}")


@expected_failure("text is listed with the other kinds, last")
def test_each_field_has_its_type() -> None:
    reader: Reads = build_reader(Records())
    for kind, expected in SCHEMAS.items():
        found: list[tuple[str, str]] = [(f.label, str(f.type))
                                        for f in read_schema(reader, kind).fields]
        need_equal(found, list(expected), f"the types of {kind}")


@expected_failure("text is listed with the other kinds, last")
def test_only_the_fields_an_entry_may_be_without_are_optional() -> None:
    reader: Reads = build_reader(Records())
    for kind in SCHEMAS:
        optional: set[str] = {f.label for f in read_schema(reader, kind).fields
                              if not f.required}
        need_equal(optional, OPTIONAL.get(kind, set()), f"the optional fields of {kind}")


@expected_failure("text is listed with the other kinds, last")
def test_roofs_and_wild_slots_alone_are_read_only() -> None:
    reader: Reads = build_reader(Records())
    for kind in SCHEMAS:
        need_equal(read_schema(reader, kind).editable, kind not in READ_ONLY,
                   f"editable of {kind}")


@expected_failure("text is listed with the other kinds, last")
def test_the_six_kinds_standing_on_a_map_have_a_position() -> None:
    reader: Reads = build_reader(Records())
    for kind in SCHEMAS:
        need_equal(read_schema(reader, kind).has_position, kind in POSITIONED,
                   f"has_position of {kind}")


# --------------------------------------------------------------------- the event entries

def test_each_npc_is_an_entity_with_the_strings_the_table_shows() -> None:
    full: Npc = Npc("handle-a", 0, 4, 5, "GRAMPS", "STANDING_DOWN", "Hello", "-1")
    silent: Npc = Npc("handle-b", 1, 6, 7, "", "", "", "")
    reader: Reads = build_reader(Records(tables=build_tables(npcs=[full, silent])))
    need_equal(show_entities(reader, "npc"), [
        ("npc", Ref("npc", "handle-a"),
         {"#": "0", "y": "4", "x": "5", "sprite": "GRAMPS", "movement": "STANDING_DOWN",
          "says": "Hello", "event flag": "-1"}, ""),
        ("npc", Ref("npc", "handle-b"),
         {"#": "1", "y": "6", "x": "7", "sprite": "", "movement": "", "says": "",
          "event flag": ""}, ""),
    ], "the NPC entities")


def test_each_trainer_is_an_entity_with_empty_strings_for_what_it_lacks() -> None:
    full: Trainer = Trainer("t-a", 2, 4, 5, "LASS", "YOUNGSTER", "1", "3", "EVENT_BEAT")
    bare: Trainer = Trainer("t-b", 3, 6, 7, "LASS", "", "", "", "")
    reader: Reads = build_reader(Records(tables=build_tables(trainers=[full, bare])))
    need_equal(show_entities(reader, "trainer"), [
        ("trainer", Ref("trainer", "t-a"),
         {"#": "2", "y": "4", "x": "5", "sprite": "LASS", "class": "YOUNGSTER",
          "party": "1", "sight": "3", "event flag": "EVENT_BEAT"}, ""),
        ("trainer", Ref("trainer", "t-b"),
         {"#": "3", "y": "6", "x": "7", "sprite": "LASS", "class": "", "party": "",
          "sight": "", "event flag": ""}, ""),
    ], "the trainer entities")


def test_each_prop_is_an_entity_with_empty_strings_for_what_it_lacks() -> None:
    ball: Prop = Prop("p-a", 0, 1, 2, "itemball", "POTION", "2", "EVENT_BALL")
    rock: Prop = Prop("p-b", 1, 3, 4, "rock", "", "", "")
    reader: Reads = build_reader(Records(tables=build_tables(props=[ball, rock])))
    need_equal(show_entities(reader, "prop"), [
        ("prop", Ref("prop", "p-a"),
         {"#": "0", "y": "1", "x": "2", "kind": "itemball", "what": "POTION", "qty": "2",
          "event flag": "EVENT_BALL"}, ""),
        ("prop", Ref("prop", "p-b"),
         {"#": "1", "y": "3", "x": "4", "kind": "rock", "what": "", "qty": "",
          "event flag": ""}, ""),
    ], "the prop entities")


def test_each_sign_is_an_entity_whose_ref_names_a_signpost() -> None:
    sign: Signpost = Signpost("s-a", 0, 1, 2, "READ", "TownSign")
    blank: Signpost = Signpost("s-b", 1, 3, 4, "", "")
    reader: Reads = build_reader(Records(tables=build_tables(signposts=[sign, blank])))
    need_equal(show_entities(reader, "sign"), [
        ("sign", Ref("signpost", "s-a"),
         {"#": "0", "y": "1", "x": "2", "kind": "READ", "points at": "TownSign"}, ""),
        ("sign", Ref("signpost", "s-b"),
         {"#": "1", "y": "3", "x": "4", "kind": "", "points at": ""}, ""),
    ], "the sign entities")


def test_a_warp_is_numbered_from_one() -> None:
    door: Warp = Warp("w-a", 0, 1, 2, "ROUTE_29", "3")
    nowhere: Warp = Warp("w-b", 1, 3, 4, "", "")
    reader: Reads = build_reader(Records(tables=build_tables(warps=[door, nowhere])))
    need_equal(show_entities(reader, "warp"), [
        ("warp", Ref("warp", "w-a"),
         {"#": "1", "y": "1", "x": "2", "to map": "ROUTE_29", "their warp #": "3"}, ""),
        ("warp", Ref("warp", "w-b"),
         {"#": "2", "y": "3", "x": "4", "to map": "", "their warp #": ""}, ""),
    ], "the warp entities")


def test_each_trigger_is_an_entity_with_empty_strings_for_what_it_lacks() -> None:
    fires: Trigger = Trigger("x-a", 0, 1, 2, "$0", "TownScript")
    idle: Trigger = Trigger("x-b", 1, 3, 4, "$1", "")
    reader: Reads = build_reader(Records(tables=build_tables(triggers=[fires, idle])))
    need_equal(show_entities(reader, "trigger"), [
        ("trigger", Ref("trigger", "x-a"),
         {"#": "0", "scene": "$0", "y": "1", "x": "2", "runs": "TownScript"}, ""),
        ("trigger", Ref("trigger", "x-b"),
         {"#": "1", "scene": "$1", "y": "3", "x": "4", "runs": ""}, ""),
    ], "the trigger entities")


def test_a_coordinate_that_is_not_a_number_is_empty() -> None:
    npc: Npc = Npc("h", 0, None, None, "GRAMPS", "STILL", "", "")
    reader: Reads = build_reader(Records(tables=build_tables(npcs=[npc])))
    values: list[LabelledValues] = list_values(reader, "npc")
    need_equal([(v["y"], v["x"]) for v in values], [("", "")], "the coordinates")


def test_an_entry_past_the_count_byte_carries_a_warning() -> None:
    tables: MapTables = build_tables(
        npcs=[Npc("n", 0, 1, 1, "", "", "", ""),
              Npc("n2", 1, 1, 1, "", "", "", "", undeclared=True)],
        trainers=[Trainer("t", 0, 1, 1, "", "", "", "", "", undeclared=True)],
        props=[Prop("p", 0, 1, 1, "", "", "", "", undeclared=True)],
        signposts=[Signpost("s", 0, 1, 1, "", "", undeclared=True)],
        warps=[Warp("w", 0, 1, 1, "", "", undeclared=True)],
        triggers=[Trigger("x", 0, 1, 1, "", "", undeclared=True)])
    reader: Reads = build_reader(Records(tables=tables))
    found: dict[str, list[str]] = {
        kind: [e.warning for e in list_entities(reader, kind)] for kind in POSITIONED}
    need_equal(found, {"npc": ["", PAST_COUNT], "trainer": [PAST_COUNT],
                       "prop": [PAST_COUNT], "warp": [PAST_COUNT], "sign": [PAST_COUNT],
                       "trigger": [PAST_COUNT]}, "the warnings")
    numbers: list[str] = [v["#"] for v in list_values(reader, "npc")]
    need_equal(numbers, ["0", "1"], "the numbers, which the warning leaves unmarked")


def test_lists_that_cannot_be_read_are_refused_and_the_rest_still_answers() -> None:
    records: Records = Records(tables_refusal="TownA.asm has no event header",
                               connections=[Link("north", "ROUTE_29", 0)],
                               wild={"grass": {"day": [WildMon(2, "PIDGEY")]}},
                               roof=Roof(group=3))
    reader: Reads = build_reader(records)
    for kind in POSITIONED:
        try:
            found: list[Entity] = list_entities(reader, kind)
        except Unreadable as exc:
            need_equal(str(exc), "TownA.asm has no event header", f"the reason for {kind}")
            continue
        raise AssertionError(f"list_entities answered {found!r} for unreadable {kind}")
    for kind in ("map", "connection", "roof", "wild_slot"):
        need_equal(len(list_entities(reader, kind)), 1, f"the number of {kind} entities")


def test_each_block_of_dialogue_is_a_text_entity() -> None:
    blocks: list[TextRef] = [
        TextRef(label=".Talk", owner="TownScript", lineno=10, prose="Hi", box="speech"),
        TextRef(label=".Talk", owner="TownScript", lineno=20, prose="Bye\nnow", box="speech"),
        TextRef(label="TownSign", owner="TownSign", lineno=30, prose="TOWN", box="sign")]
    records: Records = Records(texts=blocks)
    reader: Reads = build_reader(records)
    try:
        found: list[Entity] = list_entities(reader, "text")
    except ValueError as exc:
        raise AssertionError(f"text is not read: {exc}") from exc
    need_equal([(str(e.kind), e.ref, dict(e.values), e.warning) for e in found], [
        ("text", Ref("text", ("TownScript", ".Talk", 10)),
         {"label": ".Talk", "text": "Hi"}, ""),
        ("text", Ref("text", ("TownScript", ".Talk", 20)),
         {"label": ".Talk", "text": "Bye\nnow"}, ""),
        ("text", Ref("text", ("TownSign", "TownSign", 30)),
         {"label": "TownSign", "text": "TOWN"}, ""),
    ], "the text entities")


def test_every_kind_but_the_map_s_own_can_be_deleted() -> None:
    records: Records = Records()
    reader: Reads = build_reader(records)
    kinds: tuple[str, ...] = ("map", *POSITIONED, "connection")
    found: dict[str, object] = {
        kind: getattr(read_schema(reader, kind), "deletable", None) for kind in kinds}
    need_equal(found, {kind: kind != "map" for kind in kinds}, "deletable by kind")


# --------------------------------------------------------------------------- the edges

def test_connections_are_sorted_and_lack_what_the_source_does_not_write() -> None:
    links: list[Link] = [Link("west", "ROUTE_30", -5), Link("north", "ROUTE_29", 0)]
    reader: Reads = build_reader(Records(connections=links))
    need_equal(show_entities(reader, "connection"), [
        ("connection", Ref("connection", key="north"),
         {"direction": "north", "to map": "ROUTE_29", "offset": "0"}, ""),
        ("connection", Ref("connection", key="west"),
         {"direction": "west", "to map": "ROUTE_30", "offset": "-5"}, ""),
    ], "the connection entities")


def test_a_connection_carries_the_columns_the_source_writes() -> None:
    links: list[Link] = [Link("east", "A", offset=2, coord=7, strip=9),
                         Link("north", "B", offset=4, coord=1, strip=9),
                         Link("south", "C", offset=3, coord=3, strip=9),
                         Link("west", "D", offset=1, coord=0)]
    reader: Reads = build_reader(Records(connections=links))
    need_equal(list_values(reader, "connection"), [
        {"direction": "east", "to map": "A", "coord": "7", "offset": "2", "strip": "9",
         "delta": "+5"},
        {"direction": "north", "to map": "B", "coord": "1", "offset": "4", "strip": "9",
         "delta": "-3"},
        {"direction": "south", "to map": "C", "coord": "3", "offset": "3", "strip": "9",
         "delta": "+0"},
        {"direction": "west", "to map": "D", "coord": "0", "offset": "1", "delta": "-1"},
    ], "the connection values")


# --------------------------------------------------------------------------- wild slots

def test_each_wild_mon_is_a_slot_that_names_its_table_and_time() -> None:
    wild: WildTables = {
        "grass": {"morn": [WildMon(2, "PIDGEY"), WildMon(3, "RATTATA", "ALOLAN")],
                  "day": [WildMon(4, "HOOTHOOT")]},
        "water": {"any": [WildMon(20, "TENTACOOL")]},
    }
    reader: Reads = build_reader(Records(wild=wild))
    ref: Ref = Ref("wild_slot")
    need_equal(show_entities(reader, "wild_slot"), [
        ("wild_slot", ref, {"table": "grass", "time": "morn", "#": "1", "level": "2",
                            "species": "PIDGEY"}, ""),
        ("wild_slot", ref, {"table": "grass", "time": "morn", "#": "2", "level": "3",
                            "species": "RATTATA", "form": "ALOLAN"}, ""),
        ("wild_slot", ref, {"table": "grass", "time": "day", "#": "1", "level": "4",
                            "species": "HOOTHOOT"}, ""),
        ("wild_slot", ref, {"table": "water", "time": "any", "#": "1", "level": "20",
                            "species": "TENTACOOL"}, ""),
    ], "the wild slot entities")


# --------------------------------------------------------------------------- the map

def test_the_map_is_one_entity_with_the_strings_of_the_attributes_table() -> None:
    attributes: Attributes = build_attributes(
        tileset="TILESET_JOHTO", permission="TOWN", landmark="NEW_BARK_TOWN",
        music="MUSIC_NEW_BARK", palette="PALETTE_AUTO", fishgroup="FISHGROUP_SHORE",
        phone="1", border_block="$5", blk="maps/TownA.blk",
        banks={"block data": "$2A   in “Blocks”", "script": "",
               "secondary header": "$25   in “Headers”"})
    reader: Reads = build_reader(Records(attributes=attributes))
    need_equal(show_entities(reader, "map"), [("map", Ref("map"), {
        "Label": "TownA", "Map id": "TOWN_A", "Group": "3  (map 7 within it)",
        "Size": "9 × 10 blocks", "Blocks": "maps/TownA.blk", "Tileset": "TILESET_JOHTO",
        "Permission": "TOWN", "Landmark": "NEW_BARK_TOWN", "Music": "MUSIC_NEW_BARK",
        "Palette": "PALETTE_AUTO", "Fish group": "FISHGROUP_SHORE", "Phone service": "1",
        "Border block": "$5", "Section: block data": "$2A   in “Blocks”",
        "Section: script": FLOATING, "Section: secondary header": "$25   in “Headers”",
    }, "")], "the map entity")


def test_a_header_value_the_source_does_not_say_is_empty() -> None:
    attributes: Attributes = build_attributes(phone=UNSAID)
    reader: Reads = build_reader(Records(attributes=attributes))
    need_equal(list_values(reader, "map"), [{
        "Label": "TownA", "Map id": "TOWN_A", "Group": "3  (map 7 within it)",
        "Size": "9 × 10 blocks", "Blocks": "", "Tileset": "", "Permission": "",
        "Landmark": "", "Music": "", "Palette": "", "Fish group": "", "Phone service": "",
        "Border block": "",
    }], "the values of a map that says nothing")


# --------------------------------------------------------------------------- the roof

def test_a_map_in_no_roof_group_has_no_roof_entity() -> None:
    reader: Reads = build_reader(Records(roof=None))
    need_equal(list_entities(reader, "roof"), [], "the roof entities")


def test_a_roof_is_one_entity_with_the_rows_of_the_roof_table() -> None:
    roof: Roof = Roof(group=3, tiles=1, tile_file="gfx/roofs/1.png",
                      colors=("#000001", "#000002", "#000003", "#000004"), mislabelled=0)
    reader: Reads = build_reader(Records(roof=roof))
    need_equal(show_entities(reader, "roof"), [("roof", Ref("roof"), {
        "Group": "3", "Roof tiles": "gfx/roofs/1.png", "Morn / day": "#000001   #000002",
        "Nite": "#000003   #000004",
        "⚠ source": "roofs.asm comments this byte '; group 0', but the engine reads it "
                    "for group 3 (LoadMapGroupRoof indexes by wMapGroup, no offset).",
    }, "")], "the roof entity")


def test_a_roof_the_source_cannot_supply_says_why() -> None:
    cases: list[tuple[Roof, LabelledValues]] = [
        (Roof(group=4), {"Group": "4", "Roof": "none — MapGroupRoofs says -1 for this group"}),
        (Roof(group=4, tiles=6),
         {"Group": "4", "Roof tiles": "roof 6, which has no file behind it"}),
        (Roof(group=40, past_end=True, entries=28),
         {"Group": "40",
          "Roof": "group 40 is past the end of MapGroupRoofs, which has 28 entries. The "
                  "engine still indexes it, so it reads whatever assembles after the table."}),
    ]
    for roof, expected in cases:
        reader: Reads = build_reader(Records(roof=roof))
        need_equal(list_values(reader, "roof"), [expected], f"the values of {roof}")


# --------------------------------------------------------------------------- what Reads asks

#: The questions of a mounted tree's reader.
QUESTIONS = ["list_entities", "list_maps", "list_schemas", "read_blocks", "texts"]


def test_reads_asks_for_entities_blocks_and_texts_alone() -> None:
    reads: type = getattr(contract, "Reads")
    asked: list[str] = conformance.protocol_methods(reads)
    need_equal(asked, QUESTIONS, "what Reads asks")


def test_a_reader_answering_those_questions_alone_is_a_reads() -> None:
    class Answering:
        def list_maps(self) -> dict[MapLabel, MapConst]: return {}
        def list_schemas(self) -> tuple[EntitySchema, ...]: return ()
        def list_entities(self, map: MapLabel, kind: EntityKind) -> list[Entity]: return []
        def read_blocks(self, map: MapLabel) -> Blocks: return build_blocks()
        def texts(self, label: str) -> list[object]: return []

    reads: type = getattr(contract, "Reads")
    reader: Answering = Answering()
    problems: list[conformance.Problem] = conformance.check_protocol(reader, reads)
    need_equal([str(p) for p in problems], [], "what a reader of entities lacks of Reads")
    need(isinstance(reader, reads), "a reader of entities is not a Reads")


def test_a_record_entity_reader_declares_reads() -> None:
    reads: type = getattr(contract, "Reads")
    bases: tuple[type, ...] = fetch_record_entity_reads().__mro__
    need(reads in bases, f"Reads is not among {[base.__name__ for base in bases]}")


def test_there_is_no_reader_of_entities_beside_reads() -> None:
    for package in (contract, crystal_studio_sdk):
        need(not hasattr(package, "EntityReads"),
             f"{package.__name__}.EntityReads is still there")
        need("EntityReads" not in package.__all__,
             f"{package.__name__}.__all__ still names EntityReads")


@expected_failure("text is a kind to edit, off the grid and never removed")
def test_text_is_edited_never_deleted_and_stands_on_no_tile() -> None:
    reader: Reads = build_reader(Records())
    schema: EntitySchema = read_schema(reader, "text")
    found: tuple[bool, bool, bool] = (schema.editable, schema.deletable,
                                      schema.has_position)
    need_equal(found, (True, False, False), "editable, deletable and placed")


# --------------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order."""
    return [(name, cast(TestFn, fn)) for name, fn in list(globals().items())
            if name.startswith("test_") and callable(fn)]


def main(argv: list[str]) -> int:
    run_markers_ignored: bool = "--runxfail" in argv
    unexpected: int = 0
    for name, fn in collect_tests():
        reason: str | None = _EXPECTED_FAILURES.get(name)
        marked: bool = reason is not None and not run_markers_ignored
        try:
            fn()
        except AssertionError as exc:
            if marked:
                print(f"  ok   {name} (expected failure: {reason})")
            else:
                print(f"  FAIL {name}: {exc}")
                unexpected += 1
            continue
        except Exception as exc:
            print(f"  FAIL {name}: {type(exc).__name__}: {exc}")
            unexpected += 1
            continue
        if marked:
            print(f"  FAIL {name}: passes while marked as an expected failure; "
                  "remove its expected_failure decorator")
            unexpected += 1
        else:
            print(f"  ok   {name}")
    print(f"\n{'FAILURES: ' + str(unexpected) if unexpected else 'all ok'}")
    return 1 if unexpected else 0


if __name__ == "__main__":
    exit_code: int = main(sys.argv[1:])
    raise SystemExit(exit_code)
