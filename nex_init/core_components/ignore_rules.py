"""ignore_rules.py - Stdlib-only .gitignore, pyproject.toml, and Nested Standalone Project Exclusion Policy."""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

try:
    import tomllib as _tomllib
except ImportError:
    _tomllib = None  # type: ignore[assignment]

_NESTED_PROJECT_MARKERS: Set[str] = {"pyproject.toml", "Cargo.toml"}


def _load_toml_stdlib(pyproject: Path) -> Dict[str, Any]:
    if _tomllib is not None:
        try:
            return _tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except Exception:
            return {}
    data: Dict[str, Any] = {}
    section, buf = "", ""
    for line in pyproject.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section, buf = stripped[1:-1].strip(), ""
            continue
        buf = f"{buf} {stripped}".strip() if buf else stripped
        if buf.count("[") > buf.count("]"):
            continue
        if "=" in buf:
            k, v = [p.strip() for p in buf.split("=", 1)]
            buf = ""
            if section in ("tool.pytest.ini_options", "tool.nex-trace", "tool.nex-init"):
                items = re.findall(r"""['"]([^'"]+)['"]""", v) if (v.startswith("[") and v.endswith("]")) else [x.strip("\"'") for x in v.split() if x.strip("\"'")]
                data.setdefault(section, {})[k] = items
    return data


def _extract_toml_excludes(root_dir: Path) -> Set[str]:
    pp = root_dir / "pyproject.toml"
    if not pp.is_file():
        return set()
    parsed = _load_toml_stdlib(pp)
    excludes: Set[str] = set()
    if _tomllib is not None:
        tool = parsed.get("tool", {})
        norec = tool.get("pytest", {}).get("ini_options", {}).get("norecursedirs", [])
        excludes.update(norec.split() if isinstance(norec, str) else [str(p) for p in norec if p])
        for sec in ("nex-trace", "nex-init"):
            sec_excl = tool.get(sec, {}).get("exclude", [])
            excludes.update([sec_excl] if isinstance(sec_excl, str) else [str(p) for p in sec_excl if p])
    else:
        excludes.update(parsed.get("tool.pytest.ini_options", {}).get("norecursedirs", []))
        excludes.update(parsed.get("tool.nex-trace", {}).get("exclude", []))
        excludes.update(parsed.get("tool.nex-init", {}).get("exclude", []))
    return excludes


def _load_gitignore_patterns(root_dir: Path) -> List[str]:
    gi = root_dir / ".gitignore"
    if not gi.is_file():
        return []
    return [ln.strip() for ln in gi.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip() and not ln.strip().startswith(("#", "!"))]


def _match_pattern(rel_posix: str, name: str, is_dir: bool, pattern: str) -> bool:
    pat = pattern.strip()
    if not pat:
        return False
    if pat.endswith("/"):
        if not is_dir:
            return False
        pat = pat.rstrip("/")
    anchored = pat.startswith("/")
    pat = pat.lstrip("/")
    if not pat:
        return False
    if "/" in pat:
        if anchored:
            return fnmatch.fnmatch(rel_posix, pat) or rel_posix.startswith(pat + "/")
        return fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(rel_posix, f"*/{pat}") or f"/{pat}/" in f"/{rel_posix}/"
    return fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat)


class IgnorePolicy:
    def __init__(self, root_dir: Path, extra_excludes: Sequence[str] = (), include_nested: bool = False, base_ignored_dirs: Set[str] = frozenset()) -> None:
        self.root_dir = root_dir.resolve()
        self.include_nested = include_nested
        self.base_ignored_dirs = set(base_ignored_dirs)
        self.patterns: List[str] = _load_gitignore_patterns(self.root_dir)
        self.patterns.extend(sorted(_extract_toml_excludes(self.root_dir)))
        self.patterns.extend(str(x).strip() for x in extra_excludes if str(x).strip())

    def is_nested_project(self, dir_path: Path) -> bool:
        if self.include_nested:
            return False
        resolved = dir_path.resolve()
        return resolved != self.root_dir and any((resolved / m).is_file() for m in _NESTED_PROJECT_MARKERS)

    def is_excluded(self, path: Path, is_dir: Optional[bool] = None) -> bool:
        resolved = path.resolve()
        if resolved == self.root_dir:
            return False
        dir_flag = path.is_dir() if is_dir is None else is_dir
        name = path.name
        if dir_flag and (name in self.base_ignored_dirs or name == "result" or name.startswith("result-") or name.endswith((".egg-info", ".dist-info"))):
            return True
        if dir_flag and self.is_nested_project(resolved):
            return True
        try:
            rel_posix = resolved.relative_to(self.root_dir).as_posix()
        except ValueError:
            rel_posix = name
        return any(_match_pattern(rel_posix, name, dir_flag, pat) for pat in self.patterns)
