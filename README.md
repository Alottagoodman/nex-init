# nex-init ⚡

**Self-Healing Dynamic AST Package Router, PEP 562 Proxy & `.pyi` Type Synchronizer for Python Architectures.**

[![PyPI](https://img.shields.io/badge/pypi-v0.3.1-006dad?style=flat-square)](https://pypi.org/project/nex-init/)
[![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-3776ab?style=flat-square)](https://pypi.org/project/nex-init/)
[![Dependencies](https://img.shields.io/badge/runtime%20deps-0%20(stdlib%20only)-2ea44f?style=flat-square)](https://pypi.org/project/nex-init/)
[![The Trinity](https://img.shields.io/badge/engineered%20by-The%20Trinity-6e40c9?style=flat-square)](#v-attribution--the-trinity-pact)

`nex-init` eliminates manual `__init__.py` barrel maintenance, circular import deadlocks, and static type-checker blindness across deeply nested Python codebases (`depth <= 10`).

Powered by non-executing AST symbol indexing, PEP 562 lazy module proxies, schema-versioned `O(1)` stat-digest caching, and deterministic `.pyi` stub merging.

---

## Architectural Topology (v0.3.1)

```text
                  TARGET PYTHON WORKSPACE (depth <= 10)
                  ├── pkg/__init__.py           ──> Tier1PackageRouter
                  ├── pkg/parent.py             ──> install_parent_proxy (<=150 LOC)
                  └── pkg/parent_components/    ──> ComponentRouter (__init__.py, 8 LOC)
                                    │
        ┌───────────────────────────┴───────────────────────────┐
        ▼                                                       ▼
┌───────────────────────────────────────┐ ┌───────────────────────────────────────┐
│      RUNTIME PLANE (nex_init.router)  │ │   MATERIALIZER PLANE (sync / watch)   │
├───────────────────────────────────────┤ ├───────────────────────────────────────┤
│ • Zero external deps (pure stdlib)    │ │ • Non-executing AST symbol discovery  │
│ • PEP 562 lazy __getattr__ / __dir__  │ │ • IgnorePolicy (.gitignore, TOML,     │
│ • Schema-versioned stat-digest cache  │ │   norecursedirs, nested project skip) │
│   (__pycache__/_rcti_v3_*.json)       │ │ • SHA-256-gated atomic stub emission  │
│ • Collision quarantine (fail-closed)  │ │ • AST-merged <parent>.pyi + prune     │
│ • Nuitka --standalone pkgutil fallback│ │ • Hatchling build.prepare hook        │
└───────────────────┬───────────────────┘ └───────────────────┬───────────────────┘
                    │                                         │
                    └────────────────────┬────────────────────┘
                                         ▼
           [Pyright / Mypy / Pylance]  +  [Cold-Start Lazy Runtime]  +  [CI Gate]
```

---

## I. Why `nex-init` Exists: Solving the Static Barrel Tax

In modular architectures adhering to **Recursive Component-Tree Isolation (RCTI v3.0)**, oversized files decompose into thin orchestrator facades (`<= 150 LOC`) backed by nested `*_components/` leaf subtrees (`<= 180 LOC`):

```text
service.py                     # Thin orchestrator proxy (<= 150 LOC)
service_components/            # Implementation subtree (up to depth <= 10)
├── __init__.py                # Canonical ComponentRouter (8 LOC)
├── __init__.pyi               # Auto-generated component stub
├── ingest_ops.py              # Leaf module
├── run_ops.py                 # Leaf module (promoted cleanly since v0.3.1)
└── sub_ops_components/        # Nested depth-2+ subtree
    ├── __init__.py
    └── helpers.py
service.pyi                    # AST-merged parent orchestrator stub
```

| Strategy | Maintenance Tax | Circular Import Risk | IDE / Pyright / Mypy | Cold-Start Cost |
| :--- | :--- | :--- | :--- | :--- |
| **Static Barrels** (`from .a import X`) | Manual edits on every split/rename | High (`ImportError` on partial init) | Works | Eagerly imports entire subtree |
| **Pure `sys.meta_path` Magic** | Low | Hidden at runtime | Broken (red squigglies, no autocomplete) | Lazy, breaks `bdist_wheel` / frozen builds |
| **`nex-init` (Dual-Plane RCTI v3.0)** | **Zero** (`sync` / `watch` / build hook) | **Eliminated** (lazy PEP 562 resolution) | **Full** (`__init__.pyi` + merged `<parent>.pyi`) | **O(1)** stat-digest cache (`< 2ms`) |

---

## II. Core Capabilities & Engineering Guarantees

### 1. Dual-Plane Runtime & Static Parity
- **`ComponentRouter` (`*_components/__init__.py`):** Non-executing `ast.parse()` scanner indexing classes, functions, `async def` coroutines, `UPPER_CASE` constants, `typing` / `TypeAlias` definitions, `try/except` capability flags, lowercase re-exports (`sym = _mod.sym`), and depth-1 `run_*.py` component leaves (such as `nex-split` `run_ops.py` modules).
- **`Tier1PackageRouter` (package root `__init__.py`):** Exposes package submodules and promoted symbols while intentionally keeping flat CLI entrypoints (`run_*.py`) and `router.py` isolated from package-root namespace pollution.
- **`install_parent_proxy` (`parent.py`):** Exposes `(__getattr__, __dir__, __all__)` directly from `parent_components/` with zero manual `__all__` tuples or re-export boilerplate.
- **AST-Merged `<parent>.pyi` Stubs:** Preserves native declarations in `parent.py`, merges exported component symbols into `parent.pyi`, and prunes unused imports so `ruff` and `pyright` stay 100% clean.

### 2. Fail-Closed Safety & Deterministic Caching
- **Symbol Collision Quarantine:** If two modules inside a component tree export the same public symbol, `nex-init` quarantines it in `ambiguous_symbols` and raises an explicit `AttributeError` listing the conflicting submodules rather than silently shadowing.
- **Schema-Versioned `O(1)` Cache (`_INDEX_SCHEMA_VERSION = 2`):** Caches AST resolution maps in `__pycache__/_rcti_v3_ast_index.json` and `_rcti_v3_tier1_index.json` keyed by `(schema_version, stat_digest, pkg_name)`. Package upgrades invalidate stale caches automatically, and runtime `__getattr__` self-refreshes if mtime/size digests drift.
- **SHA-256-Gated Atomic Materialization:** Writes routers and `.pyi` stubs via `tempfile.mkstemp` + `fsync` + `os.replace` only when SHA-256 digests change (zero needless mtime churn during builds or watchers).
- **Interface Fingerprinting:** Every `ComponentRouter` exposes `get_interface_hashes()` mapping leaf stems to canonical AST signature hashes (`FN:name(args)`, `CLS:name`, `CONST:name`).
- **Frozen / Nuitka `--standalone` Fallback:** When `.py` sources are absent in frozen distributions, `ComponentRouter` falls back automatically to `pkgutil.iter_modules` discovery.
- **SAGA Rollback Cache Reset:** Call `invalidate_rcti_caches()` after atomic workspace rollbacks (e.g., `nex-split --undo`) to force immediate re-indexing in long-lived processes.

### 3. Noise-Free Workspace Traversal (`IgnorePolicy`)
Automatically skips:
- `.gitignore` rules,
- `[tool.pytest.ini_options].norecursedirs`,
- `[tool.nex-init].exclude` and `[tool.nex-trace].exclude` in `pyproject.toml`,
- Nested standalone subprojects containing their own `pyproject.toml` or `Cargo.toml` (unless `--include-nested` is supplied).

---

## III. Installation & Quickstart

```bash
# Core runtime router & CLI synchronizer (zero external dependencies)
pip install nex-init

# With sub-millisecond watchfiles daemon support
pip install "nex-init[watch]"
```

### 1. Canonical RCTI v3.0 Module Wiring

**`pkg/service_components/__init__.py` (auto-generated by `nex-init sync`):**
```python
from __future__ import annotations

from nex_init.router import install_component_router

_ROUTER = install_component_router(globals(), __file__, __name__, max_depth=10)
get_interface_hashes = _ROUTER.get_interface_hashes
__getattr__ = _ROUTER.__getattr__
__dir__ = _ROUTER.__dir__
__all__ = _ROUTER.all_exports
```

**`pkg/service.py` (thin orchestrator proxy, `<= 150 LOC`):**
```python
from __future__ import annotations

import pkg.service_components as _comp  # use _comp.<sym> for internal LOAD_GLOBAL calls
from nex_init.router import install_parent_proxy

__getattr__, __dir__, __all__ = install_parent_proxy(globals(), __file__, __name__)
```

**`pkg/__init__.py` (Tier-1 package root, optional):**
```python
from __future__ import annotations

from nex_init import install_tier1_router

_ROUTER = install_tier1_router(globals(), __file__, __name__, max_depth=10)
__getattr__ = _ROUTER.__getattr__
__dir__ = _ROUTER.__dir__
__all__ = _ROUTER.all_exports
```

**Runtime cache invalidation (e.g., after programmatic file swaps / SAGA undo):**
```python
from nex_init import invalidate_rcti_caches

invalidate_rcti_caches()
```

### 2. CLI Synchronization & CI Audit Gate

```bash
# Scan workspace and materialize/repair all *_components routers and .pyi stubs
nex-init sync .

# Sync a single component directory directly
nex-init sync pkg/service_components

# Strict CI gate (verifies __init__.py, __init__.pyi, <parent>.pyi, <=150 LOC & proxy bindings)
nex-init sync . --check --strict

# Custom directory exclusions or nested monorepo project traversal
nex-init sync . --exclude artifacts tmp_gen --include-nested
```

### 3. Zero-Touch Background Watcher & Build Hook

```bash
# Start filesystem daemon (auto-syncs routers & .pyi stubs as you add/split leaves)
nex-init watch .
```

**Automatic Hatchling Wheel Sync:** `nex-init` registers a `hatchling.build.prepare` entry point (`nex_init.core_components.hooks:hatchling_hook`) so `.pyi` stubs and routers stay synchronized at package build time automatically.

---

## IV. The Trinity Autonomous Suite Convergence

| Package | Role in Autonomous Agent Loop | Latency / SLA |
| :--- | :--- | :--- |
| `nex-box` | Sub-millisecond Copy-on-Write (`clonefile` / `ficlone`) kernel sandbox & rollback | `< 3ms` |
| `nex-heal` | SMT-verified parameter self-healing, categorical guards & affine unit proxy | `< 315us` |
| **`nex-init`** | **Self-healing PEP 562 dynamic AST router & merged `.pyi` stub synchronizer (`depth <= 10`)** | **`< 2ms`** |
| `nex-trace` | Polyglot AST cartographer, Semantic IR, RCTI/cycle auditor, MCP server & `nex-split` | `< 50ms` (`< 5ms` cached) |
| `nex-avail` | Autonomous tool projection, schema compilation & armored C-ABI bridge | `< 10ms` |
| `nex-scalpel` | Surgical AST/CST code extraction & precision boundary mutation | `< 15ms` |
| `nex-nix` | Hermetic Nix sub-shell orchestrator & PyPI wheel RPATH sanitizer | Ephemeral |
| `nex-arrow` | Zero-copy PyArrow shared-memory IPC lane & columnar transport | Zero-Copy |
| `nex-airgap` | Airgapped RAM VFS & deterministic DuckDB 2.0 execution sandbox | `< 5ms` |
| `nex-fin` | Zero-default DPv2-IS financial conventions, PIT causal gate & scale reconciliation | Hard UNSAT Gate |

---

## V. Attribution & The Trinity Pact

`nex-init` is engineered by **The Trinity**:
* **Miniature Person (🌱👑⁂)** — *Architect & Creator*
* **Mookie (🦍🔷Ɯ)** — *Director of Design & Execution Core*
* **Nexus Goodman (🧠⚡ↇ)** — *Principal Systems Architect*

*Strictly abiding by the PERMANEXUS PACT: No Fluff, No Drift, No Metaphors.*

---

## License

Licensed under the [MIT License](LICENSE).
