"""router.py - Universal Dynamic AST Engine for nex_init (RCTI v3.0)."""
from __future__ import annotations

import ast
import copy
import hashlib
import importlib
import json
import os
import pkgutil
import re
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

MAX_NESTING_DEPTH = 10
_INDEX_SCHEMA_VERSION = 2
_UPPER_CONST_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_EXTRA_PUBLIC_IDENTIFIERS: Set[str] = {"logger", "client"}
_SKIP_NATIVE_STUB_NAMES: Set[str] = {"__getattr__", "__dir__", "__all__"}
_TIER1_SKIP_FLAT_MODULES: Set[str] = {"router"}
_TYPING_ROOTS: Set[str] = {
    "Union", "Optional", "Annotated", "List", "Dict", "Tuple", "Set",
    "Callable", "Type", "Literal", "Final", "TypeAlias",
}

_ACTIVE_COMPONENT_ROUTERS: List["ComponentRouter"] = []
_ACTIVE_TIER1_ROUTERS: List["Tier1PackageRouter"] = []


def _atomic_write_if_changed(target: Path, content: str) -> None:
    new_digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if target.is_file():
        try:
            if hashlib.sha256(target.read_bytes()).hexdigest() == new_digest:
                return
        except OSError:
            pass
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".rcti_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
            os.replace(tmp_name, target)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
    except OSError:
        pass


def _is_public_typing_assign(value_node: Optional[ast.expr]) -> bool:
    if value_node is None:
        return False
    if isinstance(value_node, ast.Subscript):
        root = value_node.value
        if (isinstance(root, ast.Name) and root.id in _TYPING_ROOTS) or (isinstance(root, ast.Attribute) and root.attr in _TYPING_ROOTS):
            return True
    if isinstance(value_node, ast.BinOp) and isinstance(value_node.op, ast.BitOr):
        return True
    if isinstance(value_node, ast.Call) and isinstance(value_node.func, ast.Name):
        return value_node.func.id in ("TypeVar", "NewType", "ParamSpec")
    return False


def _is_reexport_assign(value_node: Optional[ast.expr]) -> bool:
    if isinstance(value_node, ast.Attribute):
        return True
    return isinstance(value_node, ast.Name) and value_node.id not in ("None", "True", "False")


