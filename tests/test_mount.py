#!/usr/bin/env python3
"""The mount answers without raising: `find_claims`, `ask_adapter`, `mount`.

Every adapter here is a fake with a neutral name (`alpha`, `beta`, `gamma`), so
the mount is tested as a registry it asks in turn and nothing else. The registry
is controlled by replacing `importlib.metadata.entry_points` with real
`EntryPoint` objects, so `EntryPoint.load` and `_get_registered_hacks` run for
real.

Each test is a strict expected failure until the group's code exists: it must
fail on its own assertion (a name that is not built yet is asserted, not
imported), and a test that passes while still marked fails the file. The coder
removes the `expected_failure` decorator of a test when it goes green.

    python tests/test_mount.py              # markers honoured
    python tests/test_mount.py --runxfail   # markers ignored: show each assertion
"""

from __future__ import annotations

import importlib.metadata
import inspect
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Generator, cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from crystal_studio_sdk.contract import mount as m  # noqa: E402
from crystal_studio_sdk.contract.files import DataPath, LoadedTree, ReadOnlyTree  # noqa: E402
from crystal_studio_sdk.contract.hack import Hack  # noqa: E402
from crystal_studio_sdk.contract.mount import NearMiss, UnknownTree  # noqa: E402

PLUGIN_GROUP = "crystal_studio.plugins"
TOUCHED_MODULE = "fake_touched_log"
ROOT: Path = Path("/nowhere/tree")
NOTES: DataPath = DataPath("notes.txt")
STUB_READS: Any = object()

#: What a fake adapter is like. "claim", "miss", "none" and "raise" say how its
#: `claims` ends, a claim being a `Hack` until the mount has `Claimant` and `True`
#: from then on; "loadfail" is a module that cannot be imported; "buildfail" and
#: "nobuild" claim and cannot be built; "answers-*" answer something that is
#: neither yes, a near-miss nor nothing.
Behaviour = str
CLAIMING: tuple[Behaviour, ...] = ("claim", "buildfail", "nobuild")
TestFn = Callable[[], None]
_EXPECTED_FAILURES: dict[str, str] = {}


def expected_failure(reason: str) -> Callable[[TestFn], TestFn]:
    def register(fn: TestFn) -> TestFn:
        _EXPECTED_FAILURES[fn.__name__] = reason
        return fn
    return register


