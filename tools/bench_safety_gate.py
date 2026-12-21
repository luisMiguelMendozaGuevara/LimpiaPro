"""Benchmark the per-file safety gate the way a winapp2 scan uses it.

Creates a synthetic tree (D directories x F files) and asks the delete
safety gate about every file several times, reporting the BEST pass (the
machine is noisy; the minimum is the stable estimator).

Usage: python tools/bench_safety_gate.py [--dirs N] [--files N] [--runs N]
"""

import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_tree(base, dirs, files):
    paths = []
    for d in range(dirs):
        folder = os.path.join(base, f"dir_{d}")
        os.makedirs(folder, exist_ok=True)
        for f in range(files):
            path = os.path.join(folder, f"file_{f}.tmp")
            with open(path, "wb") as fh:
                fh.write(b"x")
            paths.append(path)
    return paths


def _pass(paths, is_safe_delete_target):
    t0 = time.perf_counter()
    allowed = 0
    for path in paths:
        if is_safe_delete_target(path, is_dir=False):
            allowed += 1
    return time.perf_counter() - t0, allowed


def main():
    from limpiapro.safety import invalidate_safety_guard
    from limpiapro.utils import is_safe_delete_target

    def _arg(flag, default):
        return int(sys.argv[sys.argv.index(flag) + 1]) if flag in sys.argv else default

    dirs = _arg("--dirs", 50)
    files = _arg("--files", 200)
    runs = _arg("--runs", 5)

    scratch = tempfile.mkdtemp(prefix="lp_gate_bench_")
    try:
        paths = _build_tree(scratch, dirs, files)
        total = len(paths)
        invalidate_safety_guard()
        times = []
        allowed = 0
        for _ in range(runs):
            dt, allowed = _pass(paths, is_safe_delete_target)
            times.append(dt)
        best = min(times)
        print(f"files={total} dirs={dirs} runs={runs} allowed={allowed}/{total}")
        print(f"best: {best * 1000:8.1f} ms ({best / total * 1e6:5.1f} us/call) "
              f"all={[round(t * 1000, 1) for t in times]}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
