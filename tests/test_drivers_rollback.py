"""Driver rollback: device lookup by hardware ID and DiRollbackDriver."""

from __future__ import annotations

import ctypes

import pytest

from limpiapro.drivers import rollback


class _FakeSetupApi:
    def __init__(self, hw_id="PCI\\VEN_1&DEV_2", found=True):
        self.hw_id = hw_id
        self.found = found
        self.destroyed = []
        self.handle = 1234

    def SetupDiGetClassDevsW(self, *_args):
        return self.handle

    def SetupDiEnumDeviceInfo(self, handle, index, data_ptr):
        if self.found and index == 0:
            data_ptr._obj.DevInst = 7
            return 1
        return 0

    def SetupDiGetDeviceRegistryPropertyW(self, handle, devinfo, prop,
                                          regtype, buf, size, needed):
        raw = (self.hw_id + "\x00\x00").encode("utf-16-le")
        ctypes.memmove(buf, raw, len(raw))
        needed._obj.value = len(raw)
        return 1

    def SetupDiDestroyDeviceInfoList(self, handle):
        self.destroyed.append(handle)
        return 1


class _FakeNewDev:
    def __init__(self, ok=True):
        self.ok = ok
        self.argtypes = None
        self.restype = None

    def DiRollbackDriver(self, *_args):
        return 1 if self.ok else 0


def test_hardware_ids_are_lowercased():
    setupapi = _FakeSetupApi(hw_id="PCI\\VEN_1&DEV_2\x00PCI\\VEN_9")
    got = rollback._hardware_ids(setupapi, None,
                                 rollback._SP_DEVINFO_DATA())
    assert got == ["pci\\ven_1&dev_2", "pci\\ven_9"]


def test_find_device_matches_a_present_device(monkeypatch):
    setupapi = _FakeSetupApi()
    monkeypatch.setattr(rollback, "_load_apis",
                        lambda: (setupapi, _FakeNewDev()))
    handle, data = rollback.find_device("pci\\ven_1&dev_2")
    assert handle == setupapi.handle
    assert data is not None and data.DevInst == 7
    assert setupapi.destroyed == []


def test_find_device_returns_none_and_releases_the_set(monkeypatch):
    setupapi = _FakeSetupApi(found=False)
    monkeypatch.setattr(rollback, "_load_apis",
                        lambda: (setupapi, _FakeNewDev()))
    assert rollback.find_device("pci\\ven_404") == (None, None)
    assert setupapi.destroyed == [setupapi.handle]


def test_find_device_requires_a_hardware_id(monkeypatch):
    monkeypatch.setattr(rollback, "_load_apis",
                        lambda: pytest.fail("must not touch the API"))
    assert rollback.find_device("") == (None, None)


def test_rollback_driver_success(monkeypatch):
    setupapi = _FakeSetupApi()
    monkeypatch.setattr(rollback, "is_admin", lambda: True)
    monkeypatch.setattr(rollback, "_load_apis",
                        lambda: (setupapi, _FakeNewDev(ok=True)))

    outcome = rollback.rollback_driver("pci\\ven_1&dev_2", "Dev")

    assert outcome.ok is True
    assert outcome.error == ""
    assert setupapi.destroyed == [setupapi.handle]


def test_rollback_driver_failure_reports_the_win32_error(monkeypatch):
    setupapi = _FakeSetupApi()
    monkeypatch.setattr(rollback, "is_admin", lambda: True)
    monkeypatch.setattr(rollback, "_load_apis",
                        lambda: (setupapi, _FakeNewDev(ok=False)))
    monkeypatch.setattr(rollback.ctypes, "get_last_error", lambda: 5,
                        raising=False)

    outcome = rollback.rollback_driver("pci\\ven_1&dev_2", "Dev")

    assert outcome.ok is False
    assert outcome.error == "win32:5"


def test_rollback_driver_not_found(monkeypatch):
    setupapi = _FakeSetupApi(found=False)
    monkeypatch.setattr(rollback, "is_admin", lambda: True)
    monkeypatch.setattr(rollback, "_load_apis",
                        lambda: (setupapi, _FakeNewDev()))

    outcome = rollback.rollback_driver("pci\\ven_404", "Dev")

    assert outcome.ok is False
    assert outcome.error == "not_found"
