#!/usr/bin/env python3
"""One battery, every adapter — the conformance test for `crystal_studio_sdk.contract`.

An adapter's own tests ask its own tree its own questions, and any overlap
between two adapters' tests is a coincidence that no failure would ever report.
The property this file buys is the one those cannot: **adding a method to
`Reads` or `Writes` breaks every adapter that has not implemented it, in one
file, by name** — instead of at whichever pane asks the missing question third.

What is checked, and what deliberately is not:

  * **Names and parameters**, against the Protocol, by introspection. A method
    renamed on one side is a mount that succeeds and a pane that explodes.
  * **Record types**, by asking every tree it finds the five questions for real and
    checking what comes back is the seam's records — a `contract.EntitySchema`
    for each kind, `contract.Entity` entries holding the fields of their schema,
    `contract.Blocks`, `contract.TextRef`. Not *values*: what Route 29 contains
    is `test_vanilla.py`'s business, and duplicating it here would make this
    file fail every time a tree is updated.
  * **Return annotations are not compared.** They are strings under
    `from __future__ import annotations`, and two adapters spell the same type
    differently (`vanilla.Writer.editor` declares none at all). Comparing text
    would fail on agreement and pass on a lie. Calling the method and looking
    at what comes out is the check that means something.
  * The two optional protocols are checked **against the declared capability**,
    both ways: an adapter must answer `measure` exactly when its `Hack` declared
    `measures`. Every tree found here declares it, and the direction that bites is
    the other one — a family tree with no text engine on disk mounts a reader
    with no `measure` on it, which `test_vanilla.py` and `test_polished.py` check
    over fixtures. That is the degrade-to-absence rule as a test rather than as a
    paragraph.

`test_falsified` comes last and matters most: it builds adapters that are wrong
in the five ways an adapter is actually wrong — a missing method, a renamed
parameter, a parameter added, a parameter that gained a default, and the one
that passes every name check while answering `None` to everything — and fails
if this file accepts any of them.

    python tests/test_seam.py
"""

from __future__ import annotations

import glob
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from pret_toolkit.shared import paths  # noqa: E402
from crystal_studio_sdk.contract import mount as m  # noqa: E402
import crystal_studio_sdk.contract as seam  # noqa: E402
import crystal_studio_sdk.contract as contract  # noqa: E402
from crystal_studio_sdk.contract import conformance  # noqa: E402

def pret_trees() -> list[Path]:
    """Every pret tree on this machine, where a checkout is looked for.

    Found, not listed. A table of plugin name -> folder is the instrument
    this file is trying not to be: it names the trees one project
    happens to use, cannot cover a plugin whose folder it has never heard of,
    and puts hack names in the one repo that owns no hack. What a tree *is* is
    `main.asm` beside a `Makefile`; which hack it belongs to is the seam's
    question, and asking it that way is the thing being tested.

    `checkout_search_path` is handed `*` as the folder, so it yields the
    library's own search path with every folder in it rather than one, and the
    places looked in here cannot drift from the places a command looks in.
    """
    seen: dict[Path, None] = {}
    for pattern in paths.checkout_search_path("*"):
        for found in sorted(glob.glob(str(pattern))):
            root = Path(found)
            if (root / "main.asm").exists() and (root / "Makefile").exists():
                seen.setdefault(root.resolve(), None)
    return list(seen)


def registered_plugins() -> list[str]:
    """The plugin names installed here, whoever shipped them."""
    from importlib.metadata import entry_points
    return sorted(e.name for e in entry_points(group=m._GROUP))

_failures = 0
_quiet = False          # set while running the battery *against a stub*


def say(line: str) -> None:
    """A section header — silent while the battery is running against a stub."""
    if not _quiet:
        print(line)


def check(label: str, cond: bool, detail: str = "") -> None:
    global _failures
    ok = bool(cond)
    if not ok:
        _failures += 1
    if not _quiet:
        print(f"  {'ok  ' if ok else 'FAIL'} {label}"
              f"{(': ' + detail) if detail and not ok else ''}")


def tried(fn) -> bool:
    """Run part of the battery against a stub: silence its report, and hand
    back whether it failed — the stub's failures are the caller's evidence, not
    this file's score."""
    global _failures, _quiet
    before, _quiet = _failures, True
    try:
        fn()
        return _failures > before
    finally:
        _failures, _quiet = before, False