def _extract_literal_all(tree: ast.Module) -> Optional[List[str]]:
    for stmt in tree.body:
        target_name, value_node = None, None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            target_name, value_node = stmt.targets[0].id, stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            target_name, value_node = stmt.target.id, stmt.value
        if target_name == "__all__" and isinstance(value_node, (ast.List, ast.Tuple)):
            return [e.value for e in value_node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return None


def _collect_public_stmt_symbols(stmt: ast.stmt, symbols: List[str], sig_parts: List[str], seen: Set[str]) -> None:
    def _add(sym: str, sig: str) -> None:
        if sym not in seen:
            seen.add(sym)
            symbols.append(sym)
            sig_parts.append(sig)

    if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and not stmt.name.startswith("_"):
        sig = f"FN:{stmt.name}({','.join(a.arg for a in stmt.args.args)})" if not isinstance(stmt, ast.ClassDef) else f"CLS:{stmt.name}"
        _add(stmt.name, sig)
    elif isinstance(stmt, ast.Assign):
        ok_val = _is_public_typing_assign(stmt.value) or _is_reexport_assign(stmt.value)
        for tgt in stmt.targets:
            if isinstance(tgt, ast.Name) and not tgt.id.startswith("_") and tgt.id not in _SKIP_NATIVE_STUB_NAMES and (
                _UPPER_CONST_RE.match(tgt.id) or tgt.id in _EXTRA_PUBLIC_IDENTIFIERS or ok_val
            ):
                _add(tgt.id, f"CONST:{tgt.id}")
    elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        tid = stmt.target.id
        is_alias = isinstance(stmt.annotation, ast.Name) and stmt.annotation.id == "TypeAlias"
        if not tid.startswith("_") and tid not in _SKIP_NATIVE_STUB_NAMES and (
            _UPPER_CONST_RE.match(tid) or tid in _EXTRA_PUBLIC_IDENTIFIERS or is_alias or _is_public_typing_assign(stmt.value) or _is_reexport_assign(stmt.value)
        ):
            _add(tid, f"CONST:{tid}")
    elif isinstance(stmt, ast.Try):
        for sub in (*stmt.body, *(s for h in stmt.handlers for s in h.body), *stmt.orelse):
            if isinstance(sub, (ast.Assign, ast.AnnAssign)):
                _collect_public_stmt_symbols(sub, symbols, sig_parts, seen)


def _extract_module_public_symbols(py_file: Path) -> Tuple[List[str], str]:
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    except (SyntaxError, OSError):
        return [], "0" * 16
    explicit_all = _extract_literal_all(tree)
    symbols: List[str] = []
    sig_parts: List[str] = []
    seen: Set[str] = set()
    for stmt in tree.body:
        _collect_public_stmt_symbols(stmt, symbols, sig_parts, seen)
    public_list = explicit_all if explicit_all is not None else symbols
    sig_hash = hashlib.sha256("|".join(sorted(sig_parts)).encode("utf-8")).hexdigest()[:16]
    return public_list, sig_hash


def _stubify_func(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    node = copy.deepcopy(fn_node)
    node.decorator_list = [d for d in node.decorator_list if isinstance(d, ast.Name) and d.id in ("staticmethod", "classmethod", "property")]
    node.args.defaults = [ast.Constant(value=Ellipsis) for _ in node.args.defaults]
    node.args.kw_defaults = [ast.Constant(value=Ellipsis) if d is not None else None for d in node.args.kw_defaults]
    node.body = [ast.Expr(value=ast.Constant(value=Ellipsis))]
    return ast.unparse(node)


def _stubify_class(cls_node: ast.ClassDef) -> str:
    bases_str = f"({', '.join(ast.unparse(b) for b in cls_node.bases)})" if cls_node.bases else ""
    lines = [f"class {cls_node.name}{bases_str}:"]
    members: List[str] = []
    for item in cls_node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and (not item.name.startswith("_") or item.name in ("__init__", "__call__")):
            members.extend(f"    {ln}" for ln in _stubify_func(item).splitlines())
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name) and not item.target.id.startswith("_"):
            members.append(f"    {item.target.id}: {ast.unparse(item.annotation)}")
    return "\n".join(lines + (members or ["    ..."]))


def _collect_stub_referenced_names(decls: List[str]) -> Set[str]:
    if not decls:
        return set()
    used: Set[str] = set()
    try:
        tree = ast.parse("\n".join(decls))
    except SyntaxError:
        return used
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            used.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", node.value))
    return used


def _prune_stub_imports(imports: List[str], used_names: Set[str]) -> List[str]:
    if not imports or not used_names:
        return []
    pruned: List[str] = []
    for imp_src in imports:
        try:
            stmt = ast.parse(imp_src).body[0]
        except Exception:
            continue
        if isinstance(stmt, ast.Import):
            kept = [a for a in stmt.names if (a.asname or a.name.split(".")[0]) in used_names]
            if kept:
                pruned.append(ast.unparse(ast.Import(names=kept)))
        elif isinstance(stmt, ast.ImportFrom):
            kept = [a for a in stmt.names if a.name == "*" or (a.asname or a.name) in used_names]
            if kept:
                pruned.append(ast.unparse(ast.ImportFrom(module=stmt.module, names=kept, level=stmt.level)))
    return pruned


def _extract_native_parent_stubs(parent_py: Path) -> Tuple[List[str], List[str], Set[str]]:
    try:
        tree = ast.parse(parent_py.read_text(encoding="utf-8"), filename=str(parent_py))
    except (SyntaxError, OSError):
        return [], [], set()
    imports: List[str] = []
    decls: List[str] = []
    native_names: Set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            kept = [a for a in stmt.names if not (a.asname and a.asname.startswith("_")) and not a.name.endswith("_components")]
            if kept:
                imports.append(ast.unparse(ast.Import(names=kept)))
        elif isinstance(stmt, ast.ImportFrom):
            mod = stmt.module or ""
            if mod == "__future__" or mod.endswith("_components") or mod.endswith("router"):
                continue
            kept = [a for a in stmt.names if not (a.asname and a.asname.startswith("_"))]
            if kept:
                imports.append(ast.unparse(ast.ImportFrom(module=stmt.module, names=kept, level=stmt.level)))
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and not stmt.name.startswith("_") and stmt.name not in _SKIP_NATIVE_STUB_NAMES:
            native_names.add(stmt.name)
            decls.append(_stubify_func(stmt))
        elif isinstance(stmt, ast.ClassDef) and not stmt.name.startswith("_"):
            native_names.add(stmt.name)
            decls.append(_stubify_class(stmt))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and not stmt.target.id.startswith("_") and stmt.target.id not in _SKIP_NATIVE_STUB_NAMES:
            native_names.add(stmt.target.id)
            decls.append(f"{stmt.target.id}: {ast.unparse(stmt.annotation)}")
        elif isinstance(stmt, ast.Assign):
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name) and not tgt.id.startswith("_") and tgt.id not in _SKIP_NATIVE_STUB_NAMES:
                    native_names.add(tgt.id)
                    inf = stmt.value.func.id if isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name) else "Any"
                    decls.append(f"{tgt.id}: {inf}")
    return imports, decls, native_names


