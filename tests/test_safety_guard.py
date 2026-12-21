"""SafetyGuard: protected user folders and their descendants never reach
deletion.

The reported incident ("LimpiaPro deleted folders related to Documents")
is exactly the class of bug these tests pin down: a *folder descendant*
of a protected user folder passed the old exact-match gate and was
rmtree'd whole. The policy now refuses:

  - drive roots and system/environment roots (exact match),
  - well-known user folders (Desktop, Documents, Downloads, Pictures,
    Music, Videos, ...) and ANY folder under them, as recursive targets,
  - targets reached *through* a junction that resolves into a protected
    area (os.path.realpath check),
while individual files anywhere (the cleanup itself, incl. winapp2 rules
under %UserProfile%\\Documents\\...) stay removable.
"""

import os
import subprocess

import pytest

from limpiapro.categories import CleanCategory
from limpiapro.safety import invalidate_safety_guard, safety_guard
from limpiapro.utils import _delete_measured, _delete_path, is_safe_delete_target, iter_file_sizes
from limpiapro.winapp2 import WinAppRule


def _make_junction(link: str, target: str) -> bool:
    """Create a junction with cmd mklink /J; False when unavailable."""
    if os.path.exists(link):
        return False
    try:
        r = subprocess.run(
            ["cmd", "/c", "mklink", "/J", link, target],
            capture_output=True, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False


@pytest.fixture(autouse=True)
def _profile_is_tmp(tmp_path, monkeypatch):
    """Point USERPROFILE at the test scratch dir so the guard's fallback
    roots land inside tmp_path, and reset the singleton after each test."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    invalidate_safety_guard()
    yield
    invalidate_safety_guard()


def test_known_user_folders_and_descendants_protected(tmp_path):
    guard = safety_guard()
    for name in ("Documents", "Desktop", "Downloads", "Pictures",
                 "Music", "Videos"):
        folder = tmp_path / name
        # The folder itself can never be a recursive target.
        assert guard.is_safe_delete_target(str(folder), is_dir=True) is False
        # Neither can any descendant folder.
        child = folder / "anything" / "deeper"
        assert guard.is_safe_delete_target(str(child), is_dir=True) is False


def test_descendant_folder_never_reaches_delete(tmp_path):
    """The reported incident: a folder under Documents is refused by the
    real deletion entry points and survives."""
    docs = tmp_path / "Documents"
    docs.mkdir()
    folder = docs / "MyFolder"
    folder.mkdir()
    victim = folder / "file.txt"
    victim.write_text("data", encoding="utf-8")

    gone, _freed, errors = _delete_measured(str(folder))
    assert gone is False
    assert errors and errors[0].kind == "safety"
    assert folder.exists() and victim.exists()

    assert _delete_path(str(folder)) is False
    assert folder.exists() and victim.exists()


def test_category_clean_refuses_protected_descendant(tmp_path):
    """End-to-end through CleanCategory: a folder under Documents is never
    listed nor attempted, so it survives untouched (the analyzer must not
    advertise targets the gate will refuse)."""
    docs = tmp_path / "Documents"
    docs.mkdir()
    folder = docs / "Important"
    folder.mkdir()
    (folder / "keep.txt").write_text("keep", encoding="utf-8")

    cat = CleanCategory("docs", "Docs", "", [str(docs)])
    files, scanned = cat.list_files()
    assert files == [] and scanned == 0

    removed, errors, _freed = cat.clean()
    assert removed == 0 and errors == 0
    assert (folder / "keep.txt").exists()


def test_removeself_refused_under_protected_root(tmp_path):
    """Files under Documents stay cleanable (legit winapp2 behavior), but
    REMOVESELF may never remove the folder itself."""
    docs = tmp_path / "Documents"
    docs.mkdir()
    logs = docs / "AppLogs"
    logs.mkdir()
    (logs / "a.log").write_text("x", encoding="utf-8")

    rule = WinAppRule(root=str(logs), recurse=True,
                      patterns=("*.log",), remove_self=True)
    cat = CleanCategory("app", "App", "", [])
    cat.rules = [rule]

    removed, errors, _freed = cat.clean()
    assert removed == 1      # the file is legitimately cleaned
    assert errors >= 1       # REMOVESELF refused by the safety layer
    assert logs.exists()     # the folder under Documents survives


def test_file_inside_protected_folder_still_cleanable(tmp_path):
    """Individual files under protected folders are the cleanup itself."""
    docs = tmp_path / "Documents"
    docs.mkdir()
    log = docs / "temp.log"
    log.write_text("log", encoding="utf-8")

    assert safety_guard().is_safe_delete_target(str(log), is_dir=False) is True
    gone, _freed, _errors = _delete_measured(str(log))
    assert gone is True
    assert not log.exists()


def test_junction_into_protected_folder_is_refused(tmp_path):
    """A junction whose target resolves inside a protected folder is never
    followed and never removed; its content stays untouched."""
    docs = tmp_path / "Documents"
    docs.mkdir()
    precious = docs / "precious.txt"
    precious.write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    if not _make_junction(str(link), str(docs)):
        pytest.skip("junctions are unavailable")

    # The junction itself resolves into Documents: refused as a target.
    assert safety_guard().is_safe_delete_target(str(link), is_dir=True) is False
    gone, _freed, errors = _delete_measured(str(link))
    assert gone is False
    assert errors and errors[0].kind == "safety"
    assert precious.exists()

    # A file reached THROUGH the junction is refused too (literal path
    # looks harmless, real path lives inside Documents).
    through = os.path.join(str(link), "precious.txt")
    assert safety_guard().is_safe_delete_target(through, is_dir=False) is False
    gone2, _freed2, _errors2 = _delete_measured(through)
    assert gone2 is False
    assert precious.exists()


def test_safe_junction_removed_as_link_only(tmp_path):
    """A junction that resolves outside protected areas is still cleanable,
    but only the link is removed — never its target's contents."""
    target = tmp_path / "cache_target"
    target.mkdir()
    (target / "data.bin").write_bytes(b"x" * 64)
    link = tmp_path / "cachelink"
    if not _make_junction(str(link), str(target)):
        pytest.skip("junctions are unavailable")

    gone, _freed, _errors = _delete_measured(str(link))
    assert gone is True
    assert (target / "data.bin").exists()


def test_rule_walk_does_not_descend_junctions(tmp_path):
    """os.walk descends into junctions even with followlinks=False; the
    category walk must prune them so targets never come from outside the
    rule's physical tree."""
    root = tmp_path / "root"
    root.mkdir()
    target = tmp_path / "target"   # NOT under the rule root
    target.mkdir()
    (target / "jfile.bin").write_bytes(b"j")
    link = root / "jlink"
    if not _make_junction(str(link), str(target)):
        pytest.skip("junctions are unavailable")

    rule = WinAppRule(root=str(root), recurse=True, patterns=("*.bin",))
    cat = CleanCategory("j", "J", "", [])
    cat.rules = [rule]

    targets = list(cat._iter_targets())
    assert not any(str(link) in path for _r, path in targets)
    _removed, errors, _freed = cat.clean()
    assert (target / "jfile.bin").exists()
    assert errors == 0


def test_iter_file_sizes_does_not_descend_junctions(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "big.bin").write_bytes(b"x" * 100)
    link = tmp_path / "link"
    if not _make_junction(str(link), str(target)):
        pytest.skip("junctions are unavailable")

    files = list(iter_file_sizes(str(tmp_path)))
    assert not any("link" in path for path, _size in files)


def test_backward_compat_exact_roots():
    """The historical utils.is_safe_delete_target contract is unchanged."""
    assert is_safe_delete_target("C:\\") is False
    assert is_safe_delete_target("D:\\") is False
    assert is_safe_delete_target(r"C:\Windows") is False
    assert is_safe_delete_target(r"C:\Windows\System32") is False
    assert is_safe_delete_target(r"C:\Program Files") is False
    assert is_safe_delete_target(r"C:\Program Files (x86)") is False


def test_tmp_children_still_allowed(tmp_path):
    """Ordinary scratch folders (not under any protected user folder)
    remain cleanable, as before."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    assert safety_guard().is_safe_delete_target(str(scratch), is_dir=True) is True
    assert safety_guard().is_safe_delete_target(
        str(scratch / "sub"), is_dir=True) is True


def _recent_tree(tmp_path, monkeypatch):
    """Point %APPDATA% at tmp_path, build the Recent tree and reset caches."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    invalidate_safety_guard()
    recent = tmp_path / "Microsoft" / "Windows" / "Recent"
    recent.mkdir(parents=True)
    return recent


def test_windows_shell_recent_tree_is_protected(tmp_path, monkeypatch):
    """Recent files, Quick Access pins and jump lists are user navigation
    state: the whole Recent tree is refused, file or folder."""
    recent = _recent_tree(tmp_path, monkeypatch)
    (recent / "Documento.txt.lnk").write_text("x", encoding="utf-8")
    pins = recent / "CustomDestinations"
    pins.mkdir()
    (pins / "abc.customDestinations-ms").write_bytes(b"pin")
    jumps = recent / "AutomaticDestinations"
    jumps.mkdir()
    (jumps / "abc.automaticDestinations-ms").write_bytes(b"jump")

    guard = safety_guard()
    for target, is_dir in (
        (str(recent), True),
        (str(pins), True),
        (str(jumps), True),
        (str(pins / "abc.customDestinations-ms"), False),
        (str(jumps / "abc.automaticDestinations-ms"), False),
        (str(recent / "Documento.txt.lnk"), False),
    ):
        assert guard.is_safe_delete_target(target, is_dir=is_dir) is False

    gone, _freed, errors = _delete_measured(str(recent / "Documento.txt.lnk"))
    assert gone is False
    assert errors and errors[0].kind == "safety"
    assert pins.exists() and jumps.exists()


def test_winapp_rule_targeting_recent_is_skipped(tmp_path, monkeypatch):
    """A winapp2 rule that points at the Recent tree is ignored: it never
    shows up in the preview, the measurement or the deletion."""
    recent = _recent_tree(tmp_path, monkeypatch)
    (recent / "recent.lnk").write_text("x", encoding="utf-8")
    pins = recent / "CustomDestinations"
    pins.mkdir()
    (pins / "abc.customDestinations-ms").write_bytes(b"pin")

    rule = WinAppRule(root=str(recent), recurse=True, patterns=("*",),
                      remove_self=True)
    cat = CleanCategory("winapp", "Winapp", "", [])
    cat.rules = [rule]

    assert list(cat._iter_targets()) == []
    cat.scan()
    assert cat.size == 0 and cat.files == 0
    removed, errors, _freed = cat.clean()
    assert removed == 0 and errors == 0
    assert pins.exists() and (recent / "recent.lnk").exists()


def test_build_categories_has_no_history_category(monkeypatch):
    """The standard set no longer carries a category that sweeps the
    Recent tree (that cleanup is what wiped anchored shortcuts)."""
    from limpiapro.categories import build_categories

    cats = build_categories(load_winapp=False)
    assert "history" not in {c.key for c in cats}


def test_junction_into_unprotected_folder_is_refused(tmp_path):
    """Strict reparse policy: a link to an ordinary folder must not let a
    target through it be deleted.

    Regression: is_safe_delete_target only refused targets reached through a
    junction when the resolution landed in a protected area or an OS binary
    tree. A junction to D:\\Projects (a normal folder) was accepted, so a
    winapp2 rule or a location crossing the link deleted real files there.
    """
    target = tmp_path / "archive"
    target.mkdir()
    data = target / "photo.bin"
    data.write_bytes(b"real data")
    sub = target / "sub"
    sub.mkdir()
    (sub / "nested.txt").write_text("x", encoding="utf-8")
    link = tmp_path / "cache_link"
    if not _make_junction(str(link), str(target)):
        pytest.skip("junctions are unavailable")

    guard = safety_guard()
    through_file = os.path.join(str(link), "photo.bin")
    through_dir = os.path.join(str(link), "sub")

    assert guard.path_has_reparse_ancestor(through_file) is True
    assert guard.path_has_reparse_ancestor(str(link)) is False
    assert guard.is_safe_delete_target(through_file, is_dir=False) is False
    assert guard.is_safe_delete_target(through_dir, is_dir=True) is False

    gone, _freed, errors = _delete_measured(through_file)
    assert gone is False
    assert errors and errors[0].kind == "safety"
    assert data.exists()

    gone2, _freed2, errors2 = _delete_measured(through_dir)
    assert gone2 is False
    assert errors2 and errors2[0].kind == "safety"
    assert (sub / "nested.txt").exists()

    # The link itself is still removable as a link, never its target.
    gone3, _freed3, _errors3 = _delete_measured(str(link))
    assert gone3 is True
    assert data.exists()


def test_rule_root_behind_a_junction_is_skipped(tmp_path):
    """The analysis must not advertise targets the strict gate refuses."""
    target = tmp_path / "outside"
    target.mkdir()
    (target / "junk.tmp").write_bytes(b"x" * 16)
    link = tmp_path / "linkdir"
    if not _make_junction(str(link), str(target)):
        pytest.skip("junctions are unavailable")

    # A rule whose root goes THROUGH the junction (sub-path of the link).
    deep = os.path.join(str(link), "sub")
    os.makedirs(deep, exist_ok=True)
    (target / "sub" / "junk2.tmp").write_bytes(b"y" * 16)
    rule = WinAppRule(root=deep, recurse=True, patterns=("*.tmp",))
    cat = CleanCategory("j", "J", "", [])
    cat.rules = [rule]

    assert list(cat._iter_targets()) == []
    assert cat.list_files() == ([], 0)
    removed, errors, _freed = cat.clean()
    assert removed == 0 and errors == 0
    assert (target / "sub" / "junk2.tmp").exists()


def test_gate_fast_path_matches_the_reference_rules(tmp_path):
    """The per-directory verdict cache must answer exactly like the plain
    (uncached) rule: deny-list basename, loose Windows-dir child, or inside
    an OS binary tree unless the whitelisted sub-tree exemption applies."""
    from limpiapro import safety as safety_mod

    def reference_refused(guard, path):
        canon = safety_mod._canon(path)
        name = canon.rsplit("\\", 1)[-1]
        if name in safety_mod._CRITICAL_FILE_NAMES:
            return True
        parent = canon.rsplit("\\", 1)[0] if "\\" in canon else ""
        if parent and parent == guard._windows_dir:
            return True
        for tree in guard._critical_tree_roots():
            if canon.startswith(tree + "\\"):
                rel = canon[len(tree) + 1:]
                return not rel.startswith(safety_mod._TREE_FILE_EXEMPT_PREFIXES)
        return False

    guard = safety_guard()
    windows = guard._critical_tree_roots()  # ensures _windows_dir is set
    win_dir = guard._windows_dir
    assert win_dir
    tree = sorted(windows)[0]
    cases = [
        os.path.join(win_dir, "Temp", "x.tmp"),
        os.path.join(win_dir, "explorer.exe"),
        os.path.join(tree, "drivers", "etc", "hosts"),
        os.path.join(tree, "LogFiles", "W3SVC1", "x.log"),
        os.path.join(tree, "spool", "PRINTERS", "j.spl"),
        os.path.join(tree, "winevt", "Logs", "a.evtx"),
        os.path.join(tree, "config", "x"),
        os.path.join(str(tmp_path), "ntoskrnl.exe"),
        os.path.join(str(tmp_path), "harmless.tmp"),
    ]
    for path in cases:
        got = guard.is_safe_delete_target(path, is_dir=False)
        expected = not reference_refused(guard, path)
        assert got is expected, f"{path}: fast={got} reference={expected}"


def test_reset_memo_drops_the_parent_cache(monkeypatch):
    """A chain verified clean in one operation is not reused in the next."""
    from limpiapro import safety as safety_mod
    from limpiapro.safety import SafetyGuard

    guard = SafetyGuard()
    calls = []

    def fake_realpath(p):
        calls.append(p)
        return p

    monkeypatch.setattr(safety_mod.os.path, "realpath", fake_realpath)
    guard._chain_clean_for_parent("/dirs/a")
    guard._chain_clean_for_parent("/dirs/a")
    assert calls == ["/dirs/a"], "memo hit expected"
    guard.reset_memo()
    guard._chain_clean_for_parent("/dirs/a")
    assert calls == ["/dirs/a", "/dirs/a"], "reset_memo must drop it"
    # Root sets stay cached (only the path memos are dropped).
    assert guard._exact_roots is None or isinstance(guard._exact_roots, frozenset)