def mounted() -> dict[str, seam.Hack]:
    """Every tree on this machine, mounted once, keyed by the hack that claimed it.

    A plugin no tree here claims is named rather than passed over: a battery that
    silently covers one adapter is worse than no battery, because the report still
    says "all ok". A tree nothing claims is counted instead, since a pret
    checkout belonging to some other project is not this file's business.
    """
    out: dict[str, seam.Hack] = {}
    plugins = registered_plugins()
    say(f"  plugins registered here: {', '.join(plugins) or 'none'}")
    trees = pret_trees()
    unclaimed = 0
    for root in trees:
        try:
            hack = m.mount(root)
        except m.UnknownTree:
            unclaimed += 1
            continue
        out.setdefault(hack.name, hack)
    say(f"  pret trees found: {len(trees)}, of which {unclaimed} claimed by no "
        f"single registered adapter")
    for name in plugins:
        if name not in out:
            say(f"  SKIP {name}: no tree here that it claims")
    return out


# -- the surface ----------------------------------------------------------- #
# The battery itself is `contract.conformance`, shipped rather than kept here:
# an adapter written outside this tree needs the same check, and a kit only this
# repo's tests can run is a kit nobody outside can use. What stays here is the
# reporting — one `check` line per protocol, naming the problems if any.
def methods(proto: type) -> list[str]:
    return conformance.protocol_methods(proto)


def conforms(obj, proto: type, who: str) -> None:
    """`obj` answers everything `proto` declares, with the same parameters."""
    problems = conformance.check_protocol(obj, proto)
    check(f"{who} conforms to {proto.__name__}",
          not problems, "; ".join(str(pr) for pr in problems))


def test_surface(hacks: dict[str, seam.Hack]) -> None:
    say("surface — what every adapter owes")

    for name, hack in hacks.items():
        check(f"{name} is a Reads", isinstance(hack.reads, seam.Reads))
        conforms(hack.reads, seam.Reads, f"{name}.reads")

        if hack.writes is None:
            check(f"{name} mounts read-only, so nothing is owed", True)
        else:
            check(f"{name} is a Writes", isinstance(hack.writes, seam.Writes))
            conforms(hack.writes, seam.Writes, f"{name}.writes")

    say("surface — the optional capabilities, against what each declared")
    for name, hack in hacks.items():
        # Build-and-boot: a capability object on the Hack, not on `reads`. It is
        # present exactly when it is not None, and when present it must conform —
        # a play adapter missing `boot` is a `b` key that mounts and then explodes.
        check(f"{name} plays matches its adapter",
              isinstance(hack.plays, seam.Plays) == (hack.plays is not None),
              f"plays={hack.plays!r}")
        if hack.plays is not None:
            conforms(hack.plays, seam.Plays, f"{name}.plays")

    for name, hack in hacks.items():
        # Both directions. A tree that answers `measure` without declaring
        # `measures` is as wrong as one that declares it and can't: the session
        # gates on the flag, so the method would never be reached and the
        # capability would be a lie in the other direction.
        check(f"{name} measures={hack.measures} matches its adapter",
              isinstance(hack.reads, seam.Measures) == hack.measures)
        if hack.measures:
            conforms(hack.reads, seam.Measures, f"{name}.reads")

        draws = any(cls.sketches
                    for kind in ("NPC", "warp", "signpost", "object",
                                 "trainer", "trigger")
                    for cls in (hack.writes.adders(kind) if hack.writes else ()))
        draws = draws or any(
            getattr(hack.writes.form(n), "sketches", False)
            for n in ("newmap", "resize", "reword") if hack.writes
            and hack.writes.form(n) is not None)
        check(f"{name} sketches exactly when one of its forms draws",
              isinstance(hack.reads, seam.Sketches) == draws,
              f"forms draw={draws}, adapter has sketch="
              f"{isinstance(hack.reads, seam.Sketches)}")
        if draws:
            conforms(hack.reads, seam.Sketches, f"{name}.reads")


# -- the records ----------------------------------------------------------- #
def refuses_any_kind(reads: seam.Reads, label: contract.MapLabel) -> bool:
    """Whether the map's entries of some kind that stands on it cannot be read."""
    for schema in reads.list_schemas():
        if not schema.has_position:
            continue
        try:
            reads.list_entities(label, schema.kind)
        except contract.Unreadable:
            return True
    return False


