#!/usr/bin/env python3
"""Intents, forms and actions, and the bridge that answers them with record actions.

The first part pins the contract's seam types. The rest asks a made-up writer for forms by
intent, and reads what each form answers and what its submitted action computes.

Each test marked `expected_failure` must fail on its own assertion (a missing name fails an
assertion, not an import), and a test that passes while still marked fails the file.

    PYTHONDONTWRITEBYTECODE=1 python tests/test_bridge.py
    PYTHONDONTWRITEBYTECODE=1 python tests/test_bridge.py --runxfail
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import MISSING, FrozenInstanceError, fields, is_dataclass
from pathlib import Path
from typing import Any, cast, get_args, get_type_hints

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import crystal_studio_sdk  # noqa: E402
import crystal_studio_sdk.contract  # noqa: E402
from bridge_checks import (ALLEY_ID, ROOT, TOWN, TOWN_ID, YARD_ID, Answers,  # noqa: E402
                           EchoAction, build_block, build_intent, build_writer,
                           declare_action, declare_shaped_action, describe_build,
                           fetch_bridge_name, fetch_name, need, need_equal,
                           need_refused_intent, open_form, submit_summary)
from crystal_studio_sdk.contract import (ActionError, EntityKind, FieldName,  # noqa: E402
                                         FieldValues, MapLabel, ParsedTree, Ref,
                                         SourceText, TextRef, conformance)
from crystal_studio_sdk.record_entities import (RecordAction, RecordField,  # noqa: E402
                                                Sketchable)

TestFn = Callable[[], None]
#: A record's field names, each with its type.
FieldTypes = dict[str, object]
#: A record's name, its field types and the arguments that build one.
RecordCase = tuple[str, FieldTypes, tuple[object, ...]]
#: A form's title, whether it sketches, and what it opens with.
FormOpening = tuple[str, bool, dict[str, str]]

_EXPECTED_FAILURES: dict[str, str] = {}

#: The kind a tab adds -> the word the writer's adders are asked for.
ADDER_WORDS: dict[EntityKind, str] = {
    EntityKind.NPC: "NPC", EntityKind.TRAINER: "trainer", EntityKind.PROP: "object",
    EntityKind.WARP: "warp", EntityKind.SIGN: "signpost", EntityKind.TRIGGER: "trigger",
    EntityKind.CONNECTION: "connection",
}
NO_REWORD = ("rewording text is not wired for this tree — "
             "the words are on screen to read")
TOWN_LABEL: MapLabel = MapLabel(TOWN)
NPC_REF: Ref = Ref("npc", "gramps")


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need_frozen_record(record: Any, types: FieldTypes, *parts: object) -> None:
    name: str = record.__name__
    is_record: bool = is_dataclass(record)
    need(is_record, f"{name} is not a dataclass")
    hints: dict[str, object] = get_type_hints(record)
    need_equal(list(hints.items()), list(types.items()), f"the fields of {record.__name__}")
    built: Any = record(*parts)
    try:
        setattr(built, next(iter(types)), "Other")
    except FrozenInstanceError:
        return
    raise AssertionError(f"{record.__name__} could be changed after it was built")


def need_signature(owner: type, name: str, expected: dict[str, object]) -> None:
    need(hasattr(owner, name), f"{owner.__name__}.{name} is missing")
    hints: dict[str, object] = get_type_hints(getattr(owner, name))
    need_equal(list(hints.items()), list(expected.items()),
               f"the signature of {owner.__name__}.{name}")


def list_fields(form: Any, values: dict[str, str] | None = None) -> dict[str, Any]:
    """The form's fields by name."""
    return {str(f.name): f for f in form.list_fields(values or {})}


def open_adder(action: type[EchoAction]) -> Any:
    """The form behind the NPC tab's only adder."""
    answers: Answers = Answers(adders={"NPC": (action,)})
    writer: Any = build_writer(answers)
    return open_form(writer, "AddEntity", TOWN_LABEL, EntityKind.NPC)


def open_row(answers: Answers, ref: Ref = NPC_REF) -> Any:
    writer: Any = build_writer(answers)
    return open_form(writer, "EditEntity", TOWN_LABEL, ref)


# --------------------------------------------------------------------------- intents

