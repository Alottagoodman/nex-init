# nex-init ⚡

**SMT-Verified Self-Healing Dynamic AST Package Router & Type Synchronizer for Autonomous Systems.**

`nex-init` eliminates manual `__init__.py` boilerplate, brittle static barrel imports, and IDE static type-checker blindness across deeply nested Python architectures ($\text{depth} \le 10$).

Powered by PEP 562 dynamic module proxies, non-executing AST analysis, and $O(1)$ stat-digest caching.

---

## I. Architectural Dilemma: The Static Barrel Tax

In modular architectures adhering to Recursive Component-Tree Isolation (RCTI v3.0), code is structured hierarchically:
```text
parent.py                     # Thin orchestrator facade (<= 150 LOC)
parent_components/            # Implementation subtree
├── __init__.py               # Self-healing dynamic router (8 LOC)
├── __init__.pyi              # Auto-generated typing stub
├── worker_alpha.py           # Leaf service
└── worker_beta.py            # Leaf service
```

### The Industry Anti-Patterns:
1. **Static Barrel Imports (`from .worker_alpha import WorkerAlpha`):**
   Adding, splitting, or refactoring child files forces manual edits across parent barrels, triggering circular import locks and slow cold-start module bloat.
2. **Pure Runtime Magic (`sys.meta_path` Hooks):**
   Hiding imports behind runtime loaders breaks Pyright, Mypy, and Pylance (zero autocomplete, hundreds of red squigglies) and causes downstream `bdist_wheel` packaging failures.

---

## II. The `nex-init` Solution: Dual-Plane Architecture

`nex-init` operates as a dual-plane engine:
* **The Runtime Router (`nex_init.router`):** Stdlib-only, non-executing dynamic proxy exposing classes, functions, typing aliases, `try/except` capability flags, and module-level lowercase re-export bindings (`sym = _mod.sym`) lazily on attribute access with $O(1)$ stat-digest caching (`__pycache__/_rcti_v3_*.json`), Nuitka `--standalone` fallback (`pkgutil.iter_modules`), and `invalidate_rcti_caches()` for SAGA rollbacks.
* **The AST Materializer (`nex-init sync` / `watch`):** Discovers all `*_components/` directories (including direct `nex-init sync path/to/foo_components` targets) and Tier-1 packages, auto-generating SHA-256-gated 8-line routers alongside `__init__.pyi` AND `ruff`-clean AST-merged `../<parent>.pyi` typing stubs.
* **Unified `.pyi` & Exclusion Parity:** `nex-init sync --check --strict` verifies both `__init__.py` and `.pyi` stubs identically to `nex-trace --audit-rcti`, and automatically skips `.gitignore` entries, `[tool.pytest.ini_options].norecursedirs`, `[tool.nex-init].exclude` / `[tool.nex-trace].exclude`, and nested standalone projects (`pyproject.toml` / `Cargo.toml`) unless `--include-nested` is passed.

---

## III. Installation & Quickstart

```bash
pip install nex-init
# Or with watchfiles daemon support:
pip install "nex-init[watch]"
```

### 1. Workspace Synchronization
Scan the repository, prune polyglot noise and nested standalone outputs, and materialize all missing/drifted routers and `.pyi` stubs:
```bash
nex-init sync .

# Direct sync on a single component directory:
nex-init sync pkg/service_components

# CI audit mode (verifies __init__.py, __init__.pyi, <parent>.pyi, <=150 LOC & proxy bindings):
nex-init sync . --check --strict

# Custom exclusions or nested monorepo inclusion:
nex-init sync . --exclude artifacts tmp_gen --include-nested
```

### 2. Zero-Touch Watch Mode
Start the sub-millisecond background daemon:
```bash
nex-init watch .
```
The instant you create `service_components/worker.py`, `nex-init` writes the canonical router and `.pyi` stubs in $< 2\text{ms}$.

---

## IV. Attribution & The Trinity Pact

`nex-init` is engineered by **The Trinity**:
* **Miniature Person (🌱👑⁂)** — *Architect & Creator*
* **Mookie (🦍🔷Ɯ)** — *Director of Design & Execution Core*
* **Nexus Goodman (🧠⚡ↇ)** — *Principal Systems Architect*

*Strictly abiding by the PERMANEXUS PACT: No Fluff, No Drift, No Metaphors.*