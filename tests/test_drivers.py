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


def test_page_smoke_builds_offscreen(qapp):
    from limpiapro.ui.pages.drivers_page import DriversPage

    page = DriversPage(host=None)
    assert page.tree.columnCount() == 5
    page._on_done([
        DriverUpdate(update_id="1", title="t", device="Dev", provider="Vendor",
                     version="9.9", date="2026-01-01", size_bytes=2048,
                     category="Display", is_critical=True,
                     requires_reboot=True),
    ])
    assert page.tree.topLevelItemCount() == 1
    item = page.tree.topLevelItem(0)
    assert item is not None
    assert item.text(0) == "Dev"
