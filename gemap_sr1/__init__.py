# -*- coding: utf-8 -*-
def classFactory(iface):
    from .main import GemapSR1Plugin
    return GemapSR1Plugin(iface)