def need(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def api_name(name: str) -> Any:
    need(hasattr(m, name), f"{name} is not built yet")
    return getattr(m, name)


def yes_answer(hack: Hack) -> object:
    """What `claims` answers this mount for a tree it claims."""
    return True if hasattr(m, "Claimant") else hack


def fresh_files() -> ReadOnlyTree:
    copy: LoadedTree = LoadedTree(ROOT)
    return ReadOnlyTree(copy)


def build_claimed(claimed: Any) -> Any:
    """The hack behind one value of `claimed`, or behind `ask_adapter`'s answer."""
    build: Any = getattr(claimed, "build_hack", None)
    if build is None:
        return claimed
    files: ReadOnlyTree = fresh_files()
    return build(files)


class FakeRegistry:
    """The adapters a test installs, the names whose `claims` ran, and the names
    whose `build_hack` ran with the files each was handed."""

    def __init__(self) -> None:
        self.touched: list[str] = []
        self.hacks: dict[str, Hack] = {}
        self.built: list[str] = []
        self.handed: dict[str, object] = {}
        self.entry_points: list[importlib.metadata.EntryPoint] = []

    def install(self, name: str, behaviour: Behaviour) -> None:
        if behaviour == "loadfail":
            module_name = f"fake_adapter_missing_{name}"
        else:
            module_name = f"fake_adapter_{name}"
            sys.modules[module_name] = self._module_for(name, behaviour)
        entry_point: importlib.metadata.EntryPoint = importlib.metadata.EntryPoint(
            name=name, value=module_name, group=PLUGIN_GROUP)
        self.entry_points.append(entry_point)

    def _module_for(self, name: str, behaviour: Behaviour) -> types.ModuleType:
        hack: Hack = Hack(f"hack-of-{name}", STUB_READS)
        self.hacks[name] = hack
        miss: NearMiss = NearMiss(name, f"{name} sees no marker")

        others: dict[Behaviour, object] = {
            "answers-hack": hack, "answers-text": "yes", "answers-false": False}

        def claims(root: Path) -> object:
            self.touched.append(name)
            if behaviour in CLAIMING:
                return yes_answer(hack)
            if behaviour in others:
                return others[behaviour]
            if behaviour == "miss":
                return miss
            if behaviour == "raise":
                raise ValueError(f"{name} is broken")
            return None

        def build_hack(root: Path, files: object) -> Hack:
            self.built.append(name)
            self.handed[name] = files
            if behaviour == "buildfail":
                raise ValueError(f"{name} cannot open this tree")
            return hack

        module: types.ModuleType = types.ModuleType(f"fake_adapter_{name}")
        setattr(module, "claims", claims)
        if behaviour != "nobuild":
            setattr(module, "build_hack", build_hack)
        return module


@contextmanager
def registry(adapters: dict[str, Behaviour]) -> Generator[FakeRegistry]:
    fake: FakeRegistry = FakeRegistry()
    for name, behaviour in adapters.items():
        fake.install(name, behaviour)
    real_entry_points: Any = importlib.metadata.entry_points
    log_module: types.ModuleType = types.ModuleType(TOUCHED_MODULE)
    setattr(log_module, "TOUCHED", fake.touched)
    sys.modules[TOUCHED_MODULE] = log_module

    def entry_points(group: str) -> list[importlib.metadata.EntryPoint]:
        return list(fake.entry_points)

    importlib.metadata.entry_points = entry_points  # type: ignore[assignment]
    try:
        yield fake
    finally:
        importlib.metadata.entry_points = real_entry_points
        sys.modules.pop(TOUCHED_MODULE, None)
        for name in adapters:
            sys.modules.pop(f"fake_adapter_{name}", None)


def write_hack_path_adapter(folder: Path, name: str, answer: str) -> Path:
    """A `--hack-path` adapter: `<folder>/<name>/claim.py`, loaded from the file."""
    adapter_dir: Path = folder / name
    adapter_dir.mkdir()
    source: str = (
        f"import {TOUCHED_MODULE}\n"
        "from crystal_studio_sdk.contract.hack import Hack\n"
        "from crystal_studio_sdk.contract.mount import NearMiss\n"
        "from crystal_studio_sdk.contract import mount as m\n"
        "def build_hack(root, files):\n"
        f"    return Hack('hack-of-{name}-path', None)\n"
        "def claims(root):\n"
        f"    {TOUCHED_MODULE}.TOUCHED.append('{name}-path')\n"
        f"    return {answer}\n")
    (adapter_dir / "claim.py").write_text(source)
    return adapter_dir


def write_hack_path_adapter_without_claims(folder: Path, name: str) -> Path:
    """A `--hack-path` module that imports cleanly and defines no `claims`."""
    adapter_dir: Path = folder / name
    adapter_dir.mkdir()
    (adapter_dir / "claim.py").write_text("NAME = 'no claims here'\n")
    return adapter_dir


def raised_by(fn: Callable[[], Any]) -> BaseException | None:
    try:
        fn()
    except Exception as exc:
        return exc
    return None


# --- find_claims ----------------------------------------------------------

def test_find_claims_one_claim_is_keyed_by_registry_name() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "claim", "beta": "miss"}) as fake:
        claims: Any = find_claims(ROOT)
        need(list(claims.claimed) == ["alpha"],
             f"claimed keys are {list(claims.claimed)}, not ['alpha'] "
             "(the registry name, not Hack.name)")
        need(build_claimed(claims.claimed["alpha"]) is fake.hacks["alpha"],
             "claimed['alpha'] is not alpha's Hack")
        need(claims.missed == [NearMiss("beta", "beta sees no marker")],
             f"missed is {claims.missed}, not beta's own near-miss")


