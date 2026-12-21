"""Page: actualizador de drivers (WUAPI).

Flujo completo: detectar (solo lectura), seleccionar e instalar de una en
una con red de seguridad (punto de restauracion + backup), y revertir con el
rollback nativo de Windows. Nunca reinicia sola: pregunta antes.

Arquitectura:
    - El trabajo pesado (COM) corre en hilos daemon via run_async.
    - El progreso llega por una cola y se drena en el hilo de UI con QTimer.
    - La seleccion se guarda en el checkbox de cada fila; el update_id vive
      en Qt.UserRole, nunca en el texto mostrado.
"""

from __future__ import annotations

import queue
import subprocess
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...audit_log import audit
from ...drivers import DriverService
from ...drivers.history import drop_install, load_history, record_install
from ...drivers.rollback import rollback_driver
from ...drivers.safety import prepare
from ...drivers.wuapi import install_updates
from ...i18n import t
from ...utils import _errlog, format_size, system32_exe
from .. import icons
from ..dialogs import app_confirm, app_info
from ..empty_state import EmptyState
from ..tree_helpers import make_tree
from ..workers import run_async

_STATUS_COLUMN = 5


class DriversPage(QWidget):
    """Detecta, instala y revierte controladores con Windows Update."""

    def __init__(self, host, parent: QWidget | None = None):
        super().__init__(parent)
        self.host = host
        self._service = DriverService()
        self._updates: dict[str, object] = {}
        # Persistent rollback registry (drivers installed by LimpiaPro, even
        # in an earlier session): source of truth for `_installed`.
        self._history: dict[str, dict] = {
            entry["update_id"]: entry for entry in load_history()}
        self._installed: set[str] = set(self._history)
        self._cancel = threading.Event()
        self._progress_queue: queue.Queue | None = None
        self._busy = False
        self._cancellable = False
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._pump_progress)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 8)
        lay.setSpacing(8)

        title = QLabel(t("drivers.title"))
        title.setObjectName("pageTitle")
        lay.addWidget(title)
        subtitle = QLabel(t("drivers.subtitle"))
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        lay.addWidget(subtitle)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.scan_btn = QPushButton(t("drivers.scan"))
        self.scan_btn.setProperty("kind", "success")
        self.scan_btn.clicked.connect(self.start_scan)
        self.install_btn = QPushButton(t("drivers.install"))
        self.install_btn.clicked.connect(self.start_install)
        self.rollback_btn = QPushButton(t("drivers.rollback"))
        self.rollback_btn.clicked.connect(self.start_rollback)
        self.cancel_btn = QPushButton(t("drivers.cancel"))
        self.cancel_btn.setProperty("kind", "danger")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.setVisible(False)
        bar.addWidget(self.scan_btn)
        bar.addWidget(self.install_btn)
        bar.addWidget(self.rollback_btn)
        bar.addWidget(self.cancel_btn)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("mutedText")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        self.tree = make_tree(
            self,
            [
                ("#0", t("drivers.col.device"), 340),
                ("provider", t("drivers.col.provider"), 170),
                ("version", t("drivers.col.version"), 120),
                ("date", t("drivers.col.date"), 100, "center"),
                ("size", t("drivers.col.size"), 90, "e"),
                ("status", t("drivers.col.status"), 110),
            ],
        )
        self._empty = EmptyState("package", t("drivers.idle"))
        self._stack = QStackedWidget()
        self._stack.addWidget(self._empty)
        self._stack.addWidget(self.tree)
        lay.addWidget(self._stack, 1)

        hint = QLabel(t("drivers.hint"))
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self._apply_button_icons()
        self._refresh_buttons()

    # ------------------------------------------------------------- estado
    def _apply_button_icons(self) -> None:
        icons.apply(self.scan_btn, "scan", role="on_accent")
        icons.apply(self.install_btn, "update", role="on_accent")
        icons.apply(self.rollback_btn, "refresh")
        icons.apply(self.cancel_btn, "cancel", role="error")

    def refresh_icons(self) -> None:
        self._apply_button_icons()
        self._empty.refresh_icon()

    def on_show(self) -> None:
        """No escanea sola: Windows Update puede tardar y no se lanza sin
        que el usuario lo pida."""

    def _refresh_buttons(self) -> None:
        self.scan_btn.setEnabled(not self._busy)
        self.install_btn.setEnabled(not self._busy and bool(self._updates))
        self.rollback_btn.setEnabled(not self._busy and bool(self._installed))
        # Cancel is only offered when it can actually do something: the scan
        # and the rollback run in one blocking call and cannot be aborted.
        show_cancel = self._busy and self._cancellable
        self.cancel_btn.setVisible(show_cancel)
        self.cancel_btn.setEnabled(show_cancel)

    def _begin_busy(self, cancellable: bool = True) -> None:
        self._busy = True
        self._cancellable = bool(cancellable)
        self._refresh_buttons()
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self._timer.start()

    def _end_busy(self) -> None:
        self._busy = False
        self._cancellable = False
        self._timer.stop()
        self.progress.setVisible(False)
        self.progress.setRange(0, 1)
        self._refresh_buttons()

    # ------------------------------------------------------------ escaneo
    def start_scan(self) -> None:
        """Consultar Windows Update en segundo plano."""
        if self._busy:
            return
        self._cancel.clear()
        self._begin_busy(cancellable=False)
        self.status_lbl.setText(t("drivers.scanning"))
        run_async(self, self._service.scan, self._on_scan_done,
                  on_error=self._on_scan_error)

    def _on_scan_done(self, updates) -> None:
        self._end_busy()
        self.tree.clear()
        self._updates = {update.update_id: update for update in updates}
        for update in updates:
            self.tree.addTopLevelItem(self._row(update))
        # Installed drivers leave the IsInstalled=0 search, so a rescan would
        # drop the only row the rollback can act on: keep them as rows.
        installed_only = [entry for uid, entry in self._history.items()
                          if uid not in self._updates]
        for entry in installed_only:
            self.tree.addTopLevelItem(self._history_row(entry))
        if updates:
            self._stack.setCurrentWidget(self.tree)
            self.status_lbl.setText(t("drivers.found", n=len(updates)))
        elif installed_only:
            self._stack.setCurrentWidget(self.tree)
            self.status_lbl.setText(
                t("drivers.installed_only", n=len(installed_only)))
        else:
            self._empty.text_lbl.setText(t("drivers.empty"))
            self._stack.setCurrentWidget(self._empty)
            self.status_lbl.setText("")
        self._refresh_buttons()

    def _on_scan_error(self, exc) -> None:
        self._end_busy()
        _errlog(f"drivers: scan failed: {exc!r}")
        self.status_lbl.setText(t("drivers.error", error=str(exc)))

    def _row(self, update) -> QTreeWidgetItem:
        item = QTreeWidgetItem([
            update.display_name,
            update.provider,
            update.version or "-",
            update.date or "-",
            format_size(update.size_bytes) if update.size_bytes else "-",
            "",
        ])
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Unchecked)
        item.setData(0, Qt.UserRole, update.update_id)
        if update.is_critical:
            item.setIcon(0, icons.icon("shield", "warning"))
            item.setToolTip(0, t("drivers.critical"))
        if update.requires_reboot:
            item.setToolTip(2, t("drivers.reboot"))
        return item

    def _history_row(self, entry: dict) -> QTreeWidgetItem:
        """Row for a driver installed earlier that the scan no longer offers."""
        item = QTreeWidgetItem([
            entry.get("device") or entry.get("update_id", ""),
            "-",
            "-",
            entry.get("installed_at") or "-",
            "-",
            t("drivers.status_installed"),
        ])
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Unchecked)
        item.setData(0, Qt.UserRole, entry["update_id"])
        return item

    # ---------------------------------------------------------- instalacion
    def _checked_updates(self) -> list:
        out = []
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item is None or item.checkState(0) != Qt.Checked:
                continue
            update = self._updates.get(item.data(0, Qt.UserRole))
            if update is not None:
                out.append(update)
        return out

    def _checked_history(self) -> list[dict]:
        """Checked rows that are installed drivers recorded in the history."""
        out = []
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item is None or item.checkState(0) != Qt.Checked:
                continue
            entry = self._history.get(item.data(0, Qt.UserRole))
            if entry is not None and entry.get("hardware_id"):
                out.append(entry)
        return out

    def start_install(self) -> None:
        selected = self._checked_updates()
        if not selected:
            app_info(self, "info", t("drivers.install"),
                     t("drivers.select_hint"))
            return
        if not app_confirm(self, "warning", t("drivers.install"),
                           t("drivers.install_confirm", n=len(selected))):
            return
        self._cancel.clear()
        self._progress_queue = queue.Queue()
        self._begin_busy(cancellable=True)
        run_async(self, lambda: self._install_worker(selected),
                  self._on_install_done, on_error=self._on_install_error)

    def _install_worker(self, selected):
        progress_queue = self._progress_queue
        if progress_queue is None:
            raise RuntimeError("no progress queue")
        progress_queue.put(("prepare", 0, 0, "", None))
        report = prepare()
        if not report.ok:
            return "blocked", report, []
        outcomes = install_updates(
            selected,
            on_progress=lambda *msg: progress_queue.put(msg),
            should_cancel=self._cancel.is_set)
        return "done", report, outcomes

    def _pump_progress(self) -> None:
        if self._progress_queue is None:
            return
        try:
            while True:
                self._handle_progress(self._progress_queue.get_nowait())
        except queue.Empty:
            return

    def _handle_progress(self, msg) -> None:
        stage, index, total, device, _ok = msg
        if stage == "prepare":
            self.status_lbl.setText(t("drivers.preparing"))
            self.progress.setRange(0, 0)
        elif stage == "start":
            self.progress.setRange(0, total)
            self.progress.setValue(index - 1)
            self.status_lbl.setText(
                t("drivers.installing", n=index, total=total, device=device))
        elif stage == "done":
            self.progress.setValue(index)

    def _on_install_done(self, state, report, outcomes) -> None:
        self._end_busy()
        self._progress_queue = None
        if state == "blocked":
            self.status_lbl.setText(t("drivers.install_blocked"))
            app_info(self, "warning", t("drivers.install"),
                     self._blockers_text(report.blockers))
            return
        ok = sum(1 for outcome in outcomes if outcome.ok)
        errors = len(outcomes) - ok
        for outcome in outcomes:
            audit.log_operation(
                operation="drivers", category="drivers", action="install",
                path=outcome.device,
                result="success" if outcome.ok else "failed",
                error_msg=outcome.error,
                details={"update_id": outcome.update_id,
                         "reboot": outcome.reboot_required})
            if outcome.ok:
                self._mark_installed(outcome.update_id)
        summary = t("drivers.install_summary", ok=ok, errors=errors)
        if report.warnings:
            summary = f"{summary}\n{t('drivers.warn.backup_failed')}"
        app_info(self, "success" if errors == 0 else "warning",
                 t("drivers.install"), summary)
        self.status_lbl.setText(summary)
        if (any(o.reboot_required for o in outcomes if o.ok)
                and app_confirm(self, "warning", t("drivers.install"),
                                t("drivers.reboot_confirm"))):
            self._reboot()
        self._refresh_buttons()

    def _on_install_error(self, exc) -> None:
        self._end_busy()
        self._progress_queue = None
        _errlog(f"drivers: install failed: {exc!r}")
        self.status_lbl.setText(t("drivers.error", error=str(exc)))

    def _mark_installed(self, update_id: str) -> None:
        update = self._updates.get(update_id)
        if update is not None:
            self._history = {entry["update_id"]: entry
                             for entry in record_install(update)}
        self._installed.add(update_id)
        item = self._item_for(update_id)
        if item is not None:
            item.setText(_STATUS_COLUMN, t("drivers.status_installed"))

    def _item_for(self, update_id: str) -> QTreeWidgetItem | None:
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            if item is not None and item.data(0, Qt.UserRole) == update_id:
                return item
        return None

    # ------------------------------------------------------------ rollback
    def start_rollback(self) -> None:
        selected = self._checked_history()
        if not selected:
            app_info(self, "info", t("drivers.rollback"),
                     t("drivers.rollback_none"))
            return
        device = selected[0]["device"] if len(selected) == 1 else t(
            "drivers.found", n=len(selected))
        if not app_confirm(self, "warning", t("drivers.rollback"),
                           t("drivers.rollback_confirm", device=device)):
            return
        # Rollback is a single blocking call per device: cancel cannot stop it.
        self._begin_busy(cancellable=False)
        self.status_lbl.setText(t("drivers.rolling_back"))
        run_async(self, lambda: [rollback_driver(e["hardware_id"], e["device"])
                                 for e in selected],
                  self._on_rollback_done, on_error=self._on_rollback_error)

    def _on_rollback_done(self, outcomes) -> None:
        self._end_busy()
        ok = sum(1 for outcome in outcomes if outcome.ok)
        errors = len(outcomes) - ok
        for outcome in outcomes:
            audit.log_operation(
                operation="drivers", category="drivers", action="rollback",
                path=outcome.device,
                result="success" if outcome.ok else "failed",
                error_msg=outcome.error,
                details={"hardware_id": outcome.hardware_id})
            if outcome.ok:
                self._mark_reverted(outcome.hardware_id)
        summary = t("drivers.rollback_summary", ok=ok, errors=errors)
        app_info(self, "success" if errors == 0 else "warning",
                 t("drivers.rollback"), summary)
        self.status_lbl.setText(summary)
        self._refresh_buttons()

    def _on_rollback_error(self, exc) -> None:
        self._end_busy()
        _errlog(f"drivers: rollback failed: {exc!r}")
        self.status_lbl.setText(t("drivers.rollback_failed", error=str(exc)))

    def _mark_reverted(self, hardware_id: str) -> None:
        for update_id, entry in list(self._history.items()):
            if entry.get("hardware_id") == hardware_id:
                self._history.pop(update_id, None)
                self._installed.discard(update_id)
                drop_install(update_id)
                item = self._item_for(update_id)
                if item is not None:
                    item.setText(_STATUS_COLUMN,
                                 t("drivers.status_reverted"))

    # -------------------------------------------------------------- varios
    def cancel(self) -> None:
        self._cancel.set()
        self.cancel_btn.setEnabled(False)
        self.status_lbl.setText(t("drivers.cancelling"))

    def _blockers_text(self, blockers) -> str:
        return "\n".join(t(f"drivers.block.{key}") for key in blockers)

    @staticmethod
    def _reboot() -> None:
        # Arg list, shell=False; absolute System32 path (no search-order hijack).
        subprocess.run([system32_exe("shutdown.exe"), "/r", "/t", "0"],
                       check=False, shell=False)  # nosec B603 - arg list, no shell
