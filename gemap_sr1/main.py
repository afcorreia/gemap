# -*- coding: utf-8 -*-
import os
from qgis.PyQt.QtCore import Qt
try:
    from qgis.PyQt.QtGui import QAction, QIcon
except ImportError:
    from qgis.PyQt.QtWidgets import QAction
    from qgis.PyQt.QtGui import QIcon
from qgis.core import QgsApplication
from .provider import GemapSR1Provider
from .gui.main_dialog import GemapSR1DockWidget


class GemapSR1Plugin:
    def __init__(self, iface):
        self.iface = iface
        self.pdir = os.path.dirname(__file__)
        self.provider = None
        self.action = None
        self.dock = None
        self.menu = "&GEMAP SR1"

    def _resolve_icon(self):
        for rel_path in (
            os.path.join("resources", "icon.png"),
            os.path.join("resources", "agro_m1.png"),
            "icon.png",
        ):
            full_path = os.path.join(self.pdir, rel_path)
            if os.path.exists(full_path):
                return QIcon(full_path)
        return QIcon()

    def initGui(self):
        self.provider = GemapSR1Provider()
        QgsApplication.processingRegistry().addProvider(self.provider)

        self.action = QAction(
            self._resolve_icon(),
            "GEMAP SR1 v0.24.0 — Fluxo de Trabalho",
            self.iface.mainWindow(),
        )
        self.action.setObjectName("gemap_sr1_toggle_dock")
        self.action.setCheckable(True)
        self.action.triggered.connect(self.toggle_dock)
        self.iface.addPluginToMenu(self.menu, self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        if self.dock is not None:
            self.dock.cleanup()
            self.iface.removeDockWidget(self.dock)
            self.dock.close()
            self.dock.deleteLater()
            self.dock = None

        if self.action is not None:
            try:
                self.action.triggered.disconnect(self.toggle_dock)
            except TypeError:
                pass
            self.iface.removePluginMenu(self.menu, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None

        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

        try:
            from .processing.algorithms import clear_runtime_caches
            clear_runtime_caches()
        except Exception:
            pass

    def toggle_dock(self, checked=True):
        if self.dock is None:
            self.dock = GemapSR1DockWidget(self.iface)
            self.dock.visibilityChanged.connect(self._on_dock_visibility)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)

        if checked:
            self.dock.show()
            self.dock.raise_()
        else:
            self.dock.hide()

    def _on_dock_visibility(self, visible):
        if self.action is not None and self.action.isChecked() != visible:
            self.action.blockSignals(True)
            self.action.setChecked(visible)
            self.action.blockSignals(False)
        if not visible and self.dock is not None:
            self.dock.cleanup_map_tool()