def test_find_claims_none_claims_returns_every_near_miss_in_order() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"gamma": "miss", "alpha": "miss", "beta": "miss"}):
        claims: Any = find_claims(ROOT)
        need(claims.claimed == {}, f"claimed is {claims.claimed}, not empty")
        names: list[str] = [near.hack for near in claims.missed]
        need(names == ["alpha", "beta", "gamma"],
             f"missed names are {names}, not every adapter in registry order")


def test_find_claims_several_claims_all_reported() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "claim", "beta": "claim", "gamma": "miss"}):
        claims: Any = find_claims(ROOT)
        need(sorted(claims.claimed) == ["alpha", "beta"],
             f"claimed keys are {sorted(claims.claimed)}, not both claimants")
        need([near.hack for near in claims.missed] == ["gamma"],
             f"missed is {claims.missed}, not gamma's near-miss")


def test_find_claims_raising_claims_becomes_near_miss_and_asking_goes_on() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "raise", "beta": "claim"}) as fake:
        claims: Any = find_claims(ROOT)
        need(fake.touched == ["alpha", "beta"],
             f"asked {fake.touched}: adapters after the raising one were skipped")
        need(list(claims.claimed) == ["beta"],
             f"claimed keys are {list(claims.claimed)}, not ['beta']")
        need(len(claims.missed) == 1 and claims.missed[0].hack == "alpha",
             f"missed is {claims.missed}, not one near-miss named alpha")
        reason: str = claims.missed[0].reason
        need(reason.startswith("could not answer: ") and "ValueError" in reason,
             f"reason is {reason!r}, not 'could not answer: ValueError: ...'")


def test_find_claims_adapter_that_cannot_load_becomes_near_miss() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "loadfail", "beta": "claim"}):
        claims: Any = find_claims(ROOT)
        need(list(claims.claimed) == ["beta"],
             f"claimed keys are {list(claims.claimed)}, not ['beta']")
        need(len(claims.missed) == 1 and claims.missed[0].hack == "alpha"
             and claims.missed[0].reason.startswith("could not answer: "),
             f"missed is {claims.missed}, not a 'could not answer' near-miss for alpha")


def test_find_claims_none_answer_is_in_neither_list() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "none", "beta": "claim"}):
        claims: Any = find_claims(ROOT)
        need(list(claims.claimed) == ["beta"],
             f"claimed keys are {list(claims.claimed)}, not ['beta']")
        need(claims.missed == [], f"missed is {claims.missed}: None must be silent")


def test_find_claims_hack_path_replaces_installed_adapter_of_same_name() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "claim"}) as fake, tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d)
        override: Path = write_hack_path_adapter(
            folder, "alpha", "NearMiss('alpha', 'path declines')")
        claims: Any = find_claims(ROOT, override)
        need(claims.claimed == {}, f"claimed is {claims.claimed}: the installed alpha ran")
        need(claims.missed == [NearMiss("alpha", "path declines")],
             f"missed is {claims.missed}, not the override's near-miss")
        need(fake.touched == ["alpha-path"],
             f"asked {fake.touched}: the installed alpha must never run")


def test_find_claims_hack_path_of_new_name_is_added_beside_installed() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "claim"}), tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d)
        yes: str = "True if hasattr(m, 'Claimant') else Hack('hack-of-delta', None)"
        added: Path = write_hack_path_adapter(folder, "delta", yes)
        claims: Any = find_claims(ROOT, added)
        need(sorted(claims.claimed) == ["alpha", "delta"],
             f"claimed keys are {sorted(claims.claimed)}, not alpha and delta")


