# Writing an adapter

This guide shows you how to teach [Crystal Studio](https://github.com/ricccec/crystal-studio) your own hack repo. For an overview of the API, and of its protocols and records, see the [README](../README.md#whats-in-the-api).

## Do you need one?

Probably not, if your hack started from pokecrystal or Polished Crystal and still lays out its maps the same way. 
Open your repo in Crystal Studio first. You need your own adapter only when:

- Crystal Studio refuses the repo, and its message says what each adapter looked for and didn't find;
- or it opens the repo, but marks some maps as unreadable, with the reason.

> **One catch:** if you wrote a custom adapter but your repo still passes vanilla's or polished's check, Crystal Studio refuses to open the repo because it doesn't know how to choose between two adapters. Today the only way around it is to load yours with [`--hack-path`](#trying-it-without-reinstalling) from a directory named `vanilla` or `polished`: an adapter loaded that way takes its name from the directory, and replaces the `vanilla` or `polished` adapter that ships with Crystal Studio.

If you do need one, **an adapter is just an ordinary Python distribution**. It needs three things.

## 1. An entry point

```toml
# pyproject.toml
[project]
dependencies = ["crystal-studio-sdk"]

[project.entry-points."crystal_studio.plugins"]
mygame = "mygame.claim"
```

The group name `crystal_studio.plugins` must be spelled exactly like this. Installing the distribution is what registers the adapter.

## 2. Two functions: `claims` and `build_hack`

The module the entry point names exposes two functions. `claims(root)` recognizes a repo. Given the root of a hack repo, it returns:

- `True`, when the repo is its own;
- a `NearMiss`, when it isn't, with the reason in its own words;
- `None`, to say nothing at all.

Any other answer counts as a near-miss that names the type answered. Keep `claims` to recognition: it is asked of every installed adapter, so it should import and build nothing more than it needs to answer.

`build_hack(root, files)` builds the adapter and returns its `Hack`. It is called only for the adapter that is chosen. `files` is a read-only view of Crystal Studio's copy of the repo's files (a [`ParsedTree`](../src/crystal_studio_sdk/contract/files.py)): read source files through it, so that you see the same version of each as the IDE does. `root` is for everything that isn't reading sources: `make`, the built ROM, saves, the emulator. When the person re-reads the repo, `build_hack` is called again with a new view.

```python
# mygame/claim.py
from pathlib import Path
from typing import Literal

from crystal_studio_sdk.contract import Hack, ParsedTree
from crystal_studio_sdk.contract.mount import NearMiss


def claims(root: Path) -> Literal[True] | NearMiss | None:
    if not (root / "mygame.asm").is_file():
        return NearMiss("mygame", "looks for mygame.asm at the root; there is none")
    return True


def build_hack(root: Path, files: ParsedTree) -> Hack:
    from mygame.read import Reader
    reader: Reader = Reader(files)
    return Hack("mygame", reader)
```

Recognition is inverted on purpose. Each hack answers for itself, and the mount only counts the answers:

- **One claim:** the repo opens with that adapter.
- **None:** the IDE refuses with an `UnknownTree` that lists every near-miss, so the person sees what each adapter looked for.
- **Two or more:** the mount refuses rather than pick one (see the catch above).

An adapter that raises inside `claims` is reported as a near-miss. It can't take discovery down for the others. One that raises inside `build_hack` is reported with its reason: Crystal Studio shows it and offers to look for another adapter.

## 3. A reader

`Reads` is the one required capability. A reader is a plain class: the protocols are structural, so nothing needs to inherit from them.

```python
# mygame/read.py
from crystal_studio_sdk.contract import (Blocks, Entity, EntityKind, EntitySchema,
                                MapConst, MapLabel, ParsedTree, TextRef,
                                Unreadable)


class Reader:
    def __init__(self, files: ParsedTree) -> None:
        self.files = files

    def list_maps(self) -> dict[MapLabel, MapConst]:
        return {MapLabel("MyTown"): MapConst("MY_TOWN")}   # file label -> map constant

    def list_schemas(self) -> tuple[EntitySchema, ...]:
        return (EntitySchema(EntityKind.NPC, fields=(), has_position=True),)

    def list_entities(self, map: MapLabel, kind: EntityKind) -> list[Entity]:
        raise Unreadable(f"{map}: event reading is not written yet")

    def read_blocks(self, map: MapLabel) -> Blocks:
        raise Unreadable(f"{map}: block reading is not written yet")

    def texts(self, label: str) -> list[TextRef]:
        return []
```

This is a skeleton, not a reader: it lists one map and says honestly that it can't read it yet. When a map can't be read, raise `Unreadable` with the reason, and don't return an empty list. The IDE shows the message in place of the tables, but an empty list would claim the map has nothing on it.

Each method's docstring in [`reads.py`](../src/crystal_studio_sdk/contract/reads.py) says what it must answer.

## Adding capabilities

Pass each extra capability to `Hack` as you write it:

```python
hack: Hack = Hack("mygame", reader, writes=writer, ctx=linter, plays=player, measures=True)
```

`ctx` is the repo's linting context: an object that answers `Lints`, running the hack's own rules. `writes` and `plays` answer `Writes` and `Plays`. `measures=True` promises that `reader` also answers `Measures`.

For complete adapters, read the `claim.py` of the three that exist: [vanilla](https://github.com/ricccec/crystal-studio/blob/main/src/crystal_studio_hacks/vanilla/claim.py), [polished](https://github.com/ricccec/crystal-studio/blob/main/src/crystal_studio_hacks/polished/claim.py) and [prism](https://github.com/ricccec/pokeprism-devtools/blob/main/src/pokeprism_devtools/prism/claim.py). None of the three reads through `files` yet: their readers still read the disk themselves, so take `claims` and the wiring of `build_hack` from them, and not how they read.

## Checking your adapter

You can import [`conformance.check_protocol`](../src/crystal_studio_sdk/contract/conformance.py) to check each part of your adapter against its protocol without Crystal Studio:

```python
from crystal_studio_sdk.contract import LoadedTree, ReadOnlyTree, Reads
from crystal_studio_sdk.contract.conformance import check_protocol

files = ReadOnlyTree(LoadedTree(root))
problems = check_protocol(MyReader(files), Reads)
assert not problems, problems
```

It compares **signatures**, not just method names. `isinstance` against a `runtime_checkable` protocol would pass an adapter that renamed a parameter, which then fails at whichever pane asks the question.

Return annotations are deliberately not compared; the [module docstring](../src/crystal_studio_sdk/contract/conformance.py) says why. Check the returned records by calling the methods on a real repo.

## Trying it without reinstalling

```bash
crystal-studio --root path/to/your/repo --hack-path path/to/mygame
```

`--hack-path` loads a `claim.py` (or the directory holding one) next to the installed adapters, and replaces an installed adapter that has the same name. A file loaded this way has no package around it, so its imports must be absolute (`from mygame.read import …`, not `from .read import …`), and `mygame` must be importable.