@expected_failure("each intent is a frozen record of the map and what is meant on it")
def test_each_intent_is_a_frozen_record_of_its_map_and_target() -> None:
    cases: list[RecordCase] = [
        ("AddEntity", {"map": MapLabel, "kind": EntityKind}, (TOWN_LABEL, EntityKind.NPC)),
        ("EditEntity", {"map": MapLabel, "ref": Ref}, (TOWN_LABEL, NPC_REF)),
        ("DeleteEntity", {"map": MapLabel, "ref": Ref}, (TOWN_LABEL, NPC_REF)),
        ("ResizeMap", {"map": MapLabel}, (TOWN_LABEL,)),
    ]
    for name, types, parts in cases:
        record: Any = fetch_name("contract.intent", name)
        need_frozen_record(record, types, *parts)


@expected_failure("an intent is one of adding, editing, deleting and resizing")
def test_an_intent_is_one_of_the_four() -> None:
    intent: Any = fetch_name("contract.intent", "Intent")
    found: set[str] = {member.__name__ for member in get_args(intent)}
    need_equal(found, {"AddEntity", "EditEntity", "DeleteEntity", "ResizeMap"},
               "the members of Intent")


# --------------------------------------------------------------------------- the contract

@expected_failure("the seam types are exported by the contract and the SDK's top")
def test_the_seam_types_are_at_the_contract_and_the_sdk_top() -> None:
    exported: dict[str, str] = {
        "AddEntity": "intent", "EditEntity": "intent", "DeleteEntity": "intent",
        "ResizeMap": "intent", "Intent": "intent", "Form": "form", "Action": "action",
        "ActionError": "action", "Result": "action", "Field": "schema",
        "KeepsCaches": "writes",
    }
    for name, module in exported.items():
        defined: object = fetch_name(f"contract.{module}", name)
        for package in (crystal_studio_sdk.contract, crystal_studio_sdk):
            need(getattr(package, name, None) is defined,
                 f"{package.__name__}.{name} is not the object of contract.{module}")
            need(name in package.__all__, f"{package.__name__}.__all__ lacks {name}")


@expected_failure("a form says its title, opening values and whether it sketches, "
                  "and answers four questions")
def test_a_form_declares_three_values_and_four_questions() -> None:
    form: Any = fetch_name("contract.form", "Form")
    action: Any = fetch_name("contract.action", "Action")
    field: Any = fetch_name("contract.schema", "Field")
    hints: dict[str, object] = get_type_hints(form)
    need_equal(hints, {"title": str, "initial_values": FieldValues, "sketches": bool},
               "what a form says of itself")
    questions: list[str] = conformance.protocol_methods(form)
    need_equal(questions, ["list_choices", "list_fields", "submit", "suggest_values"],
               "what a form answers")
    need_signature(form, "list_fields",
                   {"current_values": FieldValues, "return": tuple[field, ...]})
    need_signature(form, "list_choices", {
        "field": FieldName, "typed": str, "current_values": FieldValues,
        "return": list[SourceText]})
    need_signature(form, "suggest_values", {
        "changed_field": FieldName, "current_values": FieldValues,
        "return": dict[FieldName, SourceText]})
    need_signature(form, "submit", {"current_values": FieldValues, "return": action})


@expected_failure("an action describes its change and computes edits from a parsed tree")
def test_an_action_describes_a_change_and_computes_its_edits() -> None:
    action: Any = fetch_name("contract.action", "Action")
    result: Any = fetch_name("contract.action", "Result")
    questions: list[str] = conformance.protocol_methods(action)
    need_equal(questions, ["compute_edits", "describe_change"], "what an action answers")
    need_signature(action, "describe_change", {"return": str})
    need_signature(action, "compute_edits", {"tree": ParsedTree, "return": result})


@expected_failure("a result can name the map to show, and names none unless told to")
def test_a_result_selects_no_map_unless_given_one() -> None:
    result: Any = fetch_name("contract.action", "Result")
    found: list[tuple[str, object]] = [(f.name, f.default) for f in fields(result)]
    need_equal(found, [("summary", MISSING), ("edits", MISSING), ("notes", MISSING),
                       ("select_map", None)], "the fields of Result and their defaults")
    hints: dict[str, object] = get_type_hints(result)
    need_equal(hints["select_map"], MapLabel | None, "the type of select_map")


@expected_failure("a writer that keeps caches is told apart by asking for its two methods")
def test_keeping_caches_is_asked_with_isinstance() -> None:
    keeps: Any = fetch_name("contract.writes", "KeepsCaches")

    class Both:
        def warm(self) -> None: ...
        def forget(self) -> None: ...

    class OnlyWarms:
        def warm(self) -> None: ...

    need_equal((isinstance(Both(), keeps), isinstance(OnlyWarms(), keeps)), (True, False),
               "who keeps caches")


