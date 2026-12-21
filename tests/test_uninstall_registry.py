"""Registry-backed uninstaller helpers with an in-memory winreg."""

from __future__ import annotations

from limpiapro import uninstall


class _Node:
    def __init__(self):
        self.subkeys: dict[str, _Node] = {}
        self.values: dict[str, object] = {}


class _Key:
    def __init__(self, node):
        self.node = node

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class FakeWinReg:
    HKEY_LOCAL_MACHINE = "HKLM"
    HKEY_CURRENT_USER = "HKCU"

    def __init__(self):
        self.hives = {"HKLM": _Node(), "HKCU": _Node()}

    def add_key(self, hive, path, values=None):
        node = self.hives[hive]
        for part in [p for p in path.split("\\") if p]:
            node = node.subkeys.setdefault(part, _Node())
        if values:
            node.values.update(values)
        return node

    def OpenKey(self, hive, path, *_args):
        if isinstance(hive, _Key):
            node = hive.node.subkeys.get(path)
            if node is None:
                raise OSError("missing key")
            return _Key(node)
        node = self.hives[hive]
        for part in [p for p in path.split("\\") if p]:
            node = node.subkeys.get(part)
            if node is None:
                raise OSError("missing key")
        return _Key(node)

    def QueryInfoKey(self, key):
        return (len(key.node.subkeys), 0, 0)

    def EnumKey(self, key, index):
        names = sorted(key.node.subkeys)
        if index >= len(names):
            raise OSError("out of range")
        return names[index]

    def QueryValueEx(self, key, name):
        if name not in key.node.values:
            raise OSError("missing value")
        return (key.node.values[name], 1)

    def CloseKey(self, _key):
        return None


UNINSTALL_HKLM = (r"Software\Microsoft\Windows\CurrentVersion\Uninstall")
UNINSTALL_HKCU = UNINSTALL_HKLM


def _fake_registry(monkeypatch):
    fake = FakeWinReg()
    monkeypatch.setattr(uninstall, "winreg", fake)
    return fake


def test_get_installed_apps_reads_dedupes_and_sorts(monkeypatch):
    fake = _fake_registry(monkeypatch)
    base = UNINSTALL_HKLM
    fake.add_key("HKLM", base + r"\zeta", {
        "DisplayName": "  Zeta App  ",
        "DisplayPublisher": "Zeta Corp",
        "UninstallString": '"C:\\z\\uninstall.exe" /S',
        "InstallLocation": "C:\\z",
        "EstimatedSize": 512,
    })
    # Same name + command under another product code: deduplicated.
    fake.add_key("HKLM", base + r"\zeta-copy", {
        "DisplayName": "Zeta App",
        "UninstallString": '"C:\\z\\uninstall.exe" /S',
    })
    fake.add_key("HKLM", base + r"\nameless", {"UninstallString": "x.exe"})
    fake.add_key("HKLM", base + r"\alpha", {
        "DisplayName": "Alpha",
        "EstimatedSize": "not-a-number",
    })
    fake.add_key("HKCU", UNINSTALL_HKCU + r"\beta", {
        "DisplayName": "Beta",
    })

    apps = uninstall.get_installed_apps()

    assert [a["name"] for a in apps] == ["Alpha", "Beta", "Zeta App"]
    zeta = next(a for a in apps if a["name"] == "Zeta App")
    assert zeta["publisher"] == "Zeta Corp"
    assert zeta["location"] == "C:\\z"
    assert zeta["size_kb"] == 512
    alpha = next(a for a in apps if a["name"] == "Alpha")
    assert alpha["size_kb"] == 0


def test_find_leftovers_finds_folders_and_registry(monkeypatch, tmp_path):
    fake = _fake_registry(monkeypatch)
    for var, name in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                      ("PROGRAMDATA", "program")):
        base = tmp_path / name
        base.mkdir()
        (base / "My App Data").mkdir()
        (base / "Unrelated").mkdir()
        monkeypatch.setenv(var, str(base))

    fake.add_key("HKLM", r"Software\MyApp", {})
    fake.add_key("HKLM", r"Software\Microsoft\My App", {})
    fake.add_key("HKLM", r"Software\Unrelated", {})
    fake.add_key("HKCU", r"Software\MyApp Settings", {})

    leftovers = uninstall.find_leftovers("My App")

    folders = {p for kind, p in leftovers if kind == "folder"}
    keys = {p for kind, p in leftovers if kind == "registry"}
    assert len(folders) == 3
    assert all("My App Data" in p for p in folders)
    assert any(p.endswith(r"HKLM\Software\MyApp") for p in keys)
    assert any(p.endswith(r"HKCU\Software\MyApp Settings") for p in keys)
    # Protected namespaces and unrelated keys never show up.
    assert not any("Microsoft" in p for p in keys)
    assert not any("Unrelated" in p for p in keys)


def test_find_leftovers_offers_location_only_when_unregistered(
        monkeypatch, tmp_path):
    fake = _fake_registry(monkeypatch)
    install = tmp_path / "MyAppInstall"
    install.mkdir()
    for var in ("APPDATA", "LOCALAPPDATA", "PROGRAMDATA"):
        monkeypatch.setenv(var, str(tmp_path / var.lower() / "missing"))
    fake.add_key("HKLM", UNINSTALL_HKLM + r"\myapp", {
        "DisplayName": "My App",
        "UninstallString": "u.exe",
    })

    # Still registered: the install folder must NOT be proposed.
    leftovers = uninstall.find_leftovers("My App", location=str(install))
    assert ("folder", str(install)) not in leftovers

    # Unregistered (the registry entry disappeared): now it is offered.
    fake2 = FakeWinReg()
    monkeypatch.setattr(uninstall, "winreg", fake2)
    leftovers2 = uninstall.find_leftovers("My App", location=str(install))
    assert ("folder", str(install)) in leftovers2


def test_find_leftovers_without_a_name_is_empty(monkeypatch):
    _fake_registry(monkeypatch)
    assert uninstall.find_leftovers("") == []
