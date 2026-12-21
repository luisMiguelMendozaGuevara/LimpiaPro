"""Update page: DISM command shape, busy gating and measurement caching."""

from __future__ import annotations

import subprocess

import pytest

from limpiapro.i18n import t
from limpiapro.ui import constants
from limpiapro.ui.pages import update_page as up_mod


class _Host:
    def __init__(self):
        self.busy = False
        self.logs = []
        self.busy_calls = []

    def set_busy(self, value, mode="determinate"):
        self.busy = value
        self.busy_calls.append((value, mode))

    def log(self, msg):
        self.logs.append(msg)


@pytest.fixture()
def page(qapp):
    host = _Host()
    page = up_mod.UpdatePage(host)
    return page, host


def _sync_run_async(host, worker, done, args=(), on_error=None):
    result = worker(*args)
    if isinstance(result, tuple):
        done(*result)
    else:
        done(result)


def test_dism_worker_uses_the_absolute_system32_binary(monkeypatch):
    calls = {}

    def fake_run(args, **kw):
        calls["args"] = args
        calls["kw"] = kw
        return subprocess.CompletedProcess(args, 0, stdout=" salida ",
                                           stderr="")

    monkeypatch.setattr(up_mod.subprocess, "run", fake_run)
    page = up_mod.UpdatePage.__new__(up_mod.UpdatePage)

    out = page._dism_worker(["/AnalyzeComponentStore"])

    assert out == ("salida",)
    argv = calls["args"]
    assert argv[0].lower().endswith("system32\\dism.exe") or \
        argv[0].lower().endswith("system32\\dism")
    assert argv[1:4] == ["/online", "/cleanup-image",
                         "/AnalyzeComponentStore"]
    assert calls["kw"]["timeout"] == constants.DISM_TIMEOUT_S
    assert calls["kw"]["creationflags"] == subprocess.CREATE_NO_WINDOW


def test_dism_worker_reports_command_failures(monkeypatch):
    def boom(_args, **_kw):
        raise subprocess.TimeoutExpired(cmd="dism", timeout=1)

    monkeypatch.setattr(up_mod.subprocess, "run", boom)
    page = up_mod.UpdatePage.__new__(up_mod.UpdatePage)

    (out,) = page._dism_worker(["/StartComponentCleanup"])
    assert out and "timed out" in out.lower()


def test_analyze_runs_measure_and_dism_once(monkeypatch, page):
    pg, host = page
    run_calls = []

    def fake_run(args, **kw):
        run_calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    monkeypatch.setattr(up_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(up_mod, "run_async", _sync_run_async)
    monkeypatch.setattr(up_mod, "_folder_size", lambda _p: 4096)

    pg.analyze()

    assert len(run_calls) == 1
    assert run_calls[0][-1] == "/AnalyzeComponentStore"
    assert pg._measured is True
    assert pg.size_lbl.text() == t("update.winsxs_size", size="4.0 KB")
    assert "ok" in pg.out.toPlainText()
    assert host.busy is False

    # Second analysis reuses the measured size.
    pg.analyze()
    assert len(run_calls) == 2
    assert pg._measured is True


def test_run_dism_is_ignored_while_busy(monkeypatch, page):
    pg, host = page
    host.busy = True
    calls = []
    monkeypatch.setattr(up_mod.subprocess, "run",
                        lambda *a, **k: calls.append(a))

    pg.analyze()

    assert calls == []


def test_clean_requires_confirmation(monkeypatch, page):
    pg, _host = page
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(up_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(up_mod, "run_async", _sync_run_async)
    answers = iter([False, True])
    monkeypatch.setattr("limpiapro.ui.dialogs.app_confirm",
                        lambda *a, **kw: next(answers))

    pg.clean()
    assert calls == []

    pg.clean()
    assert len(calls) == 1
    assert calls[0][-1] == "/StartComponentCleanup"


def test_measure_error_and_done_update_the_label(page, monkeypatch):
    pg, host = page
    pg._measure_error(RuntimeError("disk error"))
    assert pg._measured is False
    assert pg.size_lbl.text() == t("update.not_available")
    assert host.logs

    pg._measure_done(2048)
    assert pg._measured is True
    assert pg.size_lbl.text() == t("update.winsxs_size", size="2.0 KB")
