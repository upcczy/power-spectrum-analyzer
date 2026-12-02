"""Native Windows UI for calibrated average-power-spectrum measurements."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import math
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import __version__
from .canvas import SpectrumCanvas, SquarePlotHost
from .models import Peak, AnalysisConfig
from .io import load_spectrum, read_cs
from .core import peak_metrics, angle_between, snap_peak, analyze_arcs
from .exports import export_figure, export_csv, save_project, load_project


METHODS = {"local_fit": "局部峰拟合", "centroid": "弧段强度重心", "pixel_max": "最高像素", "manual": "手动选峰"}


class WheelSafeDoubleSpinBox(QtWidgets.QDoubleSpinBox):
    """Keep scrolling a settings page from silently editing numeric inputs."""

    def wheelEvent(self, event):
        event.ignore()


class WheelSafeSpinBox(QtWidgets.QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


class WheelSafeComboBox(QtWidgets.QComboBox):
    def wheelEvent(self, event):
        event.ignore()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"平均功率谱分析器 · APS Analyzer {__version__}")
        self.resize(1440, 820)
        self.setMinimumSize(1080, 640)
        screen = QtWidgets.QApplication.primaryScreen()
        if screen:
            available = screen.availableGeometry()
            self.resize(min(1440, available.width() - 30), min(820, available.height() - 45))
            self.move(available.center() - self.rect().center())
        self.setAcceptDrops(True)
        self.spectrum = None
        self.peaks = []
        self.result = None
        self.center = (0.0, 0.0)
        self.current_entry = None
        self._loading = False
        self._table_updating = False
        self._profile_lines = []
        self._last_dir = str(Path.home())
        self._build()
        self._style()
        self._set_ready(False)

    def _build(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(12, 10, 12, 8)
        layout.setSpacing(8)
        header = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("平均功率谱分析器")
        title.setObjectName("appTitle")
        subtitle = QtWidgets.QLabel("本地文件 · 倒空间标定 · 反射峰与夹角")
        subtitle.setObjectName("subTitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch()
        for text, slot, name in [("打开 MRC", self.open_mrc_dialog, "openMrcButton"),
                                  ("载入项目", self.open_project_dialog, "openProjectButton"),
                                  ("保存项目", self.save_project_dialog, "saveProjectButton")]:
            b = QtWidgets.QPushButton(text)
            b.setObjectName(name)
            b.clicked.connect(slot)
            header.addWidget(b)
            if name == "saveProjectButton":
                self.save_project_btn = b
        self.export_btn = QtWidgets.QPushButton("导出图表 ▾")
        self.export_btn.setObjectName("exportButton")
        menu = QtWidgets.QMenu(self)
        menu.addAction("标注图 PNG…", lambda: self.export_image_dialog("png"))
        menu.addAction("矢量图 SVG…", lambda: self.export_image_dialog("svg"))
        menu.addAction("测量表 CSV…", self.export_csv_dialog)
        self.export_btn.setMenu(menu)
        header.addWidget(self.export_btn)
        layout.addLayout(header)

        help_label = QtWidgets.QLabel("① 打开 MRC / CS 文件　② 核对标定与原点　③ 手动点选两峰，或运行弧峰分析　④ 导出结果")
        help_label.setObjectName("workflow")
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        layout.addWidget(split, 1)
        self.settings_tabs = QtWidgets.QTabWidget()
        self.settings_tabs.setObjectName("settingsTabs")
        self.settings_tabs.setMinimumWidth(285)
        self.settings_tabs.setMaximumWidth(355)
        split.addWidget(self.settings_tabs)
        self._build_file_tab()
        self._build_analysis_tab()
        self._build_display_tab()

        top = QtWidgets.QWidget()
        top_layout = QtWidgets.QVBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(7)
        tools = QtWidgets.QHBoxLayout()
        self.mode_group = QtWidgets.QButtonGroup(self)
        self.mode_buttons = {}
        for text, mode in [("浏览", "browse"), ("设置原点", "center"), ("加峰", "peak")]:
            b = QtWidgets.QPushButton(text)
            b.setCheckable(True)
            b.setObjectName({"browse": "browseModeButton", "center": "centerModeButton", "peak": "addPeakModeButton"}[mode])
            b.clicked.connect(lambda checked=False, m=mode: self._set_mode(m))
            self.mode_group.addButton(b)
            self.mode_buttons[mode] = b
            tools.addWidget(b)
        self.mode_buttons["browse"].setChecked(True)
        self.quick_analyze_btn = QtWidgets.QPushButton("运行分析")
        self.quick_analyze_btn.setObjectName("quickAnalyzeButton")
        self.quick_analyze_btn.clicked.connect(self.run_analysis)
        tools.addWidget(self.quick_analyze_btn)
        tools.addStretch()
        region = QtWidgets.QPushButton("反射区域")
        region.setObjectName("reflectionRegionButton")
        region.setToolTip("放大信号环带和左右角窗口附近，便于检查弧峰")
        region.clicked.connect(lambda: self.canvas.focus_reflections(self._config()))
        tools.addWidget(region)
        fit = QtWidgets.QPushButton("全图")
        fit.setObjectName("fitViewButton")
        fit.clicked.connect(lambda: self.canvas.fit_view())
        tools.addWidget(fit)
        top_layout.addLayout(tools)
        self.canvas = SpectrumCanvas()
        self.canvas.setMinimumSize(300, 300)
        self.canvas.peak_requested.connect(self.add_peak_at)
        self.canvas.center_requested.connect(self.set_center)
        self.canvas.center_moved.connect(self.set_center)
        self.canvas.peak_moved.connect(self.move_peak)
        self.canvas.cursor_moved.connect(self._cursor)
        self.canvas_host = SquarePlotHost(self.canvas)
        top_layout.addWidget(self.canvas_host, 1)
        self.canvas_hint = QtWidgets.QLabel("1:1 等比例 · 滚轮缩放 / 拖动平移 · 原点与峰标记可拖动")
        self.canvas_hint.setWordWrap(True)
        self.canvas_hint.setObjectName("muted")
        top_layout.addWidget(self.canvas_hint)
        split.addWidget(top)

        lower = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        lower.setObjectName("resultsSplitter")
        lower.setMinimumWidth(300)
        lower.setMaximumWidth(430)
        split.addWidget(lower)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([300, 710, 360])
        profile_panel = QtWidgets.QWidget()
        pp = QtWidgets.QVBoxLayout(profile_panel)
        pp.setContentsMargins(4, 0, 0, 0)
        pp.addWidget(QtWidgets.QLabel("角向强度剖面"))
        self.profile = pg.PlotWidget(background="w")
        self.profile.setObjectName("angularProfile")
        self.profile.setLabel("bottom", "相对子午线角度", units="°")
        self.profile.setLabel("left", "背景扣除后强度", units="a.u.")
        self.profile.showGrid(x=True, y=True, alpha=0.15)
        self.profile.addLegend(offset=(6, 6), labelTextSize="8pt")
        for axis_name in ("bottom", "left"):
            self.profile.getAxis(axis_name).enableAutoSIPrefix(False)
        self.profile.setXRange(-30, 30, padding=0)
        self.profile.setYRange(0, 1, padding=0)
        self.profile.setMinimumHeight(170)
        pp.addWidget(self.profile, 1)
        self.profile_note = QtWidgets.QLabel("运行弧峰分析后显示原始剖面、平滑曲线和测得方向。")
        self.profile_note.setObjectName("muted")
        self.profile_note.setWordWrap(True)
        pp.addWidget(self.profile_note)
        lower.addWidget(profile_panel)
        measure_panel = QtWidgets.QWidget()
        mp = QtWidgets.QVBoxLayout(measure_panel)
        mp.setContentsMargins(4, 8, 0, 0)
        result_row = QtWidgets.QHBoxLayout()
        result_row.addWidget(QtWidgets.QLabel("两峰角分离"))
        self.angle_label = QtWidgets.QLabel("—")
        self.angle_label.setObjectName("angleValue")
        result_row.addWidget(self.angle_label)
        result_row.addStretch()
        mp.addLayout(result_row)
        self.peak_table = QtWidgets.QTableWidget(0, 6)
        self.peak_table.setObjectName("peakTable")
        self.peak_table.setHorizontalHeaderLabels(["峰", "x", "y", "f / Å⁻¹", "d / Å", "角 / °"])
        self.peak_table.setAlternatingRowColors(True)
        self.peak_table.setMinimumHeight(150)
        self.peak_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.peak_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.peak_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.peak_table.verticalHeader().hide()
        # Size each measurement column by its content; equal-width stretching
        # clipped calibrated frequencies in the default narrow results pane.
        self.peak_table.horizontalHeader().setMinimumSectionSize(30)
        self.peak_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.peak_table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.peak_table.itemSelectionChanged.connect(self._selection_changed)
        mp.addWidget(self.peak_table, 1)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Ctrl 选择两行测角"))
        row.addStretch()
        self.delete_btn = QtWidgets.QPushButton("移除选中标记")
        self.delete_btn.setObjectName("removePeaksButton")
        self.delete_btn.clicked.connect(self.remove_selected)
        row.addWidget(self.delete_btn)
        mp.addLayout(row)
        lower.addWidget(measure_panel)
        lower.setStretchFactor(0, 3)
        lower.setStretchFactor(1, 2)
        lower.setSizes([340, 230])
        self.status = QtWidgets.QLabel("就绪 · 可拖入 MRC 与对应 CS 文件")
        self.status.setObjectName("statusMessage")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.statusBar().setSizeGripEnabled(True)

    @staticmethod
    def _scroll_body():
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        body = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(body)
        box.setContentsMargins(12, 14, 12, 12)
        box.setSpacing(12)
        scroll.setWidget(body)
        return scroll, body, box

    def _build_file_tab(self):
        scroll, body, box = self._scroll_body()
        self.settings_tabs.addTab(scroll, "文件 / 手动")
        box.addWidget(QtWidgets.QLabel("数据文件"))
        self.file_list = QtWidgets.QListWidget()
        self.file_list.setObjectName("fileList")
        self.file_list.setMinimumHeight(100)
        self.file_list.setMaximumHeight(160)
        self.file_list.currentItemChanged.connect(self._entry_selected)
        box.addWidget(self.file_list)
        buttons = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("添加 MRC…")
        add.clicked.connect(self.open_mrc_dialog)
        self.cs_btn = QtWidgets.QPushButton("关联 CS…")
        self.cs_btn.setObjectName("attachCsButton")
        self.cs_btn.clicked.connect(self.open_cs_dialog)
        buttons.addWidget(add)
        buttons.addWidget(self.cs_btn)
        box.addLayout(buttons)
        self.file_meta = QtWidgets.QLabel("尚未导入文件")
        self.file_meta.setWordWrap(True)
        self.file_meta.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.file_meta.setObjectName("metadataLabel")
        box.addWidget(self.file_meta)
        self.record_combo = WheelSafeComboBox()
        self.record_combo.setObjectName("csRecordCombo")
        self.record_combo.currentIndexChanged.connect(self._record_changed)
        box.addWidget(self.record_combo)
        frame_row = QtWidgets.QHBoxLayout()
        frame_row.addWidget(QtWidgets.QLabel("MRC 帧 / slice"))
        self.slice_spin = WheelSafeSpinBox()
        self.slice_spin.setObjectName("sliceSpin")
        self.slice_spin.setRange(0, 0)
        self.slice_spin.valueChanged.connect(self._slice_changed)
        frame_row.addWidget(self.slice_spin)
        box.addLayout(frame_row)
        group = QtWidgets.QGroupBox("倒空间标定")
        form = QtWidgets.QFormLayout(group)
        self.calibration_label = QtWidgets.QLabel("未标定")
        self.calibration_label.setObjectName("calibrationStatus")
        self.calibration_label.setWordWrap(True)
        form.addRow(self.calibration_label)
        self.spacing_spin = WheelSafeDoubleSpinBox()
        self.spacing_spin.setObjectName("spacingSpin")
        self.spacing_spin.setDecimals(11)
        self.spacing_spin.setRange(0, 100)
        self.spacing_spin.setSingleStep(0.00001)
        self.spacing_spin.setSpecialValueText("未设置")
        form.addRow("Δf (Å⁻¹ / px)", self.spacing_spin)
        apply = QtWidgets.QPushButton("使用手动标定")
        apply.setObjectName("applyCalibrationButton")
        apply.clicked.connect(self.apply_manual_calibration)
        form.addRow(apply)
        tip = QtWidgets.QLabel("填写倒空间步长。MRC 头中的实空间像素大小不会被当作频率标定。")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        form.addRow(tip)
        box.addWidget(group)
        center_group = QtWidgets.QGroupBox("零频原点（原始像素）")
        cf = QtWidgets.QFormLayout(center_group)
        self.center_x = self._spin(-1e6, 1e6, 3, 1)
        self.center_x.setObjectName("centerXSpin")
        self.center_y = self._spin(-1e6, 1e6, 3, 1)
        self.center_y.setObjectName("centerYSpin")
        cf.addRow("x₀", self.center_x)
        cf.addRow("y₀", self.center_y)
        center_apply = QtWidgets.QPushButton("应用原点")
        center_apply.clicked.connect(lambda: self.set_center(self.center_x.value(), self.center_y.value()))
        cf.addRow(center_apply)
        center_reset = QtWidgets.QPushButton("恢复图像中心")
        center_reset.clicked.connect(self.reset_center)
        cf.addRow(center_reset)
        box.addWidget(center_group)
        self.snap_check = QtWidgets.QCheckBox("手动点峰时吸附邻近最高像素")
        self.snap_check.setChecked(True)
        box.addWidget(self.snap_check)
        snap_row = QtWidgets.QHBoxLayout()
        snap_row.addWidget(QtWidgets.QLabel("吸附半径 / px"))
        self.snap_radius = WheelSafeSpinBox()
        self.snap_radius.setRange(0, 30)
        self.snap_radius.setValue(5)
        snap_row.addWidget(self.snap_radius)
        box.addLayout(snap_row)
        box.addStretch()

    @staticmethod
    def _spin(low, high, decimals=2, step=1):
        s = WheelSafeDoubleSpinBox()
        s.setRange(low, high)
        s.setDecimals(decimals)
        s.setSingleStep(step)
        s.setKeyboardTracking(False)
        return s

    def _build_analysis_tab(self):
        scroll, body, box = self._scroll_body()
        self.settings_tabs.addTab(scroll, "弧峰分析")
        desc = QtWidgets.QLabel("在选定环带与左右角窗内分析反射。灰线是背景带，金色是信号区域。")
        desc.setWordWrap(True)
        box.addWidget(desc)
        self.method_combo = WheelSafeComboBox()
        self.method_combo.setObjectName("methodCombo")
        for key in ("local_fit", "centroid", "pixel_max"):
            self.method_combo.addItem(METHODS[key], key)
        self.method_combo.currentIndexChanged.connect(self._config_changed)
        box.addWidget(self.method_combo)
        self.config_spins = {}
        group = QtWidgets.QGroupBox("信号环带和背景（像素半径）")
        form = QtWidgets.QFormLayout(group)
        defaults = [("r_min", "信号内半径", 235), ("r_max", "信号外半径", 248),
                    ("bg_inner_min", "内背景起点", 225), ("bg_inner_max", "内背景终点", 232),
                    ("bg_outer_min", "外背景起点", 252), ("bg_outer_max", "外背景终点", 259)]
        for key, label, value in defaults:
            s = self._spin(0, 100000, 2, 1)
            s.setValue(value)
            s.setObjectName(key + "Spin")
            s.valueChanged.connect(self._config_changed)
            self.config_spins[key] = s
            form.addRow(label, s)
        preset = QtWidgets.QPushButton("按标定建议约 4.8 Å 初始区域")
        preset.setObjectName("presetRoiButton")
        preset.clicked.connect(self.preset_roi)
        form.addRow(preset)
        preset_tip = QtWidgets.QLabel("仅为初始选区；请在图上核对反射位置。")
        preset_tip.setObjectName("muted")
        preset_tip.setWordWrap(True)
        form.addRow(preset_tip)
        box.addWidget(group)
        ag = QtWidgets.QGroupBox("角窗和峰位计算")
        af = QtWidgets.QFormLayout(ag)
        angles = [("left_min", "左角窗起点 / °", -21), ("left_max", "左角窗终点 / °", -6),
                  ("right_min", "右角窗起点 / °", 6), ("right_max", "右角窗终点 / °", 21),
                  ("axis_angle", "子午线旋转 / °", 0), ("smoothing_sigma", "平滑 σ / °", 0.5),
                  ("fit_half_width", "局部拟合半宽 / °", 0.4)]
        for key, label, value in angles:
            s = self._spin(-180 if key not in ("smoothing_sigma", "fit_half_width") else 0, 180, 2, 0.1)
            s.setValue(value)
            s.setObjectName(key + "Spin")
            s.valueChanged.connect(self._config_changed)
            self.config_spins[key] = s
            af.addRow(label, s)
        box.addWidget(ag)
        self.show_roi = QtWidgets.QCheckBox("在谱图上显示分析选区")
        self.show_roi.setChecked(True)
        self.show_roi.toggled.connect(self._refresh_annotations)
        box.addWidget(self.show_roi)
        self.analyze_btn = QtWidgets.QPushButton("运行弧峰分析")
        self.analyze_btn.setObjectName("analyzeButton")
        self.analyze_btn.clicked.connect(self.run_analysis)
        self.analyze_btn.setMinimumHeight(42)
        box.addWidget(self.analyze_btn)
        foot = QtWidgets.QLabel("分析会用两个结果峰更新当前标记。角分离是倒空间测量值，不自动赋予 helical twist 或内外层归属。")
        foot.setWordWrap(True)
        foot.setObjectName("muted")
        box.addWidget(foot)
        box.addStretch()

    def _build_display_tab(self):
        scroll, body, box = self._scroll_body()
        self.settings_tabs.addTab(scroll, "显示")
        desc = QtWidgets.QLabel("以下设置仅改变显示和导出对比度，所有计算始终使用原始数据。")
        desc.setWordWrap(True)
        box.addWidget(desc)
        form = QtWidgets.QFormLayout()
        self.low_percentile = self._spin(0, 99.9, 2, 0.1)
        self.high_percentile = self._spin(0.1, 100, 3, 0.005)
        self.low_percentile.setValue(0.5)
        self.high_percentile.setValue(99.995)
        form.addRow("低端百分位", self.low_percentile)
        form.addRow("高端百分位", self.high_percentile)
        self.log_check = QtWidgets.QCheckBox("对数显示")
        form.addRow(self.log_check)
        box.addLayout(form)
        reset = QtWidgets.QPushButton("恢复推荐对比度")
        reset.clicked.connect(self._reset_display)
        box.addWidget(reset)
        self.low_percentile.valueChanged.connect(self._display_changed)
        self.high_percentile.valueChanged.connect(self._display_changed)
        self.log_check.toggled.connect(self._display_changed)
        info = QtWidgets.QLabel("坐标约定\n• x 向右，原始 y 向下，均从 0 开始\n• 方向角以向上子午线为 0°\n• 正方向为顺时针\n• f 使用 cycles/Å，d = 1/f\n• .cs 标定的是倒空间步长")
        info.setWordWrap(True)
        info.setObjectName("coordinateInfo")
        box.addWidget(info)
        box.addStretch()

    def _style(self):
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #f5f7fb; color: #24344b; font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 12px; }
            QLabel#appTitle { font-size: 21px; font-weight: 700; color: #16334e; }
            QLabel#subTitle { color: #6c7d91; padding-left: 8px; }
            QLabel#workflow { background: #e9f1fb; color: #345a7c; border-radius: 7px; padding: 7px 10px; }
            QLabel#statusMessage { background: #edf2f8; color: #4d647e; border-radius: 6px; padding: 6px 8px; }
            QLabel#muted { color: #758398; font-size: 11px; }
            QLabel#angleValue { font-size: 25px; font-weight: 700; color: #117b94; padding-left: 10px; }
            QLabel#calibrationStatus { color: #176d83; font-weight: 600; }
            QLabel#metadataLabel { color: #64758d; font-size: 11px; padding: 3px; }
            QLabel#coordinateInfo { background: #edf2f8; padding: 12px; border-radius: 7px; line-height: 1.5; }
            QGroupBox { border: 1px solid #dce4ee; border-radius: 8px; margin-top: 12px; padding-top: 12px; background: #ffffff; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #52677f; }
            QPushButton { background: #ffffff; border: 1px solid #ced9e5; border-radius: 6px; padding: 7px 10px; min-height: 18px; }
            QPushButton:hover { background: #e9f2fc; border-color: #8db7df; }
            QPushButton:checked { background: #dbeefd; border-color: #4097d4; color: #12689f; }
            QPushButton:disabled { color: #a6b1bf; background: #eef1f5; border-color: #e0e5ec; }
            QPushButton#openMrcButton, QPushButton#analyzeButton, QPushButton#quickAnalyzeButton { background: #167cb1; color: white; font-weight: 600; border-color: #167cb1; }
            QPushButton#openMrcButton:hover, QPushButton#analyzeButton:hover, QPushButton#quickAnalyzeButton:hover { background: #116b9b; }
            QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox { background: white; border: 1px solid #d6e0eb; border-radius: 5px; padding: 5px; min-height: 20px; }
            QListWidget, QTableWidget { background: white; alternate-background-color: #f3f7fc; border: 1px solid #dce4ee; border-radius: 6px; gridline-color: #edf1f6; }
            QTableWidget::item { padding: 4px; }
            QTableWidget::item:selected, QListWidget::item:selected { background: #dbeefa; color: #194a6d; }
            QHeaderView::section { background: #eaf0f7; color: #526980; border: none; border-bottom: 1px solid #dbe3ed; padding: 7px 4px; }
            QTabWidget::pane { border: 1px solid #dce4ee; border-radius: 7px; background: white; }
            QTabBar::tab { background: #e9eef5; padding: 9px 11px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }
            QTabBar::tab:selected { background: white; color: #1675aa; font-weight: 600; }
            QSplitter::handle { background: #e0e7f0; border-radius: 2px; }
            QMenu { background: white; border: 1px solid #d6e0eb; padding: 4px; }
            QMenu::item { padding: 8px 24px; }
            QMenu::item:selected { background: #e8f2fc; }
            QScrollArea { border: none; }
        """)

    def _set_ready(self, ready):
        self.cs_btn.setEnabled(ready)
        self.analyze_btn.setEnabled(ready)
        self.quick_analyze_btn.setEnabled(ready)
        self.export_btn.setEnabled(ready)
        self.save_project_btn.setEnabled(ready)
        self.delete_btn.setEnabled(ready)
        for b in self.mode_buttons.values():
            b.setEnabled(ready)

    def _say(self, message, error=False):
        self.status.setText(message)
        self.status.setStyleSheet("color: #ad352d; background: #fff0ed;" if error else "")

    def open_mrc_dialog(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "打开平均功率谱", self._last_dir, "MRC 功率谱 (*.mrc *.mrcs *.map);;所有文件 (*)")
        if paths:
            self._last_dir = str(Path(paths[0]).parent)
            self.open_paths(paths)

    def open_cs_dialog(self):
        if self.spectrum is None:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "关联功率谱标定 CS", str(Path(self.spectrum.mrc_path).parent), "CryoSPARC 元数据 (*.cs);;所有文件 (*)")
        if path:
            self.open_paths([path])

    def open_paths(self, paths):
        paths = [str(Path(p).resolve()) for p in paths]
        mrcs = [p for p in paths if Path(p).suffix.lower() in (".mrc", ".mrcs", ".map")]
        css = [p for p in paths if Path(p).suffix.lower() == ".cs"]
        jsons = [p for p in paths if Path(p).suffix.lower() == ".json"]
        if jsons and not mrcs and not css:
            self.load_project_file(jsons[0])
            return
        if mrcs:
            first = None
            for path in mrcs:
                existing = next((self.file_list.item(i) for i in range(self.file_list.count()) if self.file_list.item(i).data(QtCore.Qt.ItemDataRole.UserRole)["mrc_path"] == path), None)
                cs = next((c for c in css if Path(c).stem == Path(path).stem), None)
                adjacent = Path(path).with_suffix(".cs")
                if cs is None and adjacent.is_file():
                    cs = str(adjacent)
                if existing:
                    if cs:
                        entry = existing.data(QtCore.Qt.ItemDataRole.UserRole)
                        entry["cs_path"] = cs
                        existing.setData(QtCore.Qt.ItemDataRole.UserRole, entry)
                    item = existing
                else:
                    item = QtWidgets.QListWidgetItem(Path(path).name)
                    item.setToolTip(path)
                    item.setData(QtCore.Qt.ItemDataRole.UserRole, {"mrc_path": path, "cs_path": cs, "record_index": 0, "slice_index": 0})
                    self.file_list.addItem(item)
                if first is None:
                    first = item
            if self.file_list.currentItem() is first:
                self._load_entry(first.data(QtCore.Qt.ItemDataRole.UserRole))
            else:
                self.file_list.setCurrentItem(first)
            return
        if css:
            if self.current_entry is None:
                ref = None
                try:
                    records = read_cs(css[0])
                    if records:
                        ref = Path(css[0]).parent / Path(records[0]["file_ref"]).name
                except Exception as exc:
                    self._say(f"CS 读取失败：{exc}", True)
                    return
                if ref and ref.is_file():
                    self.open_paths([str(ref), css[0]])
                else:
                    self._say("已找到 CS。请先打开对应 MRC，再关联该 CS 文件。", True)
            else:
                entry = dict(self.current_entry)
                entry["cs_path"] = css[0]
                entry["record_index"] = 0
                succeeded = self._load_entry(entry)
                if self.file_list.currentItem() and succeeded:
                    self.file_list.currentItem().setData(QtCore.Qt.ItemDataRole.UserRole, entry)
            return
        self._say("请选择 MRC 功率谱文件，或拖入 MRC 与对应 CS。", True)

    def _entry_selected(self, current, previous):
        if current and not self._loading:
            self._load_entry(current.data(QtCore.Qt.ItemDataRole.UserRole))

    def _load_entry(self, entry, preserve=False):
        self._loading = True
        succeeded = False
        try:
            spec = load_spectrum(entry["mrc_path"], entry.get("cs_path"), record_index=entry.get("record_index", 0),
                                 slice_index=entry.get("slice_index", 0), manual_spacing=entry.get("manual_spacing"))
            self.spectrum = spec
            self.current_entry = dict(entry)
            self.peaks = []
            self._invalidate_result()
            self.center = (spec.data.shape[1] // 2, spec.data.shape[0] // 2)
            self.center_x.setValue(self.center[0])
            self.center_y.setValue(self.center[1])
            self.spacing_spin.setValue(float(spec.spacing or 0))
            self.record_combo.clear()
            if entry.get("cs_path"):
                for record in read_cs(entry["cs_path"]):
                    self.record_combo.addItem(f"CS 记录 {record['index']} · slice {record['slice_index']}", record["index"])
                self.record_combo.setCurrentIndex(int(entry.get("record_index", 0)))
            else:
                self.record_combo.addItem("未关联 CS；可手动标定", 0)
            self.slice_spin.setRange(0, int(spec.metadata.get("nz", 1)) - 1)
            self.slice_spin.setValue(int(spec.slice_index))
            self.slice_spin.setEnabled(not bool(entry.get("cs_path")) and int(spec.metadata.get("nz", 1)) > 1)
            self.canvas.set_spectrum(spec.data, self._display_options())
            self._refresh_meta()
            self._refresh_peak_table()
            self._set_ready(True)
            succeeded = True
            item = self.file_list.currentItem()
            if item and item.data(QtCore.Qt.ItemDataRole.UserRole).get("mrc_path") == entry["mrc_path"]:
                item.setData(QtCore.Qt.ItemDataRole.UserRole, dict(entry))
            self._say(f"已载入 {Path(spec.mrc_path).name} · {spec.data.shape[1]} × {spec.data.shape[0]} · " + ("标定已就绪，可选峰或运行分析" if spec.spacing else "尚未标定；角度可测，频率与间距需先标定"))
        except Exception as exc:
            self._say(f"载入失败：{exc}", True)
        finally:
            self._loading = False
        self._refresh_annotations()
        return succeeded

    def _refresh_meta(self):
        if self.spectrum is None:
            return
        s = self.spectrum
        self.file_meta.setText(f"{Path(s.mrc_path).name}\n{s.data.shape[1]} × {s.data.shape[0]} · slice {s.slice_index}\n模板 UID：{s.template_uid or '未提供'}\nCS：{Path(s.cs_path).name if s.cs_path else '未关联'}")
        self.file_meta.setToolTip(s.mrc_path + ("\n" + s.cs_path if s.cs_path else ""))
        if s.spacing:
            self.calibration_label.setText(f"{s.calibration_source}\nΔf = {s.spacing:.10g} Å⁻¹ / px")
        else:
            self.calibration_label.setText("未标定 · 频率与间距暂不计算")

    def _record_changed(self, index):
        if self._loading or self.current_entry is None or not self.current_entry.get("cs_path"):
            return
        entry = dict(self.current_entry)
        entry["record_index"] = int(self.record_combo.currentData() or 0)
        self._load_entry(entry)

    def _slice_changed(self, value):
        if self._loading or self.current_entry is None or self.current_entry.get("cs_path"):
            return
        entry = dict(self.current_entry)
        entry["slice_index"] = value
        self._load_entry(entry)

    def apply_manual_calibration(self):
        if self.spectrum is None:
            return
        v = self.spacing_spin.value()
        if not math.isfinite(v) or v <= 0:
            self._say("倒空间采样间隔必须是大于 0 的数值，单位 Å⁻¹ / px。", True)
            return
        self.spectrum.spacing = v
        self.spectrum.calibration_source = "手动标定"
        self._invalidate_result()
        self.current_entry["manual_spacing"] = v
        if self.file_list.currentItem():
            self.file_list.currentItem().setData(QtCore.Qt.ItemDataRole.UserRole, dict(self.current_entry))
        self._refresh_meta()
        self._refresh_peak_table()
        self._say(f"已使用手动标定 Δf = {v:.10g} Å⁻¹ / px")

    def _set_mode(self, mode):
        self.canvas.set_mode(mode)
        self.mode_buttons[mode].setChecked(True)
        hints = {"browse": "浏览模式 · 滚轮缩放，拖动画面平移", "center": "请点击零频中心；也可拖动青色原点标记", "peak": "请依次点击反射峰；新标记可继续拖动，表中选两行测角"}
        self._say(hints[mode])

    def _invalidate_result(self):
        self.result = None
        if hasattr(self, "profile"):
            self.profile.clear()
            self.profile_note.setText("运行弧峰分析后显示原始剖面、平滑曲线和测得方向。")

    def set_center(self, x, y):
        if self.spectrum is None:
            return
        h, w = self.spectrum.data.shape
        if not (0 <= x < w and 0 <= y < h):
            self._say("原点必须位于图像范围内。", True)
            self._refresh_annotations()
            return
        self.center = (float(x), float(y))
        self.center_x.setValue(x)
        self.center_y.setValue(y)
        self._invalidate_result()
        self._refresh_peak_table()
        self._say(f"原点已设为 ({x:.3f}, {y:.3f})；原有拟合已清除，可重新分析。")

    def reset_center(self):
        if self.spectrum is not None:
            h, w = self.spectrum.data.shape
            self.set_center(w // 2, h // 2)

    def add_peak_at(self, x, y):
        if self.spectrum is None:
            return
        if self.snap_check.isChecked():
            x, y = snap_peak(self.spectrum.data, x, y, radius=self.snap_radius.value())
        self._invalidate_result()
        self.peaks.append(Peak(f"P{len(self.peaks) + 1}", float(x), float(y), "manual"))
        self._refresh_peak_table(select_last=True)
        self._say(f"已添加 {self.peaks[-1].label}，坐标 ({x:.2f}, {y:.2f})")

    def move_peak(self, index, x, y):
        if self.spectrum is None or not 0 <= index < len(self.peaks):
            return
        h, w = self.spectrum.data.shape
        if not (0 <= x < w and 0 <= y < h):
            self._say("峰位置必须在图像范围内。", True)
            self._refresh_annotations()
            return
        self.peaks[index].x = float(x)
        self.peaks[index].y = float(y)
        self.peaks[index].method = "manual"
        self._invalidate_result()
        self._refresh_peak_table()

    def _selected_rows(self):
        return sorted({i.row() for i in self.peak_table.selectionModel().selectedRows()})

    def _refresh_peak_table(self, select_last=False):
        if not hasattr(self, "peak_table"):
            return
        previous = self._selected_rows()
        self._table_updating = True
        self.peak_table.setRowCount(len(self.peaks))
        for i, peak in enumerate(self.peaks):
            m = peak_metrics(peak, self.center, self.spectrum.spacing if self.spectrum else None)
            values = [peak.label, f"{peak.x:.2f}", f"{peak.y:.2f}",
                      "—" if m["f_radial"] is None else f"{m['f_radial']:.5f}",
                      "—" if m["d"] is None else f"{m['d']:.3f}", f"{m['angle']:.2f}"]
            full_values = [peak.label, peak.x, peak.y, m["f_radial"], m["d"], m["angle"]]
            for col, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                full_value = "未标定" if full_values[col] is None else str(full_values[col])
                heading = self.peak_table.horizontalHeaderItem(col).text()
                item.setToolTip(f"{heading}：{full_value}\n显示值：{value}\n{METHODS.get(peak.method, peak.method)}\n原始坐标从 0 计数")
                self.peak_table.setItem(i, col, item)
        self.peak_table.resizeColumnsToContents()
        self.peak_table.clearSelection()
        select = list(range(len(self.peaks))) if len(self.peaks) <= 2 else ([len(self.peaks) - 2, len(self.peaks) - 1] if select_last else [r for r in previous if r < len(self.peaks)])
        for row in select:
            self.peak_table.selectionModel().select(self.peak_table.model().index(row, 0), QtCore.QItemSelectionModel.SelectionFlag.Select | QtCore.QItemSelectionModel.SelectionFlag.Rows)
        self._table_updating = False
        self._selection_changed()

    def _selection_changed(self):
        if self._table_updating:
            return
        selected = self._selected_rows()
        angle = None
        if len(selected) == 2:
            try:
                angle = angle_between(self.peaks[selected[0]], self.peaks[selected[1]], self.center)
            except ValueError:
                pass
        self.angle_label.setText("—" if angle is None else f"{angle:.2f}°")
        self._refresh_annotations()

    def _refresh_annotations(self, *args):
        if not hasattr(self, "canvas") or self.spectrum is None:
            return
        selected = self._selected_rows()
        angle = None
        if len(selected) == 2:
            try:
                angle = angle_between(self.peaks[selected[0]], self.peaks[selected[1]], self.center)
            except ValueError:
                pass
        self.canvas.update_annotations(self.center, self.peaks, selected, angle, self._config(), self.show_roi.isChecked())

    def remove_selected(self):
        rows = set(self._selected_rows())
        self.peaks = [p for i, p in enumerate(self.peaks) if i not in rows]
        self._invalidate_result()
        self._refresh_peak_table()
        self._say(f"已移除 {len(rows)} 个测量标记。")

    def _config(self):
        values = {k: s.value() for k, s in self.config_spins.items()}
        return AnalysisConfig(center_x=self.center[0], center_y=self.center[1], method=self.method_combo.currentData() or "local_fit", **values)

    def _config_changed(self, *args):
        if not self._loading:
            self._invalidate_result()
        self._refresh_annotations()

    def preset_roi(self):
        if self.spectrum is None or not self.spectrum.spacing:
            self._say("请先提供 CS 标定或手动设置 Δf，再建议初始区域。", True)
            return
        # This explicitly labelled initial ROI tracks the prior peptide reflection;
        # it never establishes a structural assignment for an arbitrary dataset.
        factor = (1 / (4.8 * self.spectrum.spacing)) / 244.65
        values = {"r_min": 235 * factor, "r_max": 248 * factor,
                  "bg_inner_min": 225 * factor, "bg_inner_max": 232 * factor,
                  "bg_outer_min": 252 * factor, "bg_outer_max": 259 * factor}
        self._loading = True
        for k, v in values.items():
            self.config_spins[k].setValue(v)
        self._loading = False
        self._config_changed()
        self._say("已建议约 4.8 Å 附近的初始环带；请核对是否覆盖目标反射。")

    def run_analysis(self):
        if self.spectrum is None:
            return
        self.analyze_btn.setEnabled(False)
        self.quick_analyze_btn.setEnabled(False)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        self._say("正在按原始数据计算角向剖面和峰位…")
        QtWidgets.QApplication.processEvents()
        try:
            result = analyze_arcs(self.spectrum.data, self._config())
            self.result = result
            self.peaks = list(result.peaks)
            self._refresh_peak_table()
            self._plot_profile()
            self._say(f"{METHODS.get(result.method, result.method)}完成 · 两峰角分离 {result.angle_deg:.3f}° · 可导出图表和保存项目")
        except Exception as exc:
            self._say(f"分析未完成：{exc}", True)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            self.analyze_btn.setEnabled(True)
            self.quick_analyze_btn.setEnabled(True)

    def _plot_profile(self):
        self.profile.clear()
        if self.result is None:
            return
        r = self.result
        self.profile.plot(r.angles, r.profile_raw, pen=pg.mkPen("#79b6c4", width=1.3), name="原始剖面")
        self.profile.plot(r.angles, r.profile_smoothed, pen=pg.mkPen("#d98636", width=2), name="平滑剖面")
        for pk in r.peaks:
            a = peak_metrics(pk, self.center, None)["angle"] - float(self._config().axis_angle)
            line = pg.InfiniteLine(pos=a, angle=90, pen=pg.mkPen("#b7608d", width=1.5, style=QtCore.Qt.PenStyle.DashLine))
            self.profile.addItem(line)
        self.profile.autoRange()
        self.profile_note.setText(f"{METHODS.get(r.method, r.method)} · 角分离 {r.angle_deg:.3f}°。峰位、重心和最高像素属于不同测量定义。")

    def _reset_display(self):
        self.low_percentile.setValue(0.5)
        self.high_percentile.setValue(99.995)
        self.log_check.setChecked(False)

    def _display_options(self):
        return {"low_percentile": self.low_percentile.value(), "high_percentile": self.high_percentile.value(), "log_scale": self.log_check.isChecked(), "axis_angle": self._config().axis_angle}

    def _display_changed(self, *args):
        if self.spectrum is not None:
            self.canvas.update_display(self._display_options())

    def _cursor(self, x, y):
        if self.spectrum is None:
            return
        h, w = self.spectrum.data.shape
        if not (0 <= x < w and 0 <= y < h):
            return
        dx = x - self.center[0]
        dz = self.center[1] - y
        text = f"x {x:.1f}  y {y:.1f}"
        if self.spectrum.spacing:
            f = math.hypot(dx, dz) * self.spectrum.spacing
            text += f"   |f| {f:.5f} Å⁻¹"
            if f > 0:
                text += f"   d {1/f:.2f} Å"
        self.statusBar().showMessage(text)

    def _pairs(self):
        rows = self._selected_rows()
        return [tuple(rows)] if len(rows) == 2 else []

    def export_image_dialog(self, kind):
        if self.spectrum is None:
            return
        default = str(Path(self.spectrum.mrc_path).with_name(Path(self.spectrum.mrc_path).stem + "_annotated." + kind))
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "导出标注图", default, f"{kind.upper()} (*.{kind})")
        if not path:
            return
        try:
            export_figure(path, self.spectrum, self.peaks, self.center, pairs=self._pairs(), result=self.result,
                          display_options=self._display_options(), title=Path(self.spectrum.mrc_path).stem)
            self._say(f"已导出标注图：{path}")
        except Exception as exc:
            self._say(f"导出失败：{exc}", True)

    def export_csv_dialog(self):
        if self.spectrum is None:
            return
        default = str(Path(self.spectrum.mrc_path).with_name(Path(self.spectrum.mrc_path).stem + "_measurements.csv"))
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "导出测量表", default, "CSV (*.csv)")
        if not path:
            return
        try:
            export_csv(path, self.spectrum, self.peaks, self.center, pairs=self._pairs())
            self._say(f"已导出测量表：{path}")
        except Exception as exc:
            self._say(f"导出失败：{exc}", True)

    def save_project_dialog(self):
        if self.spectrum is None:
            return
        default = str(Path(self.spectrum.mrc_path).with_name(Path(self.spectrum.mrc_path).stem + "_project.json"))
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "保存测量项目", default, "APS 项目 (*.json)")
        if not path:
            return
        try:
            save_project(path, self.project_payload())
            self._say(f"项目已保存：{path}")
        except Exception as exc:
            self._say(f"保存失败：{exc}", True)

    def project_payload(self):
        if self.spectrum is None:
            raise ValueError("尚未载入谱图")
        return {"mrc_path": self.spectrum.mrc_path, "cs_path": self.spectrum.cs_path,
                "record_index": int(self.current_entry.get("record_index", 0)), "slice_index": int(self.spectrum.slice_index),
                "manual_spacing": self.spectrum.spacing if self.spectrum.calibration_source.startswith("手动") else None,
                "spacing": self.spectrum.spacing, "calibration_source": self.spectrum.calibration_source,
                "template_uid": self.spectrum.template_uid, "center": list(self.center),
                "peaks": [asdict(p) for p in self.peaks], "pairs": self._pairs(),
                "config": asdict(self._config()), "display_options": self._display_options(), "title": Path(self.spectrum.mrc_path).stem}

    def open_project_dialog(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "载入测量项目", self._last_dir, "APS 项目 (*.json)")
        if path:
            self.load_project_file(path)

    def load_project_file(self, path):
        try:
            p = load_project(path)
            mrc = Path(p["mrc_path"])
            if not mrc.is_file():
                replacement, _ = QtWidgets.QFileDialog.getOpenFileName(self, "定位项目对应的 MRC", str(Path(path).parent), "MRC (*.mrc *.mrcs *.map)")
                if not replacement:
                    return
                p["mrc_path"] = replacement
            entry = {k: p.get(k) for k in ("mrc_path", "cs_path", "record_index", "slice_index", "manual_spacing")}
            entry["record_index"] = entry.get("record_index") or 0
            entry["slice_index"] = entry.get("slice_index") or 0
            if entry.get("cs_path") and not Path(entry["cs_path"]).is_file():
                raise ValueError("项目中的 CS 文件已移动，请先恢复文件位置或重新关联。")
            if not self._load_entry(entry):
                return
            self._loading = True
            self.center = tuple(float(v) for v in p.get("center", self.center))
            self.center_x.setValue(self.center[0])
            self.center_y.setValue(self.center[1])
            for key, value in p.get("config", {}).items():
                if key in self.config_spins:
                    self.config_spins[key].setValue(value)
            method = p.get("config", {}).get("method", "local_fit")
            i = self.method_combo.findData(method)
            self.method_combo.setCurrentIndex(max(0, i))
            disp = p.get("display_options", {})
            self.low_percentile.setValue(disp.get("low_percentile", 0.5))
            self.high_percentile.setValue(disp.get("high_percentile", 99.5))
            self.log_check.setChecked(disp.get("log_scale", False))
            self.peaks = [Peak(**v) for v in p.get("peaks", [])]
            self._loading = False
            self._refresh_peak_table()
            saved_pairs = p.get("pairs", [])
            if saved_pairs and len(saved_pairs[0]) == 2:
                self._table_updating = True
                self.peak_table.clearSelection()
                for row in saved_pairs[0]:
                    if 0 <= row < len(self.peaks):
                        self.peak_table.selectionModel().select(self.peak_table.model().index(row, 0), QtCore.QItemSelectionModel.SelectionFlag.Select | QtCore.QItemSelectionModel.SelectionFlag.Rows)
                self._table_updating = False
                self._selection_changed()
            self.canvas.update_display(self._display_options())
            existing = next((self.file_list.item(i) for i in range(self.file_list.count()) if self.file_list.item(i).data(QtCore.Qt.ItemDataRole.UserRole)["mrc_path"] == entry["mrc_path"]), None)
            if existing is None:
                item = QtWidgets.QListWidgetItem(Path(entry["mrc_path"]).name)
                item.setData(QtCore.Qt.ItemDataRole.UserRole, entry)
                self._loading = True
                self.file_list.addItem(item)
                self.file_list.setCurrentItem(item)
                self._loading = False
            else:
                self._loading = True
                existing.setData(QtCore.Qt.ItemDataRole.UserRole, entry)
                self.file_list.setCurrentItem(existing)
                self._loading = False
            self._say("项目已载入，峰标记与参数已恢复；点击运行分析可重算角向剖面。")
        except Exception as exc:
            self._loading = False
            self._say(f"项目载入失败：{exc}", True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.open_paths(paths)
            event.acceptProposedAction()
