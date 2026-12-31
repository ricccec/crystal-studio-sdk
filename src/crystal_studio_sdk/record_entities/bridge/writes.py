"""A write adapter's base: each intent, turned into the question the writer's own
methods answer."""

from __future__ import annotations

from abc import abstractmethod
from pathlib import Path

from ...contract import (AddEntity, DeleteEntity, EditEntity, EntityKind, Form,
                         Intent, KeepsCaches, MapConst, MapLabel, Ref, Refused,
                         ResizeMap, TextRef, Writes)
from ..action import RecordAction
from ..reads import TEXT_REF
from .forms import BridgedDeletion, BridgedForm

#: The word a writer's adders are asked for, by the kind being added.
_ADDER_WORDS: dict[EntityKind, str] = {
    EntityKind.NPC: "NPC", EntityKind.TRAINER: "trainer", EntityKind.PROP: "object",
    EntityKind.WARP: "warp", EntityKind.SIGN: "signpost", EntityKind.TRIGGER: "trigger",
    EntityKind.CONNECTION: "connection",
}
#: The names a writer's `form` is asked for.
_NEW_MAP_FORM = "newmap"
_RESIZE_FORM = "resize"
_REWORD_FORM = "reword"
#: The `what` of the Ref that names the map's own row.
_MAP_ROW = "map"


class BridgedWrites(Writes, KeepsCaches):
    """A base for a write adapter over record actions: it answers `open_form`
    from the methods below, which the adapter supplies."""

    root: Path

    def open_form(self, intent: Intent) -> Form:
        match intent:
            case AddEntity(map=label, kind=EntityKind.MAP):
                return self._open_named_form(_NEW_MAP_FORM, label, "adding a map")
            case AddEntity(map=label, kind=kind):
                return self._open_adder_form(label, kind)
            case ResizeMap(map=label):
                return self._open_named_form(_RESIZE_FORM, label, "resizing a map")
            case EditEntity(map=label, ref=ref) if ref.what == TEXT_REF:
                return self._open_reword_form(label, ref)
            case EditEntity(map=label, ref=ref):
                return self._open_editor_form(label, ref)
            case DeleteEntity(map=label, ref=ref):
                return self._open_deletion_form(label, ref)

    @abstractmethod
    def list_maps(self) -> dict[MapLabel, MapConst]: ...

    @abstractmethod
    def list_texts(self, label: MapLabel) -> list[TextRef]: ...

    @abstractmethod
    def adders(self, kind: str) -> tuple[type[RecordAction], ...]: ...

    @abstractmethod
    def form(self, name: str) -> type[RecordAction] | None: ...

    @abstractmethod
    def editor(self, label: str, const: str, ref: Ref, said: list[TextRef]
               ) -> tuple[type[RecordAction], dict[str, str], dict[str, str]]: ...

    @abstractmethod
    def deletion(self, label: str, const: str, ref: Ref) -> RecordAction: ...

    @abstractmethod
    def choices(self, kind: str, map_consts: tuple[str, ...],
                values: dict[str, str] | None = None) -> list[str]: ...

    @abstractmethod
    def follows(self, action: type[RecordAction], changed: str,
                values: dict[str, str]) -> dict[str, str]: ...

    @abstractmethod
    def sprite_hint(self, map_const: str, sprite: str) -> str: ...

    @abstractmethod
    def warm(self) -> None: ...

    @abstractmethod
    def forget(self) -> None: ...

    def combine_adders(self, kind: EntityKind, adders: tuple[BridgedForm, ...]) -> Form:
        """One form over the forms of a kind's several adders. A writer with
        such a kind must answer this."""
        raise NotImplementedError

    def _find_map_const(self, label: MapLabel) -> MapConst:
        """The map's id, or "" for a label that names no map."""
        return self.list_maps().get(label, MapConst(""))

    def _open_named_form(self, name: str, label: MapLabel, doing: str) -> Form:
        action_class: type[RecordAction] | None = self.form(name)
        if action_class is None:
            raise Refused(f"{doing} is not wired up yet")
        const: MapConst = self._find_map_const(label)
        return BridgedForm(action_class, const, self)

    def _open_adder_form(self, label: MapLabel, kind: EntityKind) -> Form:
        word: str = _ADDER_WORDS.get(kind, kind.value)
        action_classes: tuple[type[RecordAction], ...] = self.adders(word)
        if not action_classes:
            raise Refused(f"adding a {word} is not wired up yet")
        const: MapConst = self._find_map_const(label)
        forms: tuple[BridgedForm, ...] = tuple(
            BridgedForm(action_class, const, self) for action_class in action_classes)
        return forms[0] if len(forms) == 1 else self.combine_adders(kind, forms)

    def _open_reword_form(self, label: MapLabel, ref: Ref) -> Form:
        reword: type[RecordAction] | None = self.form(_REWORD_FORM)
        if reword is None:
            raise Refused("rewording text is not wired for this tree — "
                          "the words are on screen to read")
        block: TextRef = self._find_text_block(label, ref)
        # A label is no identity, since one label can hold two boxes, so the
        # line the block opens on goes with it.
        values: dict[str, str] = {"label": block.label, "owner": block.owner,
                                  "at": str(block.lineno), "text": block.prose}
        const: MapConst = self._find_map_const(label)
        return BridgedForm(reword, const, self, initial_values=values,
                           boxes={"text": block.box})

    def _find_text_block(self, label: MapLabel, ref: Ref) -> TextRef:
        for block in self.list_texts(label):
            if (block.owner, block.label, block.lineno) == ref.handle:
                return block
        raise Refused("that text is no longer where it was")

    def _open_editor_form(self, label: MapLabel, ref: Ref) -> Form:
        const: MapConst = self._find_map_const(label)
        # A couple of maps have a header and no script file, so the words are
        # read only for a row that could have any.
        said: list[TextRef] = [] if ref.what == _MAP_ROW else self.list_texts(label)
        action_class, values, boxes = self.editor(label, const, ref, said)
        return BridgedForm(action_class, const, self, initial_values=values,
                           boxes=boxes, target=ref)

    def _open_deletion_form(self, label: MapLabel, ref: Ref) -> Form:
        if ref.what == TEXT_REF:
            raise Refused("deleting a text is not something this does")
        const: MapConst = self._find_map_const(label)
        action: RecordAction = self.deletion(label, const, ref)
        return BridgedDeletion(action, self.root)
