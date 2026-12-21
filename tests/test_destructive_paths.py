"""Hostile filesystem cases for destructive cleanup operations."""

import os
import stat
import subprocess

import pytest

from limpiapro.categories import CleanCategory


def _make_junction(link, target) -> bool:
    """Create an NTFS junction (works without administrator rights)."""
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True
    )
    return result.returncode == 0


def test_junction_location_is_removed_as_link_only(tmp_path):
    """A cleanup location that IS a reparse point must never be traversed:
    the link is removed, its target's contents survive.

    Regression: _iter_targets listed `link/<child>` through the junction,
    so cleaning a category whose location was a junction deleted the real
    files inside the target (data loss). The broken CI masked this.
    """
    if os.name != "nt":
        pytest.skip("junctions are Windows-only")
    target = tmp_path / "target"
    target.mkdir()
    important = target / "important.txt"
    important.write_text("do not delete", encoding="utf-8")
    link = tmp_path / "link"
    if not _make_junction(link, target):
        pytest.skip("could not create a junction")

    category = CleanCategory("links", "Links", "", [str(link)])
    targets = [path for _rule, path in category._iter_targets()]
    assert targets == [str(link)], "the junction must not expose its target's contents as targets"

    removed, errors, _freed = category.clean()

    assert removed == 1
    assert errors == 0
    assert important.exists(), "the junction target was deleted"
    assert not link.exists(), "the junction link itself must be removed"


def test_symlink_is_removed_without_following_target(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    important = target / "important.txt"
    important.write_text("do not delete", encoding="utf-8")
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are unavailable")

    category = CleanCategory("links", "Links", "", [str(link)])
    removed, errors, _freed = category.clean()

    assert removed == 1
    assert errors == 0
    assert important.exists()


def test_readonly_file_is_removed(tmp_path):
    path = tmp_path / "readonly.txt"
    path.write_text("data", encoding="utf-8")
    os.chmod(path, stat.S_IREAD)

    category = CleanCategory("readonly", "Readonly", "", [str(path)])
    removed, errors, _freed = category.clean()

    assert removed == 1
    assert errors == 0
    assert not path.exists()


def test_file_disappearing_after_preview_is_skipped(tmp_path):
    path = tmp_path / "vanishing.txt"
    path.write_text("data", encoding="utf-8")
    category = CleanCategory("vanishing", "Vanishing", "", [str(path)])
    category.list_files()
    path.unlink()

    removed, errors, _freed = category.clean()

    assert removed == 1
    assert errors == 0


def test_overlapping_categories_do_not_report_double_delete(tmp_path):
    path = tmp_path / "file.txt"
    path.write_text("data", encoding="utf-8")
    first = CleanCategory("first", "First", "", [str(path)])
    second = CleanCategory("second", "Second", "", [str(path)])

    first.clean()
    removed, errors, _freed = second.clean()

    assert removed == 0
    assert errors == 0
    assert not path.exists()


def _refuse_removal(monkeypatch, victim) -> None:
    """Make os.remove fail for `victim` only (simulates a locked file)."""
    from limpiapro import utils as utils_mod

    real_remove = os.remove
    target = os.path.normcase(str(victim))

    def _remove(path, *args, **kwargs):
        if os.path.normcase(str(path)) == target:
            raise PermissionError(13, "locked by another process")
        return real_remove(path, *args, **kwargs)

    monkeypatch.setattr(utils_mod.os, "remove", _remove)


def test_undeletable_file_reports_zero_freed_bytes(tmp_path, monkeypatch):
    """A target that survives deletion freed nothing.

    Regression: the size was credited to `freed` before os.remove ran, so
    locked files were reported as freed space (and subtracted from the
    category size and the scan cache).
    """
    from limpiapro import utils as utils_mod

    path = tmp_path / "locked.tmp"
    path.write_text("1234567890", encoding="utf-8")
    _refuse_removal(monkeypatch, path)

    ok, freed, errors = utils_mod._delete_measured(str(path))

    assert ok is False
    assert freed == 0
    assert errors
    assert path.exists()


def test_partial_folder_delete_reports_only_the_removed_files(tmp_path, monkeypatch):
    """A folder whose locked file survives still reports the freed bytes."""
    from limpiapro import utils as utils_mod

    folder = tmp_path / "tree"
    folder.mkdir()
    locked = folder / "locked.tmp"
    locked.write_text("1234567890", encoding="utf-8")
    gone = folder / "gone.tmp"
    gone.write_text("12345", encoding="utf-8")
    _refuse_removal(monkeypatch, locked)

    ok, freed, errors = utils_mod._delete_measured(str(folder))

    assert ok is False
    assert freed == len("12345")
    assert not gone.exists()
    assert locked.exists()
    assert errors


def test_failed_folder_delete_records_the_root_error_once(tmp_path, monkeypatch):
    """The root folder is rmdir'd once per attempt pair, not twice.

    Regression: the root was removed with _safe_rmdir when its scandir
    iterator drained AND again after the walk, duplicating its DeleteError
    records in the audit log and in the category's delete_errors.
    """
    from limpiapro import utils as utils_mod

    folder = tmp_path / "tree2"
    folder.mkdir()
    locked = folder / "locked.tmp"
    locked.write_text("x", encoding="utf-8")
    _refuse_removal(monkeypatch, locked)

    ok, _freed, errors = utils_mod._delete_measured(str(folder))

    assert ok is False
    root = os.path.normcase(str(folder))
    root_errors = [e for e in errors if os.path.normcase(e.path) == root]
    # _safe_rmdir records the first rmdir attempt and the post-chmod retry.
    assert len(root_errors) == 2


def test_directory_symlink_inside_the_tree_is_removed_as_link(tmp_path):
    """A dir symlink inside a folder target must not abort the delete.

    Regression: it fell into _remove_file (os.remove fails on a directory
    symlink), so the link stayed behind and the folder could not be removed.
    """
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "a.tmp").write_text("x", encoding="utf-8")
    link = tree / "dirlink"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are unavailable")

    category = CleanCategory("tree", "Tree", "", [str(tree)])
    removed, errors, _freed = category.clean()

    assert removed == 1
    assert errors == 0
    assert not tree.exists()
    assert keep.exists(), "the symlink target must survive"


