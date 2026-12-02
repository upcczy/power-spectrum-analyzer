"""Interactive, original-coordinate spectrum canvas (native Qt / PyQtGraph)."""
from __future__ import annotations

import math
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets


class SquarePlotHost(QtWidgets.QWidget):
    """Reserve a square desktop workspace without stretching spectrum pixels."""

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        canvas.setParent(self)
        self.setMinimumSize(310, 310)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        height = min(self.height(), self.width())
        # The y axis consumes more width than the x axis consumes height.
        # This small allowance leaves the image viewport approximately square.
        width = min(self.width(), height + 38)
        self.canvas.setGeometry((self.width() - width) // 2, (self.height() - height) // 2, width, height)


class SpectrumCanvas(pg.PlotWidget):
    peak_requested = QtCore.Signal(float, float)
    center_requested = QtCore.Signal(float, float)
    center_moved = QtCore.Signal(float, float)
    peak_moved = QtCore.Signal(int, float, float)
    cursor_moved = QtCore.Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent=parent, background="#101827")
        self.setObjectName("spectrumCanvas")
        self.getPlotItem().setMenuEnabled(False)
        self.showGrid(x=False, y=False)
        self.setLabel("bottom", "原始像素 x")
        self.setLabel("left", "原始像素 y")
        self.getViewBox().setAspectLocked(True)
        self.getViewBox().invertY(True)
        self.getViewBox().setMouseMode(pg.ViewBox.PanMode)
        for axis in ("left", "bottom"):
            self.getAxis(axis).setTextPen("#bac7d9")
            self.getAxis(axis).setPen("#65758c")
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.addItem(self.image_item)
        self._data = None
        self._mode = "browse"
        self._overlay = []
        self._targets = []
        self._block = False
        self._center = (0.0, 0.0)
        self._empty = pg.TextItem("导入 MRC 文件开始分析", color="#d6e1ef", anchor=(0.5, 0.5))
        self._empty.setFont(QtGui.QFont("Microsoft YaHei UI", 16))
        self.addItem(self._empty)
        self._empty.setPos(0, 0)
        self.scene().sigMouseClicked.connect(self._clicked)
        self.scene().sigMouseMoved.connect(self._moved)

    def set_mode(self, mode):
        self._mode = mode
        cursor = QtCore.Qt.CursorShape.CrossCursor if mode != "browse" else QtCore.Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(cursor)

    def set_spectrum(self, data, display_options=None, reset_view=True):
        self._data = np.asarray(data)
        self._empty.hide()
        self.update_display(display_options or {})
        h, w = self._data.shape
        self.image_item.setRect(QtCore.QRectF(-0.5, -0.5, w, h))
        if reset_view:
            self.getViewBox().setRange(xRange=(-0.5, w - 0.5), yRange=(-0.5, h - 0.5), padding=0.01)

    def update_display(self, options):
        if self._data is None:
            return
        img = np.asarray(self._data, dtype=np.float64)
        img = np.nan_to_num(img, nan=0.0, posinf=0.0, neginf=0.0)
        if options.get("log_scale", False):
            img = np.log1p(np.maximum(img - float(np.min(img)), 0))
        low = float(options.get("low_percentile", 0.5))
        high = float(options.get("high_percentile", 99.995))
        if high <= low:
            high = min(100.0, low + 0.1)
        levels = np.percentile(img, [low, high])
        if levels[1] <= levels[0]:
            levels[1] = levels[0] + 1
        self.image_item.setImage(img, autoLevels=False, levels=levels, autoDownsample=True)

    def fit_view(self):
        if self._data is not None:
            h, w = self._data.shape
            self.getViewBox().setRange(xRange=(-0.5, w - 0.5), yRange=(-0.5, h - 0.5), padding=0.01)

    def focus_reflections(self, config):
        if self._data is None or config is None:
            return
        angles = np.deg2rad(np.linspace(min(config.left_min, config.right_min) + config.axis_angle,
                                        max(config.left_max, config.right_max) + config.axis_angle, 240))
        radii = [max(0.0, min(config.bg_inner_min, config.r_min)),
                 max(config.bg_outer_max, config.r_max)]
        xx = np.concatenate([config.center_x + r * np.sin(angles) for r in radii])
        yy = np.concatenate([config.center_y - r * np.cos(angles) for r in radii])
        # Include a little context around the arc instead of the entire equator.
        span = max(float(np.ptp(xx)), float(np.ptp(yy)), 40.0) * 1.30
        cx, cy = (float(xx.min()) + float(xx.max())) / 2, (float(yy.min()) + float(yy.max())) / 2
        self.getViewBox().setRange(xRange=(cx - span/2, cx + span/2),
                                  yRange=(cy - span/2, cy + span/2), padding=0)

    def _clicked(self, event):
        if self._data is None or event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        if event.isAccepted():
            return
        if not self.sceneBoundingRect().contains(event.scenePos()):
            return
        p = self.getViewBox().mapSceneToView(event.scenePos())
        x, y = float(p.x()), float(p.y())
        h, w = self._data.shape
        if not (0 <= x < w and 0 <= y < h):
            return
        if self._mode == "peak":
            self.peak_requested.emit(x, y)
        elif self._mode == "center":
            self.center_requested.emit(x, y)

    def _moved(self, pos):
        if self._data is None or not self.sceneBoundingRect().contains(pos):
            return
        p = self.getViewBox().mapSceneToView(pos)
        self.cursor_moved.emit(float(p.x()), float(p.y()))

    def _clear_overlay(self):
        for item in self._overlay + self._targets:
            self.removeItem(item)
        self._overlay = []
        self._targets = []

    def _curve(self, x, y, color, width=1.4, dashed=False):
        pen = pg.mkPen(color, width=width)
        if dashed:
            pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        item = pg.PlotCurveItem(x=x, y=y, pen=pen)
        self.addItem(item, ignoreBounds=True)
        self._overlay.append(item)
        return item

    def update_annotations(self, center, peaks, selected=None, angle=None, config=None, show_roi=True):
        self._clear_overlay()
        if self._data is None:
            return
        self._center = tuple(center)
        cx, cy = center
        h, w = self._data.shape
        axis = float(getattr(config, "axis_angle", 0.0)) if config else 0.0
        t = math.radians(axis)
        extent = max(h, w) * 1.5
        self._curve([cx - extent * math.sin(t), cx + extent * math.sin(t)],
                    [cy + extent * math.cos(t), cy - extent * math.cos(t)], "#29b7cc", dashed=True)
        self._curve([cx - extent * math.cos(t), cx + extent * math.cos(t)],
                    [cy - extent * math.sin(t), cy + extent * math.sin(t)], "#29b7cc", dashed=True)
        if config and show_roi:
            aa = np.linspace(0, 2 * np.pi, 480)
            for r, color in [(config.r_min, "#dcae43"), (config.r_max, "#dcae43"),
                             (config.bg_inner_min, "#6a7f97"), (config.bg_inner_max, "#6a7f97"),
                             (config.bg_outer_min, "#6a7f97"), (config.bg_outer_max, "#6a7f97")]:
                self._curve(cx + r * np.sin(aa), cy - r * np.cos(aa), color, 0.85, True)
            for lo, hi in [(config.left_min, config.left_max), (config.right_min, config.right_max)]:
                ph = np.deg2rad(np.linspace(lo + axis, hi + axis, 80))
                self._curve(cx + config.r_min * np.sin(ph), cy - config.r_min * np.cos(ph), "#f4c260", 2.0)
                self._curve(cx + config.r_max * np.sin(ph), cy - config.r_max * np.cos(ph), "#f4c260", 2.0)
                for deg in (lo + axis, hi + axis):
                    p = math.radians(deg)
                    self._curve([cx + config.r_min * math.sin(p), cx + config.r_max * math.sin(p)],
                                [cy - config.r_min * math.cos(p), cy - config.r_max * math.cos(p)], "#f4c260", 1.6)
        selected = list(selected or [])
        palette = ["#ff6e55", "#ffca63", "#9e8aff", "#56d3a0", "#5eb7ff", "#ef87cf"]
        for i, peak in enumerate(peaks):
            color = palette[i % len(palette)]
            target = pg.TargetItem(pos=(peak.x, peak.y), size=15, symbol="o", pen=pg.mkPen(color, width=2),
                                   brush=pg.mkBrush(0, 0, 0, 0), movable=True, label=peak.label,
                                   labelOpts={"color": color, "offset": (10, -12)})
            target.setZValue(25)
            target.sigPositionChangeFinished.connect(lambda item, idx=i: self._peak_finished(idx, item))
            self.addItem(target)
            self._targets.append(target)
        if len(selected) == 2 and all(0 <= i < len(peaks) for i in selected):
            for idx in selected:
                pk = peaks[idx]
                self._curve([cx, pk.x], [cy, pk.y], "#ffb74d", 2.1)
            if angle is not None:
                ps = [peaks[i] for i in selected]
                ph = [math.atan2(pk.x - cx, cy - pk.y) for pk in ps]
                diff = (ph[1] - ph[0] + math.pi) % (2 * math.pi) - math.pi
                radius = max(15.0, min(math.hypot(pk.x - cx, pk.y - cy) for pk in ps) * 0.3)
                aa = ph[0] + np.linspace(0, diff, 60)
                self._curve(cx + radius * np.sin(aa), cy - radius * np.cos(aa), "#ffb74d", 2.0)
                mid = ph[0] + diff / 2
                label = pg.TextItem(f"{angle:.2f}°", color="#ffb74d", anchor=(0.5, 0.5))
                label.setFont(QtGui.QFont("Segoe UI", 12, QtGui.QFont.Weight.Bold))
                label.setPos(cx + radius * 1.3 * math.sin(mid), cy - radius * 1.3 * math.cos(mid))
                label.setZValue(30)
                self.addItem(label)
                self._overlay.append(label)
        target = pg.TargetItem(pos=(cx, cy), size=19, symbol="+", pen=pg.mkPen("#30d0df", width=2.4),
                               movable=True, label="O", labelOpts={"color": "#30d0df", "offset": (10, 10)})
        target.setZValue(30)
        target.sigPositionChangeFinished.connect(self._center_finished)
        self.addItem(target)
        self._targets.append(target)

    def _peak_finished(self, index, target):
        p = target.pos()
        self.peak_moved.emit(index, float(p.x()), float(p.y()))

    def _center_finished(self, target):
        p = target.pos()
        self.center_moved.emit(float(p.x()), float(p.y()))
