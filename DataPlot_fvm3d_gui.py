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
import numpy as np
import pandas as pd

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog,
    QMessageBox, QSlider, QSizePolicy
)
from PySide6.QtCore import Qt, QThread, Signal

from DataPlot_fvm3d_engine import (
    FVM3DConfig, HAS_SCIPY_SPARSE,
    load_power_table, run_fvm3d_simulation, generate_fvm3d_markdown_report
)
from DataPlot_fvm3d_post import (
    render_3d_overview_on_fig, render_cae_3d_cutaway_on_fig,
    render_6_surfaces_on_fig, export_vtk_structured_grid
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
        # 0. Action Buttons
        # ------------------------------------------------------------------
        btn_grid = QGridLayout()
        btn_grid.setSpacing(6)

        self.fvm3d_run_btn = QPushButton("开始 3D FVM 瞬态导热仿真")
        self.fvm3d_run_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold; padding: 6px;")
        self.fvm3d_run_btn.clicked.connect(self.start_fvm3d_sim)
        btn_grid.addWidget(self.fvm3d_run_btn, 0, 0)

        self.fvm3d_stop_btn = QPushButton("终止计算")
        self.fvm3d_stop_btn.setEnabled(False)
        self.fvm3d_stop_btn.setStyleSheet("background-color: #dc2626; color: white; font-weight: bold; padding: 6px;")
        self.fvm3d_stop_btn.clicked.connect(self.stop_fvm3d_sim)
        btn_grid.addWidget(self.fvm3d_stop_btn, 0, 1)

        self.fvm3d_export_excel_btn = QPushButton("导出统计数据 (Excel)")
        self.fvm3d_export_excel_btn.setEnabled(False)
        self.fvm3d_export_excel_btn.setStyleSheet("background-color: #059669; color: white; font-weight: bold; padding: 5px;")
        self.fvm3d_export_excel_btn.clicked.connect(self.export_fvm3d_excel)
        btn_grid.addWidget(self.fvm3d_export_excel_btn, 1, 0)

        self.fvm3d_export_vtk_btn = QPushButton("导出 3D 温度场 (VTK)")
        self.fvm3d_export_vtk_btn.setEnabled(False)
        self.fvm3d_export_vtk_btn.setStyleSheet("background-color: #7c3aed; color: white; font-weight: bold; padding: 5px;")
        self.fvm3d_export_vtk_btn.clicked.connect(self.export_fvm3d_vtk)
        btn_grid.addWidget(self.fvm3d_export_vtk_btn, 1, 1)

        main_lay.addLayout(btn_grid)

        # ------------------------------------------------------------------
        # 1. Heat Source Configuration (All 4 Modes)
        # ------------------------------------------------------------------
        q_box = QGroupBox("产热功率热源配置")
        qg = QGridLayout(q_box)
        qg.setContentsMargins(6, 6, 6, 6)
        qg.setHorizontalSpacing(6)
        qg.setVerticalSpacing(4)

        qg.addWidget(QLabel("热源模式:"), 0, 0)
        self.fvm3d_qtype_combo = QComboBox()
        self.fvm3d_qtype_combo.addItems([
            "功率表插值 (table: Power.xlsx/.csv)",
            "恒定总功率 (constant)",
            "时间函数 Qh(t) (time_func)",
            "温度函数 Qh(T) (temp_func)"
        ])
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
        self.fvm3d_const_lbl = QLabel("恒定总功率 Qh (W):")
        self.fvm3d_const_edit = QLineEdit("120.0")
        qg.addWidget(self.fvm3d_const_lbl, 3, 0)
        qg.addWidget(self.fvm3d_const_edit, 3, 1, 1, 3)

        # Expression widget (for time_func or temp_func)
        self.fvm3d_expr_lbl = QLabel("功率公式 (W):")
        self.fvm3d_expr_edit = QLineEdit("120 + 30 * sin(pi * t / 100)")
        qg.addWidget(self.fvm3d_expr_lbl, 4, 0)
        qg.addWidget(self.fvm3d_expr_edit, 4, 1, 1, 3)

        main_lay.addWidget(q_box)

        # ------------------------------------------------------------------
        # 2. Geometry, Mesh, Material & Solver Controls
        # ------------------------------------------------------------------
        geo_box = QGroupBox("3D 几何、网格、正交各向异性物性与求解控制")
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
            ("lx", "x 宽度 Lx (m):", "0.160", 0, 0),
            ("ly", "y 厚度 Ly (m):", "0.020", 0, 2),
            ("lz", "z 高度 Lz (m):", "0.200", 1, 0),
            ("t_init", "初始温度 (°C):", "25.0", 1, 2),
            ("nx", "网格 nx:", "40", 2, 0),
            ("ny", "网格 ny:", "20", 2, 2),
            ("nz", "网格 nz:", "40", 3, 0),
            ("total_time", "总时长 (s):", "600.0", 3, 2),
            ("kx", "kx (W/mK):", "25.0", 4, 0),
            ("ky", "ky (W/mK):", "0.99", 4, 2),
            ("kz", "kz (W/mK):", "25.0", 5, 0),
            ("rho", "密度 ρ (kg/m3):", "2500.0", 5, 2),
            ("cp", "比热容 cp (J/kgK):", "1080.0", 6, 0),
            ("theta", "θ (0.5=CN, 1=BE):", "0.5", 6, 2),
            ("dt_initial", "时间步长 dt (s):", "5.0", 7, 0),
            ("snapshot_interval", "3D 快照间隔 (s):", "30.0", 7, 2),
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
        solver_items = ["纯 NumPy PCG (推荐/零依赖)"]
        if HAS_SCIPY_SPARSE:
            solver_items.append("SciPy 稀疏直接求解 (缓存LU)")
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
        bc_box = QGroupBox("六表面独立边界条件 (Robin / Dirichlet / Neumann / Adiabatic)")
        bc_box.setCheckable(True)
        bc_box.setChecked(True)
        bc_content = QWidget()
        bc_lay = QVBoxLayout(bc_content)
        bc_lay.setContentsMargins(0, 4, 0, 0)

        self.fvm3d_bc_table = QTableWidget(6, 4)
        self.fvm3d_bc_table.setHorizontalHeaderLabels(["表面", "边界类型", "h / T_wall / q", "T_inf (°C)"])
        self.fvm3d_bc_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.fvm3d_bc_table.verticalHeader().setDefaultSectionSize(34)
        self.fvm3d_bc_table.verticalHeader().setMinimumSectionSize(34)
        self.fvm3d_bc_table.setFixedHeight(32 + 6 * 34 + 6)
        default_bcs = [
            ("bottom", "convection", "300.0", "25.0"),
            ("top",    "convection", "5.0",   "25.0"),
            ("left",   "convection", "5.0",   "25.0"),
            ("right",  "convection", "5.0",   "25.0"),
            ("front",  "convection", "5.0",   "25.0"),
            ("back",   "convection", "5.0",   "25.0"),
        ]
        for row, (fname, btype, p1, p2) in enumerate(default_bcs):
            it = QTableWidgetItem(fname)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.fvm3d_bc_table.setItem(row, 0, it)
            cb = QComboBox()
            cb.addItems(["convection", "temperature", "heat_flux", "adiabatic"])
            cb.setCurrentText(btype)
            cb.setStyleSheet("padding: 1px 6px; min-height: 22px; max-height: 28px;")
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
        post_box = QGroupBox("3D FVM 后处理视图与分析报告")
        pg = QGridLayout(post_box)
        pg.setContentsMargins(6, 6, 6, 6)
        pg.setHorizontalSpacing(6)
        pg.setVerticalSpacing(4)

        pg.addWidget(QLabel("当前视图:"), 0, 0)
        self.fvm3d_view_combo = QComboBox()
        self.fvm3d_view_combo.addItems([
            "3D 温度统计与实体云图总览",
            "3D 实体与内部正交剖切三联图 (CAE)",
            "3D 六表面温度展开云图 (2x3)",
            "3D 空间温差演化曲线 (T_max - T_min)"
        ])
        self.fvm3d_view_combo.currentIndexChanged.connect(self.render_fvm3d_view)
        pg.addWidget(self.fvm3d_view_combo, 0, 1, 1, 3)

        pg.addWidget(QLabel("云图色谱 Map:"), 1, 0)
        self.fvm3d_cmap_combo = QComboBox()
        self.fvm3d_cmap_combo.addItems(self.fvm3d_cmap_options)
        self.fvm3d_cmap_combo.setCurrentText("jet")
        self.fvm3d_cmap_combo.currentIndexChanged.connect(self.render_fvm3d_view)
        pg.addWidget(self.fvm3d_cmap_combo, 1, 1)

        self.fvm3d_snap_lbl = QLabel("时刻: -")
        pg.addWidget(self.fvm3d_snap_lbl, 1, 2, 1, 2)

        self.fvm3d_snap_slider = QSlider(Qt.Horizontal)
        self.fvm3d_snap_slider.setRange(0, 0)
        self.fvm3d_snap_slider.setEnabled(False)
        self.fvm3d_snap_slider.valueChanged.connect(self._on_fvm3d_snap_changed)
        pg.addWidget(self.fvm3d_snap_slider, 2, 0, 1, 4)

        self.fvm3d_report_btn = QPushButton("导出分析报告 (Markdown)")
        self.fvm3d_report_btn.setEnabled(False)
        self.fvm3d_report_btn.clicked.connect(self.export_fvm3d_report)
        pg.addWidget(self.fvm3d_report_btn, 3, 0, 1, 4)

        main_lay.addWidget(post_box)

        self._on_fvm3d_qtype_changed()
        return container

    # ------------------------------------------------------------------
    # Heat Source UI Helpers
    # ------------------------------------------------------------------
    def _on_fvm3d_qtype_changed(self):
        idx = self.fvm3d_qtype_combo.currentIndex()
        is_table = (idx == 0)
        is_const = (idx == 1)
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
            fname = it0.text().strip() if it0 else ""
            btype = self.fvm3d_bc_table.cellWidget(r, 1).currentText().strip()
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
        try:
            qmap = {0: 'table', 1: 'constant', 2: 'time_func', 3: 'temp_func'}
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

        thermal = res['thermal']
        t_snaps = thermal['t_snapshots']
        n_snaps = len(t_snaps)
        self.fvm3d_snap_slider.blockSignals(True)
        self.fvm3d_snap_slider.setRange(0, max(0, n_snaps - 1))
        self.fvm3d_snap_slider.setValue(max(0, n_snaps - 1))
        self.fvm3d_snap_slider.setEnabled(n_snaps > 1)
        self.fvm3d_snap_slider.blockSignals(False)
        self.fvm3d_snap_lbl.setText(f"时刻: {t_snaps[-1]:.1f} s ({n_snaps}帧)")

        self.render_fvm3d_view()

    def _on_fvm3d_snap_changed(self, idx: int):
        if not self.fvm3d_last_result:
            return
        t_snaps = self.fvm3d_last_result['thermal']['t_snapshots']
        if 0 <= idx < len(t_snaps):
            self.fvm3d_snap_lbl.setText(f"时刻: {t_snaps[idx]:.1f} s ({idx + 1}/{len(t_snaps)})")
        if self.fvm3d_view_combo.currentIndex() in (0, 1, 2):
            self.render_fvm3d_view()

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

        if view_idx == 0:
            render_3d_overview_on_fig(self.fig, thermal, snap_idx=snap_idx, cmap_name=cmap_name)
        elif view_idx == 1:
            render_cae_3d_cutaway_on_fig(self.fig, thermal, snap_idx=snap_idx, cmap_name=cmap_name)
        elif view_idx == 2:
            render_6_surfaces_on_fig(self.fig, thermal, snap_idx=snap_idx, cmap_name=cmap_name)
        elif view_idx == 3:
            self.fig.clf()
            ax = self.fig.add_subplot(111)
            t = thermal['time_history']
            st = thermal['stats']
            dt_arr = np.array(st['max']) - np.array(st['min'])
            ax.plot(t, dt_arr, color='#dc2626', lw=2.2, label=f'全域最大温差 ΔT = T_max - T_min (峰值={np.max(dt_arr):.2f}°C)')
            ax.plot(t, st['std'], color='#2563eb', lw=1.8, linestyle='--', label='体积加权温度标准差 σ_T')
            ax.set_title('3D 电芯空间温差与温度均匀性演化', fontsize=13, fontweight='bold')
            ax.set_xlabel('时间 Time (s)', fontsize=11)
            ax.set_ylabel('温差 (°C)', fontsize=11)
            ax.legend(loc='best', fontsize=10)
            ax.grid(True, linestyle='--', alpha=0.5)
            self.fig.tight_layout()

        self.canvas.draw_idle()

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