@expected_failure("the record action and field are types of their own, not the contract's")
def test_the_record_classes_are_not_the_contract_s_action_and_field() -> None:
    action: object = fetch_name("contract.action", "Action")
    field: object = fetch_name("contract.schema", "Field")
    need(cast(object, RecordAction) is not action,
         "RecordAction is still the contract's Action")
    need_equal([f.name for f in fields(RecordField)],
               ["name", "label", "kind", "default", "choices", "options", "help", "box",
                "reveals", "depends"], "the fields of RecordField")
    need(cast(object, RecordField) is not field, "RecordField is the contract's Field")


@expected_failure("every record action is something that can be drawn")
def test_a_record_action_is_sketchable() -> None:
    bases: tuple[type, ...] = RecordAction.__mro__
    need(Sketchable in bases, f"Sketchable is not among {[b.__name__ for b in bases]}")


# --------------------------------------------------------------------- the bridged action

def build_bridged_action(action: EchoAction) -> Any:
    bridged: Any = fetch_bridge_name("BridgedAction")
    return bridged(action, ROOT)


@expected_failure("a bridged action describes itself as the record action does")
def test_a_bridged_action_describes_the_record_action_s_change() -> None:
    action: EchoAction = EchoAction(TOWN_ID)
    bridged: Any = build_bridged_action(action)
    description: str = bridged.describe_change()
    need_equal(description, f"Echo on {TOWN_ID}", "the description")


@expected_failure("a bridged action runs the record action on the root, whatever the tree")
def test_a_bridged_action_computes_its_edits_from_the_root() -> None:
    action: EchoAction = EchoAction(TOWN_ID, y="1")
    bridged: Any = build_bridged_action(action)
    result: Any = bridged.compute_edits(object())
    expected: str = describe_build("echo", TOWN_ID, {"y": "1"}, None)
    need_equal(result.summary, expected, "the summary")
    need_equal([(e.path, e.new_text) for e in result.edits],
               [("maps/Town.asm", "new\n")], "the edits")
    need_equal(result.notes, ["note of echo"], "the notes")


@expected_failure("the map a record action selects is carried in the result")
def test_a_bridged_result_selects_the_map_the_record_action_selects() -> None:
    class Adding(EchoAction):
        def selects(self) -> str | None:
            return "NewTown"

    adding: Adding = Adding(TOWN_ID)
    staying: EchoAction = EchoAction(TOWN_ID)
    bridged_adding: Any = build_bridged_action(adding)
    bridged_staying: Any = build_bridged_action(staying)
    added: Any = bridged_adding.compute_edits(object())
    stayed: Any = bridged_staying.compute_edits(object())
    need_equal((added.select_map, stayed.select_map), ("NewTown", None),
               "the selected maps")


@expected_failure("a record action's refusal reaches whoever computes the edits")
def test_a_bridged_action_lets_an_action_error_through() -> None:
    def refuse_to_add(self: EchoAction, root: Path) -> Any:
        raise ActionError("no room for another")

    class Failing(EchoAction):
        run = refuse_to_add

    failing: Failing = Failing(TOWN_ID)
    bridged: Any = build_bridged_action(failing)
    try:
        answered: object = bridged.compute_edits(object())
    except ActionError as exc:
        need_equal(str(exc), "no room for another", "the reason")
        return
    raise AssertionError(f"compute_edits answered {answered!r}")


@expected_failure("a bridged action is an action that draws as its record action does")
def test_a_bridged_action_is_an_action_that_sketches_through_the_record_action() -> None:
    class Drawing(EchoAction):
        def sketch(self, root: Path) -> Any:
            return ("drawn from", root)

    drawing: Drawing = Drawing(TOWN_ID)
    bridged: Any = build_bridged_action(drawing)
    elsewhere: Path = Path("/elsewhere")
    drawn: object = bridged.sketch(elsewhere)
    need_equal(drawn, ("drawn from", elsewhere), "the sketch")
    bases: tuple[type, ...] = type(bridged).__mro__
    for base in (fetch_name("contract.action", "Action"), Sketchable):
        need(base in bases, f"{base.__name__} is not a base of BridgedAction")


# --------------------------------------------------------------- the bridged form: fields

