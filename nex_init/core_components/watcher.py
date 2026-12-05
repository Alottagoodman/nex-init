"""watcher.py - Sub-Millisecond FileSystem Event Daemon for nex-init."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Sequence

from nex_init.core_components.ast_analyzer import build_ignore_policy, is_ignored_file, is_path_in_ignored_tree
from nex_init.core_components.stub_emitter import sync_workspace


def run_watcher(root_dir: Path, extra_excludes: Sequence[str] = (), include_nested: bool = False) -> int:
    try:
        from watchfiles import watch
    except ImportError:
        sys.stderr.write('[ERROR] watchfiles is not installed. Run `pip install "nex-init[watch]"`.\n')
        return 1

    policy = build_ignore_policy(root_dir, extra_excludes=extra_excludes, include_nested=include_nested)
    sys.stdout.write(f"[WATCHER ACTIVE] Monitoring {root_dir} (polyglot noise filters enabled)...\n")
    _, fixed = sync_workspace(root_dir, extra_excludes=extra_excludes, include_nested=include_nested)
    if fixed > 0:
        sys.stdout.write(f"[+] Initial workspace sync healed {fixed} file(s).\n")
    try:
        for changes in watch(root_dir, recursive=True):
            if any(
                not is_ignored_file(Path(ps).name)
                and not is_path_in_ignored_tree(Path(ps), policy)
                and (Path(ps).name.endswith("_components") or (Path(ps).parent.name.endswith("_components") and Path(ps).suffix == ".py"))
                for _, ps in changes
            ):
                _, count = sync_workspace(root_dir, extra_excludes=extra_excludes, include_nested=include_nested)
                if count > 0:
                    sys.stdout.write(f"[+] Auto-healed {count} router/stub file(s).\n")
    except KeyboardInterrupt:
        sys.stdout.write("\n[WATCHER STOPPED] Clean teardown.\n")
    return 0
