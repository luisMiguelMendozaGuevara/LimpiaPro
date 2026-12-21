"""Tests for the console-command helper (OEM encoding)."""

import os
import subprocess

import pytest

from limpiapro.utils import _oem_cp, run_system_cmd, system32_exe


def test_oem_cp_returns_cp_string():
    cp = _oem_cp()
    assert isinstance(cp, str)
    assert cp.isdigit()


def test_oem_cp_fallback_on_error(monkeypatch):
    class _NoCP:
        def GetOEMCP(self):
            raise OSError("no windows")

    monkeypatch.setattr("limpiapro.utils.ctypes.windll.kernel32", _NoCP())
    assert _oem_cp() == "850"


def test_run_system_cmd_decodes_oem_without_mojibake(monkeypatch):
    """When the command emits cp850 with accents, the output must come
    back without mojibake."""
    calls = {}

    def fake_run(args, **kw):
        calls["args"] = args
        calls["kw"] = kw
        raw = "Tareas con acentos: á é í ó ú ñ".encode("cp850")
        text = raw.decode(kw["encoding"], errors="replace")
        return subprocess.CompletedProcess(args, 0, stdout=text, stderr="")

    monkeypatch.setattr("limpiapro.utils.subprocess.run", fake_run)
    monkeypatch.setattr("limpiapro.utils._oem_cp", lambda: "850")

    res = run_system_cmd(["schtasks", "/query"])
    assert res.returncode == 0
    assert res.stdout == "Tareas con acentos: á é í ó ú ñ"
    assert calls["kw"]["encoding"] == "cp850"
    # The tool is resolved to an absolute System32 path (no search-order
    # hijack by a planted exe next to the app), the arguments stay intact.
    assert calls["args"][0] == system32_exe("schtasks")
    assert calls["args"][1:] == ["/query"]
    assert os.path.isabs(calls["args"][0])
    assert "system32" in calls["args"][0].lower()


def test_run_system_cmd_passes_safe_creationflags(monkeypatch):
    calls = {}

    def fake_run(args, **kw):
        calls["kw"] = kw
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr("limpiapro.utils.subprocess.run", fake_run)
    monkeypatch.setattr("limpiapro.utils._oem_cp", lambda: "850")
    run_system_cmd(["whoami"])
    assert calls["kw"]["creationflags"] == subprocess.CREATE_NO_WINDOW
    assert calls["kw"]["capture_output"] is True
    assert calls["kw"]["text"] is True


def test_drives_from_buffer_keeps_every_drive():
    """GetLogicalDriveStringsW writes a double-NUL list.

    Regression: the buffer was read through `.value`, which stops at the
    first NUL, so only C:\\ ever reached the recycle-bin size query and the
    fallback walk.
    """
    from limpiapro.recycle import _drives_from_buffer

    assert _drives_from_buffer("C:\\\x00D:\\\x00\x00") == ["C:\\", "D:\\"]
    assert _drives_from_buffer("C:\\\x00") == ["C:\\"]
    assert _drives_from_buffer("") == []


def test_system32_exe_resolves_windows_tools():
    """Bare tool names are resolved under System32, not left to the cwd.

    Regression: tasklist/taskkill/schtasks/pnputil/shutdown ran by name, and
    Windows searches the application directory and the current directory
    before System32.
    """
    if os.name != "nt":
        pytest.skip("Windows-only resolution")
    resolved = system32_exe("tasklist")
    assert os.path.isabs(resolved)
    assert resolved.lower().endswith("\\system32\\tasklist")
    assert os.path.exists(system32_exe("tasklist.exe"))
    # Paths that already carry a separator are returned untouched.
    assert system32_exe(r"C:\My Tools\tool.exe") == r"C:\My Tools\tool.exe"


def test_parse_winapp_rules_refuses_an_oversized_ini(tmp_path, monkeypatch):
    """A huge winapp2.ini is refused instead of being read whole into memory."""
    from limpiapro import winapp2

    ini = tmp_path / "huge.ini"
    ini.write_text("[Fake]\nDetect=HKCU\\Software\\NoSuchKeyLimpiaPro\n"
                   "FileKey1=%TEMP%|*.no-such-extension\n", encoding="utf-8")
    monkeypatch.setattr(winapp2, "_MAX_WINAPP_INI_BYTES", 16)

    assert winapp2.parse_winapp_rules(str(ini)) == []


def test_winapp_rule_matches_name_fast_paths():
    from limpiapro.winapp2 import WinAppRule

    star = WinAppRule("X", patterns=("*",))
    assert star.matches_name("anything.bin") is True

    single = WinAppRule("X", patterns=("*.tmp",))
    assert single.matches_name("a.TMP") is True
    assert single.matches_name("a.log") is False

    multi = WinAppRule("X", patterns=("*.tmp", "*.log"))
    assert multi.matches_name("a.log") is True
    assert multi.matches_name("a.txt") is False


def test_system32_exe_falls_back_to_getsystemdirectory(monkeypatch):
    monkeypatch.delenv("SystemRoot", raising=False)
    monkeypatch.delenv("WINDIR", raising=False)

    class _Buf:
        def __init__(self):
            self.value = r"D:\WinSys"

    class _Kernel32:
        def GetSystemDirectoryW(self, buf, _size):
            buf.value = r"D:\WinSys"
            return len(buf.value)

    class _Windll:
        kernel32 = _Kernel32()

    monkeypatch.setattr("limpiapro.utils.ctypes.windll", _Windll(), raising=False)
    assert system32_exe("pnputil.exe") == r"D:\WinSys\pnputil.exe"


def test_drivers_subprocess_calls_use_absolute_paths(monkeypatch, tmp_path):
    """pnputil and shutdown must not be launched by bare name."""
    import limpiapro.drivers.safety as driver_safety
    import limpiapro.ui.pages.drivers_page as drivers_page

    seen = []

    def fake_run(args, **kw):
        seen.append(list(args))
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(driver_safety.subprocess, "run", fake_run)
    driver_safety.export_drivers(str(tmp_path / "backup"))
    drivers_page.DriversPage._reboot()

    assert len(seen) == 2
    for argv in seen:
        assert os.path.isabs(argv[0]), argv
        assert "system32" in argv[0].lower(), argv
    assert seen[0][0].lower().endswith("pnputil.exe")
    assert seen[1][0].lower().endswith("shutdown.exe")
