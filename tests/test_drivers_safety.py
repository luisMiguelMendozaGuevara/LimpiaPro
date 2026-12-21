"""Driver preflight checks: power, disk, pending reboot, network, blockers."""

from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace

from limpiapro.drivers import safety as ds


def _fake_windll(kernel32):
    return SimpleNamespace(kernel32=kernel32)


class _PowerStatus:
    def __init__(self, code, rc=1):
        self.code = code
        self.rc = rc

    def GetSystemPowerStatus(self, ptr):
        ptr._obj.ACLineStatus = self.code
        return self.rc


def test_on_ac_power_reads_the_ac_line_status(monkeypatch):
    monkeypatch.setattr(ds.ctypes, "windll", _fake_windll(_PowerStatus(1)),
                        raising=False)
    assert ds.on_ac_power() is True

    monkeypatch.setattr(ds.ctypes, "windll", _fake_windll(_PowerStatus(0)),
                        raising=False)
    assert ds.on_ac_power() is False

    # 255 means "unknown": do not block the install.
    monkeypatch.setattr(ds.ctypes, "windll", _fake_windll(_PowerStatus(255)),
                        raising=False)
    assert ds.on_ac_power() is True


def test_on_ac_power_assumes_ac_when_the_api_fails(monkeypatch):
    monkeypatch.setattr(ds.ctypes, "windll",
                        _fake_windll(_PowerStatus(0, rc=0)), raising=False)
    assert ds.on_ac_power() is True

    class _Broken:
        def GetSystemPowerStatus(self, ptr):
            raise OSError("no power api")

    monkeypatch.setattr(ds.ctypes, "windll", _fake_windll(_Broken()),
                        raising=False)
    assert ds.on_ac_power() is True


def test_free_bytes_reports_disk_space_and_ignores_errors(monkeypatch):
    monkeypatch.setattr(ds.shutil, "disk_usage",
                        lambda path: SimpleNamespace(free=1234))
    assert ds.free_bytes("C:\\") == 1234

    def boom(_path):
        raise OSError("no such drive")

    monkeypatch.setattr(ds.shutil, "disk_usage", boom)
    assert ds.free_bytes("Z:\\") == 1 << 62


class _RegKey:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class _FakeWinReg(ModuleType):
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, existing, values):
        super().__init__("winreg")
        self.existing = set(existing)
        self.values = values  # (path, value_name) -> data

    def OpenKey(self, _hive, path):
        if path not in self.existing:
            raise OSError("missing key")
        return _RegKey(path)

    def QueryValueEx(self, key, name):
        try:
            return self.values[(key.path, name)]
        except KeyError as exc:
            raise OSError("missing value") from exc


def test_pending_reboot_detects_a_pending_rename(monkeypatch):
    path = (r"SYSTEM\CurrentControlSet\Control\Session Manager")
    fake = _FakeWinReg([path], {(path, "PendingFileRenameOperations"):
                                (["\\??\\C:\\x.tmp"], 1)})
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert ds.pending_reboot() is True


def test_pending_reboot_false_when_nothing_pending(monkeypatch):
    fake = _FakeWinReg([], {})
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert ds.pending_reboot() is False

    # An existing key with empty data is not a pending reboot either.
    path = (r"SYSTEM\CurrentControlSet\Control\Session Manager")
    fake2 = _FakeWinReg([path], {(path, "PendingFileRenameOperations"):
                                 ([], 1)})
    monkeypatch.setitem(sys.modules, "winreg", fake2)
    assert ds.pending_reboot() is False


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def test_is_online(monkeypatch):
    monkeypatch.setattr(ds.socket, "create_connection",
                        lambda *a, **k: _Conn())
    assert ds.is_online() is True

    def boom(*_a, **_k):
        raise OSError("offline")

    monkeypatch.setattr(ds.socket, "create_connection", boom)
    assert ds.is_online() is False


def test_check_blockers_reports_every_reason_in_order(monkeypatch):
    monkeypatch.setattr(ds, "is_admin", lambda: False)
    monkeypatch.setattr(ds, "on_ac_power", lambda: False)
    monkeypatch.setattr(ds, "free_bytes", lambda: 10)
    monkeypatch.setattr(ds, "pending_reboot", lambda: True)
    monkeypatch.setattr(ds, "is_online", lambda: False)

    assert ds.check_blockers() == ("admin", "battery", "disk", "reboot",
                                   "offline")


def test_check_blockers_empty_when_all_good(monkeypatch):
    monkeypatch.setattr(ds, "is_admin", lambda: True)
    monkeypatch.setattr(ds, "on_ac_power", lambda: True)
    monkeypatch.setattr(ds, "free_bytes", lambda: 1 << 40)
    monkeypatch.setattr(ds, "pending_reboot", lambda: False)
    monkeypatch.setattr(ds, "is_online", lambda: True)

    assert ds.check_blockers() == ()


def test_create_restore_point_requires_srclient(monkeypatch):
    def boom(_name):
        raise OSError("srclient missing")

    monkeypatch.setattr(ds.ctypes, "WinDLL", boom, raising=False)
    ok, err = ds.create_restore_point()
    assert ok is False and "srclient" in err


def test_create_restore_point_begins_and_ends_the_change(monkeypatch):
    events = []

    class _Fn:
        def __init__(self):
            self.argtypes = None
            self.restype = None

        def __call__(self, info_ptr, status_ptr):
            events.append(info_ptr._obj.dwEventType)
            status_ptr._obj.llSequenceNumber = 42
            return 1

    class _Dll:
        SRSetRestorePointW = _Fn()

    monkeypatch.setattr(ds.ctypes, "WinDLL", lambda _name: _Dll(),
                        raising=False)
    ok, err = ds.create_restore_point("test point")
    assert ok is True and err == ""
    assert events == [100, 101]


def test_create_restore_point_reports_a_refused_begin(monkeypatch):
    class _Fn:
        def __init__(self):
            self.argtypes = None
            self.restype = None

        def __call__(self, _info, status_ptr):
            status_ptr._obj.nStatus = 1058  # protection disabled
            return 0

    class _Dll:
        SRSetRestorePointW = _Fn()

    monkeypatch.setattr(ds.ctypes, "WinDLL", lambda _name: _Dll(),
                        raising=False)
    ok, err = ds.create_restore_point()
    assert ok is False and "1058" in err