def read_types(record_fields: tuple[RecordField, ...]) -> dict[str, str]:
    action: type[EchoAction] = declare_action("typed", record_fields)
    form: Any = open_adder(action)
    return {name: str(f.type) for name, f in list_fields(form).items()}


@expected_failure("a record field's kind decides the box when it offers no choices")
def test_a_plain_field_is_typed_by_its_kind() -> None:
    declared: tuple[RecordField, ...] = (
        RecordField("t", "t"), RecordField("i", "i", kind="int"),
        RecordField("f", "f", kind="fixed"), RecordField("l", "l", kind="lines"))
    found: dict[str, str] = read_types(declared)
    need_equal(found, {"t": "text", "i": "int", "f": "fixed", "l": "lines"},
               "the field types")


@expected_failure("a field with choices is a pick list, even a number")
def test_a_field_with_choices_is_a_pick_list_even_if_it_is_a_number() -> None:
    declared: tuple[RecordField, ...] = (
        RecordField("named", "n", choices="items"),
        RecordField("listed", "l", options=("a", "b")),
        RecordField("number", "n", kind="int", choices="items"),
        RecordField("counted", "c", kind="int", options=("1", "2")))
    found: dict[str, str] = read_types(declared)
    need_equal(found, dict.fromkeys(("named", "listed", "number", "counted"), "choice"),
               "the field types")


@expected_failure("a shown-only field and a text area stay so, whatever they offer")
def test_fixed_and_lines_win_over_choices() -> None:
    declared: tuple[RecordField, ...] = (
        RecordField("f", "f", kind="fixed", options=("a",)),
        RecordField("l", "l", kind="lines", choices="items"))
    found: dict[str, str] = read_types(declared)
    need_equal(found, {"f": "fixed", "l": "lines"}, "the field types")


@expected_failure("a form's field keeps the record field's label, default, help and box, "
                  "and asks for nothing")
def test_a_field_keeps_what_the_record_field_declares() -> None:
    declared: RecordField = RecordField("text", "What it says", kind="lines", default="Hi",
                                        help="one line each", box="sign")
    action: type[EchoAction] = declare_action("saying", (declared,))
    form: Any = open_adder(action)
    field: Any = list_fields(form)["text"]
    found: tuple[object, ...] = (field.label, field.default, field.help, field.box,
                                 field.note, field.required)
    need_equal(found, ("What it says", "Hi", "one line each", "sign", "", False),
               "the label, default, help, box, note and required")


@expected_failure("the fields are the ones the record action wants for the values so far")
def test_the_fields_follow_the_values() -> None:
    def shape(values: dict[str, str]) -> tuple[RecordField, ...]:
        names: tuple[str, ...] = ("kind", "qty") if values.get("kind") == "ball" else ("kind",)
        return tuple(RecordField(name, name) for name in names)

    shaped: type[EchoAction] = declare_shaped_action(shape)
    form: Any = open_adder(shaped)
    before: dict[str, Any] = list_fields(form)
    after: dict[str, Any] = list_fields(form, {"kind": "ball"})
    need_equal((list(before), list(after)), (["kind"], ["kind", "qty"]), "the field names")


SPRITE: RecordField = RecordField("sprite", "Sprite")
CLASS: RecordField = RecordField("cls", "Class")


def read_notes(record_fields: tuple[RecordField, ...],
               values: dict[str, str]) -> dict[str, str]:
    action: type[EchoAction] = declare_action("noted", record_fields)
    form: Any = open_adder(action)
    return {name: f.note for name, f in list_fields(form, values).items()}


@expected_failure("the sprite's line is said under the sprite, beside a class")
def test_the_sprite_has_a_note_when_a_class_stands_beside_it() -> None:
    found: dict[str, str] = read_notes((CLASS, SPRITE), {"sprite": "LASS", "cls": "A"})
    need_equal(found, {"cls": "", "sprite": f"hint for LASS on {TOWN_ID}"}, "the notes")


@expected_failure("a sprite with no class beside it has no note")
def test_the_sprite_has_no_note_without_a_class() -> None:
    found: dict[str, str] = read_notes((SPRITE,), {"sprite": "LASS"})
    need_equal(found, {"sprite": ""}, "the notes")


