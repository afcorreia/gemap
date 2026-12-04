# -*- coding: utf-8 -*-
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand
from qgis.core import QgsPointXY
from ..core.qt_compat import GEOM_POLYGON, mouse_event_pos


class FourPointCaptureTool(QgsMapToolEmitPoint):
    def __init__(self, canvas, on_complete, on_cancel=None):
        super().__init__(canvas)
        self.canvas = canvas
        self.on_complete = on_complete
        self.on_cancel = on_cancel
        self.points = []
        self.rb = QgsRubberBand(self.canvas, GEOM_POLYGON)
        self.rb.setColor(QColor(55, 58, 104, 90))
        self.rb.setStrokeColor(QColor(176, 40, 75, 255))
        self.rb.setWidth(2)

    def canvasPressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.cancel()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return

        pt = self.toMapCoordinates(mouse_event_pos(event))
        self.points.append(QgsPointXY(pt))
        self.rb.addPoint(pt, True)

        if len(self.points) == 4:
            pts_copy = list(self.points)
            self.reset_rubber_band()
            self.canvas.unsetMapTool(self)
            if self.on_complete:
                self.on_complete(pts_copy)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
        else:
            super().keyPressEvent(event)

    def cancel(self):
        self.reset_rubber_band()
        if self.canvas.mapTool() == self:
            self.canvas.unsetMapTool(self)
        if self.on_cancel:
            self.on_cancel()

    def reset_rubber_band(self):
        self.points = []
        if self.rb is not None:
            self.rb.reset(GEOM_POLYGON)

    def deactivate(self):
        self.reset_rubber_band()
        super().deactivate()
