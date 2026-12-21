"""Startup entries: folder files, disabled pairing and error branches."""

from __future__ import annotations

from limpiapro import startup


def test_get_startup_apps_lists_startup_folder_files(monkeypatch, tmp_path):
    monkeypatch.setattr(startup, "_read_reg_entries", lambda _h, _k: {})
    folder = tmp_path / "Startup"
    folder.mkdir()
    (folder / "App.lnk").write_bytes(b"")
    (folder / "tool.exe").write_bytes(b"")
    (folder / "notes.txt").write_text("ignored", encoding="utf-8")
    monkeypatch.setattr(startup, "STARTUP_FOLDERS", [str(folder)])

    entries = startup.get_startup_apps()

    names = sorted(e["name"] for e in entries)
    assert names == ["App.lnk", "tool.exe"]
    for entry in entries:
        assert entry["type"] == "file"
        assert entry["folder"] == str(folder)
        assert entry["enabled"] is True
        assert entry["command"].startswith(str(folder))


def test_get_disabled_startup_lists_disabled_files(monkeypatch, tmp_path):
    monkeypatch.setattr(startup, "_read_reg_entries", lambda _h, _k: {})
    folder = tmp_path / "Startup"
    folder.mkdir()
    (folder / "App.lnk.disabled").write_bytes(b"")
    (folder / "live.lnk").write_bytes(b"")
    monkeypatch.setattr(startup, "STARTUP_FOLDERS", [str(folder)])

    entries = startup.get_disabled_startup()

    assert len(entries) == 1
    entry = entries[0]
    assert entry["name"] == "App.lnk"
    assert entry["filename"] == "App.lnk.disabled"
    assert entry["enabled"] is False


def test_set_startup_file_disables_and_reenables(tmp_path):
    folder = str(tmp_path)
    original = tmp_path / "App.lnk"
    original.write_bytes(b"")
    entry = {"type": "file", "name": "App.lnk", "folder": folder}

    ok, msg = startup.set_startup(entry, enable=False)
    assert ok is True and msg == "OK (file)"
    assert not original.exists()
    assert (tmp_path / "App.lnk.disabled").exists()

    disabled = {"type": "file", "name": "App.lnk", "folder": folder,
                "filename": "App.lnk.disabled"}
    ok2, msg2 = startup.set_startup(disabled, enable=True)
    assert ok2 is True and msg2 == "OK (file)"
    assert original.exists()
    assert not (tmp_path / "App.lnk.disabled").exists()


def test_set_startup_file_reports_missing_targets(tmp_path):
    entry = {"type": "file", "name": "gone.lnk", "folder": str(tmp_path)}
    ok, msg = startup.set_startup(entry, enable=False)
    assert ok is False and "no longer exists" in msg

    ok2, msg2 = startup.set_startup(entry, enable=True)
    assert ok2 is False and "no longer exists" in msg2


class _FakeWinReg:
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self, values=None):
        self.values = dict(values or {})

    def OpenKey(self, hive, subkey, *_args):
        return _Key()

    def QueryValueEx(self, key, name):
        raise OSError("missing")


class _Key:
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def test_set_startup_registry_entry_missing(monkeypatch):
    monkeypatch.setattr(startup, "winreg", _FakeWinReg())
    hive, subkey, _src = startup.RUN_KEYS[0]
    entry = {"type": "reg", "name": "Gone", "hive": hive,
             "subkey": subkey, "command": "x"}
    ok, msg = startup.set_startup(entry, enable=False)
    assert ok is False and "no longer exists" in msg

    # Enabling with ACTIVE coords resolves the disabled counterpart and
    # reports the value that is not there.
    ok2, msg2 = startup.set_startup(entry, enable=True)
    assert ok2 is False and "not found" in msg2


def test_set_startup_refuses_unknown_registry_key_coords(monkeypatch):
    monkeypatch.setattr(startup, "winreg", _FakeWinReg())
    entry = {"type": "reg", "name": "Gone", "hive": "HKXX",
             "subkey": "Nope", "command": "x"}
    ok, msg = startup.set_startup(entry, enable=True)
    assert ok is False and "counterpart" in msg