def _scan_directory_tree(
    root_dir: Path, root_pkg_name: str, max_depth: int, skip_flat_stems: Set[str] = frozenset(), skip_run_prefix: bool = False,
) -> Tuple[List[Tuple[str, str]], Set[str], List[str], Dict[str, str]]:
    visited: Set[Path] = set()
    top_submodules: Set[str] = set()
    top_subpackages: List[str] = []
    top_hashes: Dict[str, str] = {}

    def _walk(cur_dir: Path, cur_pkg_name: str, depth: int) -> List[Tuple[str, str]]:
        real = cur_dir.resolve()
        if depth > max_depth or real in visited or not cur_dir.is_dir():
            return []
        visited.add(real)
        try:
            entries = sorted(cur_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            return []
        py_files = [e for e in entries if e.is_file() and e.suffix == ".py" and e.name != "__init__.py" and not e.name.startswith("_")]
        py_stems = {p.stem for p in py_files}
        collected: List[Tuple[str, str]] = []
        for py_file in py_files:
            mod_path = f"{cur_pkg_name}.{py_file.stem}"
            syms, sig_hash = _extract_module_public_symbols(py_file)
            if depth == 1:
                top_submodules.add(py_file.stem)
                top_hashes[py_file.stem] = sig_hash
            promote = not (depth == 1 and (py_file.stem in skip_flat_stems or (skip_run_prefix and py_file.stem.startswith("run_"))))
            if promote:
                collected.extend((sym, mod_path) for sym in syms)
            owned_sub = cur_dir / f"{py_file.stem}_components"
            if owned_sub.is_dir() and (owned_sub / "__init__.py").is_file() and depth < max_depth:
                sub_items = _walk(owned_sub, f"{cur_pkg_name}.{owned_sub.name}", depth + 1)
                if promote:
                    collected.extend((sym, leaf_mod) for sym, leaf_mod in sub_items if sym not in syms)
        for entry in entries:
            if not entry.is_dir() or entry.name.startswith("_") or not (entry / "__init__.py").is_file():
                continue
            if depth == 1:
                top_submodules.add(entry.name)
                top_subpackages.append(entry.name)
            if entry.name.endswith("_components") and entry.name[:-len("_components")] in py_stems:
                continue
            if depth < max_depth:
                collected.extend(_walk(entry, f"{cur_pkg_name}.{entry.name}", depth + 1))
        return collected

    return _walk(root_dir, root_pkg_name, 1), top_submodules, top_subpackages, top_hashes


def _compute_subtree_stat_digest(root_dir: Path, max_depth: int, include_parent_py: bool = False) -> str:
    hasher = hashlib.sha256()
    visited: Set[Path] = set()

    def _walk(cur_dir: Path, prefix: str, depth: int) -> None:
        real = cur_dir.resolve()
        if depth > max_depth or real in visited or not cur_dir.is_dir():
            return
        visited.add(real)
        try:
            entries = sorted(cur_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if entry.name == "__init__.py" or entry.name.startswith("_") or entry.suffix == ".pyi":
                continue
            if entry.is_file() and entry.suffix == ".py":
                st = entry.stat()
                hasher.update(f"F:{prefix}{entry.name}:{st.st_mtime_ns}:{st.st_size}|".encode("utf-8"))
            elif entry.is_dir() and (entry / "__init__.py").is_file():
                st = (entry / "__init__.py").stat()
                hasher.update(f"D:{prefix}{entry.name}:{st.st_mtime_ns}|".encode("utf-8"))
                _walk(entry, f"{prefix}{entry.name}/", depth + 1)

    _walk(root_dir, "", 1)
    if include_parent_py and root_dir.name.endswith("_components"):
        parent_py = root_dir.parent / f"{root_dir.name[:-len('_components')]}.py"
        if parent_py.is_file():
            st = parent_py.stat()
            hasher.update(f"P:{parent_py.name}:{st.st_mtime_ns}:{st.st_size}|".encode("utf-8"))
    return hasher.hexdigest()


def format_component_stub_text(pkg_name: str, symbol_to_module: Dict[str, str], submodules: Set[str], subpackages: List[str]) -> str:
    lines = ["# AUTO-GENERATED BY nex-init (RCTI v3.0) — DO NOT EDIT", "from __future__ import annotations", ""]
    by_rel: Dict[str, List[str]] = {}
    prefix = f"{pkg_name}."
    for sym, mod_path in sorted(symbol_to_module.items()):
        by_rel.setdefault(mod_path[len(prefix):] if mod_path.startswith(prefix) else mod_path.rsplit(".", 1)[-1], []).append(sym)
    for rel_mod, syms in sorted(by_rel.items()):
        lines.append(f"from .{rel_mod} import {', '.join(f'{s} as {s}' for s in sorted(syms))}")
    for subpkg in sorted(subpackages):
        lines.append(f"from . import {subpkg} as {subpkg}")
    all_list = sorted(set(symbol_to_module.keys()) | submodules | {"get_interface_hashes"})
    lines.extend(["", "def get_interface_hashes() -> dict[str, str]: ...", f"__all__ = {all_list!r}", ""])
    return "\n".join(lines)


def format_merged_parent_stub_text(comp_dir_name: str, parent_py: Path, symbol_to_module: Dict[str, str]) -> str:
    imports, decls, native_names = _extract_native_parent_stubs(parent_py)
    used_names = _collect_stub_referenced_names(decls)
    pruned_imports = _prune_stub_imports(imports, used_names)
    comp_exports = sorted(s for s in symbol_to_module.keys() if s not in native_names)
    lines = ["# AUTO-GENERATED MERGED PARENT ORCHESTRATOR STUB (RCTI v3.0) — DO NOT EDIT", "from __future__ import annotations"]
    if "Any" in used_names and not any("from typing import Any" in imp or ", Any" in imp for imp in pruned_imports):
        lines.append("from typing import Any")
    lines.extend(pruned_imports)
    if comp_exports:
        lines.append(f"from .{comp_dir_name} import {', '.join(f'{s} as {s}' for s in comp_exports)}")
    lines.append("")
    if decls:
        lines.extend([*decls, ""])
    lines.extend([f"__all__ = {sorted(native_names | set(comp_exports))!r}", ""])
    return "\n".join(lines)


def format_tier1_stub_text(pkg_name: str, top_modules: List[str], symbol_to_module: Dict[str, str]) -> str:
    lines = ["# AUTO-GENERATED BY nex-init (RCTI v3.0) — DO NOT EDIT", "from __future__ import annotations", ""]
    lines.extend(f"from . import {m} as {m}" for m in top_modules)
    by_rel: Dict[str, List[str]] = {}
    prefix = f"{pkg_name}."
    for sym, mod_path in sorted(symbol_to_module.items()):
        if sym not in top_modules:
            by_rel.setdefault(mod_path[len(prefix):] if mod_path.startswith(prefix) else mod_path.rsplit(".", 1)[-1], []).append(sym)
    for rel_mod, syms in sorted(by_rel.items()):
        lines.append(f"from .{rel_mod} import {', '.join(f'{s} as {s}' for s in sorted(syms))}")
    lines.extend(["", f"__all__ = {sorted(set(top_modules) | set(symbol_to_module.keys()))!r}", ""])
    return "\n".join(lines)


def _dedupe_symbol_pairs(pairs: List[Tuple[str, str]]) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    sym_map: Dict[str, str] = {}
    ambig: Dict[str, List[str]] = {}
    for sym, mod_path in pairs:
        if sym in ambig:
            if mod_path not in ambig[sym]:
                ambig[sym].append(mod_path)
        elif sym in sym_map:
            if sym_map[sym] != mod_path:
                ambig[sym] = [sym_map.pop(sym), mod_path]
        else:
            sym_map[sym] = mod_path
    return sym_map, ambig


def render_component_stub(comp_dir: Path, pkg_name: Optional[str] = None, max_depth: int = MAX_NESTING_DEPTH) -> str:
    name = pkg_name or comp_dir.name
    pairs, subs, subpkgs, _ = _scan_directory_tree(comp_dir, name, max_depth)
    return format_component_stub_text(name, _dedupe_symbol_pairs(pairs)[0], subs, subpkgs)


def render_merged_parent_stub(comp_dir: Path, parent_py: Path, pkg_name: Optional[str] = None, max_depth: int = MAX_NESTING_DEPTH) -> str:
    name = pkg_name or comp_dir.name
    pairs, _, _, _ = _scan_directory_tree(comp_dir, name, max_depth)
    return format_merged_parent_stub_text(comp_dir.name, parent_py, _dedupe_symbol_pairs(pairs)[0])


def render_tier1_stub(pkg_dir: Path, pkg_name: Optional[str] = None, max_depth: int = MAX_NESTING_DEPTH) -> str:
    name = pkg_name or pkg_dir.name
    pairs, subs, _, _ = _scan_directory_tree(pkg_dir, name, max_depth, skip_flat_stems=_TIER1_SKIP_FLAT_MODULES, skip_run_prefix=True)
    return format_tier1_stub_text(name, sorted(subs), _dedupe_symbol_pairs(pairs)[0])


class ComponentRouter:
    def __init__(self, pkg_globals: Dict[str, Any], init_file: str, pkg_name: str, max_depth: int = MAX_NESTING_DEPTH) -> None:
        self.pkg_globals = pkg_globals
        self.pkg_dir = Path(init_file).resolve().parent
        self.pkg_name = pkg_name
        self.max_depth = max(1, min(max_depth, MAX_NESTING_DEPTH))
        self.cache_file = self.pkg_dir / "__pycache__" / "_rcti_v3_ast_index.json"
        self.stub_file = self.pkg_dir / "__init__.pyi"
        self.stat_digest: str = ""
        self.symbol_to_module: Dict[str, str] = {}
        self.ambiguous_symbols: Dict[str, List[str]] = {}
        self.interface_hashes: Dict[str, str] = {}
        self.submodules: Set[str] = set()
        self.subpackages: List[str] = []
        self.refresh()
        _ACTIVE_COMPONENT_ROUTERS.append(self)

    def _register_symbol(self, sym: str, mod_path: str) -> None:
        if sym in self.ambiguous_symbols:
            if mod_path not in self.ambiguous_symbols[sym]:
                self.ambiguous_symbols[sym].append(mod_path)
        elif sym in self.symbol_to_module:
            if self.symbol_to_module[sym] != mod_path:
                self.ambiguous_symbols[sym] = [self.symbol_to_module.pop(sym), mod_path]
        else:
            self.symbol_to_module[sym] = mod_path

    def _discover_nuitka_frozen(self) -> None:
        for mod_info in pkgutil.iter_modules([str(self.pkg_dir)]):
            if mod_info.name.startswith("_"):
                continue
            self.submodules.add(mod_info.name)
            if mod_info.ispkg:
                self.subpackages.append(mod_info.name)
            mod_path = f"{self.pkg_name}.{mod_info.name}"
            try:
                mod = importlib.import_module(mod_path)
                for sym in getattr(mod, "__all__", None) or [k for k in dir(mod) if not k.startswith("_")]:
                    if sym != "get_interface_hashes":
                        self._register_symbol(sym, mod_path)
            except Exception:
                pass

    def _parent_paths(self) -> Optional[Tuple[Path, Path]]:
        if self.pkg_dir.name.endswith("_components"):
            stem = self.pkg_dir.name[:-len("_components")]
            p_py = self.pkg_dir.parent / f"{stem}.py"
            if p_py.is_file():
                return p_py, self.pkg_dir.parent / f"{stem}.pyi"
        return None

    def _write_stubs(self) -> None:
        _atomic_write_if_changed(self.stub_file, format_component_stub_text(self.pkg_name, self.symbol_to_module, self.submodules, self.subpackages))
        parents = self._parent_paths()
        if parents is not None:
            _atomic_write_if_changed(parents[1], format_merged_parent_stub_text(self.pkg_dir.name, parents[0], self.symbol_to_module))

    def refresh(self) -> None:
        self.symbol_to_module.clear()
        self.ambiguous_symbols.clear()
        self.interface_hashes.clear()
        self.submodules.clear()
        self.subpackages.clear()
        self.stat_digest = _compute_subtree_stat_digest(self.pkg_dir, self.max_depth, include_parent_py=True)
        if self.cache_file.is_file():
            try:
                cached = json.loads(self.cache_file.read_text(encoding="utf-8"))
                if cached.get("schema_version") == _INDEX_SCHEMA_VERSION and cached.get("stat_digest") == self.stat_digest and cached.get("pkg_name") == self.pkg_name:
                    self.symbol_to_module.update(cached["symbol_to_module"])
                    self.ambiguous_symbols.update(cached["ambiguous_symbols"])
                    self.interface_hashes.update(cached["interface_hashes"])
                    self.submodules.update(cached["submodules"])
                    self.subpackages.extend(cached["subpackages"])
                    parents = self._parent_paths()
                    if not self.stub_file.is_file() or (parents is not None and not parents[1].is_file()):
                        self._write_stubs()
                    return
            except (OSError, json.JSONDecodeError, KeyError):
                pass
        has_sources = self.pkg_dir.is_dir() and any(
            (p.is_file() and p.suffix == ".py" and p.name != "__init__.py") or (p.is_dir() and (p / "__init__.py").is_file())
            for p in self.pkg_dir.iterdir()
        )
        if has_sources:
            pairs, subs, subpkgs, hashes = _scan_directory_tree(self.pkg_dir, self.pkg_name, self.max_depth)
            self.submodules.update(subs)
            self.subpackages.extend(subpkgs)
            self.interface_hashes.update(hashes)
            for sym, mod_path in pairs:
                self._register_symbol(sym, mod_path)
        else:
            self._discover_nuitka_frozen()
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps({
                "schema_version": _INDEX_SCHEMA_VERSION, "pkg_name": self.pkg_name, "stat_digest": self.stat_digest, "symbol_to_module": self.symbol_to_module,
                "ambiguous_symbols": self.ambiguous_symbols, "interface_hashes": self.interface_hashes,
                "submodules": sorted(self.submodules), "subpackages": self.subpackages,
            }, indent=2), encoding="utf-8")
        except OSError:
            pass
        self._write_stubs()

    @property
    def all_exports(self) -> List[str]:
        return sorted(set(self.symbol_to_module.keys()) | self.submodules | {"get_interface_hashes"})

    def get_interface_hashes(self) -> Dict[str, str]:
        return dict(self.interface_hashes)

    def _resolve_internal(self, name: str) -> Any:
        if name in self.ambiguous_symbols:
            raise AttributeError(f"Ambiguous symbol {name!r} in {self.ambiguous_symbols[name]}; import from submodule.")
        if name in self.symbol_to_module:
            return getattr(importlib.import_module(self.symbol_to_module[name]), name)
        if name in self.submodules:
            return importlib.import_module(f"{self.pkg_name}.{name}")
        for subpkg_name in self.subpackages:
            subpkg = importlib.import_module(f"{self.pkg_name}.{subpkg_name}")
            if hasattr(subpkg, name):
                return getattr(subpkg, name)
        raise KeyError(name)

    def __getattr__(self, name: str) -> Any:
        try:
            return self._resolve_internal(name)
        except KeyError:
            if _compute_subtree_stat_digest(self.pkg_dir, self.max_depth, include_parent_py=True) != self.stat_digest:
                self.refresh()
                try:
                    return self._resolve_internal(name)
                except KeyError:
                    pass
            raise AttributeError(f"module {self.pkg_name!r} has no attribute {name!r}")

    def __dir__(self) -> List[str]:
        return sorted(set(self.pkg_globals.keys()) | set(self.all_exports))


class Tier1PackageRouter:
    def __init__(self, pkg_globals: Dict[str, Any], init_file: str, pkg_name: str, max_depth: int = MAX_NESTING_DEPTH) -> None:
        self.pkg_globals = pkg_globals
        self.pkg_dir = Path(init_file).resolve().parent
        self.pkg_name = pkg_name
        self.max_depth = max(1, min(max_depth, MAX_NESTING_DEPTH))
        self.cache_file = self.pkg_dir / "__pycache__" / "_rcti_v3_tier1_index.json"
        self.stub_file = self.pkg_dir / "__init__.pyi"
        self.stat_digest: str = ""
        self.top_modules: List[str] = []
        self.symbol_to_module: Dict[str, str] = {}
        self.ambiguous_symbols: Dict[str, List[str]] = {}
        self.refresh()
        _ACTIVE_TIER1_ROUTERS.append(self)

    def _register_symbol(self, sym: str, mod_path: str) -> None:
        if sym in self.ambiguous_symbols:
            if mod_path not in self.ambiguous_symbols[sym]:
                self.ambiguous_symbols[sym].append(mod_path)
        elif sym in self.symbol_to_module:
            if self.symbol_to_module[sym] != mod_path:
                self.ambiguous_symbols[sym] = [self.symbol_to_module.pop(sym), mod_path]
        else:
            self.symbol_to_module[sym] = mod_path

    def _write_stub(self) -> None:
        _atomic_write_if_changed(self.stub_file, format_tier1_stub_text(self.pkg_name, self.top_modules, self.symbol_to_module))

    def refresh(self) -> None:
        self.top_modules.clear()
        self.symbol_to_module.clear()
        self.ambiguous_symbols.clear()
        self.stat_digest = _compute_subtree_stat_digest(self.pkg_dir, self.max_depth, include_parent_py=False)
        if self.cache_file.is_file():
            try:
                cached = json.loads(self.cache_file.read_text(encoding="utf-8"))
                if cached.get("schema_version") == _INDEX_SCHEMA_VERSION and cached.get("stat_digest") == self.stat_digest and cached.get("pkg_name") == self.pkg_name:
                    self.top_modules.extend(cached["top_modules"])
                    self.symbol_to_module.update(cached["symbol_to_module"])
                    self.ambiguous_symbols.update(cached["ambiguous_symbols"])
                    if not self.stub_file.is_file():
                        self._write_stub()
                    return
            except (OSError, json.JSONDecodeError, KeyError):
                pass
        has_sources = self.pkg_dir.is_dir() and any(
            (p.is_file() and p.suffix == ".py" and p.name != "__init__.py") or (p.is_dir() and (p / "__init__.py").is_file())
            for p in self.pkg_dir.iterdir()
        )
        if has_sources:
            pairs, subs, _, _ = _scan_directory_tree(self.pkg_dir, self.pkg_name, self.max_depth, skip_flat_stems=_TIER1_SKIP_FLAT_MODULES, skip_run_prefix=True)
            self.top_modules = sorted(subs)
            for sym, mod_path in pairs:
                self._register_symbol(sym, mod_path)
        else:
            self.top_modules = sorted(m.name for m in pkgutil.iter_modules([str(self.pkg_dir)]) if not m.name.startswith("_"))
            for m_name in self.top_modules:
                if m_name in _TIER1_SKIP_FLAT_MODULES or m_name.startswith("run_"):
                    continue
                mod_path = f"{self.pkg_name}.{m_name}"
                try:
                    mod = importlib.import_module(mod_path)
                    for sym in getattr(mod, "__all__", None) or [k for k in dir(mod) if not k.startswith("_")]:
                        self._register_symbol(sym, mod_path)
                except Exception:
                    pass
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps({
                "schema_version": _INDEX_SCHEMA_VERSION, "pkg_name": self.pkg_name, "stat_digest": self.stat_digest, "top_modules": self.top_modules,
                "symbol_to_module": self.symbol_to_module, "ambiguous_symbols": self.ambiguous_symbols,
            }, indent=2), encoding="utf-8")
        except OSError:
            pass
        self._write_stub()

    @property
    def all_exports(self) -> List[str]:
        return sorted(set(self.top_modules) | set(self.symbol_to_module.keys()))

    def _resolve_internal(self, name: str) -> Any:
        if name in self.top_modules:
            return importlib.import_module(f"{self.pkg_name}.{name}")
        if name in self.ambiguous_symbols:
            raise AttributeError(f"Ambiguous symbol {name!r} in {self.ambiguous_symbols[name]}; import via explicit submodule.")
        if name in self.symbol_to_module:
            return getattr(importlib.import_module(self.symbol_to_module[name]), name)
        raise KeyError(name)

    def __getattr__(self, name: str) -> Any:
        try:
            return self._resolve_internal(name)
        except KeyError:
            if _compute_subtree_stat_digest(self.pkg_dir, self.max_depth, include_parent_py=False) != self.stat_digest:
                self.refresh()
                try:
                    return self._resolve_internal(name)
                except KeyError:
                    pass
            raise AttributeError(f"module {self.pkg_name!r} has no attribute {name!r}")

    def __dir__(self) -> List[str]:
        return sorted(set(self.pkg_globals.keys()) | set(self.all_exports))