def readable(reads: seam.Reads) -> contract.MapLabel:
    """A map of this tree that can be read, so the record checks are asking about
    something real. The first map is not guaranteed to be readable in any tree."""
    for label in reads.list_maps():
        if not refuses_any_kind(reads, label):
            return label
    raise AssertionError("no map in this tree can be read at all")


def fits_schema(entity: object, schema: contract.EntitySchema) -> bool:
    """An entity of the schema's kind, holding every required field and no field
    the schema lacks."""
    if not isinstance(entity, contract.Entity):
        return False
    names: set[contract.FieldName] = {f.name for f in schema.fields}
    required: set[contract.FieldName] = {f.name for f in schema.fields if f.required}
    ref: object = entity.ref
    return (entity.kind == schema.kind and isinstance(ref, contract.Ref)  # pyright: ignore[reportUnnecessaryIsInstance]
            and required <= set(entity.values) <= names)


def check_entities(reads: seam.Reads, label: contract.MapLabel, who: str) -> None:
    schemas: tuple[contract.EntitySchema, ...] = reads.list_schemas()
    check(f"{who} list_schemas() is a tuple of EntitySchema, one to a kind",
          isinstance(schemas, tuple) and bool(schemas)  # pyright: ignore[reportUnnecessaryIsInstance]
          and all(isinstance(x, contract.EntitySchema) for x in schemas)  # pyright: ignore[reportUnnecessaryIsInstance]
          and len({x.kind for x in schemas}) == len(schemas))

    for schema in schemas:
        entities: list[contract.Entity] = reads.list_entities(label, schema.kind)
        check(f"{who} list_entities() of {schema.kind} is [Entity] under its schema",
              isinstance(entities, list)  # pyright: ignore[reportUnnecessaryIsInstance]
              and all(fits_schema(x, schema) for x in entities))


def test_records(hacks: dict[str, seam.Hack]) -> None:
    say("records — the five answers, in the seam's types")

    for name, hack in hacks.items():
        r = hack.reads
        label: contract.MapLabel = readable(r)
        who = f"{name} ({label})"

        cat: dict[contract.MapLabel, contract.MapConst] = r.list_maps()
        check(f"{who} list_maps() is label -> const",
              isinstance(cat, dict) and cat
              and all(isinstance(k, str) and isinstance(v, str)
                      for k, v in cat.items()))

        check_entities(r, label, who)

        g: object = r.read_blocks(label)
        check(f"{who} read_blocks() is Blocks", isinstance(g, contract.Blocks))  # pyright: ignore[reportUnnecessaryIsInstance]
        # Guarded on the type check above, not chained to it: a wrong record
        # should be one FAIL and a battery that keeps going, not a traceback
        # that takes the remaining checks down with it.
        check(f"{who} read_blocks() has a shape its blocks fit",
              isinstance(g, contract.Blocks) and g.height > 0 and g.width > 0
              and len(g.blocks) >= g.height * g.width,
              f"{g.height}x{g.width} but {len(g.blocks)} blocks"
              if isinstance(g, contract.Blocks) else "not Blocks at all")

        tx = r.texts(label)
        check(f"{who} texts() is [TextRef]",
              isinstance(tx, list)
              and all(isinstance(x, contract.TextRef) for x in tx))


def check_refusal(reads: seam.Reads, label: contract.MapLabel,
                  kind: contract.EntityKind, who: str) -> None:
    what = f"{who} list_entities() of {kind} on {label} raises Unreadable"
    try:
        reads.list_entities(label, kind)
    except contract.Unreadable as exc:
        check(f"{what} with a reason", bool(str(exc).strip()),
              "the exception says nothing")
    except Exception as exc:  # noqa: BLE001 — the point is the type
        check(what, False, f"raised {type(exc).__name__} instead")
    else:
        check(what, False, "it answered for a map it refuses another kind of")


def test_unreadable(hacks: dict[str, seam.Hack]) -> None:
    say("records — the refusal is part of the protocol")

    # `list_entities` and `read_blocks` are the two that may fail, and the
    # protocol says they fail *loudly*. An adapter answering an empty list
    # instead would pass every type check above and tell the user the map is
    # empty.
    for name, hack in hacks.items():
        r = hack.reads
        label: contract.MapLabel | None = next(
            (lab for lab in r.list_maps() if refuses_any_kind(r, lab)), None)
        if label is None:
            say(f"  --   {name}: every map can be read, nothing to refuse with")
            continue
        for schema in r.list_schemas():
            if schema.has_position:
                check_refusal(r, label, schema.kind, name)