@expected_failure("the class is looked for among the fields shown for the values so far")
def test_the_note_follows_the_fields_shown_for_the_values() -> None:
    def shape(values: dict[str, str]) -> tuple[RecordField, ...]:
        return (SPRITE,) if values.get("shape") == "classless" else (CLASS, SPRITE)

    shaped: type[EchoAction] = declare_shaped_action(shape, (CLASS, SPRITE))
    form: Any = open_adder(shaped)
    classed: dict[str, Any] = list_fields(form, {"sprite": "LASS"})
    classless: dict[str, Any] = list_fields(form, {"sprite": "LASS", "shape": "classless"})
    need_equal((classed["sprite"].note, classless["sprite"].note),
               (f"hint for LASS on {TOWN_ID}", ""), "the sprite's notes")


@expected_failure("a sprite not filled in has no note")
def test_an_empty_sprite_has_no_note() -> None:
    for values in ({"sprite": ""}, dict[str, str]()):
        found: dict[str, str] = read_notes((CLASS, SPRITE), values)
        need_equal(found, {"cls": "", "sprite": ""}, f"the notes for {values}")


# ------------------------------------------------------------- the bridged form: answers

def open_picker() -> Any:
    declared: tuple[RecordField, ...] = (
        RecordField("own", "own", options=("b", "a"), choices="items"),
        RecordField("party", "party", choices="parties"),
        RecordField("to", "to", choices="maps"),
        RecordField("free", "free"))
    action: type[EchoAction] = declare_action("picking", declared)
    return open_adder(action)


@expected_failure("a pick list offers the field's own options, else the writer's choices "
                  "for the values so far, and is not filtered by what is typed")
def test_choices_are_the_field_s_options_else_the_writer_s() -> None:
    form: Any = open_picker()
    values: dict[str, str] = {"cls": "LASS"}
    own: list[str] = form.list_choices("own", "zzz", values)
    party: list[str] = form.list_choices("party", "zzz", values)
    free: list[str] = form.list_choices("free", "", values)
    need_equal(own, ["b", "a"], "the field's options")
    need_equal(party, ["parties of LASS", "OTHER"], "the writer's choices")
    need_equal(free, [], "the choices of a free field")


@expected_failure("a pick list shown only for some values offers its choices for them")
def test_choices_come_from_the_field_shown_for_the_values() -> None:
    def shape(values: dict[str, str]) -> tuple[RecordField, ...]:
        offered: str = "parties" if values.get("cls") else ""
        return (RecordField("party", "party", choices=offered),)

    shaped: type[EchoAction] = declare_shaped_action(shape)
    form: Any = open_adder(shaped)
    found: list[str] = form.list_choices("party", "", {"cls": "LASS"})
    need_equal(found, ["parties of LASS", "OTHER"], "the choices")


@expected_failure("the map choices are the map ids in the order of the map names")
def test_map_choices_are_in_label_order() -> None:
    form: Any = open_picker()
    found: list[str] = form.list_choices("to", "", {})
    need_equal(found, [ALLEY_ID, TOWN_ID, YARD_ID], "the map choices")


@expected_failure("what follows from a change is the writer's answer for the form's action")
def test_suggestions_are_what_the_writer_says_follows() -> None:
    action: type[EchoAction] = declare_action("trainer", (CLASS, SPRITE))
    form: Any = open_adder(action)
    suggested: dict[str, str] = form.suggest_values("cls", {"cls": "LASS"})
    need_equal(suggested, {"sprite": "trainer after cls=LASS"}, "the suggestions")


@expected_failure("a form takes its title and whether it sketches from the record action, "
                  "and an add form opens with nothing")
def test_an_add_form_is_described_by_its_record_action() -> None:
    drawing: type[EchoAction] = declare_action("draw", title="Add a map", sketches=True)
    plain: type[EchoAction] = declare_action("plain", title="Add an NPC")
    drawn: Any = open_adder(drawing)
    undrawn: Any = open_adder(plain)
    found: list[FormOpening] = [
        (form.title, form.sketches, dict(form.initial_values)) for form in (drawn, undrawn)]
    nothing: dict[str, str] = {}
    need_equal(found, [("Add a map", True, nothing), ("Add an NPC", False, nothing)],
               "title, sketches and initial values")


@expected_failure("submitting an add builds the record action from the map id and values, "
                  "with no target")
def test_submitting_an_add_builds_the_record_action() -> None:
    action: type[EchoAction] = declare_action("npc")
    form: Any = open_adder(action)
    values: dict[str, str] = {"y": "1", "x": "2"}
    summary: str = submit_summary(form, values)
    expected: str = describe_build("npc", TOWN_ID, values, None)
    need_equal(summary, expected, "what was built")


