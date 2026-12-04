# -*- coding: utf-8 -*-
from qgis.PyQt.QtGui import QPalette


def is_dark_theme(widget):
    bg = widget.palette().color(QPalette.ColorRole.Window)
    return bg.lightness() < 128


def step_box_stylesheet(accent_col, dark_mode=False):
    bg = "#252836" if dark_mode else "#F8FAFC"
    border = "#3E445B" if dark_mode else "#D5DEE4"
    return (
        f"QGroupBox {{"
        f"  background-color: {bg};"
        f"  border: 1px solid {border};"
        f"  border-left: 4px solid {accent_col};"
        f"  border-radius: 6px;"
        f"  margin-top: 10px;"
        f"  padding: 10px 8px 8px 8px;"
        f"  font-weight: bold;"
        f"}}"
        f"QGroupBox::title {{"
        f"  subcontrol-origin: margin;"
        f"  subcontrol-position: top left;"
        f"  left: 10px;"
        f"  padding: 0 4px;"
        f"}}"
    )


def action_btn_stylesheet(primary_col="#373A68"):
    return (
        f"QPushButton {{"
        f"  background-color: {primary_col};"
        f"  color: #FFFFFF;"
        f"  font-weight: bold;"
        f"  border-radius: 5px;"
        f"  padding: 6px 12px;"
        f"  border: none;"
        f"}}"
        f"QPushButton:hover {{"
        f"  background-color: #4A4E8A;"
        f"}}"
    )
