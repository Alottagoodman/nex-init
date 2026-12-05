"""cli.py [ORCHESTRATOR SHELL <= 150 LOC] - Sovereign CLI for nex-init."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

import nex_init.core_components as _core


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nex-init", description="nex-init: Autonomous RCTI v3.0 Package Router & Stub Synchronizer")
    sub = p.add_subparsers(dest="command", required=True)
    for name, hlp in (("sync", "Materialize missing/drifted __init__.py and .pyi stubs."), ("watch", "Watch and auto-heal routers/stubs.")):
        sp = sub.add_parser(name, help=hlp)
        sp.add_argument("target", nargs="?", default=".", help="Target directory root.")
        sp.add_argument("--exclude", nargs="*", default=[], help="Additional directory/glob patterns to exclude.")
        sp.add_argument("--include-nested", action="store_true", help="Include subdirs with own pyproject.toml/Cargo.toml.")
        if name == "sync":
            sp.add_argument("--check", action="store_true", help="Dry-run audit; exit non-zero if drift is detected.")
            sp.add_argument("--strict", action="store_true", help="Enforce <=150 LOC orchestrator ceiling and proxy bindings.")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    target_path = Path(args.target).resolve()
    if not target_path.is_dir():
        sys.stderr.write(f"[ERROR] Target path does not exist or is not a directory: {target_path}\n")
        return 1
    if args.command == "sync":
        drift_count, fixed_count = _core.sync_workspace(target_path, check_only=args.check, extra_excludes=args.exclude, include_nested=args.include_nested)
        violations = _core.audit_orchestrator_ceilings(target_path, extra_excludes=args.exclude, include_nested=args.include_nested) if args.strict else []
        if args.check:
            if drift_count > 0 or violations:
                for v in violations:
                    sys.stderr.write(f"[RCTI VIOLATION] {v}\n")
                sys.stdout.write(f"[DRIFT DETECTED] {drift_count} router/stub file(s), {len(violations)} orchestrator violation(s).\n")
                return 1
            sys.stdout.write("[VERIFIED] Workspace RCTI v3.0 package topology and .pyi stubs are 100% synchronized.\n")
            return 0
        if violations:
            for v in violations:
                sys.stderr.write(f"[RCTI VIOLATION] {v}\n")
            return 1
        sys.stdout.write(f"[DONE] Successfully synchronized workspace ({fixed_count} files written/healed).\n")
        return 0
    if args.command == "watch":
        return _core.run_watcher(target_path, extra_excludes=args.exclude, include_nested=args.include_nested)
    return 0


if __name__ == "__main__":
    sys.exit(main())