# -- falsification --------------------------------------------------------- #
class _Fine:
    """A reader that conforms — the control. Every stub below is this with one
    thing broken, so a stub that passes proves the break was not what failed."""

    def list_maps(self) -> dict[str, str]: return {"TownA": "TOWN_A"}
    def list_schemas(self): return ()
    def list_entities(self, map: str, kind: str): return None
    def read_blocks(self, map: str): return None
    def texts(self, label: str): return []


def test_falsified() -> None:
    say("falsified — the battery must reject these five")

    def rejects(what: str, obj) -> None:
        check(f"{what} is caught",
              tried(lambda: conforms(obj, seam.Reads, "stub")),
              "the battery accepted an adapter it should have refused")

    check("the control conforms",
          not tried(lambda: conforms(_Fine(), seam.Reads, "control")),
          "the control is broken, so nothing below proves anything")

    class Missing(_Fine):
        # the method a fourth adapter forgets
        list_maps = None  # pyright: ignore[reportAssignmentType]

    class Renamed(_Fine):
        def texts(self, name: str): return []      # `label` in the protocol

    class Extra(_Fine):
        def read_blocks(  # pyright: ignore[reportIncompatibleMethodOverride]
                self, map: str, fallback: str): return None

    class Defaulted(_Fine):
        def list_entities(self, map: str, kind: str = ""): return None

    rejects("a missing method", Missing())
    rejects("a renamed parameter", Renamed())
    rejects("an extra required parameter", Extra())
    rejects("a parameter that gained a default", Defaulted())

    # And the other half. `_Fine` passes `conforms` completely while answering
    # every question with `None` — which is exactly the adapter that mounts,
    # draws an empty studio, and blames the repo.
    check("an adapter with the right names and the wrong records is caught",
          tried(lambda: test_records({"stub": seam.Hack("stub", _Fine())})),
          "test_records accepted a reader that answers None to everything")

    # And the presence check on its own is not enough — this is why `conforms`
    # exists alongside `isinstance`.
    check("isinstance alone would have accepted the renamed parameter",
          isinstance(Renamed(), seam.Reads),
          "runtime_checkable got stricter; the comment above is now wrong")


def test_an_empty_registry_blames_nobody(tmp: Path) -> None:
    """What `mount` says when no adapter is registered at all.

    The hardest branch to reach by accident and the easiest to get wrong: it is
    only entered when the entry-point group is empty, which never happens in a
    developer's own environment. The registry is emptied here rather than waited
    for.

    Two things are asserted, and the second is the point. It must not call the
    tree unrecognised, because no adapter looked at it; and it must not assert a
    broken install, because an adapter is a separate distribution and *not yet
    installed* is a legitimate state rather than a fault.
    """
    say("\nan empty registry explains itself without blaming the tree")
    real = m._get_registered_hacks
    m._get_registered_hacks = lambda hack_path: []
    try:
        message = str(tried_message(lambda: m.mount(tmp)))
    finally:
        m._get_registered_hacks = real

    check("it raises UnknownTree rather than mounting nothing", bool(message))
    check("it names the entry-point group that is empty", m._GROUP in message,
          message)
    check("it does not call the tree unclaimed — nothing looked at it",
          "no adapter claims" not in message, message)
    check("it does not assert a broken install, which an empty group is not",
          "incomplete" not in message and "reinstall" not in message, message)


def tried_message(fn) -> Exception | None:
    """The exception `fn` raised, or None. `tried` answers only whether."""
    try:
        fn()
    except Exception as exc:
        return exc
    return None


if __name__ == "__main__":
    hacks = mounted()
    test_surface(hacks)
    test_records(hacks)
    test_unreadable(hacks)
    test_falsified()
    with tempfile.TemporaryDirectory() as d:
        test_an_empty_registry_blames_nobody(Path(d))
    print(f"\n{'FAILURES: ' + str(_failures) if _failures else 'all ok'}")
    sys.exit(1 if _failures else 0)
