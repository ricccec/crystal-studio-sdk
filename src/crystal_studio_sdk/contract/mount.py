"""Which hack is this tree. **The mount point.**

This is the one module allowed to know that hacks exist at all — and it knows
them only as a registry of names it asks in turn, never by branching on one.
What a hack must *answer* once mounted is the rest of this package, which knows
no names. This module owns the space between: discover the registered adapters,
ask each whether it claims this tree, and build the one that is chosen.

Recognition is inverted on purpose. A mount that recognised trees itself would
hold knowledge of every layout that no third-party adapter could join or
correct. Each adapter module answers for itself instead, in two calls:
`claims(root)` returns `True`, nothing, or a :class:`NearMiss` with a reason,
and `build_hack(root, files)` builds its :class:`~.hack.Hack`. Only the chosen
adapter is built.

Three functions, by how much of the registry they ask and whether they raise:

- :func:`find_claims` asks every adapter and returns every claimant and every
  near-miss. It raises nothing: an adapter that cannot be loaded or whose
  `claims` raises is reported as a near-miss.
- :func:`ask_adapter` asks only the adapter of one name, and likewise returns a
  :class:`NearMiss` instead of raising.
- :func:`mount` is for callers that have nobody to ask. It raises
  :class:`UnknownTree` when nothing claims the tree or the claimant cannot be
  built, and :class:`AmbiguousTree` when several claim it, because two adapters
  may both honestly recognise one tree and the mount does not rank them: the
  caller chooses.

Registration is entry points (`[project.entry-points."crystal_studio.plugins"]`
in the adapter's `pyproject.toml`), and it is the same path for every adapter,
whoever ships it. `--hack-path` (`hack_path` here) loads one more from a file,
for an author iterating on a tree who would rather not reinstall between runs.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol, TypeAlias, cast

from .files import LoadedTree, ParsedTree, ReadOnlyTree
from .hack import Hack

_GROUP = "crystal_studio.plugins"


class UnknownTree(RuntimeError):
    """No adapter claimed this tree, or its one claimant could not be built. On
    no claim the message gathers what each one *looked for*, because "unknown" is
    not actionable and "no map file ends with _MapEvents, and no
    maps/second_map_headers.asm either" is."""


class AmbiguousTree(UnknownTree):
    """Several adapters claimed this tree and the mount does not rank them.
    `adapters` holds their registry names, sorted. It is an :class:`UnknownTree`
    so that a handler written before two claims were possible still catches it."""

    def __init__(self, root: Path, adapters: tuple[str, ...]) -> None:
        self.adapters: tuple[str, ...] = adapters
        names: str = ", ".join(adapters)
        super().__init__(
            f"{root} is claimed by more than one adapter ({names}); the mount "
            "does not rank adapters, so the user must choose which one to use.")


@dataclass(frozen=True)
class NearMiss:
    """Why an adapter did not claim this tree, or could not open it. `reason`
    is the adapter's own words when it declines; for a failed load, `claims` or
    build, and for a wrong answer, the mount writes it. `hack` names the adapter,
    so two near-misses read as two voices rather than one committee-authored
    sentence."""
    hack: str
    reason: str


class _AdapterModule(Protocol):
    def claims(self, root: Path) -> object: ...  # third-party: checked on arrival

    def build_hack(self, root: Path, files: ParsedTree) -> Hack: ...


_LoadAdapter: TypeAlias = Callable[[], _AdapterModule]


@dataclass(frozen=True)
class Claimant:
    """An adapter that claims a tree and is not built yet. `name` is the one it
    is registered under."""
    name: str
    _root: Path
    _adapter: _AdapterModule

    def build_hack(self, files: ParsedTree) -> Hack | NearMiss:
        """This adapter's hack, reading the tree's sources through `files`. A
        build that fails is answered as a near-miss with its reason."""
        try:
            return self._adapter.build_hack(self._root, files)
        except Exception as exc:  # a third-party adapter is now in the loop
            return NearMiss(self.name,
                            f"could not open the tree: {type(exc).__name__}: {exc}")


@dataclass(frozen=True)
class Claims:
    """Every adapter's answer for one tree. `claimed` is keyed by the name the
    adapter is registered under, which is the name :func:`ask_adapter` takes and
    can differ from the built hack's own name; `missed` holds every near-miss,
    in registry order. An adapter that answered `None` is in neither."""
    claimed: dict[str, Claimant]
    missed: list[NearMiss]


def find_claims(root: Path, hack_path: Path | None = None) -> Claims:
    """Ask every registered adapter whether it claims `root`.

    Every adapter is asked, not just the first to match, so a caller can see all
    the claimants and every reason a hack declined. Nothing here raises: the
    moment an adapter this repo did not write can run here it can also fail, and
    one broken adapter should degrade to a near-miss, not take discovery down
    with it."""
    claimed: dict[str, Claimant] = {}
    missed: list[NearMiss] = []
    for name, load in _get_registered_hacks(hack_path):
        answer: Claimant | NearMiss | None = _ask_one(root, name, load)
        if isinstance(answer, Claimant):
            claimed[name] = answer
        elif isinstance(answer, NearMiss):
            missed.append(answer)
    return Claims(claimed, missed)


