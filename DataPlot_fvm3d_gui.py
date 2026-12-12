# -*- coding: utf-8 -*-
"""
DataPlot_fvm3d_gui.py
3D FVM Transient Thermal Simulation GUI Mixin for DataPlot.
Directly integrates FVM_Thermal_OP_TPower into DataPlot:
  - 4 heat source modes: table (Power.xlsx/.csv), constant, time_func, temp_func
  - Structured 3D mesh, anisotropic conductivity (kx, ky, kz), 6-face independent BCs
  - Pure NumPy matrix-free 7-point Jacobi-PCG (default) & optional SciPy sparse LU
  - Embedded CAE 3D solid, orthogonal cutaway, 6-surface contours, time slider, Excel/VTK/Report export
"""

import os
import time
import shutil
import subprocess
import numpy as np
import pandas as pd

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog,
    QMessageBox, QSlider, QSizePolicy, QApplication
)
from PySide6.QtCore import Qt, QThread, Signal, QTimer

from DataPlot_fvm3d_engine import (
    FVM3DConfig, HAS_SCIPY_SPARSE,
    load_power_table, run_fvm3d_simulation, generate_fvm3d_markdown_report
)
from DataPlot_fvm3d_post import (
    render_temp_power_and_dt_curves_on_fig, render_3d_solid_only_on_fig,
    render_cae_3d_cutaway_on_fig, render_6_surfaces_on_fig, export_vtk_structured_grid
)


class FVM3DWorker(QThread):
    """Background worker thread for 3D FVM transient thermal simulation."""
    progress_signal = Signal(str)
    finished_signal = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, job: dict):
        super().__init__()
        self.job = job
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _is_cancelled(self) -> bool:
        return self._cancelled

    def run(self):
        try:
            fvm_cfg = self.job['fvm_cfg']
            qh_type = self.job['qh_type']
            power_table = None
            if qh_type == 'table':
                power_table = load_power_table(
                    self.job['power_file'],
                    sheet_name=self.job.get('power_sheet', 'Sheet1'),
                    time_col=self.job.get('power_tcol', 'Time'),
                    power_col=self.job.get('power_pcol', 'Power'),
                )
            res = run_fvm3d_simulation(
                fvm_cfg=fvm_cfg,
                qh_type=qh_type,
                qh_const_W=float(self.job.get('qh_const_W', 120.0)),
                power_table=power_table,
                time_expr=self.job.get('time_expr', '120 + 30 * sin(pi * t / 100)'),
                temp_expr=self.job.get('temp_expr', '120 * (1 + 0.001 * (T - 25))'),
                progress_cb=self.progress_signal.emit,
                cancel_check=self._is_cancelled,
            )
            self.finished_signal.emit(res)
        except Exception as e:
            import traceback
            self.error_signal.emit(f"3D FVM 仿真运行出错:\n{str(e)}\n\n{traceback.format_exc()}")