@expected_failure("the bridge's form is declared as a form")
def test_a_bridged_form_and_a_deletion_are_forms() -> None:
    form_type: type = fetch_name("contract.form", "Form")
    action: type[EchoAction] = declare_action("npc")
    answers: Answers = Answers(adders={"NPC": (action,)})
    writer: Any = build_writer(answers)
    added: Any = open_form(writer, "AddEntity", TOWN_LABEL, EntityKind.NPC)
    deleted: Any = open_form(writer, "DeleteEntity", TOWN_LABEL, NPC_REF)
    for name, form in (("BridgedForm", added), ("BridgedDeletion", deleted)):
        bridged_type: type = fetch_bridge_name(name)
        need(type(form) is bridged_type, f"{type(form).__name__} is not {name}")
        need(form_type in type(form).__mro__, f"Form is not a base of {name}")


# --------------------------------------------------------------------------- the writer

@expected_failure("the bridged writer is a writer that keeps caches")
def test_a_bridged_writer_is_a_writer_that_keeps_caches() -> None:
    answers: Answers = Answers()
    writer: Any = build_writer(answers)
    keeps: type = fetch_name("contract.writes", "KeepsCaches")
    bases: tuple[type, ...] = type(writer).__mro__
    for base in (fetch_name("contract.writes", "Writes"), keeps):
        need(base in bases, f"{base.__name__} is not a base of the writer")
    need(isinstance(writer, keeps), "the writer is not a KeepsCaches")


@expected_failure("the bridged writer cannot be built without the adapter's own methods")
def test_a_bridged_writer_is_abstract() -> None:
    base: Any = fetch_bridge_name("BridgedWrites")
    empty: Any = type("EmptyWriter", (base,), {})
    try:
        built: object = empty()
    except TypeError:
        return
    raise AssertionError(f"built {built!r} with none of an adapter's methods")


# ------------------------------------------------------------------------------- adding

def declare_adder_of_each_word() -> dict[str, tuple[type[EchoAction], ...]]:
    return {word: (declare_action(f"add_{word}", title=f"Add a {word}"),)
            for word in ADDER_WORDS.values()}


@expected_failure("adding a kind opens the form of the adder for that kind's word")
def test_adding_a_kind_opens_its_word_s_adder() -> None:
    adders: dict[str, tuple[type[EchoAction], ...]] = declare_adder_of_each_word()
    answers: Answers = Answers(adders=adders)
    writer: Any = build_writer(answers)
    for kind, word in ADDER_WORDS.items():
        form: Any = open_form(writer, "AddEntity", TOWN_LABEL, kind)
        need_equal(form.title, f"Add a {word}", f"the form for {kind}")


@expected_failure("adding a kind with no adder is refused, naming its word")
def test_adding_a_kind_with_no_adder_is_refused() -> None:
    answers: Answers = Answers()
    writer: Any = build_writer(answers)
    for kind, word in ADDER_WORDS.items():
        intent: Any = build_intent("AddEntity", TOWN_LABEL, kind)
        need_refused_intent(writer, intent, f"adding a {word} is not wired up yet")


@expected_failure("a kind with several adders is combined by the writer, from one form each")
def test_several_adders_are_combined_by_the_writer() -> None:
    combined: object = object()
    handed: list[tuple[object, Any]] = []

    def combine_adders(self: object, kind: object, adders: Any) -> object:
        handed.append((kind, adders))
        return combined

    two: tuple[type[EchoAction], ...] = (declare_action("tree"), declare_action("ball"))
    answers: Answers = Answers(adders={"object": two})
    writer: Any = build_writer(answers, combine_adders=combine_adders)
    form: Any = open_form(writer, "AddEntity", TOWN_LABEL, EntityKind.PROP)
    need(form is combined, f"the form is {form!r}, not the combined one")
    need_equal([kind for kind, _ in handed], [EntityKind.PROP], "the kinds combined")
    adders: Any = handed[0][1]
    form_type: type = fetch_bridge_name("BridgedForm")
    need(isinstance(adders, tuple), f"the adders are not a tuple: {adders!r}")
    each: tuple[object, ...] = cast(tuple[object, ...], adders)
    need([type(adder) for adder in each] == [form_type, form_type],
         f"the adders are not one BridgedForm each: {each!r}")
    names: list[str] = [adder.action_class.name for adder in adders]
    need_equal(names, ["tree", "ball"], "the adders' actions, in the writer's order")
    summary: str = submit_summary(adders[0], {})
    expected: str = describe_build("tree", TOWN_ID, {}, None)
    need_equal(summary, expected, "what the first adder's form builds")


