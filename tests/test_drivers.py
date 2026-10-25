"""Tests del subsistema de drivers (F1: conversion, filtro y orden).

No tocan COM ni Windows Update: la conversion recibe objetos duck-typed y el
servicio usa un backend falso.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from limpiapro.drivers.models import DriverUpdate
from limpiapro.drivers.service import DriverService
from limpiapro.drivers.wuapi import is_critical, is_firmware, to_update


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


def _update(uid: str, device: str) -> DriverUpdate:
    return DriverUpdate(
        update_id=uid, title="t", device=device, provider="p", version="1",
        date="", size_bytes=0, category="Net", is_critical=True,
        requires_reboot=False)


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
