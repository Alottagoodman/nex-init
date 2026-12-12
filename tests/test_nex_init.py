"""Tests for nex-init .pyi stub sync, lowercase Assign re-exports, direct component dir sync, & exclusions."""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nex_init.cli import main
from nex_init.core_components.stub_emitter import sync_workspace


class TestNexInitUpstreamFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_check_catches_missing_pyi_direct_sync_and_lowercase_reexports(self) -> None:
        pkg = self.root / "engine_components"
        comp = pkg / "verify_common_components"
        comp.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "from __future__ import annotations\nfrom nex_init import install_tier1_router\n"
            "_R = install_tier1_router(globals(), __file__, __name__)\n__getattr__, __dir__, __all__ = _R.__getattr__, _R.__dir__, _R.all_exports\n",
            encoding="utf-8",
        )
        (pkg / "verify_common.py").write_text(
            "from __future__ import annotations\nfrom nex_init.router import install_parent_proxy\n"
            "__getattr__, __dir__, __all__ = install_parent_proxy(globals(), __file__, __name__)\n",
            encoding="utf-8",
        )
        (comp / "__init__.py").write_text(
            "from __future__ import annotations\nfrom nex_init import install_component_router\n"
            "_R = install_component_router(globals(), __file__, __name__, max_depth=10)\n"
            "get_interface_hashes = _R.get_interface_hashes\n__getattr__, __dir__, __all__ = _R.__getattr__, _R.__dir__, _R.all_exports\n",
            encoding="utf-8",
        )
        (comp / "validators.py").write_text("def real_fn() -> str:\n    return 'ok'\n", encoding="utf-8")
        (comp / "audit_ops.py").write_text("from . import validators as _v\nreexp_fn = _v.real_fn\n", encoding="utf-8")

        self.assertEqual(main(["sync", str(pkg), "--check", "--strict"]), 1)
        self.assertEqual(main(["sync", str(comp)]), 0)
        self.assertTrue((comp / "__init__.pyi").is_file())
        self.assertTrue((pkg / "verify_common.pyi").is_file())
        self.assertEqual(main(["sync", str(pkg)]), 0)
        self.assertEqual(main(["sync", str(pkg), "--check", "--strict"]), 0)

        sys.path.insert(0, str(self.root))
        try:
            mod = importlib.import_module("engine_components.verify_common")
            self.assertEqual(mod.reexp_fn(), "ok")
        finally:
            sys.path.remove(str(self.root))
            for k in list(sys.modules):
                if k.startswith("engine_components"):
                    sys.modules.pop(k, None)

    def test_excludes_gitignore_norecursedirs_and_nested_projects(self) -> None:
        (self.root / ".gitignore").write_text("generated_out/\n", encoding="utf-8")
        (self.root / "pyproject.toml").write_text('[tool.pytest.ini_options]\nnorecursedirs = ["scratch_dir"]\n', encoding="utf-8")
        for bad_dir in ("generated_out", "scratch_dir", "nested_pkg"):
            cdir = self.root / bad_dir / "foo_components"
            cdir.mkdir(parents=True)
            (self.root / bad_dir / "foo.py").write_text("x = 1\n", encoding="utf-8")
            (cdir / "leaf.py").write_text("def bar(): return 1\n", encoding="utf-8")
        (self.root / "nested_pkg" / "pyproject.toml").write_text('[project]\nname = "nested"\n', encoding="utf-8")
        self.assertEqual(sync_workspace(self.root, check_only=True)[0], 0)
        self.assertGreater(sync_workspace(self.root, check_only=True, include_nested=True)[0], 0)

    def test_component_router_promotes_run_prefixed_leaves_and_invalidates_v1_cache(self) -> None:
        pkg = self.root / "pkg_run_test"
        comp = pkg / "validators_components"
        comp.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "from __future__ import annotations\nfrom nex_init import install_tier1_router\n"
            "_R = install_tier1_router(globals(), __file__, __name__)\n"
            "__getattr__, __dir__, __all__ = _R.__getattr__, _R.__dir__, _R.all_exports\n",
            encoding="utf-8",
        )
        (pkg / "run_cli.py").write_text("CLI_ONLY = 99\n", encoding="utf-8")
        (pkg / "validators.py").write_text(
            "from __future__ import annotations\nfrom nex_init.router import install_parent_proxy\n"
            "__getattr__, __dir__, __all__ = install_parent_proxy(globals(), __file__, __name__)\n",
            encoding="utf-8",
        )
        (comp / "__init__.py").write_text(
            "from __future__ import annotations\nfrom nex_init import install_component_router\n"
            "_R = install_component_router(globals(), __file__, __name__, max_depth=10)\n"
            "get_interface_hashes = _R.get_interface_hashes\n"
            "__getattr__, __dir__, __all__ = _R.__getattr__, _R.__dir__, _R.all_exports\n",
            encoding="utf-8",
        )
        (comp / "run_ops.py").write_text(
            "def run_build_verification() -> str:\n    return 'verified'\n",
            encoding="utf-8",
        )
        from nex_init.router import _compute_subtree_stat_digest
        stale_cache = comp / "__pycache__" / "_rcti_v3_ast_index.json"
        stale_cache.parent.mkdir(parents=True, exist_ok=True)
        stale_cache.write_text(
            json.dumps({
                "pkg_name": "pkg_run_test.validators_components",
                "stat_digest": _compute_subtree_stat_digest(comp, 10, include_parent_py=True),
                "symbol_to_module": {},
                "ambiguous_symbols": {},
                "interface_hashes": {},
                "submodules": ["run_ops"],
                "subpackages": [],
            }),
            encoding="utf-8",
        )

        self.assertEqual(main(["sync", str(pkg)]), 0)
        self.assertEqual(main(["sync", str(pkg), "--check", "--strict"]), 0)
        sys.path.insert(0, str(self.root))
        try:
            tier1 = importlib.import_module("pkg_run_test")
            self.assertFalse(hasattr(tier1, "CLI_ONLY"))
            mod = importlib.import_module("pkg_run_test.validators")
            self.assertEqual(mod.run_build_verification(), "verified")
            cache_data = json.loads(stale_cache.read_text(encoding="utf-8"))
            self.assertEqual(cache_data.get("schema_version"), 2)
        finally:
            sys.path.remove(str(self.root))
            for k in list(sys.modules):
                if k.startswith("pkg_run_test"):
                    sys.modules.pop(k, None)


if __name__ == "__main__":
    unittest.main()
