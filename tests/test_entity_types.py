#!/usr/bin/env python3
"""The types that describe a map's entities: what a kind's rows hold, one entity, and the reader.

A record is checked for its fields, their types and their defaults, and for refusing to be
changed once built. The reader protocol is checked for its four questions and their
signatures. The names of these types and of the reader are checked at
`crystal_studio_sdk.contract` and at the SDK's top.

Each test marked `expected_failure` must fail on its own assertion (a name that is not built
yet is asserted, not imported), and a test that passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_entity_types.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_entity_types.py --runxfail
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from collections.abc import Callable
from dataclasses import MISSING, FrozenInstanceError, fields, is_dataclass
from enum import StrEnum
from pathlib import Path
from types import ModuleType
from typing import Any, cast, get_type_hints

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import crystal_studio_sdk  # noqa: E402
import crystal_studio_sdk.contract  # noqa: E402
from crystal_studio_sdk.contract import Blocks, MapLabel, Reads, Ref  # noqa: E402
from pret_toolkit.asmedit.linemodel.macro_calls import names as toolkit_names  # noqa: E402

SDK: ModuleType = crystal_studio_sdk
CONTRACT: ModuleType = crystal_studio_sdk.contract

TestFn = Callable[[], None]
#: A record field's name and its default, `MISSING` where it has none.
FieldDefaults = list[tuple[str, object]]
#: Each parameter's name and type in order, then `return`.
Signature = list[tuple[str, object]]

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


def fetch_contract_name(module: str, name: str) -> Any:
    """`name` of the contract's module `module`, asserted to exist."""
    full: str = f"crystal_studio_sdk.contract.{module}"
    need(importlib.util.find_spec(full) is not None, f"{full} is not built yet")
    loaded: ModuleType = importlib.import_module(full)
    need(hasattr(loaded, name), f"{full}.{name} is not built yet")
    return getattr(loaded, name)


def need_record(record: Any, defaults: FieldDefaults, types: dict[str, object]) -> None:
    """`record` is a dataclass with these fields in this order, these defaults and these types."""
    name: str = record.__name__
    need(is_dataclass(record), f"{name} is not a dataclass")
    found: FieldDefaults = [(f.name, f.default) for f in fields(record)]
    need_equal(found, defaults, f"the fields of {name} and their defaults")
    found_types: dict[str, object] = get_type_hints(record)
    need_equal(found_types, types, f"the types of {name}")


def need_frozen(value: object, attribute: str, replacement: object) -> None:
    what: str = f"{type(value).__name__}.{attribute}"
    before: object = getattr(value, attribute)
    try:
        setattr(value, attribute, replacement)
    except FrozenInstanceError:
        need_equal(getattr(value, attribute), before, f"{what} after a refused change")
        return
    raise AssertionError(f"{what} could be changed after it was built")


def build_field() -> Any:
    field_record: Any = fetch_contract_name("schema", "Field")
    field_type: Any = fetch_contract_name("schema", "FieldType")
    name: toolkit_names.FieldName = toolkit_names.FieldName("sprite")
    return field_record(name, "Sprite", field_type.TEXT)


def build_schema() -> Any:
    schema: Any = fetch_contract_name("schema", "EntitySchema")
    kind: Any = fetch_contract_name("names", "EntityKind")
    schema_fields: tuple[Any, ...] = (build_field(),)
    return schema(kind.NPC, schema_fields, True)


def build_entity() -> Any:
    entity: Any = fetch_contract_name("entity", "Entity")
    kind: Any = fetch_contract_name("names", "EntityKind")
    ref: Ref = Ref("npc", 0)
    values: toolkit_names.FieldValues = {
        toolkit_names.FieldName("sprite"): toolkit_names.SourceText("GRAMPS")}
    return entity(kind.NPC, ref, values)


# --------------------------------------------------------------------------- names

@expected_failure("a map's constant is a string type of its own")
def test_a_map_constant_is_a_string_type_of_its_own() -> None:
    map_const: Any = fetch_contract_name("names", "MapConst")
    need_equal(getattr(map_const, "__supertype__", None), str, "what MapConst is made of")
    need_equal(map_const.__name__, "MapConst", "the name of MapConst")