@expected_failure("adding a map opens the new-map form with the id of the map on screen")
def test_adding_a_map_opens_the_new_map_form() -> None:
    action: type[EchoAction] = declare_action("newmap")
    answers: Answers = Answers(forms={"newmap": action})
    writer: Any = build_writer(answers)
    nowhere: MapLabel = MapLabel("Nowhere")
    for label, const in ((TOWN_LABEL, TOWN_ID), (nowhere, "")):
        form: Any = open_form(writer, "AddEntity", label, EntityKind.MAP)
        summary: str = submit_summary(form, {})
        expected: str = describe_build("newmap", const, {}, None)
        need_equal(summary, expected, f"what was built on {label}")


@expected_failure("resizing opens the resize form on the map")
def test_resizing_opens_the_resize_form() -> None:
    action: type[EchoAction] = declare_action("resize")
    answers: Answers = Answers(forms={"resize": action})
    writer: Any = build_writer(answers)
    form: Any = open_form(writer, "ResizeMap", TOWN_LABEL)
    summary: str = submit_summary(form, {})
    expected: str = describe_build("resize", TOWN_ID, {}, None)
    need_equal(summary, expected, "what was built")


@expected_failure("a tree with no new-map or resize form refuses the intent")
def test_a_missing_new_map_or_resize_form_is_refused() -> None:
    answers: Answers = Answers()
    writer: Any = build_writer(answers)
    new_map: Any = build_intent("AddEntity", TOWN_LABEL, EntityKind.MAP)
    resize: Any = build_intent("ResizeMap", TOWN_LABEL)
    for intent in (new_map, resize):
        need_refused_intent(writer, intent)


# ------------------------------------------------------------------------------ editing

@expected_failure("editing a row opens the writer's editor, filled in, with the map's words")
def test_editing_a_row_opens_the_editor_with_the_map_s_texts() -> None:
    editor: type[EchoAction] = declare_action("edit", title="Edit an NPC")
    block: TextRef = build_block("Town", 4, "Hi")
    answers: Answers = Answers(editor=editor, texts=[block])
    form: Any = open_row(answers)
    need_equal((form.title, dict(form.initial_values)),
               ("Edit an NPC", {"label": TOWN, "const": TOWN_ID, "row": "npc",
                                "said": "Town.Talk@4"}), "the title and initial values")


@expected_failure("editing the map's own row reads no text")
def test_editing_the_map_row_reads_no_text() -> None:
    answers: Answers = Answers(texts_failure="this map has no script file")
    try:
        map_row: Ref = Ref("map")
        form: Any = open_row(answers, map_row)
    except RuntimeError as exc:
        raise AssertionError(f"the texts were read: {exc}") from exc
    need_equal(form.initial_values["said"], "", "the texts handed to the editor")


@expected_failure("a submitted edit changes the row that was opened")
def test_a_submitted_edit_carries_the_row_as_its_target() -> None:
    answers: Answers = Answers()
    form: Any = open_row(answers)
    summary: str = submit_summary(form, {"y": "3"})
    expected: str = describe_build("edit", TOWN_ID, {"y": "3"}, NPC_REF)
    need_equal(summary, expected, "what was built")


@expected_failure("the editor's refusal is the form's refusal")
def test_an_editor_s_refusal_is_passed_on() -> None:
    answers: Answers = Answers(editor_refusal="edit it in the neighbour")
    writer: Any = build_writer(answers)
    intent: Any = build_intent("EditEntity", TOWN_LABEL, NPC_REF)
    need_refused_intent(writer, intent, "edit it in the neighbour")


@expected_failure("the box the edited row names wins over the field's own")
def test_the_edited_row_s_box_replaces_the_field_s() -> None:
    declared: tuple[RecordField, ...] = (
        RecordField("text", "Text", kind="lines", box="speech"),
        RecordField("after", "After", kind="lines", box="speech"))
    editor: type[EchoAction] = declare_action("edit", declared)
    answers: Answers = Answers(editor=editor, boxes={"text": "sign"})
    form: Any = open_row(answers)
    found: dict[str, str] = {name: f.box for name, f in list_fields(form).items()}
    need_equal(found, {"text": "sign", "after": "speech"}, "the boxes")


