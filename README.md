# crystal-studio-sdk

**Write a [Crystal Studio](https://github.com/ricccec/crystal-studio) plugin for your own Pokémon Gen-2 hack.**

Crystal Studio is a terminal IDE for [pret](https://github.com/pret)-style disassemblies built with [RGBDS](https://github.com/gbdev/rgbds). This package is the SDK for an adapter. Its `contract` subpackage is the contract between the IDE and a disassembly repo, the part an adapter written without the SDK depends on alone: implement it in an adapter, and the IDE can work with your custom hack codebase without being forked or patched:

```text
                         Crystal Studio
                            (the IDE)
                                │
                                ▼
                       crystal-studio-sdk
                                ▲
        ┌───────────────┬───────┴───────┬───────────────┐
        │               │               │               │
     vanilla        polished           ...        your adapter
  (pokecrystal)    (Polished)
```

This page is for adapter authors. To use Crystal Studio, see [its README](https://github.com/ricccec/crystal-studio). To work on the SDK's own source, see [CONTRIBUTING.md](CONTRIBUTING.md).

## AI disclosure

crystal-studio-sdk was developed with substantial assistance from AI coding agents, with humans leading the ideas, architecture, design decisions, testing, and debugging.

We say this openly because AI assistance fundamentally shaped how the project was built. If you're not comfortable using AI-developed software, crystal-studio-sdk might not be for you.

## Installation

```bash
pip install git+https://github.com/ricccec/pret-toolkit \
            git+https://github.com/ricccec/crystal-studio-sdk
```

**Requirements:** Python 3.11 or newer. The only dependency is [pret-toolkit](https://github.com/ricccec/pret-toolkit).

The package is not on PyPI yet. Naming every dependency by URL in one command is how pip finds the ones PyPI doesn't have.

> **API stability:** the API is not stable before 1.0. Pin a commit when you depend on it.

## What's in the API

The contract is deliberately small and self-contained. Its docstrings are the reference, and the [package docstring](src/crystal_studio_sdk/contract/__init__.py) is the place to start.

The API is built around three parts:
- **The mount** lets Crystal Studio discover the installed adapters, ask each whether it recognizes the hack repo being opened (`claims`), and build the one that is chosen (`build_hack`).
- **The protocols** are the capabilities. Each hack adapter implements (some of) them. `Reads` is the one required, the bare minimum for an adapter to be able to open a repo.
- **The records** are the shared data types. The adapter builds them and Crystal Studio reads them.

Beside them, [`files`](src/crystal_studio_sdk/contract/files.py) is the session's copy of the repo's files. Crystal Studio owns it (`LoadedTree`), and an adapter is handed a read-only view of it (`ReadOnlyTree`).

### Protocols are the questions: what an adapter can answer

| Capability | Protocol | When it's absent, the IDE has… |
|---|---|---|
| Read the hack repo (**required**) | [`Reads`](src/crystal_studio_sdk/contract/reads.py): five questions, from `list_maps()` to `texts()` | nothing to open |
| Measure text in tiles | [`Measures`](src/crystal_studio_sdk/contract/reads.py) | no tile ruler under the text box |
| Edit the hack repo | [`Writes`](src/crystal_studio_sdk/contract/writes.py) | no edit forms: the repo opens read-only |
| Lint the hack repo | [`Lints`](src/crystal_studio_sdk/contract/lints.py) | no lint panel |
| Build and boot the ROM | [`Plays`](src/crystal_studio_sdk/contract/plays.py) | no boot key |

### Records are the nouns: what a Gen-2 map is made of

| Module | Records |
|---|---|
| [`events`](src/crystal_studio_sdk/contract/events.py) | The six lists of things standing on a map: `Npc`, `Trainer`, `Prop`, `Signpost`, `Warp`, `Trigger`, held together in `MapTables` |
| [`attributes`](src/crystal_studio_sdk/contract/attributes.py) | The header (`Attributes`), its edges (`Link`), and the roof its group loads (`Roof`) |
| [`blocks`](src/crystal_studio_sdk/contract/blocks.py) | The map's shape (`Blocks`), and a not-yet-created one (`Sketch`) |
| [`wild`](src/crystal_studio_sdk/contract/wild.py) | Encounters (`WildMon`) |
| [`dialogue`](src/crystal_studio_sdk/contract/dialogue.py) | The map's text (`TextRef`), and how it measures in tiles (`TextPreview`, `Measured`) |
| [`ref`](src/crystal_studio_sdk/contract/ref.py) | `Ref`, the opaque handle that names any one of the above |
| [`intent`](src/crystal_studio_sdk/contract/intent.py), [`form`](src/crystal_studio_sdk/contract/form.py) | What someone means to do on a map (`AddEntity`, `EditEntity`, `DeleteEntity`, `ResizeMap`), and the form for it (`Form`, over the `Field`s of [`schema`](src/crystal_studio_sdk/contract/schema.py)) |
| [`action`](src/crystal_studio_sdk/contract/action.py), [`diagnostic`](src/crystal_studio_sdk/contract/diagnostic.py) | A change and what computing it gives (`Action`, `Result`), and a lint finding (`Diagnostic`) |
| [`files`](src/crystal_studio_sdk/contract/files.py) | The repo's files, each held as one version (`ParsedTree`, the protocol an adapter reads; `LoadedTree` and `ReadOnlyTree`; `TreePath`, `DataPath`, `SavedFile`) |

> **Missing capabilities degrade to absence:** Each adapter declares what it can do in one [`Hack`](src/crystal_studio_sdk/contract/hack.py) record. A capability it leaves out is simply **absent** in Crystal Studio: it never crashes the IDE.

## Writing an adapter

An adapter is an ordinary Python distribution. It needs at least these three things:

1. an entry point in the `crystal_studio.plugins` group;
2. a `claims(root)` function that says whether a repo is your hack's, and a `build_hack(root, files)` function that returns its `Hack`;
3. a reader that answers `Reads`.

[docs/writing-an-adapter.md](docs/writing-an-adapter.md) walks you through the process of building an adapter, with a minimal scaffold you can copy, and shows how to [check it against the protocols](docs/writing-an-adapter.md#checking-your-adapter) from your own tests.

## Existing adapters

There are three adapters today, in two distributions:

| Adapter | For | Ships in |
|---|---|---|
| `vanilla` | [pokecrystal](https://github.com/pret/pokecrystal) | [crystal-studio](https://github.com/ricccec/crystal-studio) |
| `polished` | [Polished Crystal](https://github.com/Rangi42/polishedcrystal) | [crystal-studio](https://github.com/ricccec/crystal-studio) |
| `prism` | [Pokémon Prism](https://github.com/ricccec/pokeprism) | [pokeprism-devtools](https://github.com/ricccec/pokeprism-devtools) |

## Disclaimer

This project is not affiliated with or endorsed by Nintendo, Game Freak, Creatures, or The Pokémon Company. Pokémon is a trademark of Nintendo.

## License

MIT. See [LICENSE](LICENSE).
