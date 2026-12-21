"""Controlled A/B benchmark of the rule-based category walk.

Builds a synthetic tree (D dirs x F files), one WinAppRule per directory
(recursive, "*.tmp" masks) and measures list_files() (target walk) and
scan() (measurement walk) over the whole rule set. Deterministic tree, so
the numbers are comparable between code revisions.

Usage: python tools/bench_scan_walk.py [--dirs N] [--files N] [--runs N]
"""

import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _arg(flag, default):
    return int(sys.argv[sys.argv.index(flag) + 1]) if flag in sys.argv else default


def main():
    from limpiapro.categories import CleanCategory
    from limpiapro.winapp2 import WinAppRule

    dirs = _arg("--dirs", 200)
    files = _arg("--files", 30)
    runs = _arg("--runs", 3)

    scratch = tempfile.mkdtemp(prefix="lp_walk_bench_")
    try:
        rules = []
        for d in range(dirs):
            folder = os.path.join(scratch, f"pkg_{d}")
            sub = os.path.join(folder, "sub")
            os.makedirs(sub, exist_ok=True)
            for f in range(files):
                target = sub if f % 3 == 0 else folder
                with open(os.path.join(target, f"file_{f}.tmp"), "wb") as fh:
                    fh.write(b"x" * 8)
            rules.append(WinAppRule(root=folder, recurse=True,
                                    patterns=("*.tmp",)))
        cat = CleanCategory("bench", "Bench", "", [])
        cat.rules = rules

        best_walk = best_scan = None
        count = 0
        for _ in range(runs):
            t0 = time.perf_counter()
            _files, count = cat.list_files(limit=10)
            walk = time.perf_counter() - t0
            best_walk = walk if best_walk is None else min(best_walk, walk)
            t0 = time.perf_counter()
            cat.scan()
            scan = time.perf_counter() - t0
            best_scan = scan if best_scan is None else min(best_scan, scan)

        total_files = dirs * files
        print(f"dirs={dirs} files={files} targets={count} runs={runs}")
        print(f"list_files best: {best_walk * 1000:8.1f} ms "
              f"({best_walk / total_files * 1e6:5.1f} us/file)")
        print(f"scan       best: {best_scan * 1000:8.1f} ms "
              f"({best_scan / total_files * 1e6:5.1f} us/file)")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