def test_find_claims_hack_path_module_without_claims_becomes_near_miss() -> None:
    find_claims: Any = api_name("find_claims")
    with registry({"alpha": "claim"}), tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d)
        added: Path = write_hack_path_adapter_without_claims(folder, "delta")
        claims: Any = find_claims(ROOT, added)
        need(list(claims.claimed) == ["alpha"],
             f"claimed keys are {list(claims.claimed)}, not ['alpha']")
        need(len(claims.missed) == 1 and claims.missed[0].hack == "delta",
             f"missed is {claims.missed}, not one near-miss named delta")
        reason: str = claims.missed[0].reason
        need(reason.startswith("could not answer: AttributeError: ")
             and "'claims'" in reason,
             f"reason is {reason!r}, not a 'could not answer' naming the missing claims")


# --- ask_adapter ----------------------------------------------------------

def test_ask_adapter_claiming_adapter_returns_its_hack_and_asks_only_it() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({"alpha": "claim", "beta": "claim", "gamma": "miss"}) as fake:
        answer: Any = ask_adapter(ROOT, "beta")
        need(build_claimed(answer) is fake.hacks["beta"],
             f"answer is {answer!r}, not beta's claim")
        need(fake.touched == ["beta"], f"asked {fake.touched}, not only beta")


def test_ask_adapter_declining_adapter_returns_its_own_near_miss() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({"alpha": "miss"}):
        answer: Any = ask_adapter(ROOT, "alpha")
        need(answer == NearMiss("alpha", "alpha sees no marker"),
             f"answer is {answer!r}, not the adapter's own near-miss unchanged")


def test_ask_adapter_raising_claims_returns_near_miss() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({"alpha": "raise"}):
        answer: Any = ask_adapter(ROOT, "alpha")
        need(isinstance(answer, NearMiss) and answer.hack == "alpha"
             and answer.reason.startswith("could not answer: ")
             and "ValueError" in answer.reason,
             f"answer is {answer!r}, not a 'could not answer: ValueError' near-miss")


def test_ask_adapter_none_answer_returns_near_miss() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({"alpha": "none"}):
        answer: Any = ask_adapter(ROOT, "alpha")
        need(isinstance(answer, NearMiss) and answer.hack == "alpha"
             and answer.reason != "",
             f"answer is {answer!r}, not a near-miss with a reason")


def test_ask_adapter_unknown_name_returns_near_miss_not_key_error() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({"alpha": "claim"}):
        answer: Any = ask_adapter(ROOT, "zeta")
        need(isinstance(answer, NearMiss) and answer.hack == "zeta"
             and "no adapter by that name is installed" in answer.reason,
             f"answer is {answer!r}, not 'no adapter by that name is installed' for zeta")


def test_ask_adapter_hack_path_override_answers_for_the_name() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({"alpha": "claim"}) as fake, tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d)
        override: Path = write_hack_path_adapter(
            folder, "alpha", "NearMiss('alpha', 'path declines')")
        answer: Any = ask_adapter(ROOT, "alpha", override)
        need(answer == NearMiss("alpha", "path declines"),
             f"answer is {answer!r}, not the override's near-miss")
        need(fake.touched == ["alpha-path"],
             f"asked {fake.touched}: the installed alpha must never run")


def test_ask_adapter_hack_path_module_without_claims_returns_near_miss() -> None:
    ask_adapter: Any = api_name("ask_adapter")
    with registry({}), tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d)
        added: Path = write_hack_path_adapter_without_claims(folder, "delta")
        answer: Any = ask_adapter(ROOT, "delta", added)
        need(isinstance(answer, NearMiss) and answer.hack == "delta"
             and answer.reason.startswith("could not answer: AttributeError: ")
             and "'claims'" in answer.reason,
             f"answer is {answer!r}, not a near-miss naming the missing claims")


# --- mount and AmbiguousTree ---------------------------------------------

