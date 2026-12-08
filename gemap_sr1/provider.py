# -*- coding: utf-8 -*-
import os
from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon
from .core.version import PLUGIN_TITLE
from .processing.algorithms import (
    GemapFieldShape4PtsAlgorithm,
    GemapFieldShapeDimsAlgorithm,
    GemapFieldShapePolyAlgorithm,
    GemapUnifiedPipelineAlgorithm,
    GemapDJIThermalAlgorithm,
    GemapWeedsAlgorithm,
    GemapPrecomputedIndexAlgorithm,
    GemapStatisticalAnalysisAlgorithm,
    GemapFieldPlotAnalysisAlgorithm,
    GemapTimeSeriesAnalysisAlgorithm,
)


class GemapSR1Provider(QgsProcessingProvider):
    def loadAlgorithms(self):
        self.addAlgorithm(GemapFieldShape4PtsAlgorithm())
        self.addAlgorithm(GemapFieldShapeDimsAlgorithm())
        self.addAlgorithm(GemapFieldShapePolyAlgorithm())
        self.addAlgorithm(GemapUnifiedPipelineAlgorithm())
        self.addAlgorithm(GemapDJIThermalAlgorithm())
        self.addAlgorithm(GemapWeedsAlgorithm())
        self.addAlgorithm(GemapPrecomputedIndexAlgorithm())
        self.addAlgorithm(GemapStatisticalAnalysisAlgorithm())
        self.addAlgorithm(GemapFieldPlotAnalysisAlgorithm())
        self.addAlgorithm(GemapTimeSeriesAnalysisAlgorithm())

    def id(self):
        return "gemap_sr1"

    def name(self):
        return "GEMAP SR1 (Parcelas, Indices & Estatistica)"

    def longName(self):
        return f"{PLUGIN_TITLE} - Fenotipagem e Estatistica"

    def icon(self):
        p = os.path.dirname(__file__)
        for rel in (
            os.path.join("resources", "icon.png"),
            os.path.join("resources", "agro_m1.png"),
            "icon.png",
        ):
            ic = os.path.join(p, rel)
            if os.path.exists(ic):
                return QIcon(ic)
        return QIcon()