class FVM3DMixin:
    """Mixin integrated into PlotterGUI for Mode 3: 3D FVM Transient Thermal Simulation."""

    def _build_fvm3d_panel(self) -> QWidget:
        self.fvm3d_worker = None
        self.fvm3d_last_result = None
        self._fvm3d_cursor_state = None
        self._fvm3d_cursor_dragging = False
        self._fvm3d_mpl_cids = []
        self._fvm3d_play_timer = QTimer(self)
        self._fvm3d_play_timer.setInterval(320)
        self._fvm3d_play_timer.timeout.connect(self._on_fvm3d_play_tick)
        self.fvm3d_cmap_options = [
            "jet", "turbo", "coolwarm", "inferno", "plasma", "viridis",
            "magma", "cividis", "hot", "afmhot", "RdYlBu_r", "Spectral_r",
            "rainbow", "seismic", "bwr", "YlOrRd", "Blues", "Greens"
        ]

        container = QWidget()
        main_lay = QVBoxLayout(container)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(6)

        # ------------------------------------------------------------------
        # 1. Heat Source Configuration (All 4 Modes)
        # ------------------------------------------------------------------
        q_box = QGroupBox("产热功率")
        qg = QGridLayout(q_box)
        qg.setContentsMargins(6, 6, 6, 6)
        qg.setHorizontalSpacing(6)
        qg.setVerticalSpacing(4)

        qg.addWidget(QLabel("热源模式:"), 0, 0)
        self.fvm3d_qtype_combo = QComboBox()
        self.fvm3d_qtype_combo.addItems([
            "恒定功率值 (Constant)",
            "功率时间表 (Time table)",
            "时间函数式 Qh(t)",
            "温度函数式 Qh(T)"
        ])
        self.fvm3d_qtype_combo.setCurrentIndex(0)
        self.fvm3d_qtype_combo.currentIndexChanged.connect(self._on_fvm3d_qtype_changed)
        qg.addWidget(self.fvm3d_qtype_combo, 0, 1, 1, 3)

        # Table widgets
        self.fvm3d_tbl_lbl = QLabel("功率表文件:")
        self.fvm3d_pwr_file_edit = QLineEdit()
        self.fvm3d_pwr_file_edit.setPlaceholderText("选择 Power.xlsx 或 .csv")
        self.fvm3d_pwr_browse_btn = QPushButton("导入")
        self.fvm3d_pwr_browse_btn.setStyleSheet("background-color: #2563eb; color: white;")
        self.fvm3d_pwr_browse_btn.clicked.connect(self._browse_fvm3d_power_file)
        qg.addWidget(self.fvm3d_tbl_lbl, 1, 0)
        qg.addWidget(self.fvm3d_pwr_file_edit, 1, 1, 1, 2)
        qg.addWidget(self.fvm3d_pwr_browse_btn, 1, 3)

        self.fvm3d_sheet_lbl = QLabel("Sheet / 列:")
        self.fvm3d_sheet_combo = QComboBox()
        self.fvm3d_sheet_combo.setEditable(True)
        self.fvm3d_sheet_combo.addItem("Sheet1")
        self.fvm3d_sheet_combo.currentIndexChanged.connect(self._load_fvm3d_power_columns)
        self.fvm3d_tcol_combo = QComboBox()
        self.fvm3d_tcol_combo.setEditable(True)
        self.fvm3d_tcol_combo.addItem("Time")
        self.fvm3d_pcol_combo = QComboBox()
        self.fvm3d_pcol_combo.setEditable(True)
        self.fvm3d_pcol_combo.addItem("Power")
        qg.addWidget(self.fvm3d_sheet_lbl, 2, 0)
        qg.addWidget(self.fvm3d_sheet_combo, 2, 1)
        qg.addWidget(self.fvm3d_tcol_combo, 2, 2)
        qg.addWidget(self.fvm3d_pcol_combo, 2, 3)

        # Constant power widget
        self.fvm3d_const_lbl = QLabel("恒定总功率/W:")
        self.fvm3d_const_edit = QLineEdit("120.0")
        qg.addWidget(self.fvm3d_const_lbl, 3, 0)
        qg.addWidget(self.fvm3d_const_edit, 3, 1, 1, 3)

        # Expression widget (for time_func or temp_func)
        self.fvm3d_expr_lbl = QLabel("功率公式/W:")
        self.fvm3d_expr_edit = QLineEdit("120 + 30 * sin(pi * t / 100)")
        qg.addWidget(self.fvm3d_expr_lbl, 4, 0)
        qg.addWidget(self.fvm3d_expr_edit, 4, 1, 1, 3)

        main_lay.addWidget(q_box)

        # ------------------------------------------------------------------
        # 2. Geometry, Mesh, Material & Solver Controls
        # ------------------------------------------------------------------
        geo_box = QGroupBox("3D 几何、网格、物性、求解控制")
        geo_box.setCheckable(True)
        geo_box.setChecked(True)
        geo_content = QWidget()
        geo_vlay = QVBoxLayout(geo_content)
        geo_vlay.setContentsMargins(0, 4, 0, 4)
        geo_vlay.setSpacing(6)

        gg = QGridLayout()
        gg.setContentsMargins(0, 0, 0, 0)
        gg.setHorizontalSpacing(6)
        gg.setVerticalSpacing(5)
        gg.setColumnStretch(0, 0)
        gg.setColumnStretch(1, 1)
        gg.setColumnStretch(2, 0)
        gg.setColumnStretch(3, 1)

        self.fvm3d_inputs = {}
        fields = [
            ("lx", "X方向宽度/m:", "0.160", 0, 0),
            ("ly", "Y方向厚度/m:", "0.020", 0, 2),
            ("lz", "Z方向高度/m:", "0.200", 1, 0),
            ("t_init", "初始温度/℃:", "25.0", 1, 2),
            ("nx", "X方向网格数:", "40", 2, 0),
            ("ny", "Y方向网格数:", "20", 2, 2),
            ("nz", "Z方向网格数:", "40", 3, 0),
            ("total_time", "总时长/s:", "600.0", 3, 2),
            ("kx", "X热导率/(W/m·K):", "25.0", 4, 0),
            ("ky", "Y热导率/(W/m·K):", "0.99", 4, 2),
            ("kz", "Z热导率/(W/m·K):", "25.0", 5, 0),
            ("rho", "密度/(kg/m³):", "2500.0", 5, 2),
            ("cp", "比热容/(J/kg·K):", "1080.0", 6, 0),
            ("theta", "时间隐式权重:", "0.5", 6, 2),
            ("dt_initial", "时间步长/s:", "5.0", 7, 0),
            ("snapshot_interval", "快照间隔/s:", "30.0", 7, 2),
        ]
        for k, lbl_txt, def_v, r, c in fields:
            gg.addWidget(QLabel(lbl_txt), r, c)
            ed = QLineEdit(def_v)
            ed.setMinimumWidth(70)
            ed.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.fvm3d_inputs[k] = ed
            gg.addWidget(ed, r, c + 1)
        geo_vlay.addLayout(gg)

        # 求解器与自适应步长独立一行，避免撑宽上方左侧输入列
        solver_row = QHBoxLayout()
        solver_row.setContentsMargins(0, 2, 0, 0)
        solver_row.setSpacing(6)
        solver_row.addWidget(QLabel("线性求解器:"))
        self.fvm3d_solver_combo = QComboBox()
        solver_items = ["NumPy PCG"]
        if HAS_SCIPY_SPARSE:
            solver_items.append("SciPy Solver")
        self.fvm3d_solver_combo.addItems(solver_items)
        solver_row.addWidget(self.fvm3d_solver_combo, 1)

        self.fvm3d_adapt_chk = QCheckBox("自适应步长 (0.1~20s)")
        self.fvm3d_adapt_chk.setChecked(False)
        solver_row.addWidget(self.fvm3d_adapt_chk)
        geo_vlay.addLayout(solver_row)

        geo_box_lay = QVBoxLayout(geo_box)
        geo_box_lay.setContentsMargins(6, 2, 6, 6)
        geo_box_lay.addWidget(geo_content)
        geo_box.toggled.connect(geo_content.setVisible)
        main_lay.addWidget(geo_box)

        # ------------------------------------------------------------------
        # 3. 6-Face Independent Boundary Conditions
        # ------------------------------------------------------------------
        bc_box = QGroupBox("边界条件")
        bc_box.setCheckable(True)
        bc_box.setChecked(True)
        bc_content = QWidget()
        bc_lay = QVBoxLayout(bc_content)
        bc_lay.setContentsMargins(0, 4, 0, 0)

        self.fvm3d_bc_table = QTableWidget(6, 4)
        self.fvm3d_bc_table.setHorizontalHeaderLabels(["表面", "边界类型", "换热/壁温/热流", "环境温度/℃"])
        self.fvm3d_bc_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.fvm3d_bc_table.verticalHeader().setDefaultSectionSize(34)
        self.fvm3d_bc_table.verticalHeader().setMinimumSectionSize(34)
        self.fvm3d_bc_table.setFixedHeight(32 + 6 * 34 + 6)
        default_bcs = [
            ("Bottom", "Convection", "300.0", "25.0"),
            ("Top",    "Convection", "5.0",   "25.0"),
            ("Left",   "Convection", "5.0",   "25.0"),
            ("Right",  "Convection", "5.0",   "25.0"),
            ("Front",  "Convection", "5.0",   "25.0"),
            ("Back",   "Convection", "5.0",   "25.0"),
        ]
        for row, (fname, btype, p1, p2) in enumerate(default_bcs):
            it = QTableWidgetItem(fname)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.fvm3d_bc_table.setItem(row, 0, it)
            cb = QComboBox()
            cb.addItems(["Convection", "Temperature", "Heat_Flux", "Adiabatic"])
            cb.setCurrentText(btype)
            cb.setStyleSheet(
                "QComboBox { padding: 1px 6px; min-height: 22px; max-height: 28px; }"
                "QComboBox QAbstractItemView { min-height: 96px; }"
            )
            self.fvm3d_bc_table.setCellWidget(row, 1, cb)
            self.fvm3d_bc_table.setItem(row, 2, QTableWidgetItem(p1))
            self.fvm3d_bc_table.setItem(row, 3, QTableWidgetItem(p2))
        bc_lay.addWidget(self.fvm3d_bc_table)

        bc_box_lay = QVBoxLayout(bc_box)
        bc_box_lay.setContentsMargins(6, 2, 6, 6)
        bc_box_lay.addWidget(bc_content)
        bc_box.toggled.connect(bc_content.setVisible)
        main_lay.addWidget(bc_box)

        # ------------------------------------------------------------------
        # 4. Postprocessing Views, ColorMap & Time Slider
        # ------------------------------------------------------------------
        post_box = QGroupBox("计算后处理")
        pg = QGridLayout(post_box)
        pg.setContentsMargins(6, 6, 6, 6)
        pg.setHorizontalSpacing(6)
        pg.setVerticalSpacing(4)

        # Action Buttons (2 rows x 3 columns) placed inside 计算后处理
        btn_grid = QGridLayout()
        btn_grid.setSpacing(5)

        self.fvm3d_run_btn = QPushButton("开始计算")
        self.fvm3d_run_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold; padding: 6px;")
        self.fvm3d_run_btn.clicked.connect(self.start_fvm3d_sim)
        btn_grid.addWidget(self.fvm3d_run_btn, 0, 0)

        self.fvm3d_stop_btn = QPushButton("终止计算")
        self.fvm3d_stop_btn.setEnabled(False)
        self.fvm3d_stop_btn.setStyleSheet("background-color: #dc2626; color: white; font-weight: bold; padding: 6px;")
        self.fvm3d_stop_btn.clicked.connect(self.stop_fvm3d_sim)
        btn_grid.addWidget(self.fvm3d_stop_btn, 0, 1)

        self.fvm3d_export_excel_btn = QPushButton("保存数据")
        self.fvm3d_export_excel_btn.setEnabled(False)
        self.fvm3d_export_excel_btn.setStyleSheet("background-color: #059669; color: white; font-weight: bold; padding: 6px;")
        self.fvm3d_export_excel_btn.setToolTip("导出 3D FVM 温度统计演化表 (.xlsx)")
        self.fvm3d_export_excel_btn.clicked.connect(self.export_fvm3d_excel)
        btn_grid.addWidget(self.fvm3d_export_excel_btn, 0, 2)

        self.fvm3d_export_vtk_btn = QPushButton("保存VTK")
        self.fvm3d_export_vtk_btn.setEnabled(False)
        self.fvm3d_export_vtk_btn.setStyleSheet("background-color: #7c3aed; color: white; font-weight: bold; padding: 5px;")
        self.fvm3d_export_vtk_btn.setToolTip("导出当前时刻 ParaView 3D 温度场 (.vtk)")
        self.fvm3d_export_vtk_btn.clicked.connect(self.export_fvm3d_vtk)
        btn_grid.addWidget(self.fvm3d_export_vtk_btn, 1, 0)

        self.fvm3d_report_btn = QPushButton("保存报告")
        self.fvm3d_report_btn.setEnabled(False)
        self.fvm3d_report_btn.setStyleSheet("background-color: #0284c7; color: white; font-weight: bold; padding: 5px;")
        self.fvm3d_report_btn.clicked.connect(self.export_fvm3d_report)
        btn_grid.addWidget(self.fvm3d_report_btn, 1, 1)

        self.fvm3d_import_plot_btn = QPushButton("导入绘图")
        self.fvm3d_import_plot_btn.setEnabled(False)
        self.fvm3d_import_plot_btn.setStyleSheet("background-color: #d97706; color: white; font-weight: bold; padding: 5px;")
        self.fvm3d_import_plot_btn.setToolTip("将 3D FVM 温度/温差/产热功率曲线直接导入 GENERAL 绘图面板进行自定义绘图")
        self.fvm3d_import_plot_btn.clicked.connect(self.import_fvm3d_to_general)
        btn_grid.addWidget(self.fvm3d_import_plot_btn, 1, 2)
        pg.addLayout(btn_grid, 0, 0, 1, 4)

        pg.addWidget(QLabel("当前视图:"), 1, 0)
        self.fvm3d_view_combo = QComboBox()
        self.fvm3d_view_combo.addItems([
            "1D 实体温度曲线",
            "2D 表面温度云图",
            "3D 实体温度云图",
            "3D 实体/正交剖切云图",
        ])
        self.fvm3d_view_combo.currentIndexChanged.connect(self.render_fvm3d_view)
        pg.addWidget(self.fvm3d_view_combo, 1, 1, 1, 3)

        pg.addWidget(QLabel("云图色谱:"), 2, 0)
        self.fvm3d_cmap_combo = QComboBox()
        self.fvm3d_cmap_combo.addItems(self.fvm3d_cmap_options)
        self.fvm3d_cmap_combo.setCurrentText("jet")
        self.fvm3d_cmap_combo.currentIndexChanged.connect(self.render_fvm3d_view)
        pg.addWidget(self.fvm3d_cmap_combo, 2, 1)

        chk_row = QHBoxLayout()
        chk_row.setSpacing(6)
        self.fvm3d_show_ticks_chk = QCheckBox("3D刻度数值")
        self.fvm3d_show_ticks_chk.setChecked(True)
        self.fvm3d_show_ticks_chk.setToolTip("取消勾选可隐藏 3D 云图坐标轴数值刻度，仅保留 x/y/z 轴标签")
        self.fvm3d_show_ticks_chk.stateChanged.connect(self.render_fvm3d_view)
        chk_row.addWidget(self.fvm3d_show_ticks_chk)

        self.fvm3d_show_mesh_chk = QCheckBox("显示网格线")
        self.fvm3d_show_mesh_chk.setChecked(False)
        self.fvm3d_show_mesh_chk.setToolTip("默认关闭以显示平滑连续温度云图；勾选后叠加表面网格线")
        self.fvm3d_show_mesh_chk.stateChanged.connect(self.render_fvm3d_view)
        chk_row.addWidget(self.fvm3d_show_mesh_chk)
        pg.addLayout(chk_row, 2, 2, 1, 2)

        # Unified font family & font size controls for all plot text elements + Update button
        font_fam_row = QHBoxLayout()
        font_fam_row.setContentsMargins(0, 2, 0, 0)
        font_fam_row.setSpacing(5)
        font_fam_row.addWidget(QLabel("统一字体:"))
        self.fvm3d_font_family_combo = QComboBox()
        self.fvm3d_font_family_combo.addItems([
            "Microsoft YaHei",
            "SimSun",
            "SimHei",
            "KaiTi",
            "FangSong",
            "Arial",
            "Times New Roman",
            "Calibri",
            "DejaVu Sans",
        ])
        self.fvm3d_font_family_combo.setCurrentText("Microsoft YaHei")
        self.fvm3d_font_family_combo.currentIndexChanged.connect(self.render_fvm3d_view)
        font_fam_row.addWidget(self.fvm3d_font_family_combo, 1)

        font_fam_row.addWidget(QLabel("统一字号:"))
        self.fvm3d_fs_uniform_edit = QLineEdit("")
        self.fvm3d_fs_uniform_edit.setPlaceholderText("空值按各项字号绘制")
        self.fvm3d_fs_uniform_edit.setFixedWidth(74)
        self.fvm3d_fs_uniform_edit.setToolTip("填写数值后点击更新将统一覆盖全部文字字号；留空则按下方各项字号分别绘制")
        self.fvm3d_fs_uniform_edit.returnPressed.connect(self.render_fvm3d_view)
        font_fam_row.addWidget(self.fvm3d_fs_uniform_edit)
        pg.addLayout(font_fam_row, 3, 0, 1, 4)

        fs_grid = QGridLayout()
        fs_grid.setContentsMargins(0, 2, 0, 2)
        fs_grid.setHorizontalSpacing(4)
        fs_grid.setVerticalSpacing(4)

        fs_grid.addWidget(QLabel("标题字号:"), 0, 0)
        self.fvm3d_fs_title_edit = QLineEdit("12.0")
        self.fvm3d_fs_title_edit.returnPressed.connect(self.render_fvm3d_view)
        fs_grid.addWidget(self.fvm3d_fs_title_edit, 0, 1)

        fs_grid.addWidget(QLabel("标签字号:"), 0, 2)
        self.fvm3d_fs_axis_edit = QLineEdit("12.0")
        self.fvm3d_fs_axis_edit.returnPressed.connect(self.render_fvm3d_view)
        fs_grid.addWidget(self.fvm3d_fs_axis_edit, 0, 3)

        fs_grid.addWidget(QLabel("刻度字号:"), 0, 4)
        self.fvm3d_fs_tick_edit = QLineEdit("12.0")
        self.fvm3d_fs_tick_edit.returnPressed.connect(self.render_fvm3d_view)
        fs_grid.addWidget(self.fvm3d_fs_tick_edit, 0, 5)

        fs_grid.addWidget(QLabel("色标字号:"), 1, 0)
        self.fvm3d_fs_cbar_edit = QLineEdit("12.5")
        self.fvm3d_fs_cbar_edit.returnPressed.connect(self.render_fvm3d_view)
        fs_grid.addWidget(self.fvm3d_fs_cbar_edit, 1, 1)

        fs_grid.addWidget(QLabel("图例字号:"), 1, 2)
        self.fvm3d_fs_legend_edit = QLineEdit("12.0")
        self.fvm3d_fs_legend_edit.returnPressed.connect(self.render_fvm3d_view)
        fs_grid.addWidget(self.fvm3d_fs_legend_edit, 1, 3)

        self.fvm3d_update_font_btn = QPushButton("更新")
        self.fvm3d_update_font_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold;")
        self.fvm3d_update_font_btn.clicked.connect(self.render_fvm3d_view)
        fs_grid.addWidget(self.fvm3d_update_font_btn, 1, 4, 1, 2)

        pg.addLayout(fs_grid, 4, 0, 1, 4)

        self.fvm3d_snap_lbl = QLabel("时刻: -")
        pg.addWidget(self.fvm3d_snap_lbl, 5, 0, 1, 1)

        self.fvm3d_snap_slider = QSlider(Qt.Horizontal)
        self.fvm3d_snap_slider.setRange(0, 0)
        self.fvm3d_snap_slider.setEnabled(False)
        self.fvm3d_snap_slider.valueChanged.connect(self._on_fvm3d_snap_changed)
        pg.addWidget(self.fvm3d_snap_slider, 5, 1, 1, 3)

        # Playback & animation export controls
        play_lay = QHBoxLayout()
        play_lay.setSpacing(5)
        self.fvm3d_play_btn = QPushButton("播放")
        self.fvm3d_play_btn.setEnabled(False)
        self.fvm3d_play_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold;")
        self.fvm3d_play_btn.clicked.connect(self.start_fvm3d_playback)
        play_lay.addWidget(self.fvm3d_play_btn)

        self.fvm3d_pause_btn = QPushButton("停止")
        self.fvm3d_pause_btn.setEnabled(False)
        self.fvm3d_pause_btn.setStyleSheet("background-color: #dc2626; color: white; font-weight: bold;")
        self.fvm3d_pause_btn.clicked.connect(self.stop_fvm3d_playback)
        play_lay.addWidget(self.fvm3d_pause_btn)

        self.fvm3d_export_video_btn = QPushButton("保存动画 (MP4/GIF)")
        self.fvm3d_export_video_btn.setEnabled(False)
        self.fvm3d_export_video_btn.setStyleSheet("background-color: #0f766e; color: white; font-weight: bold;")
        self.fvm3d_export_video_btn.clicked.connect(self.export_fvm3d_animation)
        play_lay.addWidget(self.fvm3d_export_video_btn, 1)
        pg.addLayout(play_lay, 6, 0, 1, 4)

        main_lay.addWidget(post_box)

        self._on_fvm3d_qtype_changed()
        return container

    # ------------------------------------------------------------------
    # Heat Source UI Helpers
    # ------------------------------------------------------------------
    def _on_fvm3d_qtype_changed(self):
        idx = self.fvm3d_qtype_combo.currentIndex()
        is_const = (idx == 0)
        is_table = (idx == 1)
        is_expr = (idx in (2, 3))

        for w in (self.fvm3d_tbl_lbl, self.fvm3d_pwr_file_edit, self.fvm3d_pwr_browse_btn,
                  self.fvm3d_sheet_lbl, self.fvm3d_sheet_combo, self.fvm3d_tcol_combo, self.fvm3d_pcol_combo):
            w.setVisible(is_table)

        self.fvm3d_const_lbl.setVisible(is_const)
        self.fvm3d_const_edit.setVisible(is_const)

        self.fvm3d_expr_lbl.setVisible(is_expr)
        self.fvm3d_expr_edit.setVisible(is_expr)
        if idx == 2:
            self.fvm3d_expr_lbl.setText("公式 Qh(t) (W):")
            if "T" in self.fvm3d_expr_edit.text() and "t" not in self.fvm3d_expr_edit.text():
                self.fvm3d_expr_edit.setText("120 + 30 * sin(pi * t / 100)")
        elif idx == 3:
            self.fvm3d_expr_lbl.setText("公式 Qh(T) (W):")
            if "t" in self.fvm3d_expr_edit.text() and "T" not in self.fvm3d_expr_edit.text():
                self.fvm3d_expr_edit.setText("120 * (1 + 0.001 * (T - 25))")

    def _browse_fvm3d_power_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择产热功率表文件", "", "Data Files (*.xlsx *.xls *.csv);;All Files (*)")
        if not path:
            return
        self.fvm3d_pwr_file_edit.setText(path)
        try:
            self.fvm3d_sheet_combo.blockSignals(True)
            self.fvm3d_sheet_combo.clear()
            if path.lower().endswith(('.xlsx', '.xls')):
                xl = pd.ExcelFile(path)
                self.fvm3d_sheet_combo.addItems(xl.sheet_names)
            else:
                self.fvm3d_sheet_combo.addItem("[CSV]")
            self.fvm3d_sheet_combo.blockSignals(False)
            self._load_fvm3d_power_columns()
        except Exception as e:
            self.fvm3d_sheet_combo.blockSignals(False)
            self.update_status(f"[3D FVM] 读取功率表失败: {e}")

    def _load_fvm3d_power_columns(self):
        path = self.fvm3d_pwr_file_edit.text().strip()
        if not path or not os.path.exists(path):
            return
        try:
            if path.lower().endswith(('.xlsx', '.xls')):
                df = pd.read_excel(path, sheet_name=self.fvm3d_sheet_combo.currentText(), nrows=5)
            else:
                df = pd.read_csv(path, nrows=5)
            cols = [str(c) for c in df.columns]
            self.fvm3d_tcol_combo.clear()
            self.fvm3d_pcol_combo.clear()
            self.fvm3d_tcol_combo.addItems(cols)
            self.fvm3d_pcol_combo.addItems(cols)
            if len(cols) >= 1:
                self.fvm3d_tcol_combo.setCurrentIndex(0)
            if len(cols) >= 2:
                self.fvm3d_pcol_combo.setCurrentIndex(1)
            for i, c in enumerate(cols):
                if c.lower() in ('time', 't', '时间'):
                    self.fvm3d_tcol_combo.setCurrentIndex(i)
                if 'power' in c.lower() or '功率' in c.lower() or c.lower() == 'qh':
                    self.fvm3d_pcol_combo.setCurrentIndex(i)
        except Exception as e:
            self.update_status(f"[3D FVM] 解析列名失败: {e}")

    def _collect_fvm3d_config(self) -> FVM3DConfig:
        bcs = {}
        for r in range(6):
            it0 = self.fvm3d_bc_table.item(r, 0)
            it2 = self.fvm3d_bc_table.item(r, 2)
            it3 = self.fvm3d_bc_table.item(r, 3)
            fname = it0.text().strip().lower() if it0 else ""
            btype = self.fvm3d_bc_table.cellWidget(r, 1).currentText().strip().lower()
            p1 = float((it2.text().strip() if it2 else "") or "0.0")
            p2 = float((it3.text().strip() if it3 else "") or "25.0")
            if btype == 'convection':
                bcs[fname] = {'type': 'convection', 'h': p1, 'T_inf': p2}
            elif btype == 'temperature':
                bcs[fname] = {'type': 'temperature', 'T_wall': p1}
            elif btype == 'heat_flux':
                bcs[fname] = {'type': 'heat_flux', 'q_flux': p1}
            else:
                bcs[fname] = {'type': 'adiabatic'}

        def _f(k, default):
            return float(self.fvm3d_inputs[k].text().strip() or default)

        solver_mode = 'scipy_direct' if (self.fvm3d_solver_combo.currentIndex() == 1 and HAS_SCIPY_SPARSE) else 'numpy_pcg'
        adapt = self.fvm3d_adapt_chk.isChecked()
        dt_val = _f("dt_initial", "0.1" if adapt else "5.0")
        return FVM3DConfig(
            lx=_f("lx", "0.16"), ly=_f("ly", "0.02"), lz=_f("lz", "0.20"),
            nx=max(1, int(round(_f("nx", "40")))),
            ny=max(1, int(round(_f("ny", "20")))),
            nz=max(1, int(round(_f("nz", "40")))),
            kx=_f("kx", "25.0"), ky=_f("ky", "0.99"), kz=_f("kz", "25.0"),
            rho=_f("rho", "2500.0"), cp=_f("cp", "1080.0"),
            theta=_f("theta", "0.5"),
            dt_initial=dt_val,
            total_time=_f("total_time", "600.0"),
            t_init=_f("t_init", "25.0"),
            adaptive_dt=adapt,
            solver_mode=solver_mode,
            snapshot_interval=_f("snapshot_interval", "30.0"),
            boundary_conditions=bcs,
        )

    # ------------------------------------------------------------------
    # Start / Stop / Finish Handlers
    # ------------------------------------------------------------------
    def start_fvm3d_sim(self):
        self.stop_fvm3d_playback()
        try:
            qmap = {0: 'constant', 1: 'table', 2: 'time_func', 3: 'temp_func'}
            qh_type = qmap[self.fvm3d_qtype_combo.currentIndex()]
            pwr_file = self.fvm3d_pwr_file_edit.text().strip()
            if qh_type == 'table' and (not pwr_file or not os.path.exists(pwr_file)):
                QMessageBox.warning(self, "提示", "请先导入有效的产热功率表文件 (Power.xlsx 或 .csv)！")
                return
            job = {
                'fvm_cfg': self._collect_fvm3d_config(),
                'qh_type': qh_type,
                'power_file': pwr_file,
                'power_sheet': self.fvm3d_sheet_combo.currentText().strip() or 'Sheet1',
                'power_tcol': self.fvm3d_tcol_combo.currentText().strip() or 'Time',
                'power_pcol': self.fvm3d_pcol_combo.currentText().strip() or 'Power',
                'qh_const_W': float(self.fvm3d_const_edit.text().strip() or "120.0"),
                'time_expr': self.fvm3d_expr_edit.text().strip(),
                'temp_expr': self.fvm3d_expr_edit.text().strip(),
            }
        except Exception as e:
            QMessageBox.critical(self, "参数错误", f"请检查 3D FVM 参数输入:\n{str(e)}")
            return

        if self.fvm3d_worker and self.fvm3d_worker.isRunning():
            self.fvm3d_worker.cancel()
            self.fvm3d_worker.wait(200)

        self.fvm3d_run_btn.setEnabled(False)
        self.fvm3d_stop_btn.setEnabled(True)
        self.fvm3d_export_excel_btn.setEnabled(False)
        self.fvm3d_export_vtk_btn.setEnabled(False)
        self.fvm3d_report_btn.setEnabled(False)
        self.fvm3d_import_plot_btn.setEnabled(False)

        self.update_status("=" * 50)
        self.update_status(f"[启动] 开始 3D FVM 瞬态导热仿真 (热源={job['qh_type']})...")
        self.update_status("=" * 50)

        self.fvm3d_worker = FVM3DWorker(job)
        self.fvm3d_worker.progress_signal.connect(self.update_status)
        self.fvm3d_worker.finished_signal.connect(self._on_fvm3d_finished)
        self.fvm3d_worker.error_signal.connect(self._on_fvm3d_error)
        self.fvm3d_worker.finished.connect(self._on_fvm3d_thread_done)
        self.fvm3d_worker.start()

    def stop_fvm3d_sim(self):
        if self.fvm3d_worker and self.fvm3d_worker.isRunning():
            self.fvm3d_stop_btn.setEnabled(False)
            self.fvm3d_worker.cancel()
            self.update_status("[中止] 正在请求终止 3D FVM 求解...")

    def _on_fvm3d_thread_done(self):
        self.fvm3d_run_btn.setEnabled(True)
        self.fvm3d_stop_btn.setEnabled(False)

    def _on_fvm3d_error(self, err_msg: str):
        self.update_status(err_msg)
        self._on_fvm3d_thread_done()
        QMessageBox.critical(self, "3D FVM 计算错误", err_msg)

    def _on_fvm3d_finished(self, res: dict):
        self.fvm3d_last_result = res
        self._on_fvm3d_thread_done()
        self.fvm3d_export_excel_btn.setEnabled(True)
        self.fvm3d_export_vtk_btn.setEnabled(True)
        self.fvm3d_report_btn.setEnabled(True)
        self.fvm3d_import_plot_btn.setEnabled(True)

        thermal = res['thermal']
        t_snaps = thermal['t_snapshots']
        n_snaps = len(t_snaps)
        self.fvm3d_snap_slider.blockSignals(True)
        self.fvm3d_snap_slider.setRange(0, max(0, n_snaps - 1))
        self.fvm3d_snap_slider.setValue(max(0, n_snaps - 1))
        self.fvm3d_snap_slider.setEnabled(n_snaps > 1)
        self.fvm3d_snap_slider.blockSignals(False)
        self.fvm3d_snap_lbl.setText(f"时刻: {t_snaps[-1]:.1f} s ({n_snaps}帧)")
        can_play = n_snaps > 1
        self.fvm3d_play_btn.setEnabled(can_play)
        self.fvm3d_pause_btn.setEnabled(False)
        self.fvm3d_export_video_btn.setEnabled(can_play)

        self.render_fvm3d_view()

    def _on_fvm3d_snap_changed(self, idx: int):
        if not self.fvm3d_last_result:
            return
        t_snaps = self.fvm3d_last_result['thermal']['t_snapshots']
        if 0 <= idx < len(t_snaps):
            self.fvm3d_snap_lbl.setText(f"时刻: {t_snaps[idx]:.1f} s ({idx + 1}/{len(t_snaps)})")
            if self.fvm3d_view_combo.currentIndex() == 0 and self._fvm3d_cursor_state is not None:
                self._update_fvm3d_1d_cursor_at(float(t_snaps[idx]))
                return
        if self.fvm3d_view_combo.currentIndex() in (0, 1, 2, 3):
            self.render_fvm3d_view()

    # ------------------------------------------------------------------
    # Playback & Interactive 1D Cursor Handlers
    # ------------------------------------------------------------------
    def start_fvm3d_playback(self):
        if not self.fvm3d_last_result:
            return
        if self.fvm3d_snap_slider.maximum() <= 0:
            return
        self.fvm3d_play_btn.setEnabled(False)
        self.fvm3d_pause_btn.setEnabled(True)
        self._fvm3d_play_timer.start()

    def stop_fvm3d_playback(self):
        if self._fvm3d_play_timer.isActive():
            self._fvm3d_play_timer.stop()
        can_play = bool(self.fvm3d_last_result and self.fvm3d_snap_slider.maximum() > 0)
        self.fvm3d_play_btn.setEnabled(can_play)
        self.fvm3d_pause_btn.setEnabled(False)

    def _on_fvm3d_play_tick(self):
        if not self.fvm3d_last_result:
            self.stop_fvm3d_playback()
            return
        max_idx = self.fvm3d_snap_slider.maximum()
        if max_idx <= 0:
            self.stop_fvm3d_playback()
            return
        nxt = self.fvm3d_snap_slider.value() + 1
        if nxt > max_idx:
            nxt = 0
        self.fvm3d_snap_slider.setValue(nxt)

    def _unbind_fvm3d_cursor_events(self):
        if hasattr(self, 'canvas') and self._fvm3d_mpl_cids:
            for cid in self._fvm3d_mpl_cids:
                try:
                    self.canvas.mpl_disconnect(cid)
                except Exception:
                    pass
        self._fvm3d_mpl_cids = []
        self._fvm3d_cursor_dragging = False
        self._fvm3d_cursor_state = None

    def _bind_fvm3d_cursor_events(self, state: dict):
        self._unbind_fvm3d_cursor_events()
        self._fvm3d_cursor_state = state
        if not hasattr(self, 'canvas'):
            return
        self._fvm3d_mpl_cids = [
            self.canvas.mpl_connect('button_press_event', self._on_fvm3d_cursor_press),
            self.canvas.mpl_connect('motion_notify_event', self._on_fvm3d_cursor_motion),
            self.canvas.mpl_connect('button_release_event', self._on_fvm3d_cursor_release),
        ]

    def _update_fvm3d_1d_cursor_at(self, t_val: float):
        st = self._fvm3d_cursor_state
        if not st:
            return
        t_hist = st['t_hist']
        t_sel = float(np.clip(t_val, t_hist[0], t_hist[-1]))
        st['vline1'].set_xdata([t_sel, t_sel])
        st['vline2'].set_xdata([t_sel, t_sel])

        v_tmax = float(np.interp(t_sel, t_hist, st['t_max']))
        v_tavg = float(np.interp(t_sel, t_hist, st['t_avg']))
        v_tmin = float(np.interp(t_sel, t_hist, st['t_min']))
        v_dt = float(np.interp(t_sel, t_hist, st['dt']))
        v_std = float(np.interp(t_sel, t_hist, st['std']))

        labels1 = [
            f'最高温 T_max: {v_tmax:.2f} ℃',
            f'体积均温 T_avg: {v_tavg:.2f} ℃',
            f'最低温 T_min: {v_tmin:.2f} ℃',
        ]
        if st['q'] is not None:
            v_q = float(np.interp(t_sel, t_hist, st['q']))
            labels1.append(f'总产热功率 Q: {v_q:.1f} W')
        for txt_obj, new_lbl in zip(st['leg1'].get_texts(), labels1):
            txt_obj.set_text(new_lbl)
        st['leg1'].set_title(f't = {t_sel:.1f} s')

        labels2 = [
            f'最大温差 ΔT: {v_dt:.2f} ℃ (峰值 {np.max(st["dt"]):.2f} ℃)',
            f'温度标准差 σ_T: {v_std:.2f} ℃',
        ]
        for txt_obj, new_lbl in zip(st['leg2'].get_texts(), labels2):
            txt_obj.set_text(new_lbl)
        st['leg2'].set_title(f't = {t_sel:.1f} s')

        self.canvas.draw_idle()

    def _on_fvm3d_cursor_press(self, event):
        st = self._fvm3d_cursor_state
        if not st or event.button != 1 or event.xdata is None:
            return
        if event.inaxes in (st['ax1'], st['ax1r'], st['ax2']):
            self._fvm3d_cursor_dragging = True
            self._update_fvm3d_1d_cursor_at(event.xdata)

    def _on_fvm3d_cursor_motion(self, event):
        if not self._fvm3d_cursor_dragging or event.xdata is None:
            return
        st = self._fvm3d_cursor_state
        if st and event.inaxes in (st['ax1'], st['ax1r'], st['ax2']):
            self._update_fvm3d_1d_cursor_at(event.xdata)

    def _on_fvm3d_cursor_release(self, event):
        self._fvm3d_cursor_dragging = False

    def _get_fvm3d_font_cfg(self) -> dict:
        def _parse_fs(edit, default, lo=5.0, hi=28.0):
            try:
                return float(np.clip(float(edit.text().strip()), lo, hi))
            except Exception:
                return default
        family = self.fvm3d_font_family_combo.currentText() if hasattr(self, 'fvm3d_font_family_combo') else 'Microsoft YaHei'
        u_txt = self.fvm3d_fs_uniform_edit.text().strip() if hasattr(self, 'fvm3d_fs_uniform_edit') else ""
        if u_txt:
            try:
                u_val = float(np.clip(float(u_txt), 5.0, 28.0))
                return {
                    'title': u_val,
                    'axis_label': u_val,
                    'tick': u_val,
                    'cbar': u_val,
                    'legend': u_val,
                    'family': family,
                }
            except Exception:
                pass
        return {
            'title': _parse_fs(self.fvm3d_fs_title_edit, 12.0),
            'axis_label': _parse_fs(self.fvm3d_fs_axis_edit, 12.0),
            'tick': _parse_fs(self.fvm3d_fs_tick_edit, 12.0),
            'cbar': _parse_fs(self.fvm3d_fs_cbar_edit, 12.5),
            'legend': _parse_fs(self.fvm3d_fs_legend_edit, 12.0),
            'family': family,
        }

    # ------------------------------------------------------------------
    # Visualization & Export
    # ------------------------------------------------------------------
    def render_fvm3d_view(self):
        if not self.fvm3d_last_result:
            return
        thermal = self.fvm3d_last_result['thermal']
        view_idx = self.fvm3d_view_combo.currentIndex()
        cmap_name = self.fvm3d_cmap_combo.currentText()
        snap_idx = self.fvm3d_snap_slider.value() if self.fvm3d_snap_slider.isEnabled() else -1
        show_ticks = self.fvm3d_show_ticks_chk.isChecked() if hasattr(self, 'fvm3d_show_ticks_chk') else True
        show_mesh = self.fvm3d_show_mesh_chk.isChecked() if hasattr(self, 'fvm3d_show_mesh_chk') else False
        font_cfg = self._get_fvm3d_font_cfg()

        self._unbind_fvm3d_cursor_events()

        if view_idx == 0:
            state = render_temp_power_and_dt_curves_on_fig(self.fig, thermal, snap_idx=snap_idx, font_cfg=font_cfg)
            self._bind_fvm3d_cursor_events(state)
        elif view_idx == 1:
            render_6_surfaces_on_fig(
                self.fig, thermal, snap_idx=snap_idx, cmap_name=cmap_name, font_cfg=font_cfg
            )
        elif view_idx == 2:
            render_3d_solid_only_on_fig(
                self.fig, thermal, snap_idx=snap_idx, cmap_name=cmap_name,
                show_3d_ticks=show_ticks, show_mesh_edges=show_mesh, font_cfg=font_cfg
            )
        elif view_idx == 3:
            render_cae_3d_cutaway_on_fig(
                self.fig, thermal, snap_idx=snap_idx, cmap_name=cmap_name,
                show_3d_ticks=show_ticks, show_mesh_edges=show_mesh, font_cfg=font_cfg
            )

        self.canvas.draw_idle()

    def export_fvm3d_animation(self):
        if not self.fvm3d_last_result:
            return
        self.stop_fvm3d_playback()
        thermal = self.fvm3d_last_result['thermal']
        n_frames = len(thermal['t_snapshots'])
        if n_frames < 2:
            QMessageBox.warning(self, "提示", "当前快照帧数少于 2 帧，无法导出动画。")
            return

        default_name = f"FVM3D_Animation_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 3D FVM 瞬态动画", default_name,
            "MP4 视频 (*.mp4);;GIF 动图 (*.gif)"
        )
        if not path:
            return

        ext = os.path.splitext(path)[1].lower()
        fps = 4
        frames_rgb = []
        orig_idx = self.fvm3d_snap_slider.value()
        self.fvm3d_export_video_btn.setEnabled(False)
        self.fvm3d_play_btn.setEnabled(False)
        try:
            self.update_status(f"正在渲染动画帧 (共 {n_frames} 帧)...")
            for i in range(n_frames):
                self.fvm3d_snap_slider.blockSignals(True)
                self.fvm3d_snap_slider.setValue(i)
                self.fvm3d_snap_slider.blockSignals(False)
                self.render_fvm3d_view()
                self.canvas.draw()
                QApplication.processEvents()
                buf = self.canvas.buffer_rgba()
                rgba = np.asarray(buf, dtype=np.uint8)
                if rgba.ndim == 1:
                    try:
                        w_phys, h_phys = self.canvas.get_width_height(physical=True)
                    except TypeError:
                        w_phys, h_phys = self.canvas.get_width_height()
                    rgba = rgba.reshape((h_phys, w_phys, 4))
                frames_rgb.append(rgba[:, :, :3].copy())

            h_min = min(fr.shape[0] for fr in frames_rgb)
            w_min = min(fr.shape[1] for fr in frames_rgb)
            w_even, h_even = max(2, w_min - (w_min % 2)), max(2, h_min - (h_min % 2))

            if ext == ".gif":
                from PIL import Image
                pil_frames = [Image.fromarray(fr[:h_even, :w_even, :]) for fr in frames_rgb]
                pil_frames[0].save(
                    path, save_all=True, append_images=pil_frames[1:],
                    duration=int(1000 / fps), loop=0
                )
            else:
                ffmpeg_exe = shutil.which("ffmpeg")
                if ffmpeg_exe:
                    cmd = [
                        ffmpeg_exe, "-y",
                        "-f", "rawvideo", "-vcodec", "rawvideo",
                        "-s", f"{w_even}x{h_even}", "-pix_fmt", "rgb24",
                        "-r", str(fps), "-i", "-",
                        "-an", "-vcodec", "libx264", "-pix_fmt", "yuv420p",
                        path
                    ]
                    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                    for fr in frames_rgb:
                        proc.stdin.write(fr[:h_even, :w_even, :].tobytes())
                    proc.stdin.close()
                    _, err = proc.communicate()
                    if proc.returncode != 0:
                        raise RuntimeError(err.decode("utf-8", errors="replace"))
                else:
                    try:
                        import cv2
                        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                        vw = cv2.VideoWriter(path, fourcc, fps, (w_even, h_even))
                        for fr in frames_rgb:
                            vw.write(cv2.cvtColor(fr[:h_even, :w_even, :], cv2.COLOR_RGB2BGR))
                        vw.release()
                    except ImportError:
                        raise RuntimeError("系统未检测到 ffmpeg，建议选择保存为 GIF 动图 (.gif) 或安装 ffmpeg。")

            self.update_status(f"[导出成功] 动画已保存至: {path}")
            QMessageBox.information(self, "导出成功", f"动画已成功保存至:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"保存动画失败:\n{str(e)}")
        finally:
            self.fvm3d_snap_slider.blockSignals(True)
            self.fvm3d_snap_slider.setValue(orig_idx)
            self.fvm3d_snap_slider.blockSignals(False)
            t_snaps = thermal['t_snapshots']
            if 0 <= orig_idx < len(t_snaps):
                self.fvm3d_snap_lbl.setText(f"时刻: {t_snaps[orig_idx]:.1f} s ({orig_idx + 1}/{len(t_snaps)})")
            self.render_fvm3d_view()
            can_play = n_frames > 1
            self.fvm3d_export_video_btn.setEnabled(can_play)
            self.fvm3d_play_btn.setEnabled(can_play)

    def export_fvm3d_excel(self):
        if not self.fvm3d_last_result:
            return
        default_name = f"FVM3D_Thermal_Result_{time.strftime('%Y%m%d_%H%M%S')}.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "导出 3D FVM 温度统计", default_name, "Excel Files (*.xlsx)")
        if not path:
            return
        try:
            self.fvm3d_last_result['stats_df'].to_excel(path, index=False, sheet_name='FVM3D_Stats')
            self.update_status(f"[导出成功] 3D FVM 统计数据已保存至: {path}")
            QMessageBox.information(self, "导出成功", f"统计数据已保存至:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def export_fvm3d_vtk(self):
        if not self.fvm3d_last_result:
            return
        thermal = self.fvm3d_last_result['thermal']
        snap_idx = self.fvm3d_snap_slider.value() if self.fvm3d_snap_slider.isEnabled() else -1
        T_snaps = thermal['T_snapshots']
        t_snaps = thermal['t_snapshots']
        idx = max(0, min(len(T_snaps) - 1, snap_idx if snap_idx >= 0 else len(T_snaps) - 1))
        default_name = f"FVM_3D_Field_t{t_snaps[idx]:.0f}s.vtk"
        path, _ = QFileDialog.getSaveFileName(self, "导出 ParaView VTK 温度场", default_name, "VTK Files (*.vtk)")
        if not path:
            return
        try:
            export_vtk_structured_grid(
                thermal['mesh'], T_snaps[idx], path,
                material_props=thermal['material_props'],
                boundary_conditions=thermal['boundary_conditions'],
            )
            self.update_status(f"[VTK导出成功] 已保存 t={t_snaps[idx]:.1f}s 3D 温度场至: {path}")
            QMessageBox.information(self, "导出成功", f"ParaView VTK 文件已保存至:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def export_fvm3d_report(self):
        if not self.fvm3d_last_result:
            return
        default_name = f"FVM3D_Analysis_Report_{time.strftime('%Y%m%d_%H%M%S')}.md"
        path, _ = QFileDialog.getSaveFileName(self, "导出 3D FVM 分析报告", default_name, "Markdown Files (*.md)")
        if not path:
            return
        try:
            generate_fvm3d_markdown_report(self.fvm3d_last_result, path)
            self.update_status(f"[报告导出成功] 3D FVM 分析报告已保存至: {path}")
            QMessageBox.information(self, "导出成功", f"分析报告已保存至:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def import_fvm3d_to_general(self, view_idx=None):
        """将 3D FVM 温度/温差/产热功率曲线导入 GENERAL 绘图面板。"""
        if not self.fvm3d_last_result:
            QMessageBox.warning(self, "提示", "请先完成 3D FVM 仿真计算后再导入绘图！")
            return
        thermal = self.fvm3d_last_result['thermal']
        t_hist = np.asarray(thermal['time_history'], dtype=float)
        stats = thermal['stats']
        t_max = np.asarray(stats['max'], dtype=float)
        t_avg = np.asarray(stats['avg'], dtype=float)
        t_min = np.asarray(stats['min'], dtype=float)
        t_std = np.asarray(stats['std'], dtype=float)
        dt_arr = t_max - t_min
        q_hist = thermal.get('q_history', None)
        has_q = (q_hist is not None and len(q_hist) == len(t_hist))

        v_idx = 0 if (view_idx is None or isinstance(view_idx, bool)) else int(view_idx)
        if v_idx == 1:
            data = {
                'Time/s': t_hist,
                '最大温差 ΔT/℃': dt_arr,
                '温度标准差 σ_T/℃': t_std,
            }
            y1_cols = ['最大温差 ΔT/℃', '温度标准差 σ_T/℃']
            y2_cols = []
            y1_title, y2_title = 'Temperature Diff/℃', ''
        elif v_idx == 0:
            data = {
                'Time/s': t_hist,
                '最高温 T_max/℃': t_max,
                '体积均温 T_avg/℃': t_avg,
                '最低温 T_min/℃': t_min,
            }
            y1_cols = ['最高温 T_max/℃', '体积均温 T_avg/℃', '最低温 T_min/℃']
            y2_cols = []
            if has_q:
                data['总产热功率 Q/W'] = np.asarray(q_hist, dtype=float)
                y2_cols = ['总产热功率 Q/W']
            y1_title, y2_title = 'Temperature/℃', ('HeatingPower/W' if y2_cols else '')
        else:
            data = {
                'Time/s': t_hist,
                '最高温 T_max/℃': t_max,
                '体积均温 T_avg/℃': t_avg,
                '最低温 T_min/℃': t_min,
                '最大温差 ΔT/℃': dt_arr,
                '温度标准差 σ_T/℃': t_std,
            }
            y1_cols = ['最高温 T_max/℃', '体积均温 T_avg/℃', '最低温 T_min/℃']
            y2_cols = []
            if has_q:
                data['总产热功率 Q/W'] = np.asarray(q_hist, dtype=float)
                y2_cols = ['总产热功率 Q/W']
            y1_title, y2_title = 'Temperature/℃', ('HeatingPower/W' if y2_cols else '')

        df_out = pd.DataFrame(data)
        self.import_dataframe_to_general(
            df_out,
            x_col='Time/s',
            y1_cols=y1_cols,
            y2_cols=y2_cols,
            x_title='Time/s',
            y1_title=y1_title,
            y2_title=y2_title,
            status_msg=f"[导入绘图] 已将 3D FVM 曲线（共 {len(df_out.columns) - 1} 条可选曲线）导入 GENERAL 绘图面板。",
            sim_mode_key='fvm3d',
            sim_view_idx=v_idx,
        )