def test_mount_one_claim_mounts_and_none_raises_plain_unknown_tree() -> None:
    ambiguous: Any = api_name("AmbiguousTree")
    with registry({"alpha": "claim", "beta": "miss"}) as fake:
        mounted: Hack = m.mount(ROOT)
        need(mounted is fake.hacks["alpha"], f"mounted {mounted!r}, not alpha's Hack")
    with registry({"alpha": "miss", "beta": "miss"}):
        error: BaseException | None = raised_by(lambda: m.mount(ROOT))
        need(isinstance(error, UnknownTree), f"raised {error!r}, not UnknownTree")
        need(not isinstance(error, ambiguous),
             "nothing claimed, yet AmbiguousTree was raised")
        need("alpha sees no marker" in str(error) and "beta sees no marker" in str(error),
             f"message {str(error)!r} does not carry every near-miss")


def test_mount_several_claims_raise_ambiguous_tree_naming_adapters() -> None:
    ambiguous: Any = api_name("AmbiguousTree")
    with registry({"gamma": "claim", "alpha": "claim", "beta": "miss"}):
        error: BaseException | None = raised_by(lambda: m.mount(ROOT))
        need(isinstance(error, ambiguous), f"raised {error!r}, not AmbiguousTree")
        need(isinstance(error, UnknownTree),
             "AmbiguousTree is not a subclass of UnknownTree")
        need(getattr(error, "adapters", None) == ("alpha", "gamma"),
             f"adapters is {getattr(error, 'adapters', None)!r}, not ('alpha', 'gamma') "
             "(sorted registry names, not Hack.name)")
        message: str = str(error)
        need("alpha" in message and "gamma" in message,
             f"message {message!r} does not name the claimants")
        need("choose" in message.lower(),
             f"message {message!r} does not say the user must choose")


def test_mount_agrees_with_find_claims_for_each_setup() -> None:
    find_claims: Any = api_name("find_claims")
    ambiguous: Any = api_name("AmbiguousTree")
    one: dict[str, Behaviour] = {"alpha": "claim", "beta": "miss", "gamma": "raise"}
    none: dict[str, Behaviour] = {"alpha": "miss", "beta": "none"}
    several: dict[str, Behaviour] = {"alpha": "claim", "beta": "claim"}
    with registry(one):
        claims: Any = find_claims(ROOT)
        (only,) = claims.claimed.values()
        need(m.mount(ROOT) is build_claimed(only),
             "mount did not return the hack of find_claims' sole claim")
    with registry(none):
        need(find_claims(ROOT).claimed == {}, "find_claims found a claim in 'none'")
        error: BaseException | None = raised_by(lambda: m.mount(ROOT))
        need(type(error) is UnknownTree, f"mount raised {error!r}, not UnknownTree")
    with registry(several):
        need(len(find_claims(ROOT).claimed) == 2, "find_claims did not see both claims")
        error: BaseException | None = raised_by(lambda: m.mount(ROOT))
        need(type(error) is ambiguous, f"mount raised {error!r}, not AmbiguousTree")


# --- recognising a tree is split from building its adapter ----------------

@expected_failure("find_claims answers a Claimant per adapter and builds none")
def test_find_claims_names_each_claimant_and_builds_no_adapter() -> None:
    claimant: Any = api_name("Claimant")
    with registry({"alpha": "claim", "beta": "claim"}) as fake:
        claims: Any = m.find_claims(ROOT)
        need(sorted(claims.claimed) == ["alpha", "beta"],
             f"claimed keys are {sorted(claims.claimed)}, not both claimants")
        need(all(isinstance(value, claimant) and value.name == name
                 for name, value in claims.claimed.items()),
             f"claimed holds {claims.claimed}, not a Claimant under each registry name")
        need(fake.built == [], f"find_claims built {fake.built}")