# ----------------------------------------------------------------------------- rewording

#: Two boxes share a label under one owner, and another owner has one on the same line.
BLOCKS = [build_block("Other", 20, "elsewhere"),
          build_block("Town", 10, "first"),
          build_block("Town", 20, "second\nmore", box="sign")]
SECOND_BOX: Ref = Ref("text", ("Town", ".Talk", 20))


def build_reword_answers() -> Answers:
    declared: tuple[RecordField, ...] = (
        RecordField("label", "Block", kind="fixed"),
        RecordField("text", "Text", kind="lines"))
    reword: type[EchoAction] = declare_action("reword", declared, title="Reword")
    return Answers(forms={"reword": reword}, texts=BLOCKS)


@expected_failure("editing a text opens the reword form on the block of that owner, "
                  "label and line")
def test_editing_a_text_opens_the_block_it_names() -> None:
    answers: Answers = build_reword_answers()
    form: Any = open_row(answers, SECOND_BOX)
    need_equal((form.title, dict(form.initial_values)),
               ("Reword", {"label": ".Talk", "owner": "Town", "at": "20",
                           "text": "second\nmore"}), "the title and initial values")
    shown: dict[str, Any] = list_fields(form)
    need_equal(shown["text"].box, "sign", "the box of the text")
    values: dict[str, str] = dict(form.initial_values)
    submitted: str = submit_summary(form, values)
    need(submitted.startswith(f"reword {TOWN_ID} {sorted(values.items())} "),
         f"what was built is {submitted!r}")


@expected_failure("a text that is no longer where it was is refused")
def test_editing_a_text_that_is_gone_is_refused() -> None:
    answers: Answers = build_reword_answers()
    writer: Any = build_writer(answers)
    moved: Ref = Ref("text", ("Town", ".Talk", 21))
    intent: Any = build_intent("EditEntity", TOWN_LABEL, moved)
    need_refused_intent(writer, intent)


@expected_failure("a tree with no reword form says the words can only be read")
def test_editing_a_text_without_a_reword_form_is_refused() -> None:
    answers: Answers = Answers(texts=BLOCKS)
    writer: Any = build_writer(answers)
    intent: Any = build_intent("EditEntity", TOWN_LABEL, SECOND_BOX)
    need_refused_intent(writer, intent, NO_REWORD)


# ----------------------------------------------------------------------------- deleting

@expected_failure("a deletion is titled as its action is, and draws nothing")
def test_a_deletion_takes_its_title_from_the_action_and_does_not_sketch() -> None:
    answers: Answers = Answers()
    writer: Any = build_writer(answers)
    form: Any = open_form(writer, "DeleteEntity", TOWN_LABEL, NPC_REF)
    need_equal((form.title, form.sketches), ("Title of remove", False),
               "the title and whether it sketches")

@expected_failure("deleting is a form with nothing to fill in, whose action is the "
                  "writer's deletion")
def test_deleting_is_a_form_with_no_fields_over_the_writer_s_deletion() -> None:
    answers: Answers = Answers(editor_refusal="the editor was asked")
    writer: Any = build_writer(answers)
    form: Any = open_form(writer, "DeleteEntity", TOWN_LABEL, NPC_REF)
    listed: object = form.list_fields({})
    need_equal(listed, (), "the fields")
    need_equal(dict(form.initial_values), dict[str, str](), "the initial values")
    summary: str = submit_summary(form, {})
    expected: str = describe_build("remove", TOWN_ID, {"label": TOWN, "row": "npc"}, None)
    need_equal(summary, expected, "what was built")


@expected_failure("the deletion's refusal is the form's refusal")
def test_a_deletion_s_refusal_is_passed_on() -> None:
    answers: Answers = Answers(deletion_refusal="not the whole map")
    writer: Any = build_writer(answers)
    map_row: Ref = Ref("map")
    intent: Any = build_intent("DeleteEntity", TOWN_LABEL, map_row)
    need_refused_intent(writer, intent, "not the whole map")


@expected_failure("a text cannot be deleted")
def test_deleting_a_text_is_refused() -> None:
    answers: Answers = Answers(texts=BLOCKS)
    writer: Any = build_writer(answers)
    intent: Any = build_intent("DeleteEntity", TOWN_LABEL, SECOND_BOX)
    need_refused_intent(writer, intent)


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
