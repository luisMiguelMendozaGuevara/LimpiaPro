"""Recycle-bin helpers: shell API results and the fallback walk."""

from __future__ import annotations

from types import SimpleNamespace

from limpiapro import recycle


def test_recycle_bin_size_uses_the_shell_api(monkeypatch):
    monkeypatch.setattr(recycle, "_query_recycle_bin", lambda: 4096)
    assert recycle.recycle_bin_size() == 4096


def test_recycle_bin_size_falls_back_to_walking_every_drive(monkeypatch):
    """When the shell API fails, every drive's $Recycle.Bin is measured."""
    monkeypatch.setattr(recycle, "_query_recycle_bin", lambda: None)
    monkeypatch.setattr(recycle, "_logical_drives",
                        lambda: ["C:\\", "D:\\", "E:\\"])
    monkeypatch.setattr(recycle.os.path, "isdir",
                        lambda p: p != "E:\\$Recycle.Bin")
    monkeypatch.setattr(recycle, "_folder_size",
                        lambda p: 100 if p.startswith("C:") else 250)

    assert recycle.recycle_bin_size() == 350


def test_query_recycle_bin_sums_all_drives(monkeypatch):
    class _Shell32:
        def SHQueryRecycleBinW(self, drive, info_ptr):
            info_ptr._obj.i64Size = 10 if drive == "C:\\" else 20
            return 0

    class _Kernel32:
        def GetLogicalDriveStringsW(self, size, buf):
            raw = "C:\\\x00D:\\\x00\x00"
            buf[:len(raw)] = raw
            return len(raw)

    monkeypatch.setattr(recycle.ctypes, "windll",
                        SimpleNamespace(shell32=_Shell32(),
                                        kernel32=_Kernel32()),
                        raising=False)
    assert recycle._query_recycle_bin() == 30


def test_query_recycle_bin_returns_none_on_failure(monkeypatch):
    def boom(_buf_size, _buf):
        raise OSError("no kernel32")

    monkeypatch.setattr(recycle.ctypes, "windll",
                        SimpleNamespace(shell32=None,
                                        kernel32=SimpleNamespace(
                                            GetLogicalDriveStringsW=boom)),
                        raising=False)
    assert recycle._query_recycle_bin() is None


def test_empty_recycle_bin_success_and_failure(monkeypatch):
    calls = []

    def fake_empty(_hwnd, _path, flags):
        calls.append(flags)
        return next(results)

    results = iter([0, 0x80070005])
    monkeypatch.setattr(recycle.ctypes, "windll",
                        SimpleNamespace(shell32=SimpleNamespace(
                            SHEmptyRecycleBinW=fake_empty)),
                        raising=False)

    ok, msg = recycle.empty_recycle_bin()
    assert ok is True and "emptied" in msg
    # Confirmation and sound flags: the app already asked, no beep.
    assert calls[0] == 0x00000001 | 0x00000004

    ok2, msg2 = recycle.empty_recycle_bin()
    assert ok2 is False and "code" in msg2


def test_empty_recycle_bin_reports_an_api_exception(monkeypatch):
    def boom(_hwnd, _path, _flags):
        raise OSError("shell unavailable")

    monkeypatch.setattr(recycle.ctypes, "windll",
                        SimpleNamespace(shell32=SimpleNamespace(
                            SHEmptyRecycleBinW=boom)),
                        raising=False)
    ok, msg = recycle.empty_recycle_bin()
    assert ok is False and "shell unavailable" in msg
