"""Tests for the duplicate file finder."""

import os
from concurrent.futures import ThreadPoolExecutor

from limpiapro.duplicates import DuplicateScanner


def test_finds_group_of_duplicates(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"identical content" * 10)
    (tmp_path / "b.bin").write_bytes(b"identical content" * 10)
    (tmp_path / "c.bin").write_bytes(b"something else" * 10)

    scanner = DuplicateScanner(str(tmp_path), min_size_mb=0, workers=2)
    groups = scanner.scan()

    assert len(groups) == 1
    assert len(groups[0]) == 2
    names = sorted(os.path.basename(p) for p in groups[0])
    assert names == ["a.bin", "b.bin"]


def test_different_files_are_not_grouped(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"aaaa")
    (tmp_path / "b.bin").write_bytes(b"bbbb")

    scanner = DuplicateScanner(str(tmp_path), min_size_mb=0, workers=2)
    assert scanner.scan() == []


def test_min_size_filters(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"x" * 100)
    (tmp_path / "b.bin").write_bytes(b"x" * 100)

    scanner = DuplicateScanner(str(tmp_path), min_size_mb=1, workers=2)
    assert scanner.scan() == []


def test_cancel_stops_the_scan(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"x" * 100)
    scanner = DuplicateScanner(str(tmp_path), min_size_mb=0, workers=2)
    scanner.cancel = True
    assert scanner.scan() == []


def test_cancel_between_hash_phases_returns_no_groups(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"same" * 100)
    (tmp_path / "b.bin").write_bytes(b"same" * 100)
    scanner = DuplicateScanner(str(tmp_path), min_size_mb=0, workers=2)
    original = DuplicateScanner._hash_paths
    calls = []

    def wrapper(self, paths, hasher, pool):
        calls.append(1)
        if len(calls) == 2:
            self.cancel = True
        return original(self, paths, hasher, pool)

    DuplicateScanner._hash_paths = wrapper
    try:
        assert scanner.scan() == []
    finally:
        DuplicateScanner._hash_paths = original
    assert len(calls) >= 2


def test_unreadable_candidate_is_counted_as_skipped(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"same" * 100)
    (tmp_path / "b.bin").write_bytes(b"same" * 100)
    scanner = DuplicateScanner(str(tmp_path), min_size_mb=0, workers=2)
    missing = str(tmp_path / "vanished.bin")

    with ThreadPoolExecutor(max_workers=1) as pool:
        result = scanner._hash_paths([missing], scanner._prehash, pool)

    assert result == {}
    assert scanner.skipped == 1


def test_delete_duplicates_skips_changed_files(tmp_path):
    from limpiapro.duplicates import delete_duplicates

    path = tmp_path / "copy.bin"
    path.write_bytes(b"data")
    snapshot = {str(path): (999, 12345)}  # stale: size/mtime differ

    removed, errors, changed = delete_duplicates([str(path)], snapshot)

    assert (removed, errors, changed) == (0, 0, 1)
    assert path.exists()


def test_delete_duplicates_reports_success_and_failures(tmp_path, monkeypatch):
    from limpiapro import utils as utils_mod
    from limpiapro.duplicates import delete_duplicates

    good = tmp_path / "good.bin"
    good.write_bytes(b"12345")
    locked = tmp_path / "locked.bin"
    locked.write_bytes(b"abc")

    real_remove = os.remove

    def refuse(target):
        if os.path.normcase(str(target)) == os.path.normcase(str(locked)):
            raise PermissionError(13, "locked")
        return real_remove(target)

    monkeypatch.setattr(utils_mod.os, "remove", refuse)

    snapshot = {
        str(good): (os.stat(good).st_size, os.stat(good).st_mtime_ns),
        str(locked): (os.stat(locked).st_size, os.stat(locked).st_mtime_ns),
    }
    removed, errors, changed = delete_duplicates(
        [str(good), str(locked), str(tmp_path / "gone.bin")], snapshot)

    assert removed == 1
    assert errors == 1
    assert changed == 0
    assert not good.exists()
    assert locked.exists()
