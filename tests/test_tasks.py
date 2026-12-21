"""Scheduled tasks: verbose state parsing and enable/disable."""

from __future__ import annotations

import csv
import io
import subprocess

from limpiapro import tasks


def _csv_text(rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    for row in rows:
        writer.writerow(row)
    return out.getvalue()


def _verbose_row(name="\\App\\Task", scheduled="Disabled"):
    row = [""] * 12
    row[1] = name
    row[11] = scheduled
    return row


def test_get_task_states_parses_verbose_rows(monkeypatch):
    text = _csv_text([
        ["Host", "TaskName", "Next", "Status", "a", "b", "c", "d", "e",
         "f", "g", "Scheduled Task State"],
        _verbose_row("\\App\\Task", "Disabled"),
        _verbose_row("\\App\\Other", "Enabled"),
        _verbose_row("not-a-path", "Enabled"),   # junk row, skipped
        ["short", "row"],                          # malformed, skipped
    ])

    def fake_cmd(args, timeout=60):
        return subprocess.CompletedProcess(args, 0, stdout=text, stderr="")

    monkeypatch.setattr(tasks, "run_system_cmd", fake_cmd)

    assert tasks.get_task_states() == {
        "\\App\\Task": "Disabled",
        "\\App\\Other": "Enabled",
    }


def test_get_task_states_returns_empty_on_command_failure(monkeypatch):
    def boom(_args, timeout=60):
        raise OSError("schtasks missing")

    monkeypatch.setattr(tasks, "run_system_cmd", boom)
    assert tasks.get_task_states() == {}


def test_get_task_states_without_rows(monkeypatch):
    def fake_cmd(args, timeout=60):
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(tasks, "run_system_cmd", fake_cmd)
    assert tasks.get_task_states() == {}


def test_set_task_enabled_builds_the_schtasks_command(monkeypatch):
    calls = []

    def fake_cmd(args, timeout=60):
        calls.append(args)
        rc = 0 if "/enable" in args else 1
        return subprocess.CompletedProcess(args, rc, stdout="OK", stderr="")

    monkeypatch.setattr(tasks, "run_system_cmd", fake_cmd)

    ok, msg = tasks.set_task_enabled("\\App\\Task", True)
    assert ok is True and msg == "OK"
    assert calls[0][1:] == ["/change", "/tn", "\\App\\Task", "/enable"]

    ok2, _msg2 = tasks.set_task_enabled("\\App\\Task", False)
    assert ok2 is False
    assert calls[1][1:] == ["/change", "/tn", "\\App\\Task", "/disable"]


def test_set_task_enabled_reports_command_exceptions(monkeypatch):
    def boom(_args, timeout=60):
        raise subprocess.TimeoutExpired(cmd="schtasks", timeout=30)

    monkeypatch.setattr(tasks, "run_system_cmd", boom)
    ok, msg = tasks.set_task_enabled("\\App\\Task", True)
    assert ok is False and "timed out" in msg