@expected_failure("the kinds of entity are a fixed list of eleven strings")
def test_the_kinds_of_entity_are_eleven_fixed_strings() -> None:
    kind: Any = fetch_contract_name("names", "EntityKind")
    need(issubclass(kind, StrEnum), "EntityKind is not a StrEnum")
    found: dict[str, str] = {member.name: member.value for member in kind}
    need_equal(found, {
        "MAP": "map", "NPC": "npc", "TRAINER": "trainer", "PROP": "prop", "SIGN": "sign",
        "WARP": "warp", "TRIGGER": "trigger", "CONNECTION": "connection",
        "WILD_SLOT": "wild_slot", "ROOF": "roof", "TEXT": "text",
    }, "the members of EntityKind")


@expected_failure("the contract names a field and its value with the toolkit's own types")
def test_the_names_of_a_field_and_its_value_are_the_toolkits_own() -> None:
    for name in ("FieldName", "SourceText", "FieldValues"):
        found: object = fetch_contract_name("names", name)
        need(found is getattr(toolkit_names, name),
             f"contract.names.{name} is {found!r}, not the toolkit's own object")


# --------------------------------------------------------------------------- schemas

@expected_failure("a field's type is one of the five boxes a form draws")
def test_a_field_type_is_one_of_five_boxes() -> None:
    field_type: Any = fetch_contract_name("schema", "FieldType")
    need(issubclass(field_type, StrEnum), "FieldType is not a StrEnum")
    found: dict[str, str] = {member.name: member.value for member in field_type}
    need_equal(found, {"INT": "int", "TEXT": "text", "CHOICE": "choice", "LINES": "lines",
                       "FIXED": "fixed"}, "the members of FieldType")


@expected_failure("a field has a name, a label and a type, and is required unless it says not")
def test_a_field_is_required_unless_it_says_otherwise() -> None:
    field_record: Any = fetch_contract_name("schema", "Field")
    field_type: Any = fetch_contract_name("schema", "FieldType")
    need_record(field_record,
                [("name", MISSING), ("label", MISSING), ("type", MISSING), ("required", True)],
                {"name": toolkit_names.FieldName, "label": str, "type": field_type,
                 "required": bool})


@expected_failure("a field cannot be changed after it is built")
def test_a_field_cannot_be_changed_after_it_is_built() -> None:
    field: Any = build_field()
    need_frozen(field, "label", "Other")


@expected_failure("a schema holds a kind, its fields, whether it has a position and is editable")
def test_a_schema_says_its_kind_fields_position_and_whether_it_is_editable() -> None:
    schema: Any = fetch_contract_name("schema", "EntitySchema")
    field_record: Any = fetch_contract_name("schema", "Field")
    kind: Any = fetch_contract_name("names", "EntityKind")
    need_record(schema,
                [("kind", MISSING), ("fields", MISSING), ("has_position", MISSING),
                 ("editable", True)],
                {"kind": kind, "fields": tuple[field_record, ...], "has_position": bool,
                 "editable": bool})


@expected_failure("a schema is editable unless it says otherwise")
def test_a_schema_is_editable_unless_it_says_otherwise() -> None:
    schema: Any = build_schema()
    need_equal(schema.editable, True, "editable of a schema that does not say")


@expected_failure("a schema cannot be changed after it is built")
def test_a_schema_cannot_be_changed_after_it_is_built() -> None:
    schema: Any = build_schema()
    need_frozen(schema, "editable", False)


# --------------------------------------------------------------------------- entities

@expected_failure("an entity holds a kind, a ref and values, and may hold problems and a warning")
def test_an_entity_holds_its_kind_ref_values_problems_and_warning() -> None:
    entity: Any = fetch_contract_name("entity", "Entity")
    kind: Any = fetch_contract_name("names", "EntityKind")
    need_record(entity,
                [("kind", MISSING), ("ref", MISSING), ("values", MISSING), ("problems", ()),
                 ("warning", "")],
                {"kind": kind, "ref": Ref, "values": toolkit_names.FieldValues,
                 "problems": tuple[str, ...], "warning": str})


