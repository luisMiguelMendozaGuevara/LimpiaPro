"""WUAPI backend (drivers): scan flow, install lifecycle and helpers.

All COM is faked: these tests never touch Windows Update.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from limpiapro.drivers import wuapi


def _raw_update(uid="UID-1", cls="Net", title="Intel - Network - 1.2.3",
                **extra):
    base = {
        "Title": title,
        "DriverClass": cls,
        "DriverModel": "Intel Ethernet",
        "DriverProvider": "Intel",
        "DriverVerVersion": "1.2.3",
        "DriverVerDate": datetime(2026, 1, 2, 3, 4),
        "MaxDownloadSize": 1000,
        "RebootRequired": False,
        "IsDownloaded": False,
        "DriverHardwareID": "pci\\ven_8086&dev_1234",
        "Identity": SimpleNamespace(UpdateID=uid),
    }
    base.update(extra)
    return SimpleNamespace(**base)


class _Collection:
    def __init__(self, items):
        self._items = list(items)

    @property
    def Count(self):
        return len(self._items)

    def Item(self, index):
        return self._items[index]


class _Searcher:
    def __init__(self, items, error=None):
        self.items = items
        self.error = error
        self.queries = []

    def Search(self, query):
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(Updates=_Collection(self.items))


class _Session:
    def __init__(self, searcher):
        self._searcher = searcher

    def CreateUpdateSearcher(self):
        return self._searcher


def _fake_module():
    return SimpleNamespace(IUpdateSession=object(),
                           IWindowsDriverUpdate=object(),
                           IWindowsDriverUpdate2=object(),
                           IUpdateCollection=object())


def _patch_com(monkeypatch, session):
    import comtypes
    import comtypes.client

    calls = {"init": 0, "uninit": 0}

    monkeypatch.setattr(comtypes, "CoInitialize",
                        lambda: calls.__setitem__("init", calls["init"] + 1))
    monkeypatch.setattr(comtypes, "CoUninitialize",
                        lambda: calls.__setitem__("uninit",
                                                  calls["uninit"] + 1))
    monkeypatch.setattr(comtypes.client, "CreateObject",
                        lambda progid, interface=None: session)
    monkeypatch.setattr(wuapi, "_wuapi_module", _fake_module)
    return calls


def test_scan_returns_only_installable_drivers(monkeypatch):
    items = [_raw_update("UID-1"), _raw_update("UID-2", cls="Firmware")]
    searcher = _Searcher(items)
    calls = _patch_com(monkeypatch, _Session(searcher))

    updates = wuapi.WuapiBackend().scan()

    assert [u.update_id for u in updates] == ["UID-1"]
    assert updates[0].device == "Intel Ethernet"
    assert updates[0].is_critical is True
    assert searcher.queries == [wuapi._DRIVER_QUERY]
    assert calls == {"init": 1, "uninit": 1}


def test_scan_wraps_and_translates_wua_errors(monkeypatch):
    searcher = _Searcher([], error=RuntimeError("error 0x80070422"))
    _patch_com(monkeypatch, _Session(searcher))

    with pytest.raises(wuapi.WuaapiError) as excinfo:
        wuapi.WuapiBackend().scan()

    assert "wuauserv" in str(excinfo.value)


def test_scan_maps_offline_errors(monkeypatch):
    searcher = _Searcher([], error=RuntimeError("0x8024402c"))
    _patch_com(monkeypatch, _Session(searcher))

    with pytest.raises(wuapi.WuaapiError) as excinfo:
        wuapi.WuapiBackend().scan()
    assert "Windows Update" in str(excinfo.value)


def test_friendly_error_falls_back_to_the_message():
    assert wuapi._friendly_error(RuntimeError("boom")) == "boom"


def test_wuapi_module_loads_and_caches(monkeypatch):
    import comtypes.client

    loaded = []

    class _Mod:
        IUpdateSession = object()

    def fake_get_module(path):
        loaded.append(path)
        return _Mod()

    monkeypatch.setattr(wuapi, "_module", None)
    monkeypatch.setattr(comtypes.client, "GetModule", fake_get_module)
    monkeypatch.setenv("SystemRoot", r"X:\Win")

    first = wuapi._wuapi_module()
    second = wuapi._wuapi_module()

    assert first is second
    assert loaded == [r"X:\Win\System32\wuapi.dll"]
    monkeypatch.setattr(wuapi, "_module", None)


def test_to_update_uses_the_typed_driver_interface(monkeypatch):
    driver2 = SimpleNamespace(RebootRequired=True)

    class _Raw:
        Title = "Intel - Display - 1.2.3"
        DriverClass = "Display"
        DriverModel = "Intel UHD"
        DriverProvider = "Intel"
        DriverVerVersion = "1.2.3"
        DriverVerDate = datetime(2026, 5, 1)
        MaxDownloadSize = 10
        RebootRequired = False
        IsDownloaded = True
        DriverHardwareID = "pci\\ven_1"
        Identity = SimpleNamespace(UpdateID="uid-x")

        def QueryInterface(self, iface):
            if iface == module.IWindowsDriverUpdate2:
                return driver2
            return self

    module = SimpleNamespace(IWindowsDriverUpdate=object(),
                             IWindowsDriverUpdate2=object())
    update = wuapi.to_update(_Raw(), module)

    assert update.requires_reboot is True
    assert update.update_id == "uid-x"
    assert update.is_critical is True


def test_to_update_tolerates_query_interface_failures():
    class _Failing:
        DriverClass = "Net"
        Title = "x"
        Identity = SimpleNamespace(UpdateID="UID-9")

        def QueryInterface(self, _iface):
            raise RuntimeError("no interface")

    module = SimpleNamespace(IWindowsDriverUpdate=object(),
                             IWindowsDriverUpdate2=object())
    update = wuapi.to_update(_Failing(), module)
    assert update is not None and update.update_id == "UID-9"


def test_ole_date_and_decimal_edge_cases():
    assert wuapi._ole_date_text(date(2026, 1, 2)) == "2026-01-02"
    assert wuapi._ole_date_text("2026-03-04T05:06:07") == "2026-03-04"
    assert wuapi._ole_date_text(None) == ""
    assert wuapi._dec_int(SimpleNamespace(Lo64=2, Hi32=1, scale=0,
                                          sign=0)) == (1 << 64) | 2
    assert wuapi._dec_int(SimpleNamespace(Lo64=100, Hi32=0, scale=2,
                                          sign=0)) == 1
    assert wuapi._dec_int(SimpleNamespace(Lo64=5, Hi32=0, scale=0,
                                          sign=1)) == -5
    assert wuapi._dec_int("not-a-number") == 0


def test_install_backend_searches_and_closes(monkeypatch):
    items = [_raw_update("UID-ABC")]
    searcher = _Searcher(items)
    session = _Session(searcher)
    calls = _patch_com(monkeypatch, session)

    backend = wuapi.WuapiInstallBackend()
    assert list(backend._items) == ["uid-abc"]
    backend.close()
    assert calls["uninit"] == 1


def test_install_backend_uninitializes_com_on_failure(monkeypatch):
    import comtypes
    import comtypes.client

    calls = {"uninit": 0}
    monkeypatch.setattr(comtypes, "CoInitialize", lambda: None)
    monkeypatch.setattr(comtypes, "CoUninitialize",
                        lambda: calls.__setitem__("uninit",
                                                  calls["uninit"] + 1))
    monkeypatch.setattr(wuapi, "_wuapi_module", _fake_module)

    def boom(_progid, interface=None):
        raise RuntimeError("no session")

    monkeypatch.setattr(comtypes.client, "CreateObject", boom)
    with pytest.raises(RuntimeError):
        wuapi.WuapiInstallBackend()
    assert calls["uninit"] == 1


def _driver_update(uid="uid-1", device="Dev"):
    from limpiapro.drivers.models import DriverUpdate

    return DriverUpdate(update_id=uid, title="t", device=device,
                        provider="p", version="1", date="", size_bytes=0,
                        category="Net", is_critical=False,
                        requires_reboot=False)


def test_install_updates_reports_backend_exceptions():
    updates = [_driver_update()]

    class _Backend:
        def install(self, update):
            raise RuntimeError("boom")

        def close(self):
            raise AssertionError("caller-provided backend is not closed")

    outcomes = wuapi.install_updates(updates, backend=_Backend())
    assert outcomes[0].ok is False
    assert "boom" in outcomes[0].error


def test_install_updates_closes_an_owned_backend(monkeypatch):
    closed = []

    class _Backend:
        def install(self, update):
            return True, "", False

        def close(self):
            closed.append(True)

    monkeypatch.setattr(wuapi, "WuapiInstallBackend", _Backend)
    outcomes = wuapi.install_updates([_driver_update()])

    assert outcomes[0].ok is True
    assert closed == [True]