def test_junction_inside_the_tree_is_removed_as_link(tmp_path):
    """A junction inside a folder target is unlinked, its target untouched
    (same branch the directory-symlink fix unified, works without symlink
    privileges)."""
    if os.name != "nt":
        pytest.skip("junctions are Windows-only")
    outside = tmp_path / "outside"
    outside.mkdir()
    keep = outside / "keep.txt"
    keep.write_text("keep", encoding="utf-8")
    holder = tmp_path / "holder"
    tree = holder / "tree_j"
    tree.mkdir(parents=True)
    (tree / "a.tmp").write_text("x", encoding="utf-8")
    link = tree / "jlink"
    if not _make_junction(link, outside):
        pytest.skip("could not create a junction")

    # The location is `holder`: its top-level target is the whole folder
    # `tree_j`, so the junction is found by the in-tree walk of
    # _delete_measured (the branch the symlink fix unified).
    category = CleanCategory("tree", "Tree", "", [str(holder)])
    removed, errors, _freed = category.clean()

    assert removed == 1
    assert errors == 0
    assert not tree.exists()
    assert keep.exists(), "the junction target must survive"


def test_parallel_map_keeps_order_and_failure_semantics():
    from limpiapro.utils import _parallel_map

    out = _parallel_map(lambda x: x * 2, [3, 1, 2])
    assert out == [6, 2, 4]
    # workers=1 is the synchronous path and keeps the same contract.
    assert _parallel_map(lambda x: x * 2, [3, 1, 2], workers=1) == [6, 2, 4]

    def boom(x):
        if x == 2:
            raise RuntimeError("boom")
        return x

    assert _parallel_map(boom, [1, 2, 3]) == [1, None, 3]


def test_delete_measured_reports_a_scandir_failure(tmp_path, monkeypatch):
    """A folder that cannot be listed is reported, not crashed on."""
    from limpiapro import utils as utils_mod

    folder = tmp_path / "tree_scandir"
    folder.mkdir()
    real_scandir = os.scandir

    def boom(path):
        if os.path.normcase(str(path)) == os.path.normcase(str(folder)):
            raise PermissionError(13, "access denied")
        return real_scandir(path)

    monkeypatch.setattr(utils_mod.os, "scandir", boom)

    ok, freed, errors = utils_mod._delete_measured(str(folder))

    assert ok is False
    assert freed == 0
    assert errors and errors[0].operation == "scandir"
    assert errors[0].kind == "access_denied"