@expected_failure("ask_adapter answers a Claimant and builds nothing")
def test_ask_adapter_answers_a_claimant_and_builds_nothing() -> None:
    claimant: Any = api_name("Claimant")
    with registry({"alpha": "claim"}) as fake:
        answer: Any = m.ask_adapter(ROOT, "alpha")
        need(isinstance(answer, claimant) and answer.name == "alpha",
             f"answer is {answer!r}, not a Claimant named alpha")
        need(fake.built == [], f"ask_adapter built {fake.built}")


@expected_failure("a claimant builds its own adapter, from the files it is given")
def test_a_claimant_builds_only_its_adapter_from_the_files_given() -> None:
    api_name("Claimant")
    with registry({"alpha": "claim", "beta": "claim"}) as fake:
        claims: Any = m.find_claims(ROOT)
        files: ReadOnlyTree = fresh_files()
        built: Any = claims.claimed["beta"].build_hack(files)
        need(built is fake.hacks["beta"], f"built {built!r}, not beta's Hack")
        need(fake.built == ["beta"], f"built {fake.built}, not beta alone")
        need(fake.handed["beta"] is files,
             f"beta was handed {fake.handed['beta']!r}, not the files given")


@expected_failure("two claimants are ambiguous and neither is built")
def test_mount_of_an_ambiguous_tree_builds_no_adapter() -> None:
    api_name("Claimant")
    ambiguous: Any = api_name("AmbiguousTree")
    with registry({"alpha": "claim", "beta": "claim"}) as fake:
        error: BaseException | None = raised_by(lambda: m.mount(ROOT))
        need(isinstance(error, ambiguous), f"raised {error!r}, not AmbiguousTree")
        need(fake.built == [], f"mount built {fake.built} of an ambiguous tree")


@expected_failure("mount with no files hands the sole claimant a view of the tree")
def test_mount_without_files_builds_the_sole_claimant_on_a_view_of_the_tree() -> None:
    api_name("Claimant")
    with registry({"alpha": "claim", "beta": "miss"}) as fake, \
            tempfile.TemporaryDirectory() as d:
        root: Path = Path(d)
        (root / NOTES).write_bytes(b"of this tree")
        m.mount(root)
        need(fake.built == ["alpha"], f"mount built {fake.built}, not alpha once")
        handed: Any = fake.handed["alpha"]
        need(isinstance(handed, ReadOnlyTree) and not isinstance(handed, LoadedTree),
             f"alpha was handed {handed!r}, not a read-only view")
        read: bytes | None = handed.read_content(NOTES)
        need(read == b"of this tree", f"the view reads {read!r}, not the tree's file")


@expected_failure("mount hands the adapter the files its caller gave")
def test_mount_hands_the_adapter_the_files_it_was_given() -> None:
    need("files" in inspect.signature(m.mount).parameters, "mount takes no files yet")
    mount_with_files: Any = m.mount
    with registry({"alpha": "claim"}) as fake:
        files: ReadOnlyTree = fresh_files()
        mount_with_files(ROOT, files=files)
        need(fake.handed.get("alpha") is files,
             f"alpha was handed {fake.handed.get('alpha')!r}, not the files given")


@expected_failure("a build that raises is a near-miss with its reason")
def test_a_claimant_whose_build_raises_answers_a_near_miss_with_its_reason() -> None:
    api_name("Claimant")
    with registry({"alpha": "buildfail"}):
        claimed: Any = m.ask_adapter(ROOT, "alpha")
        need(hasattr(claimed, "build_hack"), f"ask_adapter answered {claimed!r}")
        error: BaseException | None = None
        answer: Any = None
        files: ReadOnlyTree = fresh_files()
        try:
            answer = claimed.build_hack(files)
        except Exception as exc:
            error = exc
        need(error is None, f"build_hack raised {error!r} instead of answering")
        need(isinstance(answer, NearMiss) and answer.hack == "alpha"
             and "alpha cannot open this tree" in answer.reason,
             f"answer is {answer!r}, not alpha's near-miss with the failure's words")