def ask_adapter(
        root: Path, name: str, hack_path: Path | None = None) -> Claimant | NearMiss:
    """Ask only the adapter registered as `name`, and load only that one.

    Always answers with the claimant or a reason: an adapter that declines keeps
    its own near-miss, one that fails or says nothing, or is not installed, gets
    one written here, because the caller named it and needs to be told why it
    did not mount."""
    registry: dict[str, _LoadAdapter] = dict(_get_registered_hacks(hack_path))
    load: _LoadAdapter | None = registry.get(name)
    if load is None:
        return NearMiss(name, "no adapter by that name is installed")
    answer: Claimant | NearMiss | None = _ask_one(root, name, load)
    if answer is None:
        return NearMiss(name, "declined without giving a reason")
    return answer


def mount(root: Path, hack_path: Path | None = None,
          files: ParsedTree | None = None) -> Hack:
    """The hack of the one adapter that claims this tree, reading through
    `files`, or through a new copy of the tree's files when none is given.
    :class:`UnknownTree` when no adapter claims it or that one cannot be built,
    :class:`AmbiguousTree` when several do.

    Loud on purpose, and measured: before this gate existed, five of the eight
    prism parsers failed *silently* on a pokecrystal checkout (`None`, `[]`,
    `{}`), so the studio opened on one and reported an empty repo with a
    straight face. An error that names the tree beats a session that swears the
    repo has no maps in it."""
    claims: Claims = find_claims(root, hack_path)
    if len(claims.claimed) > 1:
        raise AmbiguousTree(root, tuple(sorted(claims.claimed)))
    if not claims.claimed:
        raise UnknownTree(_explain_no_claim(root, claims.missed))
    (only,) = claims.claimed.values()
    if files is None:
        copy: LoadedTree = LoadedTree(root)
        files = ReadOnlyTree(copy)
    built: Hack | NearMiss = only.build_hack(files)
    if isinstance(built, NearMiss):
        raise UnknownTree(f"{built.hack} claims {root} and {built.reason}")
    return built


def _ask_one(
        root: Path, name: str, load: _LoadAdapter) -> Claimant | NearMiss | None:
    """One adapter's answer. A failure to load or to answer, and an answer that
    is not `True`, a near-miss or `None`, are near-misses."""
    try:
        adapter: _AdapterModule = load()
        answer: object = adapter.claims(root)
    except Exception as exc:  # a third-party adapter is now in the loop
        return NearMiss(name, f"could not answer: {type(exc).__name__}: {exc}")
    if answer is True:
        return Claimant(name, root, adapter)
    if answer is None or isinstance(answer, NearMiss):
        return answer
    return NearMiss(name, f"answered with a {type(answer).__name__}, where claims "
                          "answers True, a NearMiss or None")


def _explain_no_claim(root: Path, missed: list[NearMiss]) -> str:
    """The message when nothing claimed: every near-miss, by hack, sorted for a
    stable read. Empty means no adapter is registered at all, which is not the
    tree's fault and says so — and is not necessarily anybody's fault, because an
    adapter is a separate distribution that may simply not be installed yet.
    Both readings of an empty registry are offered rather than one asserted."""
    if not missed:
        return (f"no adapter is registered under the {_GROUP!r} entry-point "
                f"group, so nothing could even look at {root}. An adapter is what "
                "teaches these tools one hack's layout, and it registers itself "
                "when installed — so either none is installed yet, or one is on "
                "disk and was never installed, which registers nothing.")
    reasons = "; ".join(f"{m.hack} {m.reason}"
                        for m in sorted(missed, key=lambda m: m.hack))
    return f"{root} is a tree no adapter claims: {reasons}."


def _get_registered_hacks(
        hack_path: Path | None) -> list[tuple[str, _LoadAdapter]]:
    """Each registered adapter as `(name, load)`, sorted by name for stable
    messages. `load()` imports the adapter and returns its module — deferred,
    so enumerating the registry imports no reader, writer or linter, only the
    module that gets asked. A `--hack-path` override replaces the entry point
    of the same name, which is how an author iterates on `prism` without
    reinstalling over the installed one."""
    reg: dict[str, _LoadAdapter] = {}
    for ep in importlib.metadata.entry_points(group=_GROUP):
        reg[ep.name] = ep.load
    if hack_path is not None:
        name, load = _load_hack_from_path(Path(hack_path))
        reg[name] = load
    return sorted(reg.items())


def _load_hack_from_path(path: Path) -> tuple[str, _LoadAdapter]:
    """A `--hack-path` adapter, loaded from a file rather than the registry: the
    `claim.py` inside a directory, or the file itself, named for its package so
    an override of `prism` replaces prism. Loaded this way it has no package to
    hang a relative import on, so the module must reach the contract by its
    installed name (`crystal_studio_sdk.contract`) — the package a third-party
    adapter depends on anyway."""
    claim = path / "claim.py" if path.is_dir() else path
    name = claim.parent.name if claim.name == "claim.py" else claim.stem

    def load() -> _AdapterModule:
        spec = importlib.util.spec_from_file_location(f"_hack_path_{name}", claim)
        if spec is None or spec.loader is None:
            raise ImportError(f"{claim} is not an importable Python module")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return cast(_AdapterModule, module)

    return name, load
