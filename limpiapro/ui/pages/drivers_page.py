"""Page: actualizador de drivers (WUAPI).

F1: solo deteccion/listado (sin descargar ni instalar). La pagina se crea de
forma lazy al abrirla y consulta Windows Update en un hilo daemon, igual que
el resto de paginas.

Arquitectura:
    - DriverService.scan() corre via run_async (nunca en el hilo de UI).
    - La lista es de solo lectura; seleccionar/instalar llega en F2.
    - El firmware/BIOS queda excluido en el backend, no en la UI.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...drivers import DriverService
from ...i18n import t
from ...utils import _errlog, format_size
from .. import icons
from ..empty_state import EmptyState
from ..tree_helpers import make_tree
from ..workers import run_async


class DriversPage(QWidget):
    """Lista las actualizaciones de driver disponibles (solo lectura en F1)."""

    def __init__(self, host, parent: QWidget | None = None):
        super().__init__(parent)
        self.host = host
        self._service = DriverService()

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
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("mutedText")
        self.status_lbl.setWordWrap(True)
        bar.addWidget(self.scan_btn)
        bar.addWidget(self.status_lbl, 1)
        lay.addLayout(bar)

        self.tree = make_tree(
            self,
            [
                ("#0", t("drivers.col.device"), 360),
                ("provider", t("drivers.col.provider"), 200),
                ("version", t("drivers.col.version"), 140),
                ("date", t("drivers.col.date"), 100, "center"),
                ("size", t("drivers.col.size"), 90, "e"),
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

    # ------------------------------------------------------------- estado
    def _apply_button_icons(self) -> None:
        """Asignar el icono tematico al boton de analizar."""
        icons.apply(self.scan_btn, "scan", role="on_accent")

    def refresh_icons(self) -> None:
        """Re-aplicar iconos tras un cambio de tema claro/oscuro."""
        self._apply_button_icons()
        self._empty.refresh_icon()

    def on_show(self) -> None:
        """No escanea sola: Windows Update puede tardar y no se lanza sin
        que el usuario lo pida. La pagina solo se construye al abrirla."""

    # ------------------------------------------------------------ acciones
    def start_scan(self) -> None:
        """Consultar Windows Update en segundo plano."""
        self.scan_btn.setEnabled(False)
        self.status_lbl.setText(t("drivers.scanning"))
        run_async(self, self._service.scan, self._on_done,
                  on_error=self._on_error)

    def _on_done(self, updates) -> None:
        self.scan_btn.setEnabled(True)
        self.tree.clear()
        for update in updates:
            self.tree.addTopLevelItem(self._row(update))
        if updates:
            self._stack.setCurrentWidget(self.tree)
            self.status_lbl.setText(t("drivers.found", n=len(updates)))
        else:
            self._empty.text_lbl.setText(t("drivers.empty"))
            self._stack.setCurrentWidget(self._empty)
            self.status_lbl.setText("")

    def _on_error(self, exc) -> None:
        self.scan_btn.setEnabled(True)
        _errlog(f"drivers: scan failed: {exc!r}")
        self.status_lbl.setText(t("drivers.error", error=str(exc)))

    def _row(self, update) -> QTreeWidgetItem:
        """Construir la fila de una actualizacion (con aviso si es critica)."""
        item = QTreeWidgetItem([
            update.display_name,
            update.provider,
            update.version,
            update.date,
            format_size(update.size_bytes) if update.size_bytes else "-",
        ])
        if update.is_critical:
            item.setIcon(0, icons.icon("shield", "warning"))
            item.setToolTip(0, t("drivers.critical"))
        if update.requires_reboot:
            item.setToolTip(2, t("drivers.reboot"))
        return item
