"""Tests for the i18n module: language detection and the t() contract."""

from pathlib import Path

import pytest

from limpiapro import i18n


@pytest.fixture(autouse=True)
def _restore_lang():
    """Keep the module-level LANG untouched between tests."""
    original = i18n.LANG
    yield
    i18n.LANG = original


def test_key_parity_between_languages():
    """Every key must exist in both language tables (and vice versa)."""
    es_keys = set(i18n._STRINGS["es"])
    en_keys = set(i18n._STRINGS["en"])
    assert es_keys == en_keys


def test_all_values_are_ascii():
    """Project convention: no accents/nn (Latin-1 range) in translation
    values, keeping them immune to code-page issues. Decorative emoji in
    the sidebar keys are allowed (Python source is UTF-8, tkinter renders
    them natively)."""
    for lang, table in i18n._STRINGS.items():
        for key, value in table.items():
            offenders = [ch for ch in value if 0x80 <= ord(ch) < 0x100]
            assert not offenders, f"{lang}/{key} has accents: {offenders}"


def test_t_interpolates_placeholders():
    i18n.LANG = "es"
    assert i18n.t("clean.n_files", n=3) == "3 archivos"
    i18n.LANG = "en"
    assert i18n.t("clean.n_files", n=3) == "3 files"


def test_t_without_format_args_returns_plain():
    i18n.LANG = "es"
    assert i18n.t("status.ready") == "Listo"


def test_t_unknown_key_returns_the_key_and_logs(monkeypatch):
    logged = []
    monkeypatch.setattr(i18n, "_errlog", lambda msg: logged.append(msg))
    assert i18n.t("no.such.key") == "no.such.key"
    assert any("no.such.key" in msg for msg in logged)


def test_t_falls_back_to_spanish_when_key_missing_in_lang(monkeypatch):
    i18n.LANG = "en"
    monkeypatch.setitem(i18n._STRINGS["en"], "test.only.es", None)
    i18n._STRINGS["es"]["test.only.es"] = "solo espanol"
    try:
        assert i18n.t("test.only.es") == "solo espanol"
    finally:
        del i18n._STRINGS["es"]["test.only.es"]
        del i18n._STRINGS["en"]["test.only.es"]


def test_detect_language_env_override(monkeypatch):
    monkeypatch.setenv("LIMPIAPRO_LANG", "en")
    assert i18n.detect_language() == "en"
    monkeypatch.setenv("LIMPIAPRO_LANG", "ES")
    assert i18n.detect_language() == "es"
    monkeypatch.setenv("LIMPIAPRO_LANG", "fr")
    # Unknown overrides fall through to the Windows detection.
    assert i18n.detect_language() in ("es", "en")


class _FakeWinDLL:
    """Stand-in for ctypes.windll (absent on POSIX) with a fake kernel32."""

    def __init__(self, kernel32):
        self.kernel32 = kernel32


def _fake_windll(monkeypatch, kernel32):
    # raising=False: ctypes.windll does not exist on POSIX, where the
    # attribute must be CREATED for the tests to exercise the Win32 path.
    monkeypatch.setattr(i18n.ctypes, "windll", _FakeWinDLL(kernel32),
                        raising=False)


def test_detect_language_spanish_langid(monkeypatch):
    class _Kernel32:
        def GetUserDefaultUILanguage(self):
            return 0x0C0A  # Spanish (Spain)

    _fake_windll(monkeypatch, _Kernel32())
    assert i18n.detect_language() == "es"


def test_detect_language_other_langid_maps_to_english(monkeypatch):
    class _Kernel32:
        def GetUserDefaultUILanguage(self):
            return 0x0409  # English (US)

    _fake_windll(monkeypatch, _Kernel32())
    assert i18n.detect_language() == "en"


class _LocaleNameKernel32:
    """GetUserDefaultUILanguage is broken; GetUserDefaultLocaleName works."""

    def __init__(self, name):
        self._name = name

    def GetUserDefaultUILanguage(self):
        raise OSError("no UI language")

    def GetUserDefaultLocaleName(self, buf, size):
        buf.value = self._name
        return len(self._name)


def test_detect_language_api_failure_falls_back_to_locale_name(monkeypatch):
    monkeypatch.delenv("LIMPIAPRO_LANG", raising=False)
    monkeypatch.setattr(i18n, "_WIN", True)
    _fake_windll(monkeypatch, _LocaleNameKernel32("es_ES"))
    assert i18n.detect_language() == "es"
    _fake_windll(monkeypatch, _LocaleNameKernel32("fr_FR"))
    assert i18n.detect_language() == "en"


def test_detect_language_env_fallback_without_win32(monkeypatch):
    # POSIX path of _system_locale_name: standard env vars, gettext order.
    class _Broken:
        def GetUserDefaultUILanguage(self):
            raise OSError("no UI language")

    monkeypatch.delenv("LIMPIAPRO_LANG", raising=False)
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setattr(i18n, "_WIN", False)
    _fake_windll(monkeypatch, _Broken())

    monkeypatch.setenv("LC_ALL", "es_ES.UTF-8")
    assert i18n.detect_language() == "es"
    monkeypatch.setenv("LC_ALL", "C")
    monkeypatch.setenv("LC_MESSAGES", "es_MX")
    assert i18n.detect_language() == "es"
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.detect_language() == "en"
    monkeypatch.delenv("LANG", raising=False)
    assert i18n.detect_language() == "en"


def test_system_locale_name_env_precedence(monkeypatch):
    monkeypatch.setattr(i18n, "_WIN", False)
    monkeypatch.setenv("LC_ALL", "es_ES")
    monkeypatch.setenv("LC_MESSAGES", "de_DE")
    monkeypatch.setenv("LANG", "fr_FR")
    assert i18n._system_locale_name() == "es_ES"
    monkeypatch.delenv("LC_ALL", raising=False)
    assert i18n._system_locale_name() == "de_DE"
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    assert i18n._system_locale_name() == "fr_FR"


def test_no_unused_translation_keys():
    """Every key in the string tables must be reachable from the UI code.

    Any string literal in the package counts as a use (keys are also passed
    around through tables like _NAV or resolved by helper functions), and
    dynamic keys built from a prefix (`t('kind.' + kind)`,
    `t(f"drivers.block.{key}")`) exempt their prefix.
    """
    import ast

    from limpiapro.i18n import _STRINGS

    root = Path(__file__).resolve().parent.parent
    used: set[str] = set()
    prefixes: set[str] = set()
    for py in (root / "limpiapro").rglob("*.py"):
        rel = py.relative_to(root).as_posix()
        if rel.startswith("limpiapro/i18n/") or "__pycache__" in rel:
            continue
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.add(node.value)
            elif (isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Name)
                  and node.func.id == "t" and node.args):
                arg = node.args[0]
                if isinstance(arg, ast.JoinedStr):
                    prefixes.add("".join(v.value for v in arg.values
                                         if isinstance(v, ast.Constant)))
                elif (isinstance(arg, ast.BinOp)
                      and isinstance(arg.left, ast.Constant)
                      and isinstance(arg.left.value, str)):
                    prefixes.add(arg.left.value)

    dead = sorted(
        key for table in _STRINGS.values() for key in table
        if key not in used
        and not any(key.startswith(prefix) for prefix in prefixes if prefix))
    assert dead == [], f"unused translation keys: {dead}"
