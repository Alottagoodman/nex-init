"""stub_emitter.py - Materializer for Canonical 8-Line Routers, .pyi Type Stubs, and RCTI Ceiling Audits."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import List, Sequence, Tuple

from nex_init.core_components.ast_analyzer import find_component_directories, find_tier1_packages, inspect_parent_file_needs_proxy
from nex_init.router import render_component_stub, render_merged_parent_stub, render_tier1_stub

ORCHESTRATOR_MAX_LOC = 150

TIER1_INIT_TEMPLATE = """from __future__ import annotations

from nex_init import install_tier1_router

_ROUTER = install_tier1_router(globals(), __file__, __name__)
__getattr__ = _ROUTER.__getattr__
__dir__ = _ROUTER.__dir__
__all__ = _ROUTER.all_exports
"""

COMPONENT_INIT_TEMPLATE = """from __future__ import annotations

from nex_init import install_component_router

_ROUTER = install_component_router(globals(), __file__, __name__, max_depth=10)
get_interface_hashes = _ROUTER.get_interface_hashes
__getattr__ = _ROUTER.__getattr__
__dir__ = _ROUTER.__dir__
__all__ = _ROUTER.all_exports
"""


def _atomic_write_if_changed(target: Path, content: str) -> bool:
    new_digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if target.is_file():
        try:
            if hashlib.sha256(target.read_bytes()).hexdigest() == new_digest:
                return False
        except OSError:
            pass
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".nex_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
        return True
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _apply_sync(target: Path, expected: str, check_only: bool) -> Tuple[int, int]:
    if target.is_file():
        try:
            if hashlib.sha256(target.read_bytes()).hexdigest() == hashlib.sha256(expected.encode("utf-8")).hexdigest():
                return 0, 0
        except OSError:
            pass
    if check_only:
        return 1, 0
    return 1, (1 if _atomic_write_if_changed(target, expected) else 0)


def audit_orchestrator_ceilings(root_dir: Path, extra_excludes: Sequence[str] = (), include_nested: bool = False) -> List[str]:
    violations: List[str] = []
    for comp_dir in find_component_directories(root_dir, extra_excludes=extra_excludes, include_nested=include_nested):
        parent_py = comp_dir.parent / f"{comp_dir.name[:-len('_components')]}.py"
        if not parent_py.is_file():
            continue
        loc = len(parent_py.read_text(encoding="utf-8", errors="replace").splitlines())
        if loc > ORCHESTRATOR_MAX_LOC:
            violations.append(f"{parent_py}: {loc} LOC exceeds {ORCHESTRATOR_MAX_LOC} LOC orchestrator ceiling.")
        if inspect_parent_file_needs_proxy(parent_py):
            violations.append(f"{parent_py}: missing install_parent_proxy(...) dynamic binding.")
    return violations


def sync_workspace(root_dir: Path, check_only: bool = False, extra_excludes: Sequence[str] = (), include_nested: bool = False) -> Tuple[int, int]:
    drift_count = 0
    fixed_count = 0

    for comp_dir in find_component_directories(root_dir, extra_excludes=extra_excludes, include_nested=include_nested):
        init_file = comp_dir / "__init__.py"
        if not init_file.is_file() or "install_component_router" not in init_file.read_text(encoding="utf-8", errors="replace"):
            drift_count += 1
            if not check_only and _atomic_write_if_changed(init_file, COMPONENT_INIT_TEMPLATE):
                fixed_count += 1
        d, f = _apply_sync(comp_dir / "__init__.pyi", render_component_stub(comp_dir, pkg_name=comp_dir.name), check_only)
        drift_count += d
        fixed_count += f
        parent_stem = comp_dir.name[:-len("_components")]
        parent_py = comp_dir.parent / f"{parent_stem}.py"
        if parent_py.is_file():
            d, f = _apply_sync(comp_dir.parent / f"{parent_stem}.pyi", render_merged_parent_stub(comp_dir, parent_py, pkg_name=comp_dir.name), check_only)
            drift_count += d
            fixed_count += f

    for t1_dir in find_tier1_packages(root_dir, extra_excludes=extra_excludes, include_nested=include_nested):
        init_file = t1_dir / "__init__.py"
        if not init_file.is_file():
            drift_count += 1
            if not check_only and _atomic_write_if_changed(init_file, TIER1_INIT_TEMPLATE):
                fixed_count += 1
            uses_router = True
        else:
            txt = init_file.read_text(encoding="utf-8", errors="replace")
            uses_router = ("install_tier1_router" in txt) or ("install_component_router" in txt)
        if uses_router:
            d, f = _apply_sync(t1_dir / "__init__.pyi", render_tier1_stub(t1_dir, pkg_name=t1_dir.name), check_only)
            drift_count += d
            fixed_count += f

    return drift_count, fixed_count