@expected_failure("a module with no build_hack is a near-miss when built")
def test_a_claimant_without_build_hack_answers_a_near_miss() -> None:
    api_name("Claimant")
    with registry({"alpha": "nobuild"}):
        claimed: Any = m.ask_adapter(ROOT, "alpha")
        need(hasattr(claimed, "build_hack"), f"ask_adapter answered {claimed!r}")
        error: BaseException | None = None
        answer: Any = None
        files: ReadOnlyTree = fresh_files()
        try:
            answer = claimed.build_hack(files)
        except Exception as exc:
            error = exc
        need(error is None, f"build_hack raised {error!r} instead of answering")
        need(isinstance(answer, NearMiss) and "build_hack" in answer.reason,
             f"answer is {answer!r}, not a near-miss naming the missing build_hack")


@expected_failure("mount refuses, with the reason, a sole claimant that cannot be built")
def test_mount_raises_unknown_tree_with_the_reason_of_a_failed_build() -> None:
    with registry({"alpha": "buildfail"}):
        error: BaseException | None = raised_by(lambda: m.mount(ROOT))
        need(isinstance(error, UnknownTree), f"raised {error!r}, not UnknownTree")
        need("alpha cannot open this tree" in str(error),
             f"message {str(error)!r} does not say why alpha failed to open the tree")


@expected_failure("a claims that answers a Hack is a near-miss that says so")
def test_find_claims_a_hack_for_an_answer_is_a_near_miss_naming_it() -> None:
    with registry({"alpha": "answers-hack"}) as fake:
        claims: Any = m.find_claims(ROOT)
        need(claims.claimed == {}, f"claimed is {claims.claimed}: a Hack was taken as yes")
        need(len(claims.missed) == 1 and claims.missed[0].hack == "alpha"
             and "Hack" in claims.missed[0].reason,
             f"missed is {claims.missed}, not a near-miss of alpha naming Hack")
        need(fake.built == [], f"find_claims built {fake.built}")


@expected_failure("asking one adapter, a Hack for an answer is a near-miss that says so")
def test_ask_adapter_a_hack_for_an_answer_is_a_near_miss_naming_it() -> None:
    with registry({"alpha": "answers-hack"}):
        answer: Any = m.ask_adapter(ROOT, "alpha")
        need(isinstance(answer, NearMiss) and answer.hack == "alpha"
             and "Hack" in answer.reason,
             f"answer is {answer!r}, not a near-miss of alpha naming Hack")


@expected_failure("any other answer than yes, a near-miss or nothing names its type")
def test_find_claims_any_other_answer_is_a_near_miss_naming_its_type() -> None:
    with registry({"alpha": "answers-text", "beta": "answers-false"}):
        claims: Any = m.find_claims(ROOT)
        reasons: dict[str, str] = {near.hack: near.reason for near in claims.missed}
        need(claims.claimed == {}, f"claimed is {claims.claimed}, not empty")
        need("str" in reasons.get("alpha", ""),
             f"missed is {claims.missed}, with no near-miss of alpha naming str")
        need("bool" in reasons.get("beta", ""),
             f"missed is {claims.missed}, with no near-miss of beta naming bool")


@expected_failure("a --hack-path module supplies claims and build_hack")
def test_hack_path_supplies_both_the_claim_and_the_build() -> None:
    api_name("Claimant")
    with registry({"alpha": "claim"}) as fake, tempfile.TemporaryDirectory() as d:
        folder: Path = Path(d)
        override: Path = write_hack_path_adapter(folder, "alpha", "True")
        claimed: Any = m.ask_adapter(ROOT, "alpha", override)
        need(hasattr(claimed, "build_hack"), f"ask_adapter answered {claimed!r}")
        files: ReadOnlyTree = fresh_files()
        built: Any = claimed.build_hack(files)
        need(getattr(built, "name", None) == "hack-of-alpha-path",
             f"built {built!r}, not the hack of the --hack-path module")
        need(fake.built == [], f"the installed adapter was built: {fake.built}")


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
    sys.exit(exit_code)