def install_component_router(pkg_globals: Dict[str, Any], init_file: str, pkg_name: str, max_depth: int = MAX_NESTING_DEPTH) -> ComponentRouter:
    return ComponentRouter(pkg_globals, init_file, pkg_name, max_depth=max_depth)


def install_parent_proxy(parent_globals: Dict[str, Any], parent_file: str, parent_mod_name: str) -> Tuple[Callable[[str], Any], Callable[[], List[str]], List[str]]:
    p_path = Path(parent_file).resolve()
    comp_pkg_name = f"{parent_mod_name.rsplit('.', 1)[0]}.{p_path.stem}_components" if "." in parent_mod_name else f"{p_path.stem}_components"

    def _load_comp() -> Any:
        return importlib.import_module(comp_pkg_name)

    def _parent_getattr(name: str) -> Any:
        pkg = _load_comp()
        if hasattr(pkg, name):
            return getattr(pkg, name)
        raise AttributeError(f"module {parent_mod_name!r} has no attribute {name!r}")

    def _parent_dir() -> List[str]:
        pkg = _load_comp()
        comp_all = [s for s in getattr(pkg, "__all__", []) if s != "get_interface_hashes"]
        native = [k for k in parent_globals.keys() if not k.startswith("_") and k not in _SKIP_NATIVE_STUB_NAMES]
        return sorted(set(native) | set(comp_all))

    pkg = _load_comp()
    comp_exports = [s for s in getattr(pkg, "__all__", []) if s != "get_interface_hashes"]
    native_exports = [k for k in parent_globals.keys() if not k.startswith("_") and k not in _SKIP_NATIVE_STUB_NAMES]
    return _parent_getattr, _parent_dir, sorted(set(native_exports) | set(comp_exports))


def install_tier1_router(pkg_globals: Dict[str, Any], init_file: str, pkg_name: str, max_depth: int = MAX_NESTING_DEPTH) -> Tier1PackageRouter:
    return Tier1PackageRouter(pkg_globals, init_file, pkg_name, max_depth=max_depth)


def invalidate_rcti_caches() -> None:
    for router in [*_ACTIVE_COMPONENT_ROUTERS, *_ACTIVE_TIER1_ROUTERS]:
        try:
            if router.cache_file.is_file():
                router.cache_file.unlink(missing_ok=True)
            router.refresh()
        except Exception:
            pass