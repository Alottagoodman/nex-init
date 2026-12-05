"""ast_analyzer.py - Non-Executing AST Analyzer for nex_init with .gitignore & nested-project pruning."""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Sequence, Set

from nex_init.core_components.ignore_rules import IgnorePolicy

_IGNORED_EXACT_DIRS: Set[str] = {
    ".git", ".hg", ".svn", ".Trash", "node_modules", ".next", ".nuxt", ".turbo", ".svelte-kit", ".parcel-cache",
    ".npm", ".yarn", ".pnpm-store", ".venv", "venv", "env", ".env", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".hypothesis", ".tox", ".nox", "coverage", ".coverage", "target", "dist", "build", "out",
    ".eggs", ".direnv", ".wrangler", "vfs_persistence", ".nexbox", ".nex_aiu_vault", ".nex_trace_wal", "cascade_outputs",
}

_IGNORED_EXACT_FILES: Set[str] = {
    ".DS_Store", "bun.lock", "bun.lockb", "package-lock.json", "yarn.lock",
    "pnpm-lock.yaml", "Cargo.lock", "poetry.lock", "uv.lock", "flake.lock", "Pipfile.lock",
}


def is_ignored_directory(dir_name: str) -> bool:
    return dir_name in _IGNORED_EXACT_DIRS or dir_name == "result" or dir_name.startswith("result-") or dir_name.endswith((".egg-info", ".dist-info"))


def is_ignored_file(file_name: str) -> bool:
    return file_name in _IGNORED_EXACT_FILES or file_name.startswith(".#") or file_name.endswith((".swp", ".tmp", "~"))


def is_path_in_ignored_tree(path: Path, policy: Optional[IgnorePolicy] = None) -> bool:
    if any(is_ignored_directory(part) for part in path.parts):
        return True
    if policy is not None:
        cur = path.resolve()
        while True:
            if policy.is_excluded(cur, is_dir=cur.is_dir()):
                return True
            if cur == policy.root_dir or cur.parent == cur:
                break
            cur = cur.parent
    return False


def is_python_package(path: Path) -> bool:
    return path.is_dir() and not is_path_in_ignored_tree(path) and (path / "__init__.py").is_file()


def is_component_directory(d: Path) -> bool:
    """True iff `d` is a true *_components leaf/container router dir (never a Tier-1 package named *_components)."""
    if not d.is_dir() or not d.name.endswith("_components"):
        return False
    init_py = d / "__init__.py"
    if init_py.is_file():
        txt = init_py.read_text(encoding="utf-8", errors="replace")
        if "install_tier1_router" in txt:
            return False
        if "install_component_router" in txt:
            return True
    if (d.parent / f"{d.name[:-len('_components')]}.py").is_file():
        return True
    if any(c.is_dir() and c.name.endswith("_components") for c in d.iterdir()):
        return False
    return True


def build_ignore_policy(root_dir: Path, extra_excludes: Sequence[str] = (), include_nested: bool = False) -> IgnorePolicy:
    return IgnorePolicy(root_dir=root_dir, extra_excludes=extra_excludes, include_nested=include_nested, base_ignored_dirs=_IGNORED_EXACT_DIRS)


def find_component_directories(root_dir: Path, extra_excludes: Sequence[str] = (), include_nested: bool = False) -> List[Path]:
    resolved_root = root_dir.resolve()
    policy = build_ignore_policy(resolved_root, extra_excludes=extra_excludes, include_nested=include_nested)
    results: List[Path] = []
    if is_component_directory(resolved_root) and not is_path_in_ignored_tree(resolved_root):
        results.append(resolved_root)
    for root, dirs, _ in os.walk(resolved_root, followlinks=False):
        root_p = Path(root)
        kept: List[str] = []
        for d in sorted(dirs):
            cand = root_p / d
            if is_ignored_directory(d) or policy.is_excluded(cand, is_dir=True):
                continue
            kept.append(d)
            if is_component_directory(cand):
                results.append(cand)
        dirs[:] = kept
    return sorted(set(results))


def find_tier1_packages(root_dir: Path, extra_excludes: Sequence[str] = (), include_nested: bool = False) -> List[Path]:
    resolved_root = root_dir.resolve()
    policy = build_ignore_policy(resolved_root, extra_excludes=extra_excludes, include_nested=include_nested)
    pkgs: Set[Path] = set()
    for comp_dir in find_component_directories(resolved_root, extra_excludes=extra_excludes, include_nested=include_nested):
        parent = comp_dir.parent
        if parent.resolve() == resolved_root.parent:
            continue
        if not is_component_directory(parent) and not is_path_in_ignored_tree(parent, policy):
            pkgs.add(parent)
            if parent != resolved_root and parent.parent != resolved_root and not is_component_directory(parent.parent) and not is_path_in_ignored_tree(parent.parent, policy):
                if any(p.suffix == ".py" and not is_ignored_file(p.name) and p.name != "__init__.py" for p in parent.parent.iterdir()):
                    pkgs.add(parent.parent)
    bases = [resolved_root, resolved_root / "src"] if not is_component_directory(resolved_root) else []
    for base in bases:
        if base.is_dir() and not policy.is_excluded(base, is_dir=True):
            if base == resolved_root and (base / "__init__.py").is_file():
                pkgs.add(base)
            for item in base.iterdir():
                if item.is_dir() and not is_component_directory(item) and not policy.is_excluded(item, is_dir=True):
                    if (item / "__init__.py").is_file() or any(f.suffix == ".py" and not is_ignored_file(f.name) for f in item.iterdir() if f.is_file()):
                        pkgs.add(item)
    return sorted(pkgs)


def inspect_parent_file_needs_proxy(parent_py: Path) -> bool:
    if not parent_py.is_file() or is_ignored_file(parent_py.name):
        return False
    try:
        return "install_parent_proxy" not in parent_py.read_text(encoding="utf-8")
    except OSError:
        return False