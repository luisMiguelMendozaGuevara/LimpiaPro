"""Automated dead-code guard for the package.

Scans limpiapro/ for functions, classes and methods that nothing references:
no ast.Name / ast.Attribute use in the package, the tests or the entry
scripts, no string literal with the same name (getattr(page, "on_show")
dispatch). Widget overrides that Qt calls through the C++ vtable and the
process entry points are allow-listed; everything else is dead code.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Qt calls these through the vtable (never by name from Python) and the
# entry points are reached through an import alias.
_ALLOWED = {
    "main",                 # app_qt: imported as qt_main in limpiador.py
    "itemAt", "expandingDirections", "hasHeightForWidth", "heightForWidth",
    "setGeometry", "sizeHint", "minimumSize", "addItem",
    "closeEvent", "showEvent", "paintEvent", "resizeEvent", "event",
    "keyPressEvent", "mousePressEvent", "wheelEvent",
}


def _files(folder: str) -> list[Path]:
    out = []
    for path in (REPO / folder).rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        out.append(path)
    return out


def _collect_defs() -> list[tuple[str, int, str, str]]:
    defs = []
    for path in _files("limpiapro"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs.append((str(path.relative_to(REPO)), node.lineno,
                             node.name, "func"))
            elif isinstance(node, ast.ClassDef):
                defs.append((str(path.relative_to(REPO)), node.lineno,
                             node.name, "class"))
                defs.extend(
                    (str(path.relative_to(REPO)), sub.lineno, sub.name,
                     "method")
                    for sub in node.body
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return defs


def _referenced_names() -> set[str]:
    refs: set[str] = set()
    files = _files("limpiapro") + _files("tests")
    for extra in ("limpiador.py", "upload_release.py"):
        candidate = REPO / extra
        if candidate.exists():
            files.append(candidate)
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name):
                refs.add(node.id)
            elif isinstance(node, ast.Attribute):
                refs.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                refs.add(node.value)
    return refs


def test_no_unreferenced_functions_or_methods():
    refs = _referenced_names()
    dead = []
    for path, lineno, name, kind in _collect_defs():
        if name.startswith("__") and name.endswith("__"):
            continue
        if name in _ALLOWED:
            continue
        if name not in refs:
            dead.append(f"{kind} {path}:{lineno} {name}")
    assert dead == [], "unreferenced code in limpiapro/: " + "; ".join(dead)


def _module_constants() -> list[tuple[str, int, str]]:
    out = []
    for path in _files("limpiapro"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign):
                targets = [node.target]
            else:
                continue
            out.extend(
                (str(path.relative_to(REPO)), node.lineno, target.id)
                for target in targets
                if isinstance(target, ast.Name) and target.id.isupper())
    return out


def test_no_unused_module_constants():
    refs = _referenced_names()
    dead = []
    for path, lineno, name in _module_constants():
        if name not in refs:
            dead.append(f"const {path}:{lineno} {name}")
    assert dead == [], "unused module constants: " + "; ".join(dead)
