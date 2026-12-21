"""Tests del subsistema de drivers (F1: conversion, filtro y orden).

No tocan COM ni Windows Update: la conversion recibe objetos duck-typed y el
servicio usa un backend falso.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from limpiapro.drivers.models import DriverUpdate
from limpiapro.drivers.service import DriverService
from limpiapro.drivers.wuapi import is_critical, is_firmware, to_update


@pytest.fixture(autouse=True)
def _isolated_driver_history(tmp_path, monkeypatch):
    """Each driver test gets its own empty install history file."""
    import limpiapro.drivers.history as history

    monkeypatch.setattr(history, "history_path",
                        lambda: str(tmp_path / "driver_installs.json"))
    yield


def _raw(**overrides):
    base = {
        "Title": "Intel - Display - 1.2.3",
        "DriverClass": "Display",
        "DriverManufacturer": "Intel",
        "DriverModel": "Intel UHD",
        "DriverVerVersion": "1.2.3",
        "DriverVerDate": datetime(2026, 5, 1, 12, 0),
        "MaxDownloadSize": 1234,
        "RebootRequired": False,
        "IsDownloaded": False,
        "Identity": SimpleNamespace(UpdateID="abc"),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_firmware_is_excluded():
    assert is_firmware("Firmware")
    assert is_firmware("SystemFirmware")
    assert is_firmware("", "Dell BIOS update")
    assert not is_firmware("Display", "Intel - Display")
    assert to_update(_raw(DriverClass="Firmware", Title="BIOS")) is None


def test_conversion_maps_fields():
    update = to_update(_raw())
    assert update is not None
    assert update.update_id == "abc"
    assert update.device == "Intel UHD"
    assert update.provider == "Intel"
    assert update.version == "1.2.3"
    assert update.date == "2026-05-01"
    assert update.size_bytes == 1234
    assert update.is_critical is True
    assert update.requires_reboot is False


def test_missing_optional_attributes_are_safe():
    raw = SimpleNamespace(Title="Generic", DriverClass="Printer")
    update = to_update(raw)
    assert update is not None
    assert update.device == "Generic"  # falls back to the title
    assert update.version == "" and update.size_bytes == 0


def test_ole_date_and_decimal_decoding():
    from limpiapro.drivers.wuapi import _dec_int, _ole_date_text

    assert _ole_date_text(42337.0) == "2015-11-29"
    assert _ole_date_text(datetime(2026, 5, 1, 12, 0)) == "2026-05-01"

    class _Dec:
        Hi32 = 0
        Lo64 = 30099
        scale = 0
        sign = 0

    assert _dec_int(_Dec()) == 30099
    assert _dec_int(1234) == 1234
    assert _dec_int(None) == 0


def test_version_parsed_from_title():
    from limpiapro.drivers.wuapi import _version_from_title

    assert _version_from_title(
        "INTEL - System - 1/1/1970 - 10.1.1.44") == "10.1.1.44"
    assert _version_from_title("INTEL driver update for Mobile") == ""


def test_critical_classes():
    assert is_critical("Net")
    assert is_critical("System")
    assert not is_critical("Printer")


def test_service_sorts_critical_first():
    class _Backend:
        def scan(self):
            return [
                DriverUpdate(update_id="2", title="t", device="Zeta",
                             provider="p", version="1", date="", size_bytes=0,
                             category="Printer", is_critical=False,
                             requires_reboot=False),
                DriverUpdate(update_id="1", title="t", device="Alpha",
                             provider="p", version="1", date="", size_bytes=0,
                             category="Display", is_critical=True,
                             requires_reboot=False),
            ]

    out = DriverService(backend=_Backend()).scan()
    assert [u.update_id for u in out] == ["1", "2"]


def test_main_window_nav_lists_drivers():
    from limpiapro.ui.main_window import _NAV

    assert "drivers" in {key for key, _label in _NAV}


def test_safety_blockers(monkeypatch):
    import limpiapro.drivers.safety as safety

    monkeypatch.setattr(safety, "is_admin", lambda: False)
    monkeypatch.setattr(safety, "on_ac_power", lambda: False)
    monkeypatch.setattr(safety, "free_bytes", lambda: 0)
    monkeypatch.setattr(safety, "pending_reboot", lambda: True)
    monkeypatch.setattr(safety, "is_online", lambda: False)
    assert safety.check_blockers() == (
        "admin", "battery", "disk", "reboot", "offline")


def test_safety_prepare_requires_restore_point(monkeypatch):
    import limpiapro.drivers.safety as safety

    monkeypatch.setattr(safety, "check_blockers", lambda: ())
    monkeypatch.setattr(safety, "create_restore_point", lambda: (False, "boom"))
    report = safety.prepare()
    assert report.ok is False
    assert report.blockers == ("restore_point",)


def test_safety_prepare_warns_when_backup_fails(monkeypatch):
    import limpiapro.drivers.safety as safety

    monkeypatch.setattr(safety, "check_blockers", lambda: ())
    monkeypatch.setattr(safety, "create_restore_point", lambda: (True, ""))
    monkeypatch.setattr(safety, "export_drivers", lambda dest: (False, "nope"))
    monkeypatch.setattr(safety, "backup_dir", lambda: r"C:\tmp\drivers")
    report = safety.prepare()
    assert report.ok is True and report.restore_point is True
    assert report.warnings == ("backup_failed",)


def _update(uid: str, device: str, hardware_id: str = "") -> DriverUpdate:
    return DriverUpdate(
        update_id=uid, title="t", device=device, provider="p", version="1",
        date="", size_bytes=0, category="Net", is_critical=True,
        requires_reboot=False, hardware_id=hardware_id)


def test_install_updates_uses_backend_and_reports_progress():
    from limpiapro.drivers.wuapi import install_updates

    updates = [_update("1", "A"), _update("2", "B")]
    calls = []

    class _Backend:
        def install(self, update):
            calls.append(update.update_id)
            ok = update.update_id == "1"
            return ok, "" if ok else "boom", ok

    events = []
    outcomes = install_updates(
        updates, on_progress=lambda *msg: events.append(msg),
        backend=_Backend())
    assert calls == ["1", "2"]
    assert [outcome.ok for outcome in outcomes] == [True, False]
    assert outcomes[0].reboot_required is True
    assert events[0][0] == "start" and events[-1][0] == "done"


def test_install_updates_stops_on_cancel():
    from limpiapro.drivers.wuapi import install_updates

    updates = [_update(str(i), str(i)) for i in range(3)]
    calls = []

    class _Backend:
        def install(self, update):
            calls.append(update.update_id)
            return True, "", False

    outcomes = install_updates(
        updates, backend=_Backend(),
        should_cancel=lambda: len(calls) >= 1)
    assert calls == ["0"]
    assert len(outcomes) == 1


def test_rollback_requires_admin(monkeypatch):
    import limpiapro.drivers.rollback as rollback

    monkeypatch.setattr(rollback, "is_admin", lambda: False)
    outcome = rollback.rollback_driver("pci\\ven_8086&dev_9d10", "Dev")
    assert outcome.ok is False
    assert outcome.error == "admin"


def test_install_done_marks_rows(monkeypatch, qapp):
    import limpiapro.ui.pages.drivers_page as page_mod
    from limpiapro.drivers.models import InstallOutcome, SafetyReport

    monkeypatch.setattr(page_mod, "app_info", lambda *a, **k: None)
    monkeypatch.setattr(page_mod, "app_confirm", lambda *a, **k: False)
    page = page_mod.DriversPage(host=None)
    update = _update("1", "Dev")
    page._on_scan_done([update])
    page._on_install_done(
        "done", SafetyReport(ok=True, restore_point=True),
        [InstallOutcome(update.update_id, update.device, True)])
    assert "1" in page._installed


def test_page_smoke_builds_offscreen(qapp):
    from limpiapro.ui.pages.drivers_page import DriversPage

    page = DriversPage(host=None)
    assert page.tree.columnCount() == 6
    page._on_scan_done([
        DriverUpdate(update_id="1", title="t", device="Dev", provider="Vendor",
                     version="9.9", date="2026-01-01", size_bytes=2048,
                     category="Display", is_critical=True,
                     requires_reboot=True),
    ])
    assert page.tree.topLevelItemCount() == 1
    item = page.tree.topLevelItem(0)
    assert item is not None
    assert item.text(0) == "Dev"


def test_filekey_unknown_flag_drops_the_rule():
    """A CCleaner-only flag sitting in the mask position must not become a mask.

    winapp2.ini:29217 carries
    `%ProgramFiles%\\Steam\\userdata\\*\\*|RemoveEmptyFoldersOnly|REMOVESELF`;
    it used to parse as patterns=('removeemptyfoldersonly',) plus remove_self
    (an inert rule with a latent "delete things" trap if the root resolved).
    """
    from limpiapro.winapp2 import _parse_filekey

    assert _parse_filekey(
        "%ProgramFiles%\\Steam\\userdata\\*\\*|RemoveEmptyFoldersOnly|"
        "REMOVESELF", []) is None
    assert _parse_filekey("%TEMP%\\App|*.tmp|SOMETHING_ELSE", []) is None


def test_filekey_reads_every_flag():
    """Flags are parts 2..N and may be combined; the mask is only part 1."""
    from limpiapro.winapp2 import _parse_filekey

    rule = _parse_filekey("%TEMP%\\App|*.tmp;*.log|RECURSE|REMOVESELF", [])
    assert rule is not None
    assert rule.recurse is True
    assert rule.remove_self is True
    assert rule.patterns == ("*.tmp", "*.log")

    shorthand = _parse_filekey("%TEMP%\\App|RECURSE", [])
    assert shorthand is not None and shorthand.recurse is True
    assert shorthand.patterns == ("*",)


def test_op_result_ok_accepts_only_success_codes():
    from limpiapro.drivers.wuapi import _op_result_ok

    assert _op_result_ok(2) is True
    assert _op_result_ok(3) is True
    assert _op_result_ok(4) is False
    assert _op_result_ok(5) is False
    assert _op_result_ok(None) is False


class _FakeCollection:
    def __init__(self):
        self.added = []

    def Add(self, item):
        self.added.append(item)


class _FakeDownloader:
    def __init__(self, code, log):
        self._code = code
        self._log = log
        self.Updates = None

    def Download(self):
        self._log.append("download")
        return SimpleNamespace(ResultCode=self._code)


class _FakeInstaller:
    def __init__(self, log):
        self._log = log
        self.Updates = None

    def Install(self):
        self._log.append("install")
        return SimpleNamespace(ResultCode=2, RebootRequired=False)


class _FakeSession:
    def __init__(self, download_code, log):
        self._download_code = download_code
        self._log = log

    def CreateUpdateDownloader(self):
        return _FakeDownloader(self._download_code, self._log)

    def CreateUpdateInstaller(self):
        return _FakeInstaller(self._log)


class _FakeClient:
    def CreateObject(self, progid, interface=None):
        return _FakeCollection()


def _install_backend(download_code, log):
    """WuapiInstallBackend wired to COM fakes (no COM, no Windows Update)."""
    from limpiapro.drivers.wuapi import WuapiInstallBackend

    backend = WuapiInstallBackend.__new__(WuapiInstallBackend)
    backend._module = SimpleNamespace(IUpdateCollection=object())
    backend._client = _FakeClient()
    backend._session = _FakeSession(download_code, log)
    backend._items = {"uid": object()}
    return backend


def test_install_does_not_install_when_download_fails():
    log: list = []
    backend = _install_backend(4, log)  # orcFailed

    ok, error, reboot = backend.install(_update("uid", "Dev"))

    assert ok is False
    assert error == "download_failed:4"
    assert reboot is False
    assert log == ["download"]


def test_install_runs_installer_after_a_good_download():
    log: list = []
    backend = _install_backend(2, log)  # orcSucceeded

    ok, error, reboot = backend.install(_update("uid", "Dev"))

    assert ok is True
    assert error == ""
    assert reboot is False
    assert log == ["download", "install"]


def test_install_unknown_update_is_not_found():
    backend = _install_backend(2, [])
    ok, error, _reboot = backend.install(_update("missing", "Dev"))
    assert ok is False and error == "not_found"


def test_driver_history_round_trip(tmp_path):
    from limpiapro.drivers import history

    path = str(tmp_path / "hist.json")
    assert history.load_history(path) == []

    history.record_install(_update("uid-1", "Dev", "pci\\ven_1"), path)
    history.record_install(_update("uid-2", "Dev2", "pci\\ven_2"), path)
    entries = history.load_history(path)
    assert [e["update_id"] for e in entries] == ["uid-1", "uid-2"]
    assert entries[0]["hardware_id"] == "pci\\ven_1"
    assert entries[0]["installed_at"]

    # Reinstalling the same update replaces its entry instead of duplicating.
    history.record_install(_update("uid-1", "Dev", "pci\\ven_1"), path)
    assert len(history.load_history(path)) == 2

    history.drop_install("uid-1", path)
    assert [e["update_id"] for e in history.load_history(path)] == ["uid-2"]


def test_driver_history_ignores_a_corrupt_file(tmp_path):
    from limpiapro.drivers import history

    path = tmp_path / "hist.json"
    path.write_text("{not json", encoding="utf-8")
    assert history.load_history(str(path)) == []


def test_rescan_keeps_an_installed_driver_as_a_rollback_row(
        monkeypatch, qapp):
    """An installed driver leaves the WU search, but stays revertible."""
    from PySide6.QtCore import Qt

    import limpiapro.ui.pages.drivers_page as page_mod
    from limpiapro.drivers import history

    monkeypatch.setattr(page_mod, "app_info", lambda *a, **k: None)
    monkeypatch.setattr(page_mod, "app_confirm", lambda *a, **k: False)
    history.record_install(_update("uid-1", "Dev", "pci\\ven_1"))

    page = page_mod.DriversPage(host=None)
    assert "uid-1" in page._installed
    assert page.rollback_btn.isEnabled()

    page._on_scan_done([_update("uid-2", "Other", "pci\\ven_2")])

    assert page.tree.topLevelItemCount() == 2
    assert page._checked_updates() == []  # history rows are not installable
    item = page._item_for("uid-1")
    assert item is not None
    item.setCheckState(0, Qt.Checked)
    assert [e["update_id"] for e in page._checked_history()] == ["uid-1"]
    checked = page._item_for("uid-2")
    checked.setCheckState(0, Qt.Checked)
    # uid-2 is not installed: it never becomes a rollback candidate.
    assert [e["update_id"] for e in page._checked_history()] == ["uid-1"]


def test_revert_drops_the_history_entry(monkeypatch, qapp):
    import limpiapro.ui.pages.drivers_page as page_mod
    from limpiapro.drivers import history
    from limpiapro.drivers.models import RollbackOutcome

    monkeypatch.setattr(page_mod, "app_info", lambda *a, **k: None)
    history.record_install(_update("uid-1", "Dev", "pci\\ven_1"))
    page = page_mod.DriversPage(host=None)
    page._on_scan_done([_update("uid-1", "Dev", "pci\\ven_1")])

    page._on_rollback_done([
        RollbackOutcome("pci\\ven_1", "Dev", True), ])

    assert page._installed == set()
    assert history.load_history() == []
    item = page._item_for("uid-1")
    assert item is not None
    assert item.text(5) != ""


def test_scan_and_rollback_do_not_offer_a_dead_cancel_button(qapp):
    """Cancel is only shown while it can actually stop the work."""
    from limpiapro.ui.pages.drivers_page import DriversPage

    page = DriversPage(host=None)
    page._begin_busy(cancellable=False)
    assert page.cancel_btn.isHidden() is True
    page._end_busy()
    page._begin_busy(cancellable=True)
    assert page.cancel_btn.isHidden() is False
    assert page.install_btn.isEnabled() is False
    page._end_busy()