@expected_failure("an entity has no problem and no warning unless it is given one")
def test_an_entity_has_no_problem_and_no_warning_unless_given_one() -> None:
    entity: Any = build_entity()
    need_equal(entity.problems, (), "problems of an entity that was given none")
    need_equal(entity.warning, "", "warning of an entity that was given none")


@expected_failure("an entity cannot be changed after it is built")
def test_an_entity_cannot_be_changed_after_it_is_built() -> None:
    entity: Any = build_entity()
    need_frozen(entity, "warning", "past the count byte")


# --------------------------------------------------------------------------- the reader

def list_public_methods(protocol: type) -> set[str]:
    return {name for name, value in vars(protocol).items()
            if not name.startswith("_") and callable(value)}


@expected_failure("the entity reader asks four questions, and the map reader nine")
def test_the_entity_reader_asks_four_questions_and_reads_asks_nine() -> None:
    reader: Any = fetch_contract_name("reads", "EntityReads")
    need(getattr(reader, "_is_protocol", False), "EntityReads is not a Protocol")
    asked: set[str] = list_public_methods(reader)
    need_equal(asked, {"list_maps", "list_schemas", "list_entities", "read_blocks"},
               "what EntityReads asks")
    reads_asked: set[str] = list_public_methods(Reads)
    need_equal(reads_asked,
               {"maps", "parses", "connections", "tables", "attributes", "geometry", "wild",
                "roof", "texts"},
               "what Reads asks")


@expected_failure("each question of the entity reader takes and returns the contract's types")
def test_each_question_of_the_entity_reader_has_its_signature() -> None:
    reader: Any = fetch_contract_name("reads", "EntityReads")
    kind: Any = fetch_contract_name("names", "EntityKind")
    map_const: Any = fetch_contract_name("names", "MapConst")
    schema: Any = fetch_contract_name("schema", "EntitySchema")
    entity: Any = fetch_contract_name("entity", "Entity")
    expected: dict[str, Signature] = {
        "list_maps": [("return", dict[MapLabel, map_const])],
        "list_schemas": [("return", tuple[schema, ...])],
        "list_entities": [("map", MapLabel), ("kind", kind), ("return", list[entity])],
        "read_blocks": [("map", MapLabel), ("return", Blocks)],
    }
    for name, signature in expected.items():
        need(hasattr(reader, name), f"EntityReads.{name} is not built yet")
        hints: dict[str, object] = get_type_hints(getattr(reader, name))
        found: Signature = list(hints.items())
        need_equal(found, signature, f"the signature of EntityReads.{name}")


# --------------------------------------------------------------------------- exports

#: Each name of the entity types and their reader that the contract exports, by the module
#: that defines it. `schema.Field` is not one of them: `contract.Field` is the form field.
EXPORTED: dict[str, str] = {
    "MapConst": "names", "EntityKind": "names", "FieldName": "names", "SourceText": "names",
    "FieldValues": "names", "FieldType": "schema", "EntitySchema": "schema",
    "Entity": "entity", "EntityReads": "reads",
}


@expected_failure("the entity names are at the contract and the SDK's top, Field the form's")
def test_entity_names_are_at_the_contract_and_the_sdk_top_and_field_is_the_forms() -> None:
    for name, module in EXPORTED.items():
        defined: object = fetch_contract_name(module, name)
        for package in (CONTRACT, SDK):
            where: str = f"{package.__name__}.{name}"
            need(getattr(package, name, None) is defined,
                 f"{where} is not the object of contract.{module}")
            need(name in package.__all__, f"{where} is missing from __all__")
    form_field: object = fetch_contract_name("action", "Field")
    for package in (CONTRACT, SDK):
        need(getattr(package, "Field", None) is form_field,
             f"{package.__name__}.Field is not the form field")


# --------------------------------------------------------------------------- runner

def collect_tests() -> list[tuple[str, TestFn]]:
    """Every module-level `test_*` function in definition order, marked or not."""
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
