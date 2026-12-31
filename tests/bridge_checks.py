"""A made-up write adapter over record actions, and the assertions asked of the bridge.

Every answer of the writer says what it was asked, so the question shows in the outcome:
an action's summary names its class, map id, values, target and root, and an editor's
prefilled values name the label, map id and text blocks it was handed. The bridge is
fetched by name, so that a missing one fails an assertion.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from crystal_studio_sdk.contract import Ref, Refused, TextRef
from crystal_studio_sdk.record_entities import RecordAction, RecordField
from pret_toolkit.shared.edits import Edit

ROOT: Path = Path("/made-up-tree")
#: The fields an action wants for the values filled in so far.
FieldShape = Callable[[dict[str, str]], tuple[RecordField, ...]]

TOWN = "TownA"
TOWN_ID = "ZZZ_TOWN"
#: The maps are listed town first. By label the order is alley, town, yard, and by id it
#: is yard, alley, town.
_ALLEY = "Alley"
ALLEY_ID = "YYY_ALLEY"
_YARD = "Yard"
YARD_ID = "AAA_YARD"


# --------------------------------------------------------------------------- assertions

def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def need_equal(actual: object, expected: object, what: str) -> None:
    need(actual == expected, f"{what} is {actual!r}, not {expected!r}")


def need_refused_intent(writer: Any, intent: object, sentence: str = "") -> None:
    """The writer refuses the intent, with exactly `sentence` when one is given."""
    try:
        answered: object = writer.open_form(intent)
    except Refused as exc:
        if sentence:
            need_equal(str(exc), sentence, "the refusal")
        return
    raise AssertionError(f"not refused: {answered!r}")


# --------------------------------------------------------------------------- fetching

def fetch_name(module: str, name: str) -> Any:
    """`name` of `crystal_studio_sdk.<module>`, asserted to exist."""
    full: str = f"crystal_studio_sdk.{module}"
    need(importlib.util.find_spec(full) is not None, f"{full} is missing")
    loaded: ModuleType = importlib.import_module(full)
    need(hasattr(loaded, name), f"{full}.{name} is missing")
    return getattr(loaded, name)


def fetch_bridge_name(name: str) -> Any:
    return fetch_name("record_entities.bridge", name)


def build_intent(name: str, *parts: object) -> Any:
    intent: Any = fetch_name("contract.intent", name)
    return intent(*parts)


# --------------------------------------------------------------------------- the actions

def _build_echo_result(self: EchoAction, root: Path) -> Any:
    result: Any = fetch_name("contract.action", "Result")
    summary: str = describe_build(type(self).name, self.map_const, self.values,
                                  self.target, root)
    edit: Edit = Edit("maps/Town.asm", True, "rewrite", new_text="new\n", base="old\n")
    return result(summary, [edit], [f"note of {type(self).name}"])


class EchoAction(RecordAction):
    """A record action that says, in its result, what it was built from."""
    name = "echo"
    title = "Echo"

    def __init__(self, map_const: str, **values: str) -> None:
        super().__init__(**values)
        self.map_const = map_const

    def describe(self) -> str:
        return f"{self.title} on {self.map_const}"

    run = _build_echo_result


def describe_build(name: str, map_const: str, values: dict[str, str],
                   target: Ref | None, root: Path = ROOT) -> str:
    return f"{name} {map_const} {sorted(values.items())} target={target} root={root}"


def declare_action(name: str, fields: tuple[RecordField, ...] = (), *,
                   title: str = "", sketches: bool = False) -> type[EchoAction]:
    facts: dict[str, object] = {"name": name, "title": title or f"Title of {name}",
                                "FIELDS": fields, "sketches": sketches}
    return type(name, (EchoAction,), facts)


def declare_shaped_action(shape: FieldShape,
                          declared: tuple[RecordField, ...] = ()) -> type[EchoAction]:
    """An action whose fields for the current values are what `shape` answers, whatever
    its fixed list `declared` holds."""
    action: type[EchoAction] = declare_action("shaped", declared)

    def fields_for(cls: type, values: dict[str, str]) -> tuple[RecordField, ...]:
        return shape(values)

    setattr(action, "fields_for", classmethod(fields_for))
    return action


# --------------------------------------------------------------------------- the writer

def build_block(owner: str, lineno: int, prose: str, *, label: str = ".Talk",
                box: str = "speech") -> TextRef:
    return TextRef(label=label, owner=owner, lineno=lineno, prose=prose, box=box)


@dataclass
class Answers:
    """What the made-up writer answers."""
    #: An adder's word -> the record action classes behind it.
    adders: dict[str, tuple[type[EchoAction], ...]] = field(
        default_factory=dict[str, tuple[type[EchoAction], ...]])
    #: A form's name -> its record action class.
    forms: dict[str, type[EchoAction]] = field(default_factory=dict[str, type[EchoAction]])
    editor: type[EchoAction] = field(default_factory=lambda: declare_action("edit"))
    boxes: dict[str, str] = field(default_factory=dict[str, str])
    texts: list[TextRef] = field(default_factory=list[TextRef])
    #: Non-empty: reading the texts raises with it.
    texts_failure: str = ""
    editor_refusal: str = ""
    deletion_refusal: str = ""


class _WriterHooks:
    """The methods an adapter's writer supplies, over the given answers."""

    def __init__(self, answers: Answers) -> None:
        self.root = ROOT
        self.answers = answers

    def list_maps(self) -> dict[str, str]:
        return {TOWN: TOWN_ID, _ALLEY: ALLEY_ID, _YARD: YARD_ID}

    def list_texts(self, label: str) -> list[TextRef]:
        if self.answers.texts_failure:
            raise RuntimeError(self.answers.texts_failure)
        need_equal(label, TOWN, "the label `list_texts` was asked")
        return self.answers.texts

    def adders(self, kind: str) -> tuple[type[EchoAction], ...]:
        return self.answers.adders.get(kind, ())

    def form(self, name: str) -> type[EchoAction] | None:
        return self.answers.forms.get(name)

    def editor(self, label: str, const: str, ref: Ref,
               said: list[TextRef]) -> tuple[type[EchoAction], dict[str, str], dict[str, str]]:
        if self.answers.editor_refusal:
            raise Refused(self.answers.editor_refusal)
        heard: str = ",".join(f"{t.owner}{t.label}@{t.lineno}" for t in said)
        values: dict[str, str] = {"label": label, "const": const, "row": ref.what,
                                  "said": heard}
        return self.answers.editor, values, self.answers.boxes

    def deletion(self, label: str, const: str, ref: Ref) -> EchoAction:
        if self.answers.deletion_refusal:
            raise Refused(self.answers.deletion_refusal)
        removal: type[EchoAction] = declare_action("remove")
        return removal(const, label=label, row=ref.what)

    def choices(self, kind: str, map_consts: tuple[str, ...],
                values: dict[str, str] | None = None) -> list[str]:
        if kind == "maps":
            return list(map_consts)
        return [f"{kind} of {(values or {}).get('cls', '')}", "OTHER"]

    def follows(self, action: type[EchoAction], changed: str,
                values: dict[str, str]) -> dict[str, str]:
        return {"sprite": f"{action.name} after {changed}={values.get(changed)}"}

    def sprite_hint(self, map_const: str, sprite: str) -> str:
        return f"hint for {sprite} on {map_const}"

    def warm(self) -> None:
        pass

    def forget(self) -> None:
        pass


def build_writer(answers: Answers, **extra_methods: Callable[..., Any]) -> Any:
    bases: tuple[type, ...] = (_WriterHooks, fetch_bridge_name("BridgedWrites"))
    writer_class: Any = type("FakeWriter", bases, dict(extra_methods))
    return writer_class(answers)


def open_form(writer: Any, intent: str, *parts: object) -> Any:
    built: Any = build_intent(intent, *parts)
    try:
        return writer.open_form(built)
    except Refused as exc:
        raise AssertionError(f"refused: {exc}") from exc


def submit_summary(form: Any, values: dict[str, str]) -> str:
    """The summary of the edits the form's submitted action computes."""
    action: Any = form.submit(values)
    result: Any = action.compute_edits(object())
    return str(result.summary)
