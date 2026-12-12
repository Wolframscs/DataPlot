# -*- coding: utf-8 -*-
"""
DataPlot_normmodel_gui.py
NASA NDARC 归一化电池电压模型（Normalized Model）GUI Mixin 与后台辨识线程。
集成于 PlotterGUI -> SIMULATION -> 0D 统计模型（Mode 5）。
"""

import os
import re
import sys
import json
import traceback
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox, QRadioButton, QButtonGroup,
    QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog,
    QMessageBox, QTextEdit, QDialog, QApplication
)
from PySide6.QtCore import Qt, QThread, Signal

from DataPlot_fvm3d_post import _apply_plot_font_family
from DataPlot_peukert_gui import PeukertCopyPasteTable
from DataPlot_normmodel_engine import (
    DEFAULT_THERMAL_CFG,
    load_builtin_example,
    load_builtin_ocv,
    load_custom_ocv_file,
    export_ocv_csv,
    load_normmodel_excel,
    export_curves_to_wide_excel,
    export_blank_template_excel,
    export_master_curve_excel,
    compute_default_phys_bounds,
    identify_normmodel_branch,
    simulate_const_rates,
    simulate_const_power,
    simulate_profile,
    get_normmodel_markdown_formulas,
    export_normmodel_results,
    _pack_curve_dict,
)


def _nm_resource_path(rel_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    cand = os.path.join(base, rel_path)
    if os.path.exists(cand):
        return cand
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


def _parse_float_list(text: str):
    """解析逗号、顿号或斜杠分隔的浮点数列表（如 '25/35/45' 或 '0.5, 2, 5'）。"""
    tokens = [t.strip() for t in re.split(r"[,，、/\s;；]+", str(text).strip()) if t.strip()]
    return [float(t) for t in tokens]


class CustomOcvSelectDialog(QDialog):
    """自定义 OCV 文件（Excel/CSV）Sheet 与 SOC/OCV 列选择对话框。"""
    def __init__(self, filepath: str, parent=None):
        super().__init__(parent)
        self.filepath = filepath
        self.is_excel = not filepath.lower().endswith(".csv")
        self.setWindowTitle("选择 OCV 曲线对应列")
        self.resize(400, 180)
        lay = QGridLayout(self)
        lay.setSpacing(8)

        self.sheet_combo = QComboBox()
        self.soc_combo = QComboBox()
        self.ocv_combo = QComboBox()

        row = 0
        if self.is_excel:
            self._xl = pd.ExcelFile(filepath)
            self.sheet_combo.addItems(self._xl.sheet_names)
            self.sheet_combo.currentTextChanged.connect(self._reload_columns)
            lay.addWidget(QLabel("工作表 Sheet:"), row, 0)
            lay.addWidget(self.sheet_combo, row, 1)
            row += 1
        else:
            self._xl = None

        lay.addWidget(QLabel("SOC 列 (0~1 或 0~100):"), row, 0)
        lay.addWidget(self.soc_combo, row, 1)
        row += 1
        lay.addWidget(QLabel("OCV 列 (V):"), row, 0)
        lay.addWidget(self.ocv_combo, row, 1)
        row += 1

        btn_row = QHBoxLayout()
        btn_ok = QPushButton("确定导入")
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(btn_ok, 1)
        btn_row.addWidget(btn_cancel, 1)
        lay.addLayout(btn_row, row, 0, 1, 2)

        self._reload_columns()

    def _reload_columns(self):
        if self.is_excel:
            df = self._xl.parse(self.sheet_combo.currentText(), nrows=5)
        else:
            df = pd.read_csv(self.filepath, nrows=5)
        cols = [str(c) for c in df.columns]
        self.soc_combo.clear()
        self.ocv_combo.clear()
        self.soc_combo.addItems(cols)
        self.ocv_combo.addItems(cols)
        for i, c in enumerate(cols):
            cl = c.lower()
            if "soc" in cl:
                self.soc_combo.setCurrentIndex(i)
            if "ocv" in cl or "volt" in cl or "电压" in cl:
                self.ocv_combo.setCurrentIndex(i)
        if self.soc_combo.currentIndex() == self.ocv_combo.currentIndex() and len(cols) >= 2:
            self.soc_combo.setCurrentIndex(0)
            self.ocv_combo.setCurrentIndex(1)

    def get_selection(self):
        sh = self.sheet_combo.currentText() if self.is_excel else None
        return sh, self.soc_combo.currentText(), self.ocv_combo.currentText()


class NormModelIdentifyWorker(QThread):
    """后台执行纯 NumPy PSO + Nelder-Mead 全量参数辨识线程。"""
    log_signal = Signal(str)
    finished_signal = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, dis_curves, chg_curves, cfg):
        super().__init__()
        self.dis_curves = dis_curves
        self.chg_curves = chg_curves
        self.cfg = cfg
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            out = {"dis_model": None, "chg_model": None}
            q_max = float(self.cfg["q_max"])
            v_max = float(self.cfg["v_max"])
            t_ref = float(self.cfg["t_ref"])
            master_method = str(self.cfg.get("master_method", "gaussian"))
            n_particles = int(self.cfg["n_particles"])
            max_iter = int(self.cfg["max_iter"])
            n_grid = int(self.cfg["n_grid"])
            cc_thresh = self.cfg.get("cc_thresh", 0.95)
            custom_bounds = self.cfg.get("custom_bounds", None)

            if self.dis_curves:
                self.log_signal.emit(
                    f"[NormModel] 开始辨识放电模型（{len(self.dis_curves)} 条曲线, 主曲线={master_method}, T_ref={t_ref:.1f}℃）..."
                )
                out["dis_model"] = identify_normmodel_branch(
                    self.dis_curves, temp_ref=t_ref, q_max=q_max, v_max=v_max,
                    direction="discharge", master_method=master_method,
                    n_particles=n_particles, max_iter=max_iter, n_grid=n_grid,
                    progress_cb=lambda msg: self.log_signal.emit(msg),
                    cancel_cb=lambda: self._cancelled,
                    cc_thresh=None, custom_bounds=custom_bounds,
                )
                m = out["dis_model"]
                self.log_signal.emit(
                    f"[NormModel] 放电模型完成: R={m['r_cell']*1000:.3f} mΩ, "
                    f"RMSE={m['mean_rmse_mv']:.2f} mV, MPE={m['mean_mpe_pct']:.2f}%, R2={m['mean_r2']:.4f}"
                )

            if self.chg_curves:
                cc_info = f", 恒流阈值={cc_thresh:g}" if (cc_thresh and float(cc_thresh) > 0) else ""
                self.log_signal.emit(
                    f"[NormModel] 开始辨识充电模型（{len(self.chg_curves)} 条曲线, 主曲线={master_method}, T_ref={t_ref:.1f}℃{cc_info}）..."
                )
                out["chg_model"] = identify_normmodel_branch(
                    self.chg_curves, temp_ref=t_ref, q_max=q_max, v_max=v_max,
                    direction="charge", master_method=master_method,
                    n_particles=n_particles, max_iter=max_iter, n_grid=n_grid,
                    progress_cb=lambda msg: self.log_signal.emit(msg),
                    cancel_cb=lambda: self._cancelled,
                    cc_thresh=cc_thresh, custom_bounds=custom_bounds,
                )
                m = out["chg_model"]
                self.log_signal.emit(
                    f"[NormModel] 充电模型完成: R={m['r_cell']*1000:.3f} mΩ, "
                    f"RMSE={m['mean_rmse_mv']:.2f} mV, MPE={m['mean_mpe_pct']:.2f}%, R2={m['mean_r2']:.4f}"
                )

            if out["dis_model"] is None and out["chg_model"] is None:
                raise ValueError("请先导入并勾选至少一条放电或充电曲线。")
            self.finished_signal.emit(out)
        except InterruptedError as e:
            self.error_signal.emit(str(e))
        except Exception as e:
            self.error_signal.emit(f"{e}\n{traceback.format_exc()}")


class NormModelMixin:
    """DataPlot 0D 归一化电压模型 (NDARC Normalized Model) 界面与交互 Mixin。"""

    def _nm_make_collapsible_box(self, title: str, checked: bool = True):
        box = QGroupBox(title)
        box.setCheckable(True)
        box.setChecked(checked)
        outer = QVBoxLayout(box)
        outer.setContentsMargins(4, 6, 4, 4)
        outer.setSpacing(2)
        content = QWidget()
        inner = QVBoxLayout(content)
        inner.setContentsMargins(2, 2, 2, 2)
        inner.setSpacing(5)
        outer.addWidget(content)
        content.setVisible(checked)
        box.toggled.connect(content.setVisible)
        return box, inner

    def _build_normmodel_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.normmodel_worker = None
        self.nm_curves = []
        self.nm_dis_model = None
        self.nm_chg_model = None
        self.nm_sim_result = None
        self.nm_custom_ocv_soc = None
        self.nm_custom_ocv_v = None
        self.nm_custom_ocv_label = ""
        self._nm_prev_sim_temp = "25"
        self._nm_syncing_table = False

        # ── 0. NDARC Normalized Model 公式显示选项卡（加载 Normalized Model.svg） ──
        eq_box, eq_lay = self._nm_make_collapsible_box("NDARC Normalized Model", checked=True)
        svg_loaded = False
        try:
            from DataPlot_simulation import ResponsiveSvgWidget, load_fixed_svg_bytes
            svg_bytes = load_fixed_svg_bytes(("Normalized Model.svg", "NDARC Norm Model.svg"), __file__)
            if svg_bytes:
                w_svg = ResponsiveSvgWidget(svg_bytes)
                if w_svg.is_valid():
                    eq_lay.addWidget(w_svg)
                    svg_loaded = True
        except Exception:
            svg_loaded = False
        if not svg_loaded:
            lbl_fb = QLabel(
                "kd = (Q / Qmax) * (1 + kdI * I - kdT * dT)\n"
                "V_sim = Vmax * Fv(kd) + kVT * dT^3 -/+ I * R\n"
                "m * Cp * dT/dt = I * (V_sim - OCV) - h * As * (T - Tamb)"
            )
            lbl_fb.setStyleSheet(
                "background:#ffffff; color:#0f172a; padding:8px; border:1px solid #cbd5e1; "
                "border-radius:4px; font-family:Consolas, monospace; font-size:11px;"
            )
            eq_lay.addWidget(lbl_fb)

        layout.addWidget(eq_box)

        # ── 1. 测试参数输入表 ──
        data_box, data_lay = self._nm_make_collapsible_box("测试参数输入表", checked=True)

        row_ex = QHBoxLayout()
        row_ex.addWidget(QLabel("参考示例:"))
        self.nm_example_combo = QComboBox()
        self.nm_example_combo.addItem("LFP (A123 26650, 2.5 Ah)", "LFP")
        self.nm_example_combo.addItem("NMC (LG M50 21700, 5.0 Ah)", "NMC")
        self.nm_example_combo.addItem("NCA (Panasonic 18650, 3.2 Ah)", "NCA")
        row_ex.addWidget(self.nm_example_combo, 1)
        btn_load_ex = QPushButton("加载示例")
        btn_load_ex.clicked.connect(self._nm_load_builtin_example)
        btn_save_ex = QPushButton("保存示例")
        btn_save_ex.clicked.connect(self._nm_save_example_excel)
        row_ex.addWidget(btn_load_ex)
        row_ex.addWidget(btn_save_ex)
        data_lay.addLayout(row_ex)

        # 4 个按钮均分宽度：下载模板 | 放电数据 | 充电数据 | 清除数据
        row_imp = QHBoxLayout()
        btn_dl_tpl = QPushButton("下载模板")
        btn_dl_tpl.clicked.connect(self._nm_download_template)
        btn_imp_dis = QPushButton("加载放电数据")
        btn_imp_dis.clicked.connect(lambda: self._nm_import_excel("discharge"))
        btn_imp_chg = QPushButton("加载充电数据")
        btn_imp_chg.clicked.connect(lambda: self._nm_import_excel("charge"))
        btn_clear_data = QPushButton("清除加载数据")
        btn_clear_data.clicked.connect(self._nm_clear_data)
        for b in (btn_dl_tpl, btn_imp_dis, btn_imp_chg, btn_clear_data):
            row_imp.addWidget(b, 1)
        data_lay.addLayout(row_imp)

        # 同一行：充电极性（正/负） + 温度工况（选择框 全选 清除）
        row_pol_flt = QHBoxLayout()
        row_pol_flt.setSpacing(4)
        row_pol_flt.addWidget(QLabel("充电极性:"))
        self.nm_pol_pos_rb = QRadioButton("正")
        self.nm_pol_neg_rb = QRadioButton("负")
        self.nm_pol_pos_rb.setChecked(True)
        self.nm_pol_group = QButtonGroup(panel)
        self.nm_pol_group.addButton(self.nm_pol_pos_rb, 0)
        self.nm_pol_group.addButton(self.nm_pol_neg_rb, 1)
        self.nm_pol_group.idClicked.connect(self._nm_on_sign_changed)
        row_pol_flt.addWidget(self.nm_pol_pos_rb)
        row_pol_flt.addWidget(self.nm_pol_neg_rb)

        row_pol_flt.addWidget(QLabel("温度工况:"))
        self.nm_temp_filter_combo = QComboBox()
        self.nm_temp_filter_combo.addItem("全部温度", "ALL")
        self.nm_temp_filter_combo.currentIndexChanged.connect(self._nm_apply_temp_filter)
        row_pol_flt.addWidget(self.nm_temp_filter_combo, 1)

        btn_sel_all = QPushButton("全选")
        btn_sel_all.clicked.connect(lambda: self._nm_toggle_all_curves(True))
        btn_sel_none = QPushButton("清除")
        btn_sel_none.clicked.connect(lambda: self._nm_toggle_all_curves(False))
        row_pol_flt.addWidget(btn_sel_all)
        row_pol_flt.addWidget(btn_sel_none)
        data_lay.addLayout(row_pol_flt)

        # 测试数据绘图行：恒流阈值 | 绘图选择 | 容量/时间 | 电压/电流/温度/1x3联图 | 绘制
        row_raw_plot = QHBoxLayout()
        row_raw_plot.setSpacing(4)
        row_raw_plot.addWidget(QLabel("恒流阈值:"))
        self.nm_cc_thresh_edit = QLineEdit("0.95")
        self.nm_cc_thresh_edit.setMaximumWidth(48)
        self.nm_cc_thresh_edit.setToolTip("充电模型自动截取纯恒流 (CC) 段阈值 (I >= 阈值*I_cc)，填 0 或留空则不截取")
        row_raw_plot.addWidget(self.nm_cc_thresh_edit)
        row_raw_plot.addWidget(QLabel("绘图选择:"))
        self.nm_raw_x_combo = QComboBox()
        self.nm_raw_x_combo.addItems(["容量/Ah", "时间/s"])
        self.nm_raw_y_combo = QComboBox()
        self.nm_raw_y_combo.addItems(["电压/V", "电流/A", "温度/℃", "1×3 (V/I/T)"])
        row_raw_plot.addWidget(self.nm_raw_x_combo, 1)
        row_raw_plot.addWidget(self.nm_raw_y_combo, 1)
        btn_plot_raw = QPushButton("绘制")
        btn_plot_raw.clicked.connect(self._nm_plot_selected_raw_curves)
        row_raw_plot.addWidget(btn_plot_raw)
        data_lay.addLayout(row_raw_plot)

        self.nm_data_table = QTableWidget(0, 7)
        self.nm_data_table.setHorizontalHeaderLabels(
            ["选用", "方向", "温度/℃", "倍率/C", "点数", "容量/Ah", "电流/A"]
        )
        self.nm_data_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.nm_data_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.nm_data_table.verticalHeader().setVisible(False)
        self.nm_data_table.setFixedHeight(175)
        self.nm_data_table.itemChanged.connect(self._nm_on_table_item_changed)
        data_lay.addWidget(self.nm_data_table)
        layout.addWidget(data_box)

        # ── 2. 模型配置（含归一化主曲线方法 + 可复制 4x2 辨识结果表格） ──
        cfg_box, cfg_lay = self._nm_make_collapsible_box("模型配置", checked=True)
        g_cfg = QGridLayout()
        g_cfg.setSpacing(5)
        self.nm_qmax_edit = QLineEdit("2.50")
        self.nm_qmax_edit.setToolTip("辨识样本电芯的基准容量 (Ah)，同时用于缺少电流列数据时的安时积分推算")
        self.nm_vmax_edit = QLineEdit("3.60")
        self.nm_vmin_edit = QLineEdit("2.00")
        self.nm_tref_edit = QLineEdit("25.0")
        self.nm_npart_edit = QLineEdit("35")
        self.nm_niter_edit = QLineEdit("80")
        self.nm_master_method_combo = QComboBox()
        self.nm_master_method_combo.addItem("高斯核回归", "gaussian")
        self.nm_master_method_combo.addItem("线性插值", "linear")
        self.nm_ngrid_edit = QLineEdit("250")

        specs = [
            ("基准容量 /Ah:",  self.nm_qmax_edit,           0, 0),
            ("上限电压 /V:",   self.nm_vmax_edit,           0, 2),
            ("下限电压 /V:",   self.nm_vmin_edit,           1, 0),
            ("参考温度 /℃:",   self.nm_tref_edit,           1, 2),
            ("种群规模:",      self.nm_npart_edit,          2, 0),
            ("迭代次数:",      self.nm_niter_edit,          2, 2),
            ("归一化主曲线:",  self.nm_master_method_combo, 3, 0),
            ("主曲线网格数:",  self.nm_ngrid_edit,          3, 2),
        ]
        for txt, w, r, c in specs:
            g_cfg.addWidget(QLabel(txt), r, c)
            g_cfg.addWidget(w, r, c + 1)
        cfg_lay.addLayout(g_cfg)

        # 4 个参数的寻优辨识范围（自动按数据最大电流初始化，支持用户手动微调）
        g_bnd = QGridLayout()
        g_bnd.setSpacing(4)
        self.nm_bnd_kdi_lo = QLineEdit("-0.02")
        self.nm_bnd_kdi_hi = QLineEdit("0.06")
        self.nm_bnd_kdt_lo = QLineEdit("-0.04")
        self.nm_bnd_kdt_hi = QLineEdit("0.04")
        self.nm_bnd_r_lo = QLineEdit("0.2")
        self.nm_bnd_r_hi = QLineEdit("100.0")
        self.nm_bnd_kvt_lo = QLineEdit("-8e-5")
        self.nm_bnd_kvt_hi = QLineEdit("8e-5")

        def _make_range_row(lo_e, hi_e):
            w_r = QWidget()
            hl = QHBoxLayout(w_r)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(3)
            hl.addWidget(lo_e, 1)
            hl.addWidget(QLabel("~"))
            hl.addWidget(hi_e, 1)
            return w_r

        bnd_specs = [
            ("k_dI范围(1/A):",  _make_range_row(self.nm_bnd_kdi_lo, self.nm_bnd_kdi_hi), 0, 0),
            ("k_dT范围(1/K):",  _make_range_row(self.nm_bnd_kdt_lo, self.nm_bnd_kdt_hi), 0, 2),
            ("内阻R范围(mΩ):",  _make_range_row(self.nm_bnd_r_lo,   self.nm_bnd_r_hi),   1, 0),
            ("k_VT范围(V/K³):", _make_range_row(self.nm_bnd_kvt_lo, self.nm_bnd_kvt_hi), 1, 2),
        ]
        for txt, w, r, c in bnd_specs:
            g_bnd.addWidget(QLabel(txt), r, c)
            g_bnd.addWidget(w, r, c + 1)
        g_bnd.setColumnStretch(1, 1)
        g_bnd.setColumnStretch(3, 1)
        cfg_lay.addLayout(g_bnd)

        # 第 1 行按钮：开始辨识 | 终止辨识 | 绘制曲线（均分宽度）
        row_id_btn = QHBoxLayout()
        self.nm_run_id_btn = QPushButton("开始辨识")
        self.nm_run_id_btn.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        self.nm_run_id_btn.clicked.connect(self.start_normmodel_identify)
        self.nm_stop_id_btn = QPushButton("终止辨识")
        self.nm_stop_id_btn.setStyleSheet(
            "background-color:#dc2626; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        self.nm_stop_id_btn.setEnabled(False)
        self.nm_stop_id_btn.clicked.connect(self.stop_normmodel_identify)
        self.nm_plot_master_btn = QPushButton("绘制曲线")
        self.nm_plot_master_btn.setStyleSheet(
            "background-color:#059669; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        self.nm_plot_master_btn.clicked.connect(self._nm_plot_master_curve_click)
        for b in (self.nm_run_id_btn, self.nm_stop_id_btn, self.nm_plot_master_btn):
            row_id_btn.addWidget(b, 1)
        cfg_lay.addLayout(row_id_btn)

        # 第 2 行按钮：保存参数 | 导入参数 | 保存曲线（均分宽度）
        row_io_btn = QHBoxLayout()
        btn_save_cfg = QPushButton("保存参数")
        btn_save_cfg.clicked.connect(self._nm_save_model_json)
        btn_load_cfg = QPushButton("导入参数")
        btn_load_cfg.clicked.connect(self._nm_load_model_json)
        btn_save_curve = QPushButton("保存曲线")
        btn_save_curve.clicked.connect(self._nm_save_master_curve_excel)
        for b in (btn_save_cfg, btn_load_cfg, btn_save_curve):
            row_io_btn.addWidget(b, 1)
        cfg_lay.addLayout(row_io_btn)

        # 辨识结果：4 行 × 4 列（4x2 键值表），支持 Ctrl+C 直接粘贴至 Excel
        self.nm_res_branch_combo = QComboBox()
        self.nm_res_branch_combo.addItem("放电模式", "discharge")
        self.nm_res_branch_combo.addItem("充电模式", "charge")
        self.nm_res_branch_combo.addItem("混合模式", "mixed")
        self.nm_res_branch_combo.currentIndexChanged.connect(self._nm_on_branch_changed)

        self.nm_res_table = PeukertCopyPasteTable(4, 4)
        self.nm_res_table.horizontalHeader().setVisible(False)
        self.nm_res_table.verticalHeader().setVisible(False)
        self.nm_res_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.nm_res_table.setFixedHeight(124)
        self.nm_res_table.setToolTip("选中表格单元格可直接复制至 Excel")
        res_labels = [
            ("辨识模式",      "k_dT (1/K)"),
            ("k_dI (1/A)",    "k_VT (V/K³)"),
            ("Rmohm (mΩ)",    "决定系数 R²"),
            ("RMSE (mV)",     "MPE (%)"),
        ]
        for r_i, (k_l, k_r) in enumerate(res_labels):
            self.nm_res_table.setRowHeight(r_i, 29)
            it_kl = QTableWidgetItem(k_l)
            it_kl.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it_kl.setTextAlignment(Qt.AlignCenter)
            self.nm_res_table.setItem(r_i, 0, it_kl)

            it_vl = QTableWidgetItem("放电模式" if r_i == 0 else "-")
            it_vl.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it_vl.setTextAlignment(Qt.AlignCenter)
            self.nm_res_table.setItem(r_i, 1, it_vl)

            it_kr = QTableWidgetItem(k_r)
            it_kr.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it_kr.setTextAlignment(Qt.AlignCenter)
            self.nm_res_table.setItem(r_i, 2, it_kr)

            it_vr = QTableWidgetItem("-")
            it_vr.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it_vr.setTextAlignment(Qt.AlignCenter)
            self.nm_res_table.setItem(r_i, 3, it_vr)
        self.nm_res_table.setCellWidget(0, 1, self.nm_res_branch_combo)
        cfg_lay.addWidget(self.nm_res_table)
        layout.addWidget(cfg_box)

        # ── 3. 仿真工况（规整 2 列对齐网格 + 时间-倍率表 + 跨容量缩放/内阻因子 + Bernardi 集总热模型） ──
        sim_box, sim_lay = self._nm_make_collapsible_box("仿真工况", checked=True)

        g_sim = QGridLayout()
        g_sim.setSpacing(5)
        g_sim.setColumnStretch(1, 1)
        g_sim.setColumnStretch(3, 1)

        self.nm_sim_mode_combo = QComboBox()
        self.nm_sim_mode_combo.addItem("恒倍率/电流", "const_rate")
        self.nm_sim_mode_combo.addItem("恒功率", "const_power")
        self.nm_sim_mode_combo.addItem("时间-倍率表", "rate")
        self.nm_sim_mode_combo.addItem("时间-电流表", "current")
        self.nm_sim_mode_combo.addItem("时间-功率表", "power")
        self.nm_sim_mode_combo.currentIndexChanged.connect(self._nm_on_sim_mode_changed)

        self.nm_sim_dir_combo = QComboBox()
        self.nm_sim_dir_combo.addItem("放电", "discharge")
        self.nm_sim_dir_combo.addItem("充电", "charge")
        self.nm_sim_dir_combo.addItem("混合", "mixed")
        self.nm_sim_dir_combo.currentIndexChanged.connect(self._nm_on_sim_dir_changed)

        self.nm_sim_dt_edit = QLineEdit("")
        self.nm_sim_dt_edit.setPlaceholderText("空值自适应")
        self.nm_sim_dt_edit.setToolTip("时间步长(s)：留空自适应；表格工况模式下填正数将自动按该步长线性加密重采样")

        self.nm_sim_temp_edit = QLineEdit("25")
        self.nm_sim_temp_edit.setPlaceholderText("如 25/35/45")

        self.nm_sim_soc0_edit = QLineEdit("100.0")

        self.nm_sim_cycles_edit = QLineEdit("1")
        self.nm_sim_cycles_edit.setEnabled(False)
        self.nm_sim_cycles_edit.setToolTip("仅针对表格工况模式激活，例如输入 10 表示连续执行 10 圈工况循环")

        self.nm_sim_qmax_edit = QLineEdit("2.50")
        self.nm_sim_qmax_edit.setToolTip("目标待仿真电芯容量 (Ah)，例如将 2.5 Ah 软包模型迁移至 314 Ah 方壳电芯")
        self.nm_sim_rfactor_edit = QLineEdit("1.0")
        self.nm_sim_rfactor_edit.setToolTip("内阻缩放因子 α_R = R_sim / R_ref，默认自动等于 模型配置电芯容量 / 仿真电芯容量，也可手动微调")
        self.nm_sim_qmax_edit.textEdited.connect(self._nm_update_default_rfactor)
        self.nm_qmax_edit.textEdited.connect(self._nm_update_default_rfactor)

        self.nm_sim_vmax_edit = QLineEdit("3.60")
        self.nm_sim_vmin_edit = QLineEdit("2.00")
        self.nm_sim_socmax_edit = QLineEdit("100.0")
        self.nm_sim_socmin_edit = QLineEdit("0.0")
        self.nm_vmax_edit.textEdited.connect(lambda txt: self.nm_sim_vmax_edit.setText(txt))
        self.nm_vmin_edit.textEdited.connect(lambda txt: self.nm_sim_vmin_edit.setText(txt))

        sim_grid_specs = [
            ("模式选择:",    self.nm_sim_mode_combo,   0, 0),
            ("仿真工况:",    self.nm_sim_dir_combo,    0, 2),
            ("时间步长/s:",  self.nm_sim_dt_edit,      1, 0),
            ("恒定温度/℃:",  self.nm_sim_temp_edit,    1, 2),
            ("初始SOC/%:",   self.nm_sim_soc0_edit,    2, 0),
            ("循环圈数:",    self.nm_sim_cycles_edit,  2, 2),
            ("电芯容量/Ah:", self.nm_sim_qmax_edit,    3, 0),
            ("内阻因子:",    self.nm_sim_rfactor_edit, 3, 2),
            ("上限电压/V:",  self.nm_sim_vmax_edit,    4, 0),
            ("下限电压/V:",  self.nm_sim_vmin_edit,    4, 2),
            ("上限SOC/%:",   self.nm_sim_socmax_edit,  5, 0),
            ("下限SOC/%:",   self.nm_sim_socmin_edit,  5, 2),
        ]
        for txt, w, r, c in sim_grid_specs:
            g_sim.addWidget(QLabel(txt), r, c)
            g_sim.addWidget(w, r, c + 1)
        sim_lay.addLayout(g_sim)

        # 模式 1：恒倍率 / 恒流输入区
        self.nm_const_widget = QWidget()
        c_lay = QHBoxLayout(self.nm_const_widget)
        c_lay.setContentsMargins(0, 0, 0, 0)
        c_lay.setSpacing(4)
        c_lay.addWidget(QLabel("倍率/电流:"))
        self.nm_rates_edit = QLineEdit("0.5, 2, 5")
        self.nm_rate_unit_combo = QComboBox()
        self.nm_rate_unit_combo.addItems(["C", "A"])
        c_lay.addWidget(self.nm_rates_edit, 1)
        c_lay.addWidget(self.nm_rate_unit_combo)
        sim_lay.addWidget(self.nm_const_widget)

        # 模式 2：恒功率输入区
        self.nm_const_power_widget = QWidget()
        cp_lay = QHBoxLayout(self.nm_const_power_widget)
        cp_lay.setContentsMargins(0, 0, 0, 0)
        cp_lay.setSpacing(4)
        cp_lay.addWidget(QLabel("恒定功率/W:"))
        self.nm_const_power_edit = QLineEdit("10, 25, 40")
        self.nm_const_power_edit.setPlaceholderText("如 10, 25, 40")
        cp_lay.addWidget(self.nm_const_power_edit, 1)
        self.nm_const_power_widget.setVisible(False)
        sim_lay.addWidget(self.nm_const_power_widget)

        # 模式 3 / 4：时间/SOC 工况表输入区
        self.nm_profile_widget = QWidget()
        p_lay = QVBoxLayout(self.nm_profile_widget)
        p_lay.setContentsMargins(0, 2, 0, 2)
        p_lay.setSpacing(4)

        # 第 3 行：时间格式（时间/s | SOC/%） | 导入工况 | 示例工况
        row_pt = QHBoxLayout()
        row_pt.setSpacing(4)
        row_pt.addWidget(QLabel("时间格式:"))
        self.nm_profile_tmode_combo = QComboBox()
        self.nm_profile_tmode_combo.addItem("时间/s", "time")
        self.nm_profile_tmode_combo.addItem("SOC/%", "soc")
        self.nm_profile_tmode_combo.currentIndexChanged.connect(self._nm_on_sim_mode_changed)
        row_pt.addWidget(self.nm_profile_tmode_combo, 1)
        btn_imp_prof = QPushButton("导入工况")
        btn_imp_prof.clicked.connect(self._nm_import_profile_file)
        btn_ex_prof = QPushButton("示例工况")
        btn_ex_prof.clicked.connect(self._nm_fill_example_profile)
        row_pt.addWidget(btn_imp_prof, 1)
        row_pt.addWidget(btn_ex_prof, 1)
        p_lay.addLayout(row_pt)

        # 行编辑按钮：添加行 | 删除行 | 清除行（均分宽度）
        row_pe = QHBoxLayout()
        row_pe.setSpacing(4)
        btn_add_row = QPushButton("添加行")
        btn_add_row.clicked.connect(self._nm_profile_add_row)
        btn_del_row = QPushButton("删除行")
        btn_del_row.clicked.connect(self._nm_profile_del_row)
        btn_clr_row = QPushButton("清除行")
        btn_clr_row.clicked.connect(lambda: self.nm_profile_table.setRowCount(0))
        for b in (btn_add_row, btn_del_row, btn_clr_row):
            row_pe.addWidget(b, 1)
        p_lay.addLayout(row_pe)

        self.nm_profile_table = PeukertCopyPasteTable(0, 4)
        self.nm_profile_table.setHorizontalHeaderLabels(["时间/s", "电流/A", "温度/℃(可空)", "静置/s"])
        self.nm_profile_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.nm_profile_table.verticalHeader().setVisible(False)
        self.nm_profile_table.setFixedHeight(140)
        p_lay.addWidget(self.nm_profile_table)
        self.nm_profile_widget.setVisible(False)
        sim_lay.addWidget(self.nm_profile_widget)

        # 可选 Bernardi 集总热模型开关与参数面板
        self.nm_thermal_chk = QCheckBox("集总热模型 (Bernardi 产热)")
        self.nm_thermal_chk.setChecked(False)
        self.nm_thermal_chk.toggled.connect(self._nm_on_thermal_toggled)
        sim_lay.addWidget(self.nm_thermal_chk)

        self.nm_thermal_widget = QWidget()
        th_vlay = QVBoxLayout(self.nm_thermal_widget)
        th_vlay.setContentsMargins(4, 2, 4, 2)
        th_vlay.setSpacing(4)

        row_ocv = QHBoxLayout()
        row_ocv.setSpacing(4)
        row_ocv.addWidget(QLabel("示例 OCV:"))
        self.nm_ocv_combo = QComboBox()
        self.nm_ocv_combo.addItem("LFP 示例 OCV (0.05C)", "LFP")
        self.nm_ocv_combo.addItem("NMC 示例 OCV (0.05C)", "NMC")
        self.nm_ocv_combo.addItem("NCA 示例 OCV (0.05C)", "NCA")
        self.nm_ocv_combo.addItem("自定义 OCV 文件", "custom")
        self.nm_ocv_combo.currentIndexChanged.connect(self._nm_on_ocv_source_changed)
        row_ocv.addWidget(self.nm_ocv_combo, 1)
        btn_save_ocv = QPushButton("保存数据")
        btn_save_ocv.clicked.connect(self._nm_save_ocv_csv)
        btn_preview_ocv = QPushButton("预览")
        btn_preview_ocv.clicked.connect(self._nm_preview_ocv_curve)
        row_ocv.addWidget(btn_save_ocv)
        row_ocv.addWidget(btn_preview_ocv)
        th_vlay.addLayout(row_ocv)

        self.nm_custom_ocv_row = QWidget()
        cocv_lay = QHBoxLayout(self.nm_custom_ocv_row)
        cocv_lay.setContentsMargins(0, 0, 0, 0)
        self.nm_custom_ocv_edit = QLineEdit()
        self.nm_custom_ocv_edit.setReadOnly(True)
        self.nm_custom_ocv_edit.setPlaceholderText("请选择 xlsx 或 csv OCV 文件...")
        btn_sel_ocv = QPushButton("选择OCV")
        btn_sel_ocv.clicked.connect(self._nm_import_custom_ocv)
        cocv_lay.addWidget(self.nm_custom_ocv_edit, 1)
        cocv_lay.addWidget(btn_sel_ocv)
        self.nm_custom_ocv_row.setVisible(False)
        th_vlay.addWidget(self.nm_custom_ocv_row)

        th_grid = QGridLayout()
        th_grid.setSpacing(4)
        self.nm_th_mass_edit = QLineEdit(str(DEFAULT_THERMAL_CFG["mass_kg"]))
        self.nm_th_cp_edit = QLineEdit(str(DEFAULT_THERMAL_CFG["cp"]))
        self.nm_th_h_edit = QLineEdit(str(DEFAULT_THERMAL_CFG["h_conv"]))
        self.nm_th_area_edit = QLineEdit(str(DEFAULT_THERMAL_CFG["area_m2"]))
        self.nm_th_area_edit.setPlaceholderText("空值按电芯尺寸计算")
        self.nm_th_tamb_edit = QLineEdit(str(DEFAULT_THERMAL_CFG["t_amb"]))
        self.nm_th_tinit_edit = QLineEdit(str(DEFAULT_THERMAL_CFG["t_init"]))
        th_items = [
            ("电芯质量/kg:",       self.nm_th_mass_edit,  0, 0),
            ("比热容/(J/kg·K):",   self.nm_th_cp_edit,    0, 2),
            ("换热系数/(W/m²·K):", self.nm_th_h_edit,     1, 0),
            ("换热面积/m²:",       self.nm_th_area_edit,  1, 2),
            ("环境温度/℃:",        self.nm_th_tamb_edit,  2, 0),
            ("初始温度/℃:",        self.nm_th_tinit_edit, 2, 2),
        ]
        for txt, w, r, c in th_items:
            th_grid.addWidget(QLabel(txt), r, c)
            th_grid.addWidget(w, r, c + 1)
        th_vlay.addLayout(th_grid)

        row_dim = QHBoxLayout()
        row_dim.addWidget(QLabel("电芯尺寸/mm:"))
        self.nm_dim_l_edit = QLineEdit()
        self.nm_dim_l_edit.setPlaceholderText("厚度")
        self.nm_dim_w_edit = QLineEdit()
        self.nm_dim_w_edit.setPlaceholderText("宽度")
        self.nm_dim_h_edit = QLineEdit()
        self.nm_dim_h_edit.setPlaceholderText("高度")
        for de in (self.nm_dim_l_edit, self.nm_dim_w_edit, self.nm_dim_h_edit):
            row_dim.addWidget(de, 1)
        th_vlay.addLayout(row_dim)

        self.nm_thermal_widget.setVisible(False)
        sim_lay.addWidget(self.nm_thermal_widget)
        layout.addWidget(sim_box)

        # ── 4. 计算后处理（2x3 均宽操作按钮 + 绘图控制，完全对齐容量模型 Peukert 风格布局） ──
        post_box, post_lay = self._nm_make_collapsible_box("计算后处理", checked=True)

        # 2×3 均宽操作按钮：开始计算 | 终止计算 | 保存数据 / 保存配置 | 导入配置 | 导入绘图
        row_pbtn1 = QHBoxLayout()
        btn_run_sim = QPushButton("开始计算")
        btn_run_sim.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_run_sim.clicked.connect(self._nm_run_forward_sim)
        btn_stop_sim = QPushButton("终止计算")
        btn_stop_sim.setStyleSheet(
            "background-color:#dc2626; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_stop_sim.clicked.connect(self._nm_stop_calc)
        btn_exp_res = QPushButton("保存数据")
        btn_exp_res.setStyleSheet(
            "background-color:#059669; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_exp_res.clicked.connect(self._nm_export_results)
        for b in (btn_run_sim, btn_stop_sim, btn_exp_res):
            row_pbtn1.addWidget(b, 1)
        post_lay.addLayout(row_pbtn1)

        row_pbtn2 = QHBoxLayout()
        btn_save_all = QPushButton("保存配置")
        btn_save_all.setStyleSheet(
            "background-color:#7c3aed; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_save_all.clicked.connect(self._nm_save_full_config_json)
        btn_load_all = QPushButton("导入配置")
        btn_load_all.setStyleSheet(
            "background-color:#0284c7; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_load_all.clicked.connect(self._nm_load_full_config_json)
        btn_to_gen = QPushButton("导入绘图")
        btn_to_gen.setStyleSheet(
            "background-color:#d97706; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_to_gen.clicked.connect(self.import_normmodel_to_general)
        for b in (btn_save_all, btn_load_all, btn_to_gen):
            row_pbtn2.addWidget(b, 1)
        post_lay.addLayout(row_pbtn2)

        row_pv = QHBoxLayout()
        row_pv.addWidget(QLabel("绘图选择:"))
        self.nm_view_combo = QComboBox()
        view_items = [
            ("预测曲线 (原始 vs 预测)", "fit_cmp"),
            ("原始曲线 vs 归一化主曲线", "raw_norm"),
            ("原始曲线", "raw_only"),
            ("归一化主曲线", "norm_only"),
            ("仿真工况 (混合)", "sim_v31"),
            ("仿真工况-电压", "sim_v"),
            ("仿真工况-电流/功率", "sim_ip"),
            ("仿真工况-温度", "sim_t"),
            ("SOC-OCV 曲线", "ocv"),
            ("PSO 优化收敛轨迹", "pso_conv"),
        ]
        for v_lbl, v_key in view_items:
            self.nm_view_combo.addItem(v_lbl, v_key)
        self.nm_view_combo.currentIndexChanged.connect(self._nm_on_view_changed)
        row_pv.addWidget(self.nm_view_combo, 1)
        post_lay.addLayout(row_pv)

        row_ax_t = QHBoxLayout()
        row_ax_t.addWidget(QLabel("横轴变量:"))
        self.nm_xaxis_combo = QComboBox()
        self.nm_xaxis_combo.addItems(["容量/Ah", "时间/s", "SOC/%"])
        self.nm_xaxis_combo.currentIndexChanged.connect(self._nm_update_plot)
        row_ax_t.addWidget(self.nm_xaxis_combo, 1)
        row_ax_t.addWidget(QLabel("温度选择:"))
        self.nm_plot_temp_combo = QComboBox()
        self.nm_plot_temp_combo.addItem("全部温度", "ALL")
        self.nm_plot_temp_combo.currentIndexChanged.connect(self._nm_update_plot)
        row_ax_t.addWidget(self.nm_plot_temp_combo, 1)
        post_lay.addLayout(row_ax_t)

        row_fnt = QHBoxLayout()
        row_fnt.setSpacing(4)
        row_fnt.addWidget(QLabel("统一字体:"))
        self.nm_font_combo = QComboBox()
        self.nm_font_combo.addItems(["Microsoft YaHei", "SimHei", "SimSun", "Times New Roman", "Arial"])
        self.nm_font_combo.setMinimumWidth(80)
        row_fnt.addWidget(self.nm_font_combo, 1)
        row_fnt.addWidget(QLabel("统一字号:"))
        self.nm_fs_unified = QLineEdit()
        self.nm_fs_unified.setPlaceholderText("空值按各项字号绘制")
        row_fnt.addWidget(self.nm_fs_unified, 1)
        btn_upd = QPushButton("更新绘图")
        btn_upd.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:5px 10px; border-radius:4px;"
        )
        btn_upd.clicked.connect(self._nm_update_plot)
        row_fnt.addWidget(btn_upd)
        post_lay.addLayout(row_fnt)

        row_fs = QHBoxLayout()
        row_fs.setSpacing(4)
        row_fs.addWidget(QLabel("标题:"))
        self.nm_fs_title = QLineEdit("11.0")
        row_fs.addWidget(self.nm_fs_title, 1)
        row_fs.addWidget(QLabel("标签:"))
        self.nm_fs_label = QLineEdit("10.5")
        row_fs.addWidget(self.nm_fs_label, 1)
        row_fs.addWidget(QLabel("刻度:"))
        self.nm_fs_tick = QLineEdit("9.5")
        row_fs.addWidget(self.nm_fs_tick, 1)
        row_fs.addWidget(QLabel("图例:"))
        self.nm_fs_legend = QLineEdit("9.0")
        row_fs.addWidget(self.nm_fs_legend, 1)
        post_lay.addLayout(row_fs)

        layout.addWidget(post_box)
        layout.addStretch(1)
        return panel

    # --------------------------------------------------------------------------
    # 基础辅助（统一输出至主界面状态日志，消除双日志框）
    # --------------------------------------------------------------------------
    def _nm_log(self, msg: str):
        if hasattr(self, "update_status"):
            self.update_status(msg)
        elif hasattr(self, "status_text"):
            self.status_text.append(msg)

    def _nm_get_sign_convention(self) -> str:
        return "chg_pos" if self.nm_pol_pos_rb.isChecked() else "dis_pos"

    def _nm_get_fontsizes(self):
        uni = self.nm_fs_unified.text().strip()
        if uni:
            try:
                v = float(uni)
                return v, v, v, v
            except Exception:
                pass
        try:
            return (
                float(self.nm_fs_title.text()),
                float(self.nm_fs_label.text()),
                float(self.nm_fs_tick.text()),
                float(self.nm_fs_legend.text()),
            )
        except Exception:
            return 11.0, 10.5, 9.5, 9.0

    def _nm_get_thermal_cfg(self) -> dict:
        enabled = bool(self.nm_thermal_chk.isChecked())
        cfg = {
            "enabled": enabled,
            "mass_kg": self.nm_th_mass_edit.text().strip() or str(DEFAULT_THERMAL_CFG["mass_kg"]),
            "cp": self.nm_th_cp_edit.text().strip() or str(DEFAULT_THERMAL_CFG["cp"]),
            "h_conv": self.nm_th_h_edit.text().strip() or str(DEFAULT_THERMAL_CFG["h_conv"]),
            "area_m2": self.nm_th_area_edit.text().strip(),
            "dim_l_mm": self.nm_dim_l_edit.text().strip(),
            "dim_w_mm": self.nm_dim_w_edit.text().strip(),
            "dim_h_mm": self.nm_dim_h_edit.text().strip(),
            "t_amb": self.nm_th_tamb_edit.text().strip() or str(DEFAULT_THERMAL_CFG["t_amb"]),
            "t_init": self.nm_th_tinit_edit.text().strip() or str(DEFAULT_THERMAL_CFG["t_init"]),
            "ocv_source": self.nm_ocv_combo.currentData() or "LFP",
            "ocv_soc": None,
            "ocv_v": None,
        }
        if enabled:
            cfg["mass_kg"] = float(cfg["mass_kg"])
            cfg["cp"] = float(cfg["cp"])
            cfg["h_conv"] = float(cfg["h_conv"])
            cfg["t_amb"] = float(cfg["t_amb"])
            cfg["t_init"] = float(cfg["t_init"])
            src = cfg["ocv_source"]
            if src == "custom":
                cfg["ocv_soc"] = self.nm_custom_ocv_soc
                cfg["ocv_v"] = self.nm_custom_ocv_v
            else:
                npz_path = _nm_resource_path(os.path.join("SVG", "NormModel_Examples.npz"))
                soc_a, ocv_a = load_builtin_ocv(src, npz_path)
                cfg["ocv_soc"] = soc_a
                cfg["ocv_v"] = ocv_a
        return cfg

    # --------------------------------------------------------------------------
    # 数据导入、示例加载/保存、下载模板与直接绘制 Q-V
    # --------------------------------------------------------------------------
    def _nm_load_builtin_example(self):
        chem = self.nm_example_combo.currentData()
        npz_path = _nm_resource_path(os.path.join("SVG", "NormModel_Examples.npz"))
        try:
            curves, meta = load_builtin_example(chem, npz_path, sign_convention=self._nm_get_sign_convention())
        except Exception as e:
            QMessageBox.critical(self, "加载失败", f"内置示例加载失败：{e}")
            return

        self.nm_curves = curves
        self.nm_dis_model = None
        self.nm_chg_model = None
        self.nm_sim_result = None
        self.nm_qmax_edit.setText(f"{meta['q_max']:.2f}")
        self.nm_sim_qmax_edit.setText(f"{meta['q_max']:.2f}")
        self.nm_sim_rfactor_edit.setText("1.0")
        self.nm_vmax_edit.setText(f"{meta['v_max']:.2f}")
        self.nm_vmin_edit.setText(f"{meta['v_min']:.2f}")
        self.nm_sim_vmax_edit.setText(f"{meta['v_max']:.2f}")
        self.nm_sim_vmin_edit.setText(f"{meta['v_min']:.2f}")
        self.nm_tref_edit.setText("25.0")
        self.nm_th_mass_edit.setText(f"{meta.get('mass_g', 76.0) * 1e-3:.4f}")
        self.nm_th_cp_edit.setText(f"{meta.get('cp', 1100.0):.0f}")
        self.nm_th_area_edit.setText(f"{meta.get('area_cm2', 63.7) * 1e-4:.5f}")
        self.nm_th_h_edit.setText(f"{meta.get('h_conv', 15.0):.1f}")
        idx_ocv = self.nm_ocv_combo.findData(chem)
        if idx_ocv >= 0:
            self.nm_ocv_combo.setCurrentIndex(idx_ocv)

        self._nm_rebuild_temp_filter()
        self._nm_refresh_data_table()
        self._nm_refresh_default_bounds()
        self._nm_log(f"[示例加载] 已加载 {meta['label']}，共 {len(curves)} 条曲线（每条等容量保真 250 点）。")

    def _nm_save_example_excel(self):
        if not self.nm_curves:
            QMessageBox.warning(self, "提示", "当前参数表为空，请先加载示例或导入数据后再保存。")
            return
        chem = self.nm_example_combo.currentData() or "NormModel"
        path, _ = QFileDialog.getSaveFileName(self, "保存规范化示例 Excel", f"{chem}_Example_NormModel.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            export_curves_to_wide_excel(path, self.nm_curves)
            self._nm_log(f"[保存示例] 已导出规范宽表至 {path}")
            QMessageBox.information(self, "保存成功", f"已保存示例文件：\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _nm_download_template(self):
        path, _ = QFileDialog.getSaveFileName(self, "下载 NormModel 空白模板", "NormModel_Input_Template.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            export_blank_template_excel(path)
            self._nm_log(f"[下载模板] 已保存规范模板至 {path}")
            QMessageBox.information(self, "下载成功", f"空白输入模板已保存：\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "下载失败", str(e))

    def _nm_import_excel(self, direction: str):
        title = "选择放电宽表 Excel 文件" if direction == "discharge" else "选择充电宽表 Excel 文件"
        path, _ = QFileDialog.getOpenFileName(self, title, "", "Excel 文件 (*.xlsx *.xls)")
        if not path:
            return
        try:
            q_hint = float((self.nm_qmax_edit.text().strip() or "2.5"))
        except Exception:
            q_hint = 2.5
        try:
            new_curves = load_normmodel_excel(
                path, direction=direction, sign_convention=self._nm_get_sign_convention(), q_max_hint=q_hint
            )
        except Exception as e:
            QMessageBox.critical(self, "导入失败", f"解析 Excel 失败：\n{e}")
            return

        self.nm_curves = [c for c in self.nm_curves if c["direction"] != direction] + new_curves
        # 根据导入数据的最大实测容量自动同步基准容量与仿真容量（避免大电芯误用默认 2.5 Ah）
        q_obs_max = max((float(c["q_end"]) for c in self.nm_curves), default=0.0)
        if q_obs_max > 0.1:
            try:
                cur_q = float(self.nm_qmax_edit.text().strip() or "0")
            except Exception:
                cur_q = 0.0
            if cur_q <= 0.0 or abs(q_obs_max - cur_q) / max(q_obs_max, cur_q) > 0.25:
                self.nm_qmax_edit.setText(f"{q_obs_max:.2f}")
                self.nm_sim_qmax_edit.setText(f"{q_obs_max:.2f}")
                self.nm_sim_rfactor_edit.setText("1.0")
        self._nm_rebuild_temp_filter()
        self._nm_refresh_data_table()
        self._nm_refresh_default_bounds()
        dir_cn = "放电" if direction == "discharge" else "充电"
        self._nm_log(f"[导入{dir_cn}] {os.path.basename(path)} -> 成功解析 {len(new_curves)} 条原始全量曲线。")

    def _nm_clear_data(self):
        self.nm_curves = []
        self.nm_dis_model = None
        self.nm_chg_model = None
        self.nm_sim_result = None
        self._nm_rebuild_temp_filter()
        self._nm_refresh_data_table()
        self._nm_refresh_param_display()
        self._nm_log("[清空] 已清空所有实验曲线与辨识结果。")

    def _nm_on_sign_changed(self):
        sc = self._nm_get_sign_convention()
        for c in self.nm_curves:
            sgn = (1.0 if c["direction"] == "charge" else -1.0) if sc == "chg_pos" else (-1.0 if c["direction"] == "charge" else 1.0)
            c["i_signed"] = sgn * c["i_eff"]
            c["i_med_signed"] = float(np.median(c["i_signed"]))
        self._nm_refresh_data_table()

    def _nm_rebuild_temp_filter(self):
        self.nm_temp_filter_combo.blockSignals(True)
        self.nm_temp_filter_combo.clear()
        self.nm_temp_filter_combo.addItem("全部温度", "ALL")
        for t in sorted({c["temp_c"] for c in self.nm_curves}):
            self.nm_temp_filter_combo.addItem(f"{t:g}℃", float(t))
        self.nm_temp_filter_combo.blockSignals(False)

    def _nm_apply_temp_filter(self):
        sel = self.nm_temp_filter_combo.currentData()
        if sel is None:
            return
        for c in self.nm_curves:
            c["selected"] = True if sel == "ALL" else (abs(c["temp_c"] - float(sel)) < 1e-6)
        if sel != "ALL":
            self.nm_tref_edit.setText(f"{float(sel):g}")
            if not self.nm_thermal_chk.isChecked():
                self.nm_sim_temp_edit.setText(f"{float(sel):g}")
            else:
                self._nm_prev_sim_temp = f"{float(sel):g}"
        self._nm_refresh_data_table()

    def _nm_toggle_all_curves(self, checked: bool):
        for c in self.nm_curves:
            c["selected"] = checked
        self._nm_refresh_data_table()

    def _nm_plot_selected_raw_curves(self):
        """绘制当前勾选实验数据的单曲线（容量/时间 vs 电压/电流/温度）或 1x3 (V/I/T) 联图。"""
        sel = [c for c in self.nm_curves if c["selected"]]
        if not sel:
            QMessageBox.warning(self, "提示", "请先勾选至少 1 条实验曲线后再绘制。")
            return
        if not hasattr(self, "fig") or not hasattr(self, "canvas"):
            return
        fs_t, fs_l, fs_k, fs_g = self._nm_get_fontsizes()
        _apply_plot_font_family(self.nm_font_combo.currentText())
        self.fig.clear()

        x_idx = self.nm_raw_x_combo.currentIndex()
        y_idx = self.nm_raw_y_combo.currentIndex()
        x_key = "q" if x_idx == 0 else "time"
        x_lbl = "容量 Q / Ah" if x_idx == 0 else "时间 t / s"

        def _curve_lbl(c):
            pfx = "充电" if c["direction"] == "charge" else "放电"
            return f"{pfx} {c['temp_c']:g}℃ {c['rate_val']:g}C"

        if y_idx == 3:
            # 1x3 联图：电压 / 电流 / 温度
            specs = [
                ("volt", "端电压 V / V", "电压曲线"),
                ("i_signed", "电流 I / A", "电流曲线"),
                ("temp", "温度 T / ℃", "温度曲线"),
            ]
            for i, (yk, ylbl, tit) in enumerate(specs, start=1):
                ax = self.fig.add_subplot(1, 3, i)
                for c in sel:
                    ax.plot(c[x_key], c[yk], lw=1.7, label=_curve_lbl(c))
                ax.set_title(tit, fontsize=fs_t, fontweight="bold")
                ax.set_xlabel(x_lbl, fontsize=fs_l)
                ax.set_ylabel(ylbl, fontsize=fs_l)
                ax.grid(True, ls="--", alpha=0.4)
                ax.tick_params(labelsize=fs_k)
                if i == 1:
                    ax.legend(fontsize=fs_g, ncol=2 if len(sel) > 6 else 1)
        else:
            y_map = {
                0: ("volt", "端电压 V / V", "已选实验数据 电压曲线"),
                1: ("i_signed", "电流 I / A", "已选实验数据 电流曲线"),
                2: ("temp", "温度 T / ℃", "已选实验数据 温度曲线"),
            }
            yk, ylbl, tit = y_map[y_idx]
            ax = self.fig.add_subplot(111)
            for c in sel:
                ax.plot(c[x_key], c[yk], lw=1.9, label=_curve_lbl(c))
            ax.set_title(tit, fontsize=fs_t, fontweight="bold")
            ax.set_xlabel(x_lbl, fontsize=fs_l)
            ax.set_ylabel(ylbl, fontsize=fs_l)
            ax.grid(True, ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g, ncol=2)
            ax.tick_params(labelsize=fs_k)

        self.fig.tight_layout()
        self.canvas.draw()

    def _nm_refresh_data_table(self):
        self._nm_syncing_table = True
        try:
            self.nm_data_table.setRowCount(len(self.nm_curves))
            for r, c in enumerate(self.nm_curves):
                chk_item = QTableWidgetItem()
                chk_item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
                chk_item.setCheckState(Qt.Checked if c["selected"] else Qt.Unchecked)
                self.nm_data_table.setItem(r, 0, chk_item)
                vals = [
                    "充电" if c["direction"] == "charge" else "放电",
                    f"{c['temp_c']:g}",
                    f"{c['rate_val']:g}",
                    str(c["n_pts"]),
                    f"{c['q_end']:.3f}",
                    f"{c['i_med_signed']:+.2f}",
                ]
                for col_i, v in enumerate(vals, start=1):
                    it = QTableWidgetItem(v)
                    if col_i in (2, 3, 6):
                        # 温度/℃、倍率/C、电流/A 均允许双击直接修改（以电流为准）
                        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
                        if col_i == 2:
                            it.setToolTip("双击可修改该曲线恒定温度值 (℃)")
                        elif col_i == 3:
                            it.setToolTip("双击可修改该曲线倍率标签 (C)，不覆盖已有电流值")
                        else:
                            it.setToolTip("双击可修正该曲线电流值 (A)，若与 倍率×容量 不一致则以电流为准")
                    else:
                        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    it.setTextAlignment(Qt.AlignCenter)
                    self.nm_data_table.setItem(r, col_i, it)
        finally:
            self._nm_syncing_table = False

    def _nm_on_table_item_changed(self, item):
        if self._nm_syncing_table:
            return
        r = item.row()
        if not (0 <= r < len(self.nm_curves)):
            return
        col = item.column()
        c = self.nm_curves[r]
        if col == 0:
            c["selected"] = (item.checkState() == Qt.Checked)
        elif col == 2:
            try:
                new_t = float(item.text().strip().replace("℃", "").replace("°C", ""))
                c["temp_c"] = new_t
                c["temp_label"] = f"{new_t:g}℃"
                c["temp"] = np.full_like(c["temp"], new_t, dtype=float)
                c["temp_u"] = np.full_like(c["temp_u"], new_t, dtype=float)
                c["t_min"] = new_t
                c["t_max"] = new_t
                self._nm_rebuild_temp_filter()
                self._nm_log(f"[温度修改] 已将第 {r+1} 行 ({c['rate_val']:g}C) 设定为恒定温度 {new_t:g}℃。")
            except Exception:
                self._nm_refresh_data_table()
        elif col == 3:
            try:
                new_r = abs(float(item.text().strip().upper().replace("C", "")))
                if new_r <= 0.0:
                    raise ValueError("倍率必须大于 0")
                c["rate_val"] = new_r
                c["rate_label"] = f"{new_r:g}C"
                self._nm_refresh_data_table()
                self._nm_log(f"[倍率修改] 已将第 {r+1} 行倍率更新为 {new_r:g}C（保持当前实测电流 {c['i_med_signed']:+.2f} A 为准）。")
            except Exception:
                self._nm_refresh_data_table()
        elif col == 6:
            try:
                new_i = float(item.text().strip().replace("A", "").replace("a", ""))
                i_mag = abs(new_i)
                if i_mag <= 0.0:
                    raise ValueError("电流幅值必须大于 0")
                sc = self._nm_get_sign_convention()
                sgn = (1.0 if c["direction"] == "charge" else -1.0) if sc == "chg_pos" else (-1.0 if c["direction"] == "charge" else 1.0)
                c["i_eff"] = np.full_like(c["i_eff"], i_mag, dtype=float)
                c["i_signed"] = sgn * c["i_eff"]
                c["i_eff_u"] = np.full_like(c["i_eff_u"], i_mag, dtype=float)
                c["i_med_eff"] = float(i_mag)
                c["i_med_signed"] = float(sgn * i_mag)
                self._nm_refresh_data_table()
                self._nm_log(f"[电流修改] 已将第 {r+1} 行 ({c['rate_label']}) 电流修正为 {c['i_med_signed']:+.2f} A（以电流为准）。")
            except Exception:
                self._nm_refresh_data_table()

    # --------------------------------------------------------------------------
    # 参数辨识后台线程控制
    # --------------------------------------------------------------------------
    @staticmethod
    def _nm_fmt_bound(val: float) -> str:
        """默认参数范围格式化：小于 0.01（小数点后 3 位及以下）自动采用科学计数法显示。"""
        v = float(val)
        if v == 0.0:
            return "0"
        if abs(v) < 1e-2:
            return f"{v:.2e}"
        return f"{v:.4g}"

    def _nm_refresh_default_bounds(self):
        """按当前已加载曲线的最大电流自动计算并填充 4 个参数的默认辨识范围。"""
        db = compute_default_phys_bounds(self.nm_curves)
        self.nm_bnd_kdi_lo.setText(self._nm_fmt_bound(db["kdi_lb"]))
        self.nm_bnd_kdi_hi.setText(self._nm_fmt_bound(db["kdi_ub"]))
        self.nm_bnd_kdt_lo.setText(self._nm_fmt_bound(db["kdt_lb"]))
        self.nm_bnd_kdt_hi.setText(self._nm_fmt_bound(db["kdt_ub"]))
        self.nm_bnd_r_lo.setText(self._nm_fmt_bound(db["r_lb"]))
        self.nm_bnd_r_hi.setText(self._nm_fmt_bound(db["r_ub"]))
        self.nm_bnd_kvt_lo.setText(self._nm_fmt_bound(db["kvt_lb"]))
        self.nm_bnd_kvt_hi.setText(self._nm_fmt_bound(db["kvt_ub"]))

    def start_normmodel_identify(self):
        dis_c = [c for c in self.nm_curves if c["selected"] and c["direction"] == "discharge"]
        chg_c = [c for c in self.nm_curves if c["selected"] and c["direction"] == "charge"]
        if not dis_c and not chg_c:
            QMessageBox.warning(self, "提示", "请先导入/加载示例并勾选至少 1 条曲线。")
            return
        try:
            raw_cc = self.nm_cc_thresh_edit.text().strip()
            cc_thresh = float(raw_cc) if raw_cc else 0.0
            lb_phys = [
                float(self.nm_bnd_kdi_lo.text().strip()),
                float(self.nm_bnd_kdt_lo.text().strip()),
                float(self.nm_bnd_r_lo.text().strip()),
                float(self.nm_bnd_kvt_lo.text().strip()),
            ]
            ub_phys = [
                float(self.nm_bnd_kdi_hi.text().strip()),
                float(self.nm_bnd_kdt_hi.text().strip()),
                float(self.nm_bnd_r_hi.text().strip()),
                float(self.nm_bnd_kvt_hi.text().strip()),
            ]
            if any(u <= l for l, u in zip(lb_phys, ub_phys)):
                raise ValueError("4 个参数的辨识范围上限必须严格大于下限。")
            cfg = {
                "q_max": float(self.nm_qmax_edit.text().strip()),
                "v_max": float(self.nm_vmax_edit.text().strip()),
                "t_ref": float(self.nm_tref_edit.text().strip()),
                "master_method": self.nm_master_method_combo.currentData() or "gaussian",
                "n_particles": max(10, int(self.nm_npart_edit.text().strip())),
                "max_iter": max(10, int(self.nm_niter_edit.text().strip())),
                "n_grid": max(50, int(self.nm_ngrid_edit.text().strip())),
                "cc_thresh": cc_thresh,
                "custom_bounds": (lb_phys, ub_phys),
            }
        except Exception as e:
            QMessageBox.warning(self, "参数错误", f"请检查规格、算法配置或参数范围输入：{e}")
            return

        self.nm_run_id_btn.setEnabled(False)
        self.nm_stop_id_btn.setEnabled(True)
        self.normmodel_worker = NormModelIdentifyWorker(dis_c, chg_c, cfg)
        self.normmodel_worker.log_signal.connect(self._nm_log)
        self.normmodel_worker.finished_signal.connect(self._nm_on_identify_finished)
        self.normmodel_worker.error_signal.connect(self._nm_on_identify_error)
        self.normmodel_worker.start()

    def stop_normmodel_identify(self):
        if self.normmodel_worker is not None and self.normmodel_worker.isRunning():
            self.normmodel_worker.cancel()
            self._nm_log("[NormModel] 正在请求中止辨识线程...")

    def _nm_on_identify_finished(self, result: dict):
        self.nm_run_id_btn.setEnabled(True)
        self.nm_stop_id_btn.setEnabled(False)
        if result.get("dis_model") is not None:
            self.nm_dis_model = result["dis_model"]
        if result.get("chg_model") is not None:
            self.nm_chg_model = result["chg_model"]

        if self.nm_dis_model is not None:
            self.nm_res_branch_combo.setCurrentIndex(0)
        elif self.nm_chg_model is not None:
            self.nm_res_branch_combo.setCurrentIndex(1)
        self._nm_refresh_param_display()
        idx_v = self.nm_view_combo.findData("raw_norm")
        if idx_v >= 0:
            self.nm_view_combo.setCurrentIndex(idx_v)
        self._nm_update_plot()

    def _nm_on_identify_error(self, err_msg: str):
        self.nm_run_id_btn.setEnabled(True)
        self.nm_stop_id_btn.setEnabled(False)
        self._nm_log(f"[错误] {err_msg}")
        QMessageBox.warning(self, "辨识提示", err_msg.splitlines()[0])

    def _nm_on_branch_changed(self):
        """切换 辨识模式（放电模式 / 充电模式）时同步刷新参数表与曲线绘图。"""
        self._nm_refresh_param_display()
        vk = self.nm_view_combo.currentData() if hasattr(self, "nm_view_combo") else None
        if vk in ("raw_norm", "raw_only", "norm_only", "fit_cmp", "pso_conv"):
            self._nm_update_plot()

    def _nm_refresh_param_display(self):
        branch = self.nm_res_branch_combo.currentData()
        branch_txt = self.nm_res_branch_combo.currentText()

        def _set_cell(r, c, txt):
            it = self.nm_res_table.item(r, c)
            if it is None:
                it = QTableWidgetItem(txt)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setTextAlignment(Qt.AlignCenter)
                self.nm_res_table.setItem(r, c, it)
            else:
                it.setText(txt)

        _set_cell(0, 1, branch_txt)
        if branch == "mixed":
            # 混合模式仅用于同图显示充/放电曲线，保持当前已显示的辨识参数数值不变
            return
        mod = self.nm_dis_model if branch == "discharge" else self.nm_chg_model
        if mod is None:
            for r, c in ((0, 3), (1, 1), (1, 3), (2, 1), (2, 3), (3, 1), (3, 3)):
                _set_cell(r, c, "-")
            return
        _set_cell(0, 3, f"{mod['k_dt']:+.4e}")
        _set_cell(1, 1, f"{mod['k_di']:+.4e}")
        _set_cell(1, 3, f"{mod['k_vt']:+.4e}")
        r_mohm = mod["r_cell"] * 1000.0
        _set_cell(2, 1, f"{r_mohm:.3f}" if r_mohm < 5.0 else f"{r_mohm:.2f}")
        _set_cell(2, 3, f"{mod['mean_r2']:.4f}")
        _set_cell(3, 1, f"{mod['mean_rmse_mv']:.2f}")
        _set_cell(3, 3, f"{mod['mean_mpe_pct']:.2f}")

    def _nm_plot_master_curve_click(self):
        """一键绘制辨识后的原始曲线 vs 归一化主曲线视图（支持放电/充电/混合模式）。"""
        if self.nm_dis_model is None and self.nm_chg_model is None:
            QMessageBox.warning(self, "提示", "尚未完成参数辨识，请先点击「开始辨识」。")
            return
        idx_v = self.nm_view_combo.findData("raw_norm")
        if idx_v >= 0:
            self.nm_view_combo.setCurrentIndex(idx_v)
        self._nm_update_plot()

    def _nm_update_default_rfactor(self):
        """当模型基准容量或仿真容量变化时，自动按 Q_ref / Q_sim 刷新默认内阻因子。"""
        try:
            q_ref = float(self.nm_qmax_edit.text().strip())
            q_sim = float(self.nm_sim_qmax_edit.text().strip())
            if q_ref > 0.0 and q_sim > 0.0:
                rf = q_ref / q_sim
                self.nm_sim_rfactor_edit.setText("1.0" if abs(rf - 1.0) < 1e-6 else f"{rf:.6g}")
        except Exception:
            pass

    def _nm_save_master_curve_excel(self):
        """将辨识后的归一化主曲线、参数及主曲线图保存为规范化 Excel（充/放电并存时同文件分 Sheet 保存）。"""
        if self.nm_dis_model is None and self.nm_chg_model is None:
            QMessageBox.warning(self, "提示", "当前无可保存的归一化主曲线，请先完成参数辨识。")
            return
        if self.nm_dis_model is not None and self.nm_chg_model is not None:
            def_name = "NDARC_MasterCurve_Dis_Chg.xlsx"
        elif self.nm_dis_model is not None:
            def_name = "NDARC_MasterCurve_Discharge.xlsx"
        else:
            def_name = "NDARC_MasterCurve_Charge.xlsx"
        path, _ = QFileDialog.getSaveFileName(self, "保存归一化主曲线", def_name, "Excel (*.xlsx)")
        if not path:
            return
        try:
            export_master_curve_excel(path, dis_model=self.nm_dis_model, chg_model=self.nm_chg_model)
            self._nm_log(f"[保存曲线] 归一化主曲线、参数及图表已保存至 {path}")
            QMessageBox.information(self, "保存成功", f"主曲线数据与图表已保存：\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _nm_on_sim_dir_changed(self):
        """切换仿真工况为放电/充电时，自动同步默认初始 SOC（放电 100%，充电 0%）。"""
        sim_dir = self.nm_sim_dir_combo.currentData()
        if sim_dir == "discharge":
            self.nm_sim_soc0_edit.setText("100.0")
        elif sim_dir == "charge":
            self.nm_sim_soc0_edit.setText("0.0")

    # --------------------------------------------------------------------------
    # 仿真工况与 Bernardi 集总热模型交互
    # --------------------------------------------------------------------------
    def _nm_on_sim_mode_changed(self):
        mode = self.nm_sim_mode_combo.currentData()
        is_tbl = mode in ("rate", "current", "power")
        self.nm_const_widget.setVisible(mode == "const_rate")
        self.nm_const_power_widget.setVisible(mode == "const_power")
        self.nm_profile_widget.setVisible(is_tbl)
        self.nm_sim_cycles_edit.setEnabled(is_tbl)
        t_hdr = "时间/s" if self.nm_profile_tmode_combo.currentData() == "time" else "目标SOC/%"
        if mode == "rate":
            self.nm_profile_table.setHorizontalHeaderLabels([t_hdr, "倍率/C", "温度/℃(可空)", "静置/s"])
        elif mode == "current":
            self.nm_profile_table.setHorizontalHeaderLabels([t_hdr, "电流/A", "温度/℃(可空)", "静置/s"])
        elif mode == "power":
            self.nm_profile_table.setHorizontalHeaderLabels([t_hdr, "功率/W", "温度/℃(可空)", "静置/s"])

    def _nm_profile_add_row(self):
        r = self.nm_profile_table.rowCount()
        self.nm_profile_table.insertRow(r)
        for c in range(4):
            self.nm_profile_table.setItem(r, c, QTableWidgetItem("0" if c == 3 else ""))

    def _nm_profile_del_row(self):
        rows = sorted({idx.row() for idx in self.nm_profile_table.selectedIndexes()}, reverse=True)
        if rows:
            for r in rows:
                self.nm_profile_table.removeRow(r)
        elif self.nm_profile_table.rowCount() > 0:
            self.nm_profile_table.removeRow(self.nm_profile_table.rowCount() - 1)

    def _nm_preview_ocv_curve(self):
        """切换至 OCV(SOC) 曲线视图进行核验预览。"""
        idx_o = self.nm_view_combo.findData("ocv")
        if idx_o >= 0:
            self.nm_view_combo.setCurrentIndex(idx_o)
        self._nm_update_plot()

    def _nm_stop_calc(self):
        """终止正在运行的后台辨识或仿真任务。"""
        if self.normmodel_worker is not None and self.normmodel_worker.isRunning():
            self.stop_normmodel_identify()
        else:
            self._nm_log("[NormModel] 当前无正在运行的后台计算任务。")

    def _nm_on_view_changed(self):
        self._nm_update_plot()

    def _nm_on_thermal_toggled(self, checked: bool):
        self.nm_thermal_widget.setVisible(bool(checked))
        if checked:
            cur_txt = self.nm_sim_temp_edit.text().strip()
            if cur_txt and cur_txt.upper() != "NULL":
                self._nm_prev_sim_temp = cur_txt
            self.nm_sim_temp_edit.setText("NULL")
            self.nm_sim_temp_edit.setEnabled(False)
        else:
            self.nm_sim_temp_edit.setText(self._nm_prev_sim_temp or "25")
            self.nm_sim_temp_edit.setEnabled(True)

    def _nm_on_ocv_source_changed(self):
        self.nm_custom_ocv_row.setVisible(self.nm_ocv_combo.currentData() == "custom")

    def _nm_save_ocv_csv(self):
        """将当前选中的示例 OCV 或自定义 OCV 保存为 CSV 文件。"""
        src = self.nm_ocv_combo.currentData() or "LFP"
        try:
            if src == "custom":
                if self.nm_custom_ocv_soc is None or self.nm_custom_ocv_v is None:
                    QMessageBox.warning(self, "提示", "尚未导入自定义 OCV 文件。")
                    return
                soc_a, ocv_a = self.nm_custom_ocv_soc, self.nm_custom_ocv_v
                def_name = "Custom_OCV.csv"
            else:
                npz_path = _nm_resource_path(os.path.join("SVG", "NormModel_Examples.npz"))
                soc_a, ocv_a = load_builtin_ocv(src, npz_path)
                def_name = f"{src}_Example_OCV.csv"
            path, _ = QFileDialog.getSaveFileName(self, "保存 OCV 数据为 CSV", def_name, "CSV 文件 (*.csv)")
            if not path:
                return
            export_ocv_csv(path, soc_a, ocv_a)
            self._nm_log(f"[保存OCV] 已导出至 {path} ({len(soc_a)} 点)")
            QMessageBox.information(self, "保存成功", f"OCV 数据已保存：\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _nm_import_custom_ocv(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择自定义 OCV 文件", "", "数据文件 (*.xlsx *.xls *.csv)")
        if not path:
            return
        try:
            dlg = CustomOcvSelectDialog(path, self)
            if dlg.exec() != QDialog.Accepted:
                return
            sh, soc_col, ocv_col = dlg.get_selection()
            soc_a, ocv_a = load_custom_ocv_file(path, sheet_name=sh, soc_col=soc_col, ocv_col=ocv_col)
            self.nm_custom_ocv_soc = soc_a
            self.nm_custom_ocv_v = ocv_a
            self.nm_custom_ocv_label = f"{os.path.basename(path)} ({len(soc_a)}点)"
            self.nm_custom_ocv_edit.setText(self.nm_custom_ocv_label)
            self._nm_log(f"[自定义OCV] 已加载 {self.nm_custom_ocv_label} | OCV=[{ocv_a.min():.3f}, {ocv_a.max():.3f}]V")
        except Exception as e:
            QMessageBox.critical(self, "OCV 导入失败", str(e))

    def _nm_import_profile_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入时变工况表", "", "数据文件 (*.xlsx *.xls *.csv)")
        if not path:
            return
        try:
            df = pd.read_csv(path) if path.lower().endswith(".csv") else pd.read_excel(path)
            if df.shape[1] < 2:
                raise ValueError("工况表至少需要 2 列（时间/s, 电流/A 或 功率/W）。")
            n_rows = min(len(df), 5000)
            self.nm_profile_table.setRowCount(n_rows)
            for r in range(n_rows):
                for c in range(4):
                    if c < df.shape[1]:
                        val = df.iat[r, c]
                        txt = ("0" if c == 3 else "") if pd.isna(val) else f"{val}"
                    else:
                        txt = "0" if c == 3 else ""
                    self.nm_profile_table.setItem(r, c, QTableWidgetItem(txt))
            self._nm_log(f"[工况导入] {os.path.basename(path)} -> {n_rows} 行。")
        except Exception as e:
            QMessageBox.critical(self, "导入失败", str(e))

    def _nm_fill_example_profile(self):
        mode = self.nm_sim_mode_combo.currentData()
        sim_dir = self.nm_sim_dir_combo.currentData()
        tmode = self.nm_profile_tmode_combo.currentData()
        sc = self._nm_get_sign_convention()
        sgn_dis = -1.0 if sc == "chg_pos" else 1.0
        sgn_chg = -sgn_dis

        if tmode == "soc":
            # SOC/% 模式：每行 (目标SOC/%, 倍率/C 或 电流/A 或 功率/W, 静置/s)
            if mode == "rate":
                if sim_dir == "mixed":
                    rows = [(20.0, 2.0 * sgn_dis, 0), (90.0, 1.0 * sgn_chg, 0), (90.0, 0.0, 3600), (30.0, 3.0 * sgn_dis, 0)]
                elif sim_dir == "charge":
                    rows = [(50.0, 1.0 * sgn_chg, 0), (80.0, 2.0 * sgn_chg, 0), (80.0, 0.0, 600), (98.0, 0.5 * sgn_chg, 0)]
                else:
                    rows = [(70.0, 1.0 * sgn_dis, 0), (70.0, 0.0, 600), (30.0, 4.0 * sgn_dis, 0), (5.0, 2.0 * sgn_dis, 0)]
            elif sim_dir == "mixed":
                if mode == "current":
                    rows = [(20.0, 5.0 * sgn_dis, 0), (90.0, 2.5 * sgn_chg, 0), (90.0, 0.0, 3600), (30.0, 7.5 * sgn_dis, 0)]
                else:
                    rows = [(20.0, 18.0 * sgn_dis, 0), (90.0, 9.0 * sgn_chg, 0), (90.0, 0.0, 3600), (30.0, 25.0 * sgn_dis, 0)]
            elif sim_dir == "charge":
                rows = [(50.0, 2.5 * sgn_chg, 0), (80.0, 5.0 * sgn_chg, 0), (80.0, 0.0, 600), (98.0, 1.5 * sgn_chg, 0)] if mode == "current" else [
                    (50.0, 9.0 * sgn_chg, 0), (80.0, 18.0 * sgn_chg, 0), (80.0, 0.0, 600), (98.0, 6.0 * sgn_chg, 0)
                ]
            else:
                rows = [(70.0, 2.5 * sgn_dis, 0), (70.0, 0.0, 600), (30.0, 10.0 * sgn_dis, 0), (5.0, 5.0 * sgn_dis, 0)] if mode == "current" else [
                    (70.0, 10.0 * sgn_dis, 0), (70.0, 0.0, 600), (30.0, 35.0 * sgn_dis, 0), (5.0, 15.0 * sgn_dis, 0)
                ]
            self.nm_profile_table.setRowCount(len(rows))
            for r, (soc_v, p_v, rst_v) in enumerate(rows):
                self.nm_profile_table.setItem(r, 0, QTableWidgetItem(f"{soc_v:g}"))
                self.nm_profile_table.setItem(r, 1, QTableWidgetItem(f"{p_v:.2f}"))
                self.nm_profile_table.setItem(r, 2, QTableWidgetItem(""))
                self.nm_profile_table.setItem(r, 3, QTableWidgetItem(f"{rst_v:g}"))
            self._nm_log("[示例工况] 已填充基于目标 SOC/% 的多步工况表（含静置时长示例）。")
            return

        # 时间/s 模式
        if mode == "rate":
            if sim_dir == "mixed":
                rows = [
                    (0, 2.0 * sgn_dis), (300, 2.0 * sgn_dis),
                    (301, 0.0), (360, 0.0),
                    (361, 1.0 * sgn_chg), (960, 1.0 * sgn_chg),
                    (961, 0.0), (1020, 0.0),
                ]
            elif sim_dir == "charge":
                rows = [
                    (0, 1.0 * sgn_chg), (300, 1.0 * sgn_chg),
                    (301, 2.0 * sgn_chg), (600, 2.0 * sgn_chg),
                    (601, 0.0), (660, 0.0),
                    (661, 0.5 * sgn_chg), (1000, 0.5 * sgn_chg),
                ]
            else:
                rows = [
                    (0, 1.0 * sgn_dis), (120, 1.0 * sgn_dis),
                    (121, 4.0 * sgn_dis), (300, 4.0 * sgn_dis),
                    (301, 0.0), (360, 0.0),
                    (361, 6.0 * sgn_dis), (600, 6.0 * sgn_dis),
                    (601, 2.0 * sgn_dis), (1000, 2.0 * sgn_dis),
                ]
        elif sim_dir == "mixed":
            if mode == "current":
                rows = [
                    (0, 5.0 * sgn_dis), (300, 5.0 * sgn_dis),
                    (301, 0.0), (360, 0.0),
                    (361, 2.5 * sgn_chg), (960, 2.5 * sgn_chg),
                    (961, 0.0), (1020, 0.0),
                ]
            else:
                rows = [
                    (0, 18.0 * sgn_dis), (300, 18.0 * sgn_dis),
                    (301, 0.0), (360, 0.0),
                    (361, 9.0 * sgn_chg), (960, 9.0 * sgn_chg),
                    (961, 0.0), (1020, 0.0),
                ]
        elif sim_dir == "charge":
            if mode == "current":
                rows = [
                    (0, 2.5 * sgn_chg), (300, 2.5 * sgn_chg),
                    (301, 5.0 * sgn_chg), (600, 5.0 * sgn_chg),
                    (601, 0.0), (660, 0.0),
                    (661, 1.5 * sgn_chg), (1000, 1.5 * sgn_chg),
                ]
            else:
                rows = [
                    (0, 9.0 * sgn_chg), (300, 9.0 * sgn_chg),
                    (301, 18.0 * sgn_chg), (600, 18.0 * sgn_chg),
                    (601, 0.0), (660, 0.0),
                    (661, 6.0 * sgn_chg), (1000, 6.0 * sgn_chg),
                ]
        else:
            if mode == "current":
                rows = [
                    (0, 2.5 * sgn_dis), (120, 2.5 * sgn_dis),
                    (121, 10.0 * sgn_dis), (300, 10.0 * sgn_dis),
                    (301, 0.0), (360, 0.0),
                    (361, 15.0 * sgn_dis), (600, 15.0 * sgn_dis),
                    (601, 5.0 * sgn_dis), (1000, 5.0 * sgn_dis),
                ]
            else:
                rows = [
                    (0, 10.0 * sgn_dis), (120, 10.0 * sgn_dis),
                    (121, 35.0 * sgn_dis), (300, 35.0 * sgn_dis),
                    (301, 0.0), (360, 0.0),
                    (361, 50.0 * sgn_dis), (600, 50.0 * sgn_dis),
                    (601, 18.0 * sgn_dis), (1000, 18.0 * sgn_dis),
                ]
        self.nm_profile_table.setRowCount(len(rows))
        for r, (t_v, p_v) in enumerate(rows):
            self.nm_profile_table.setItem(r, 0, QTableWidgetItem(f"{t_v}"))
            self.nm_profile_table.setItem(r, 1, QTableWidgetItem(f"{p_v:.2f}"))
            self.nm_profile_table.setItem(r, 2, QTableWidgetItem(""))
            self.nm_profile_table.setItem(r, 3, QTableWidgetItem("0"))
        self._nm_log("[示例工况] 已填充多阶跃动态工况表（温度列留空将自动按恒定温度或集总热模型计算）。")

    def _nm_run_forward_sim(self):
        mode = self.nm_sim_mode_combo.currentData()
        sim_dir = self.nm_sim_dir_combo.currentData()
        sc = self._nm_get_sign_convention()
        try:
            th_cfg = self._nm_get_thermal_cfg()
            raw_t = self.nm_sim_temp_edit.text().strip()
            if th_cfg["enabled"] or not raw_t or raw_t.upper() == "NULL":
                sim_temps = [float(th_cfg.get("t_init", 25.0))] if th_cfg["enabled"] else [25.0]
            else:
                sim_temps = _parse_float_list(raw_t) or [25.0]
            raw_dt = self.nm_sim_dt_edit.text().strip()
            dt_s = float(raw_dt) if raw_dt else None
            if dt_s is not None and dt_s <= 0.0:
                raise ValueError("时间步长必须大于 0 s（留空则自动）。")
            soc0 = float(self.nm_sim_soc0_edit.text().strip())
            v_max = float(self.nm_sim_vmax_edit.text().strip() or self.nm_vmax_edit.text().strip())
            v_min = float(self.nm_sim_vmin_edit.text().strip() or self.nm_vmin_edit.text().strip())
            soc_max = float(self.nm_sim_socmax_edit.text().strip() or "100.0")
            soc_min = float(self.nm_sim_socmin_edit.text().strip() or "0.0")
            if soc_max <= soc_min:
                raise ValueError("上限 SOC 必须大于下限 SOC。")
            if v_max <= v_min:
                raise ValueError("上限电压必须大于下限电压。")
            n_cycles = max(1, int(float(self.nm_sim_cycles_edit.text().strip() or "1")))
            raw_sq = self.nm_sim_qmax_edit.text().strip()
            sim_qmax = float(raw_sq) if raw_sq else None
            if sim_qmax is not None and sim_qmax <= 0.0:
                raise ValueError("仿真电芯容量必须大于 0 Ah。")
            raw_rf = self.nm_sim_rfactor_edit.text().strip()
            r_factor = float(raw_rf) if raw_rf else None
            if r_factor is not None and r_factor <= 0.0:
                raise ValueError("内阻因子必须大于 0。")
        except Exception as e:
            QMessageBox.warning(self, "参数错误", f"仿真或热模型参数错误：{e}")
            return

        try:
            if mode == "const_rate":
                if sim_dir == "mixed":
                    QMessageBox.warning(self, "模式提示", "「混合」仿真工况需配合表格工况模式使用；恒倍率模式请选择「放电」或「充电」。")
                    return
                mod = self.nm_dis_model if sim_dir == "discharge" else self.nm_chg_model
                if mod is None:
                    dir_cn = "放电" if sim_dir == "discharge" else "充电"
                    QMessageBox.warning(self, "缺少模型", f"尚未辨识【{dir_cn}模型】，请先导入并辨识{dir_cn}数据。")
                    return
                vals = _parse_float_list(self.nm_rates_edit.text())
                if not vals:
                    raise ValueError("请输入至少一个仿真倍率或电流数值。")
                self.nm_sim_result = simulate_const_rates(
                    mod, vals, unit=self.nm_rate_unit_combo.currentText(),
                    sim_temps=sim_temps, soc_init_pct=soc0,
                    v_min=v_min, v_max_cut=v_max, soc_min_pct=soc_min, soc_max_pct=soc_max,
                    sign_convention=sc, thermal_cfg=th_cfg, dt_s=dt_s,
                    sim_q_max=sim_qmax, r_factor=r_factor
                )
            elif mode == "const_power":
                if sim_dir == "mixed":
                    QMessageBox.warning(self, "模式提示", "「混合」仿真工况需配合表格工况模式使用；恒功率模式请选择「放电」或「充电」。")
                    return
                mod = self.nm_dis_model if sim_dir == "discharge" else self.nm_chg_model
                if mod is None:
                    dir_cn = "放电" if sim_dir == "discharge" else "充电"
                    QMessageBox.warning(self, "缺少模型", f"尚未辨识【{dir_cn}模型】，请先导入并辨识{dir_cn}数据。")
                    return
                p_vals = _parse_float_list(self.nm_const_power_edit.text())
                if not p_vals:
                    raise ValueError("请输入至少一个恒定功率值 (W)。")
                self.nm_sim_result = simulate_const_power(
                    mod, p_vals, sim_temps=sim_temps, soc_init_pct=soc0,
                    v_min=v_min, v_max_cut=v_max, soc_min_pct=soc_min, soc_max_pct=soc_max,
                    sign_convention=sc, thermal_cfg=th_cfg, dt_s=dt_s,
                    sim_q_max=sim_qmax, r_factor=r_factor
                )
            else:
                t_list, v_list, tp_list, rest_list = [], [], [], []
                has_tp = True
                tmode = self.nm_profile_tmode_combo.currentData() or "time"
                for r in range(self.nm_profile_table.rowCount()):
                    it0 = self.nm_profile_table.item(r, 0)
                    it1 = self.nm_profile_table.item(r, 1)
                    it3 = self.nm_profile_table.item(r, 3)
                    rst_txt = it3.text().strip() if it3 else ""
                    rst_val = float(rst_txt) if rst_txt else 0.0
                    # 允许静置行（静置/s > 0）即使第 1/2 列为空也作为有效静置工步解析
                    if rst_val <= 1e-9 and (not it0 or not it1 or not it0.text().strip() or not it1.text().strip()):
                        continue
                    t_list.append(float(it0.text().strip()) if (it0 and it0.text().strip()) else 0.0)
                    v_list.append(float(it1.text().strip()) if (it1 and it1.text().strip()) else 0.0)
                    rest_list.append(max(0.0, rst_val))
                    it2 = self.nm_profile_table.item(r, 2)
                    if it2 and it2.text().strip():
                        tp_list.append(float(it2.text().strip()))
                    else:
                        has_tp = False
                min_rows = 1 if tmode == "soc" else 2
                if len(t_list) < min_rows:
                    raise ValueError(f"请在工况表中输入或导入至少 {min_rows} 行有效数据。")
                t_prof = np.array(tp_list, dtype=float) if (has_tp and len(tp_list) == len(t_list)) else None
                self.nm_sim_result = simulate_profile(
                    t_list, v_list, mode=mode, temp_profile=t_prof, rest_profile=rest_list,
                    dis_model=self.nm_dis_model, chg_model=self.nm_chg_model,
                    sim_temps=sim_temps, soc_init_pct=soc0,
                    v_min=v_min, v_max_cut=v_max, soc_min_pct=soc_min, soc_max_pct=soc_max,
                    sign_convention=sc, thermal_cfg=th_cfg,
                    time_mode=tmode, n_cycles=n_cycles, dt_s=dt_s,
                    sim_q_max=sim_qmax, r_factor=r_factor
                )
                for w_msg in self.nm_sim_result.get("warnings", []):
                    self._nm_log(f"[仿真提示] {w_msg}")

            # 同步更新后处理中的「温度选择」下拉框
            self.nm_plot_temp_combo.blockSignals(True)
            self.nm_plot_temp_combo.clear()
            self.nm_plot_temp_combo.addItem("全部温度", "ALL")
            for tl in self.nm_sim_result.get("sim_temps", []):
                self.nm_plot_temp_combo.addItem(tl, tl)
            self.nm_plot_temp_combo.blockSignals(False)

            sim_curves = self.nm_sim_result.get("curves", [])
            ref_m = self.nm_dis_model or self.nm_chg_model
            scale_info = ""
            if ref_m and sim_qmax is not None and (abs(sim_qmax - ref_m["q_max"]) > 1e-6 or (r_factor and abs(r_factor - 1.0) > 1e-6)):
                rf_eff = r_factor if r_factor else (ref_m["q_max"] / sim_qmax)
                scale_info = f", Q_sim={sim_qmax:g}Ah, α_R={rf_eff:.5g}, R_sim={ref_m['r_cell']*rf_eff*1000:.3f}mΩ"
            self._nm_log(
                f"[仿真工况] 完成 {len(sim_curves)} 条输出曲线（集总热模型={'开启' if th_cfg['enabled'] else '关闭'}{scale_info}）："
            )
            # 输出每条曲线的核心工程指标汇总
            for sc_item in sim_curves:
                sm = sc_item.get("summary", {})
                if sm:
                    self._nm_log(
                        f"  · {sc_item['label']}: 容量={sm.get('cap_ah', 0.0):.3f} Ah | "
                        f"能量={sm.get('energy_wh', 0.0):.2f} Wh | "
                        f"均压={sm.get('v_mean', 0.0):.3f} V | "
                        f"温升ΔTmax={sm.get('dt_max', 0.0):.2f} ℃ (Tmax={sm.get('t_max', 25.0):.1f}℃) | "
                        f"末态SOC={sm.get('soc_end', 0.0):.1f}%"
                    )
        except Exception as e:
            QMessageBox.warning(self, "仿真失败", str(e))
            return

        cur_vk = self.nm_view_combo.currentData()
        if cur_vk not in ("sim_v31", "sim_v", "sim_ip", "sim_t"):
            idx_s = self.nm_view_combo.findData("sim_v31")
            if idx_s >= 0:
                self.nm_view_combo.setCurrentIndex(idx_s)
        self._nm_update_plot()

    # --------------------------------------------------------------------------
    # 绘图渲染 & 一键导入 GENERAL
    # --------------------------------------------------------------------------
    def _nm_curve_result_x(self, cr: dict, mod: dict):
        """根据「横轴变量」提取实验/拟合曲线的 X 轴数组与标签。"""
        x_mode = self.nm_xaxis_combo.currentIndex()
        if x_mode == 1 and "time" in cr and cr["time"] is not None and len(cr["time"]) == len(cr["q"]):
            return cr["time"], "时间 t / s"
        if x_mode == 2:
            q_max = max(float(mod.get("q_max", 1.0)), 1e-6)
            soc = (100.0 * (1.0 - cr["q"] / q_max)) if mod.get("direction") == "discharge" else (100.0 * cr["q"] / q_max)
            return np.clip(soc, 0.0, 100.0), "荷电状态 SOC / %"
        return cr["q"], "容量 Q / Ah"

    def _nm_get_active_models(self):
        """根据「辨识模式」(放电/充电/混合) 返回待绘图的模型列表 [(dir_pfx, model), ...]。"""
        branch = self.nm_res_branch_combo.currentData()
        if branch == "mixed":
            out = []
            if self.nm_dis_model is not None:
                out.append(("放电", self.nm_dis_model))
            if self.nm_chg_model is not None:
                out.append(("充电", self.nm_chg_model))
            return out
        if branch == "charge":
            if self.nm_chg_model is not None:
                return [("充电", self.nm_chg_model)]
            return [("放电", self.nm_dis_model)] if self.nm_dis_model is not None else []
        if self.nm_dis_model is not None:
            return [("放电", self.nm_dis_model)]
        return [("充电", self.nm_chg_model)] if self.nm_chg_model is not None else []

    def _nm_update_plot(self):
        if not hasattr(self, "fig") or not hasattr(self, "canvas"):
            return
        view_key = self.nm_view_combo.currentData() or "raw_norm"
        active_mods = self._nm_get_active_models()
        mod = active_mods[0][1] if active_mods else None

        fs_t, fs_l, fs_k, fs_g = self._nm_get_fontsizes()
        _apply_plot_font_family(self.nm_font_combo.currentText())
        self.fig.clear()

        if view_key in ("raw_norm", "raw_only", "norm_only", "fit_cmp", "pso_conv") and not active_mods:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "请先导入数据或加载示例并点击「开始辨识」", ha="center", va="center", fontsize=fs_t)
            ax.axis("off")
            self.canvas.draw()
            return

        if view_key in ("raw_norm", "raw_only", "norm_only"):
            if view_key == "raw_only":
                ax1 = self.fig.add_subplot(111)
                ax2 = None
            elif view_key == "norm_only":
                ax1 = None
                ax2 = self.fig.add_subplot(111)
            else:
                ax1 = self.fig.add_subplot(121)
                ax2 = self.fig.add_subplot(122)

            total_cr = sum(len(m["curve_results"]) for _, m in active_mods)
            colors = plt.cm.tab10(np.linspace(0, 1, max(10, total_cr)))
            c_idx = 0
            x_lbl_raw = "容量 Q / Ah"
            title_tags = []
            r_tags = []
            for m_i, (dir_pfx, m_obj) in enumerate(active_mods):
                title_tags.append(dir_pfx)
                r_m = m_obj["r_cell"] * 1000.0
                r_s = f"{r_m:.3f}" if r_m < 5.0 else f"{r_m:.2f}"
                r_tags.append(f"{dir_pfx}R={r_s}mΩ" if len(active_mods) > 1 else f"R={r_s} mΩ")
                for cr in m_obj["curve_results"]:
                    col = colors[c_idx % len(colors)]
                    c_idx += 1
                    lbl = f"{dir_pfx} {cr['temp_label']} {cr['rate_label']}"
                    if ax1 is not None:
                        x_arr, x_lbl_raw = self._nm_curve_result_x(cr, m_obj)
                        ax1.plot(x_arr, cr["volt_exp"], color=col, lw=1.8, label=lbl)
                    if ax2 is not None:
                        ax2.plot(cr["kd"], cr["fv"], color=col, lw=1.5, alpha=0.82, label=lbl)
                if ax2 is not None:
                    ls_m = "--" if dir_pfx == "放电" else "-."
                    col_m = "#0f172a" if dir_pfx == "放电" else "#dc2626"
                    ax2.plot(m_obj["grid_kd"], m_obj["grid_fv"], color=col_m, ls=ls_m, lw=2.3,
                             label=f"{dir_pfx}主曲线 Fv(kd)")

            tag_str = "/".join(title_tags)
            if ax1 is not None:
                ax1.set_title(f"[{tag_str}] 原始测试曲线", fontsize=fs_t, fontweight="bold")
                ax1.set_xlabel(x_lbl_raw, fontsize=fs_l)
                ax1.set_ylabel("端电压 V / V", fontsize=fs_l)
                ax1.grid(True, ls="--", alpha=0.4)
                ax1.legend(fontsize=fs_g, ncol=2)
                ax1.tick_params(labelsize=fs_k)
            if ax2 is not None:
                ax2.set_title(f"[{tag_str}] 归一化主曲线 ({', '.join(r_tags)})", fontsize=fs_t, fontweight="bold")
                ax2.set_xlabel("归一化容量进度 kd", fontsize=fs_l)
                ax2.set_ylabel("归一化电压 Fv", fontsize=fs_l)
                ax2.grid(True, ls="--", alpha=0.4)
                ax2.legend(fontsize=fs_g, ncol=2)
                ax2.tick_params(labelsize=fs_k)

        elif view_key == "fit_cmp":
            ax = self.fig.add_subplot(111)
            total_cr = sum(len(m["curve_results"]) for _, m in active_mods)
            colors = plt.cm.tab10(np.linspace(0, 1, max(10, total_cr)))
            c_idx = 0
            x_lbl_fit = "容量 Q / Ah"
            tag_parts, metric_parts = [], []
            for dir_pfx, m_obj in active_mods:
                tag_parts.append(dir_pfx)
                metric_parts.append(f"{dir_pfx}RMSE={m_obj['mean_rmse_mv']:.1f}mV")
                for cr in m_obj["curve_results"]:
                    col = colors[c_idx % len(colors)]
                    c_idx += 1
                    x_arr, x_lbl_fit = self._nm_curve_result_x(cr, m_obj)
                    ax.plot(x_arr, cr["volt_exp"], color=col, lw=1.9, alpha=0.85,
                            label=f"{dir_pfx} {cr['temp_label']} {cr['rate_label']} ({cr['rmse_mv']:.1f}mV)")
                    ax.plot(x_arr, cr["volt_sim"], color=col, lw=1.6, ls="--")
            ax.set_title(
                f"[{'/'.join(tag_parts)}] 拟合对比 (实线=实测, 虚线=预测 | {', '.join(metric_parts)})",
                fontsize=fs_t, fontweight="bold"
            )
            ax.set_xlabel(x_lbl_fit, fontsize=fs_l)
            ax.set_ylabel("端电压 V / V", fontsize=fs_l)
            ax.grid(True, ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g, ncol=2)
            ax.tick_params(labelsize=fs_k)

        elif view_key in ("sim_v31", "sim_v", "sim_ip", "sim_t"):
            if self.nm_sim_result is None or not self.nm_sim_result.get("curves"):
                ax = self.fig.add_subplot(111)
                ax.text(0.5, 0.5, "请点击「开始计算」运行仿真工况", ha="center", va="center", fontsize=fs_t)
                ax.axis("off")
            else:
                sel_t = self.nm_plot_temp_combo.currentData()
                curves = self.nm_sim_result["curves"]
                if sel_t and sel_t != "ALL":
                    curves = [c for c in curves if c.get("temp_label") == sel_t] or curves
                x_mode = self.nm_xaxis_combo.currentIndex()
                x_key = ("cap_ah", "time_s", "soc_pct")[x_mode]
                x_lbl = ("容量 Q / Ah", "时间 t / s", "荷电状态 SOC / %")[x_mode]

                def _draw_v(ax_v, show_xlabel=True):
                    colors = plt.cm.tab10(np.linspace(0, 1, max(10, len(curves))))
                    for ci, c in enumerate(curves):
                        col = colors[ci % len(colors)]
                        ax_v.plot(c[x_key], c["volt_v"], color=col, lw=2.0, label=c["label"])
                    ax_v.set_title("端电压", fontsize=fs_t, fontweight="bold")
                    ax_v.set_ylabel("端电压 V / V", fontsize=fs_l)
                    if show_xlabel:
                        ax_v.set_xlabel(x_lbl, fontsize=fs_l)
                    ax_v.grid(True, ls="--", alpha=0.4)
                    ax_v.legend(fontsize=fs_g, ncol=2 if len(curves) > 4 else 1)
                    ax_v.tick_params(labelsize=fs_k)

                def _draw_ip(ax_ip, show_xlabel=True):
                    ax_ip_r = ax_ip.twinx()
                    colors = plt.cm.tab10(np.linspace(0, 1, max(10, len(curves))))
                    h1, l1, h2, l2 = [], [], [], []
                    for ci, c in enumerate(curves):
                        col = colors[ci % len(colors)]
                        ln_i, = ax_ip.plot(c[x_key], c["curr_a"], color=col, lw=1.9, label=f"I: {c['label']}")
                        h1.append(ln_i); l1.append(f"I: {c['label']}")
                        ln_p, = ax_ip_r.plot(c[x_key], c["power_w"], color=col, lw=1.5, ls="--", alpha=0.82, label=f"P: {c['label']}")
                        h2.append(ln_p); l2.append(f"P: {c['label']}")
                    ax_ip.set_title("电流 / 功率", fontsize=fs_t, fontweight="bold")
                    ax_ip.set_ylabel("电流 I / A", fontsize=fs_l)
                    ax_ip_r.set_ylabel("功率 P / W", fontsize=fs_l, color="#475569")
                    if show_xlabel:
                        ax_ip.set_xlabel(x_lbl, fontsize=fs_l)
                    ax_ip.grid(True, ls="--", alpha=0.4)
                    ax_ip.legend(h1 + h2, l1 + l2, fontsize=fs_g, ncol=2 if len(curves) > 2 else 1)
                    ax_ip.tick_params(labelsize=fs_k)
                    ax_ip_r.tick_params(labelsize=fs_k)

                def _draw_t(ax_t, show_xlabel=True):
                    use_th_now = bool(self.nm_sim_result.get("thermal_enabled", False))
                    colors = plt.cm.tab10(np.linspace(0, 1, max(10, len(curves))))
                    for ci, c in enumerate(curves):
                        ax_t.plot(c[x_key], c["temp_c"], color=colors[ci % len(colors)], lw=2.0, label=c["label"])
                    tit_t = "电芯温度(集总热模型)" if use_th_now else "电芯温度 (恒温模式)"
                    ax_t.set_title(tit_t, fontsize=fs_t, fontweight="bold")
                    ax_t.set_ylabel("电芯温度 T / ℃", fontsize=fs_l)
                    if show_xlabel:
                        ax_t.set_xlabel(x_lbl, fontsize=fs_l)
                    ax_t.grid(True, ls="--", alpha=0.4)
                    ax_t.legend(fontsize=fs_g, ncol=2 if len(curves) > 4 else 1)
                    ax_t.tick_params(labelsize=fs_k)

                if view_key == "sim_v":
                    _draw_v(self.fig.add_subplot(111), show_xlabel=True)
                elif view_key == "sim_ip":
                    _draw_ip(self.fig.add_subplot(111), show_xlabel=True)
                elif view_key == "sim_t":
                    _draw_t(self.fig.add_subplot(111), show_xlabel=True)
                else:
                    # sim_v31: 3×1 纵向排布（电压+倍率 / 电流功率 / 温度）
                    ax1 = self.fig.add_subplot(3, 1, 1)
                    ax2 = self.fig.add_subplot(3, 1, 2, sharex=ax1)
                    ax3 = self.fig.add_subplot(3, 1, 3, sharex=ax1)
                    _draw_v(ax1, show_xlabel=False)
                    _draw_ip(ax2, show_xlabel=False)
                    _draw_t(ax3, show_xlabel=True)

        elif view_key == "pso_conv":
            ax = self.fig.add_subplot(111)
            for dir_pfx, m_obj in active_mods:
                conv = m_obj["pso_convergence_mv"]
                col_c = "#2563eb" if dir_pfx == "放电" else "#dc2626"
                ax.plot(np.arange(len(conv)), conv, color=col_c, lw=2.2, label=f"{dir_pfx}模型收敛轨迹")
            ax.set_title("PSO + Nelder-Mead 辨识收敛轨迹", fontsize=fs_t, fontweight="bold")
            ax.set_xlabel("迭代代数 / -", fontsize=fs_l)
            ax.set_ylabel("目标均值 RMSE / mV", fontsize=fs_l)
            ax.grid(True, ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g)
            ax.tick_params(labelsize=fs_k)

        elif view_key == "ocv":
            ax = self.fig.add_subplot(111)
            soc_a, ocv_a, ocv_title = self._nm_get_current_ocv_arrays()
            if soc_a is None or ocv_a is None:
                ax.text(0.5, 0.5, "请先选择内置示例 OCV 或导入自定义 OCV 文件", ha="center", va="center", fontsize=fs_t)
                ax.axis("off")
            else:
                ax.plot(soc_a * 100.0, ocv_a, color="#0284c7", lw=2.2, label=ocv_title)
                ax.set_title(f"OCV(SOC) 开路电压核验曲线 ({ocv_title})", fontsize=fs_t, fontweight="bold")
                ax.set_xlabel("荷电状态 SOC / %", fontsize=fs_l)
                ax.set_ylabel("开路电压 OCV / V", fontsize=fs_l)
                ax.grid(True, ls="--", alpha=0.4)
                ax.legend(fontsize=fs_g)
                ax.tick_params(labelsize=fs_k)

        self.fig.tight_layout()
        self.canvas.draw()

    def _nm_get_current_ocv_arrays(self):
        """获取当前界面选中的 OCV (soc_0to1, ocv_v, label)。"""
        src = self.nm_ocv_combo.currentData() or "LFP"
        if src == "custom":
            if self.nm_custom_ocv_soc is None or self.nm_custom_ocv_v is None:
                return None, None, "自定义 OCV"
            return self.nm_custom_ocv_soc, self.nm_custom_ocv_v, (self.nm_custom_ocv_label or "自定义 OCV")
        try:
            npz_path = _nm_resource_path(os.path.join("SVG", "NormModel_Examples.npz"))
            soc_a, ocv_a = load_builtin_ocv(src, npz_path)
            return soc_a, ocv_a, f"{src} 示例 OCV"
        except Exception:
            return None, None, f"{src} 示例 OCV"

    def import_normmodel_to_general(self):
        """将当前「绘图选择」对应的曲线数据一键导入 GENERAL 面板进行深度编辑绘图。"""
        view_key = self.nm_view_combo.currentData() or "raw_norm"
        branch = self.nm_res_branch_combo.currentData()
        mod = self.nm_dis_model if branch == "discharge" else self.nm_chg_model
        if mod is None:
            mod = self.nm_dis_model if self.nm_dis_model is not None else self.nm_chg_model

        if view_key == "ocv":
            soc_a, ocv_a, ocv_lbl = self._nm_get_current_ocv_arrays()
            if soc_a is None or ocv_a is None:
                QMessageBox.warning(self, "提示", "暂无可导入的 OCV 曲线数据。")
                return
            df_ocv = pd.DataFrame({"SOC/%": soc_a * 100.0, f"OCV_{ocv_lbl}": ocv_a})
            self.import_dataframe_to_general(
                df_ocv, x_col="SOC/%", y1_cols=[f"OCV_{ocv_lbl}"], x_title="SOC/%", y1_title="OCV/V"
            )
            return

        if view_key in ("sim_v31", "sim_v", "sim_ip", "sim_t"):
            if self.nm_sim_result is None or not self.nm_sim_result.get("curves"):
                QMessageBox.warning(self, "提示", "请先点击「开始计算」生成仿真工况后再导入绘图。")
                return
            curves = self.nm_sim_result["curves"]
            x_mode = self.nm_xaxis_combo.currentIndex()
            x_key = ("cap_ah", "time_s", "soc_pct")[x_mode]
            x_title = ("Capacity/Ah", "Time/s", "SOC/%")[x_mode]
            q_max_sim = float(self.nm_sim_result.get("q_max_sim", 1.0))

            all_x = np.unique(np.round(np.concatenate([c[x_key] for c in curves]), 6))
            cols = {x_title: all_x}
            y1_cols = []
            y1_title = "Voltage/V"
            for c in curves:
                order = np.argsort(c[x_key])
                vname = f"V_{c['label']}"
                cname = f"C_{c['label']}"
                iname = f"I_{c['label']}"
                pname = f"P_{c['label']}"
                tname = f"T_{c['label']}"
                cr_arr = c["crate"] if "crate" in c else (c["curr_a"] / max(q_max_sim, 1e-6))
                cols[vname] = np.interp(all_x, c[x_key][order], c["volt_v"][order], left=np.nan, right=np.nan)
                cols[cname] = np.interp(all_x, c[x_key][order], cr_arr[order], left=np.nan, right=np.nan)
                cols[iname] = np.interp(all_x, c[x_key][order], c["curr_a"][order], left=np.nan, right=np.nan)
                cols[pname] = np.interp(all_x, c[x_key][order], c["power_w"][order], left=np.nan, right=np.nan)
                cols[tname] = np.interp(all_x, c[x_key][order], c["temp_c"][order], left=np.nan, right=np.nan)
                if view_key == "sim_t":
                    y1_cols.append(tname); y1_title = "Temperature/℃"
                elif view_key == "sim_ip":
                    y1_cols.append(iname); y1_title = "Current/A"
                else:
                    y1_cols.append(vname)
            self.import_dataframe_to_general(
                pd.DataFrame(cols), x_col=x_title, y1_cols=y1_cols, x_title=x_title, y1_title=y1_title
            )
            return

        if mod is None:
            QMessageBox.warning(self, "提示", "请先完成参数辨识后再导入绘图。")
            return

        if view_key == "pso_conv":
            conv = np.asarray(mod.get("pso_convergence_mv", []), dtype=float)
            if conv.size == 0:
                QMessageBox.warning(self, "提示", "当前模型无 PSO 收敛轨迹数据。")
                return
            df_c = pd.DataFrame({"Iteration": np.arange(len(conv)), "RMSE_mV": conv})
            self.import_dataframe_to_general(
                df_c, x_col="Iteration", y1_cols=["RMSE_mV"], x_title="Iteration", y1_title="RMSE/mV"
            )
            return

        if view_key == "fit_cmp":
            crs = mod.get("curve_results", [])
            if not crs:
                QMessageBox.warning(self, "提示", "当前模型无逐曲线拟合对比数据。")
                return
            all_q = np.unique(np.round(np.concatenate([cr["q"] for cr in crs]), 6))
            cols = {"Capacity/Ah": all_q}
            y1_cols = []
            for cr in crs:
                order = np.argsort(cr["q"])
                tag = f"{cr['temp_label']}_{cr['rate_label']}"
                c_exp = f"Exp_{tag}"
                c_sim = f"Sim_{tag}"
                cols[c_exp] = np.interp(all_q, cr["q"][order], cr["volt_exp"][order], left=np.nan, right=np.nan)
                cols[c_sim] = np.interp(all_q, cr["q"][order], cr["volt_sim"][order], left=np.nan, right=np.nan)
                y1_cols.extend([c_exp, c_sim])
            self.import_dataframe_to_general(
                pd.DataFrame(cols), x_col="Capacity/Ah", y1_cols=y1_cols, x_title="Capacity/Ah", y1_title="Voltage/V"
            )
            return

        # view_key in ("raw_norm", "raw_only", "norm_only")：根据当前视图导出原始曲线或归一化主曲线
        crs = mod.get("curve_results", [])
        if view_key == "raw_only" and crs:
            all_q = np.unique(np.round(np.concatenate([cr["q"] for cr in crs]), 6))
            cols = {"Capacity/Ah": all_q}
            y1_cols = []
            for cr in crs:
                order = np.argsort(cr["q"])
                cname = f"V_{cr['temp_label']}_{cr['rate_label']}"
                cols[cname] = np.interp(all_q, cr["q"][order], cr["volt_exp"][order], left=np.nan, right=np.nan)
                y1_cols.append(cname)
            self.import_dataframe_to_general(
                pd.DataFrame(cols), x_col="Capacity/Ah", y1_cols=y1_cols, x_title="Capacity/Ah", y1_title="Voltage/V"
            )
            return

        g_kd = mod["grid_kd"]
        cols = {"kd": g_kd, "Master_Fv": mod["grid_fv"]}
        y1_cols = ["Master_Fv"]
        for cr in crs:
            order = np.argsort(cr["kd"])
            cname = f"Fv_{cr['temp_label']}_{cr['rate_label']}"
            cols[cname] = np.interp(g_kd, cr["kd"][order], cr["fv"][order], left=np.nan, right=np.nan)
            y1_cols.append(cname)
        self.import_dataframe_to_general(
            pd.DataFrame(cols), x_col="kd", y1_cols=y1_cols, x_title="kd", y1_title="Normalized Voltage Fv"
        )

    # --------------------------------------------------------------------------
    # 模型参数 JSON、完整配置 JSON 与结果导出
    # --------------------------------------------------------------------------
    @staticmethod
    def _nm_pack_model_for_json(m):
        if m is None:
            return None
        return {
            "direction": m["direction"],
            "master_method": m.get("master_method", "gaussian"),
            "q_max": m["q_max"], "v_max": m["v_max"], "temp_ref": m["temp_ref"],
            "k_di": m["k_di"], "k_dt": m["k_dt"], "r_cell": m["r_cell"], "k_vt": m["k_vt"],
            "grid_kd": m["grid_kd"].tolist(), "grid_fv": m["grid_fv"].tolist(),
            "mean_rmse_mv": m["mean_rmse_mv"], "mean_mae_mv": m["mean_mae_mv"],
            "mean_mpe_pct": m["mean_mpe_pct"], "mean_r2": m["mean_r2"],
            "n_curves": m["n_curves"],
        }

    @staticmethod
    def _nm_unpack_model_from_json(d):
        if not d:
            return None
        d["grid_kd"] = np.asarray(d["grid_kd"], dtype=float)
        d["grid_fv"] = np.asarray(d["grid_fv"], dtype=float)
        d.setdefault("curve_results", [])
        d.setdefault("pso_convergence_mv", [])
        return d

    def _nm_save_model_json(self):
        if self.nm_dis_model is None and self.nm_chg_model is None:
            QMessageBox.warning(self, "提示", "当前无可保存的辨识模型参数。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "保存辨识参数", "NDARC_Model_Params.json", "JSON (*.json)")
        if not path:
            return
        payload = {
            "dis_model": self._nm_pack_model_for_json(self.nm_dis_model),
            "chg_model": self._nm_pack_model_for_json(self.nm_chg_model),
            "sign_convention": self._nm_get_sign_convention(),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        self._nm_log(f"[保存参数] 已保存至 {path}")

    def _nm_load_model_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入辨识参数", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self.nm_dis_model = self._nm_unpack_model_from_json(payload.get("dis_model"))
            self.nm_chg_model = self._nm_unpack_model_from_json(payload.get("chg_model"))
            ref_m = self.nm_dis_model or self.nm_chg_model
            if ref_m:
                self.nm_qmax_edit.setText(f"{ref_m['q_max']:.2f}")
                self.nm_vmax_edit.setText(f"{ref_m['v_max']:.2f}")
                self.nm_tref_edit.setText(f"{ref_m['temp_ref']:.1f}")
            self._nm_refresh_param_display()
            self._nm_log(f"[导入参数] 已加载 {os.path.basename(path)}。")
        except Exception as e:
            QMessageBox.critical(self, "导入失败", str(e))

    def _nm_save_full_config_json(self):
        """将全部参数输入、热模型参数、OCV 数据、已导入曲线及辨识结果完整保存为 JSON。"""
        path, _ = QFileDialog.getSaveFileName(self, "保存完整配置与数据", "NDARC_Full_Config.json", "JSON (*.json)")
        if not path:
            return
        try:
            curves_ser = []
            for c in self.nm_curves:
                curves_ser.append({
                    "id": c["id"], "selected": bool(c["selected"]),
                    "temp_c": c["temp_c"], "temp_label": c["temp_label"],
                    "rate_val": c["rate_val"], "rate_label": c["rate_label"],
                    "direction": c["direction"],
                    "q": c["q"].tolist(), "volt": c["volt"].tolist(),
                    "i_eff": c["i_eff"].tolist(), "temp": c["temp"].tolist(),
                })
            prof_rows = []
            for r in range(self.nm_profile_table.rowCount()):
                row_v = [
                    (self.nm_profile_table.item(r, col).text() if self.nm_profile_table.item(r, col) else "")
                    for col in range(4)
                ]
                if any(s.strip() for s in row_v):
                    prof_rows.append(row_v)

            payload = {
                "type": "DataPlot_NDARC_FullConfig",
                "sign_convention": self._nm_get_sign_convention(),
                "model_cfg": {
                    "q_max": self.nm_qmax_edit.text(), "v_max": self.nm_vmax_edit.text(),
                    "v_min": self.nm_vmin_edit.text(), "t_ref": self.nm_tref_edit.text(),
                    "n_part": self.nm_npart_edit.text(), "n_iter": self.nm_niter_edit.text(),
                    "master_method": self.nm_master_method_combo.currentData(),
                    "n_grid": self.nm_ngrid_edit.text(),
                    "cc_thresh": self.nm_cc_thresh_edit.text(),
                    "bounds": [
                        self.nm_bnd_kdi_lo.text(), self.nm_bnd_kdi_hi.text(),
                        self.nm_bnd_kdt_lo.text(), self.nm_bnd_kdt_hi.text(),
                        self.nm_bnd_r_lo.text(),   self.nm_bnd_r_hi.text(),
                        self.nm_bnd_kvt_lo.text(), self.nm_bnd_kvt_hi.text(),
                    ],
                },
                "sim_cfg": {
                    "mode": self.nm_sim_mode_combo.currentData(),
                    "dt_s": self.nm_sim_dt_edit.text(),
                    "sim_temp": self.nm_sim_temp_edit.text(),
                    "soc0": self.nm_sim_soc0_edit.text(),
                    "n_cycles": self.nm_sim_cycles_edit.text(),
                    "sim_qmax": self.nm_sim_qmax_edit.text(),
                    "r_factor": self.nm_sim_rfactor_edit.text(),
                    "sim_vmax": self.nm_sim_vmax_edit.text(),
                    "sim_vmin": self.nm_sim_vmin_edit.text(),
                    "sim_socmax": self.nm_sim_socmax_edit.text(),
                    "sim_socmin": self.nm_sim_socmin_edit.text(),
                    "time_mode": self.nm_profile_tmode_combo.currentData(),
                    "direction": self.nm_sim_dir_combo.currentData(),
                    "rates": self.nm_rates_edit.text(),
                    "rate_unit": self.nm_rate_unit_combo.currentText(),
                    "const_power": self.nm_const_power_edit.text(),
                    "profile_rows": prof_rows,
                },
                "thermal_cfg": {
                    "enabled": bool(self.nm_thermal_chk.isChecked()),
                    "ocv_source": self.nm_ocv_combo.currentData(),
                    "custom_ocv_label": self.nm_custom_ocv_label,
                    "custom_ocv_soc": self.nm_custom_ocv_soc.tolist() if self.nm_custom_ocv_soc is not None else None,
                    "custom_ocv_v": self.nm_custom_ocv_v.tolist() if self.nm_custom_ocv_v is not None else None,
                    "mass_kg": self.nm_th_mass_edit.text(), "cp": self.nm_th_cp_edit.text(),
                    "h_conv": self.nm_th_h_edit.text(), "area_m2": self.nm_th_area_edit.text(),
                    "dim_l_mm": self.nm_dim_l_edit.text(), "dim_w_mm": self.nm_dim_w_edit.text(),
                    "dim_h_mm": self.nm_dim_h_edit.text(),
                    "t_amb": self.nm_th_tamb_edit.text(), "t_init": self.nm_th_tinit_edit.text(),
                },
                "curves": curves_ser,
                "dis_model": self._nm_pack_model_for_json(self.nm_dis_model),
                "chg_model": self._nm_pack_model_for_json(self.nm_chg_model),
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            self._nm_log(f"[保存配置] 完整工程配置与数据已保存至 {path}")
            QMessageBox.information(self, "保存成功", f"完整配置与数据已保存：\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def _nm_load_full_config_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入完整配置与数据", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)

            sc = payload.get("sign_convention", "chg_pos")
            self.nm_pol_pos_rb.setChecked(sc == "chg_pos")
            self.nm_pol_neg_rb.setChecked(sc != "chg_pos")

            mc = payload.get("model_cfg", {})
            if mc:
                self.nm_qmax_edit.setText(str(mc.get("q_max", "2.50")))
                self.nm_vmax_edit.setText(str(mc.get("v_max", "3.60")))
                self.nm_vmin_edit.setText(str(mc.get("v_min", "2.00")))
                self.nm_tref_edit.setText(str(mc.get("t_ref", "25.0")))
                self.nm_npart_edit.setText(str(mc.get("n_part", "35")))
                self.nm_niter_edit.setText(str(mc.get("n_iter", "80")))
                self.nm_ngrid_edit.setText(str(mc.get("n_grid", "250")))
                self.nm_cc_thresh_edit.setText(str(mc.get("cc_thresh", "0.95")))
                bnds = mc.get("bounds")
                if isinstance(bnds, list) and len(bnds) == 8:
                    for w_b, val_b in zip(
                        (self.nm_bnd_kdi_lo, self.nm_bnd_kdi_hi, self.nm_bnd_kdt_lo, self.nm_bnd_kdt_hi,
                         self.nm_bnd_r_lo, self.nm_bnd_r_hi, self.nm_bnd_kvt_lo, self.nm_bnd_kvt_hi),
                        bnds
                    ):
                        w_b.setText(str(val_b))
                idx_m = self.nm_master_method_combo.findData(mc.get("master_method", "gaussian"))
                if idx_m >= 0:
                    self.nm_master_method_combo.setCurrentIndex(idx_m)

            scfg = payload.get("sim_cfg", {})
            if scfg:
                idx_sm = self.nm_sim_mode_combo.findData(scfg.get("mode", "const_rate"))
                if idx_sm >= 0:
                    self.nm_sim_mode_combo.setCurrentIndex(idx_sm)
                idx_dir = self.nm_sim_dir_combo.findData(scfg.get("direction", "discharge"))
                if idx_dir >= 0:
                    self.nm_sim_dir_combo.setCurrentIndex(idx_dir)
                idx_tm = self.nm_profile_tmode_combo.findData(scfg.get("time_mode", "time"))
                if idx_tm >= 0:
                    self.nm_profile_tmode_combo.setCurrentIndex(idx_tm)
                self.nm_sim_dt_edit.setText(str(scfg.get("dt_s", "")))
                self.nm_sim_temp_edit.setText(str(scfg.get("sim_temp", "25")))
                self.nm_sim_soc0_edit.setText(str(scfg.get("soc0", "100.0")))
                self.nm_sim_cycles_edit.setText(str(scfg.get("n_cycles", "1")))
                self.nm_sim_qmax_edit.setText(str(scfg.get("sim_qmax", mc.get("q_max", "2.50"))))
                self.nm_sim_rfactor_edit.setText(str(scfg.get("r_factor", "1.0")))
                self.nm_sim_vmax_edit.setText(str(scfg.get("sim_vmax", mc.get("v_max", "3.60"))))
                self.nm_sim_vmin_edit.setText(str(scfg.get("sim_vmin", mc.get("v_min", "2.00"))))
                self.nm_sim_socmax_edit.setText(str(scfg.get("sim_socmax", "100.0")))
                self.nm_sim_socmin_edit.setText(str(scfg.get("sim_socmin", "0.0")))
                self.nm_rates_edit.setText(str(scfg.get("rates", "0.5, 2, 5")))
                self.nm_const_power_edit.setText(str(scfg.get("const_power", "10, 25, 40")))
                prows = scfg.get("profile_rows", [])
                self.nm_profile_table.setRowCount(len(prows))
                for r, rv in enumerate(prows):
                    for col in range(4):
                        txt = str(rv[col]) if col < len(rv) else ("0" if col == 3 else "")
                        self.nm_profile_table.setItem(r, col, QTableWidgetItem(txt))

            tc = payload.get("thermal_cfg", {})
            if tc:
                self.nm_thermal_chk.setChecked(bool(tc.get("enabled", False)))
                idx_o = self.nm_ocv_combo.findData(tc.get("ocv_source", "LFP"))
                if idx_o >= 0:
                    self.nm_ocv_combo.setCurrentIndex(idx_o)
                if tc.get("custom_ocv_soc") and tc.get("custom_ocv_v"):
                    self.nm_custom_ocv_soc = np.asarray(tc["custom_ocv_soc"], dtype=float)
                    self.nm_custom_ocv_v = np.asarray(tc["custom_ocv_v"], dtype=float)
                    self.nm_custom_ocv_label = str(tc.get("custom_ocv_label", "已加载自定义OCV"))
                    self.nm_custom_ocv_edit.setText(self.nm_custom_ocv_label)
                self.nm_th_mass_edit.setText(str(tc.get("mass_kg", "0.076")))
                self.nm_th_cp_edit.setText(str(tc.get("cp", "1100")))
                self.nm_th_h_edit.setText(str(tc.get("h_conv", "15.0")))
                self.nm_th_area_edit.setText(str(tc.get("area_m2", "")))
                self.nm_dim_l_edit.setText(str(tc.get("dim_l_mm", "")))
                self.nm_dim_w_edit.setText(str(tc.get("dim_w_mm", "")))
                self.nm_dim_h_edit.setText(str(tc.get("dim_h_mm", "")))
                self.nm_th_tamb_edit.setText(str(tc.get("t_amb", "25.0")))
                self.nm_th_tinit_edit.setText(str(tc.get("t_init", "25.0")))

            self.nm_curves = []
            for cd in payload.get("curves", []):
                i_eff = np.asarray(cd["i_eff"], dtype=float)
                sgn = (1.0 if cd["direction"] == "charge" else -1.0) if sc == "chg_pos" else (-1.0 if cd["direction"] == "charge" else 1.0)
                c_obj = _pack_curve_dict(
                    cd["id"], cd["temp_c"], cd["temp_label"], cd["rate_val"], cd["rate_label"],
                    cd["direction"], cd["q"], cd["volt"], i_eff, sgn * i_eff, cd["temp"]
                )
                c_obj["selected"] = bool(cd.get("selected", True))
                self.nm_curves.append(c_obj)

            self.nm_dis_model = self._nm_unpack_model_from_json(payload.get("dis_model"))
            self.nm_chg_model = self._nm_unpack_model_from_json(payload.get("chg_model"))
            self._nm_rebuild_temp_filter()
            self._nm_refresh_data_table()
            self._nm_refresh_param_display()
            self._nm_log(f"[导入配置] 已恢复完整配置与 {len(self.nm_curves)} 条曲线。")
        except Exception as e:
            QMessageBox.critical(self, "导入失败", str(e))

    def _nm_export_results(self):
        if self.nm_dis_model is None and self.nm_chg_model is None and self.nm_sim_result is None:
            QMessageBox.warning(self, "提示", "请先完成参数辨识或仿真工况后再保存结果。")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 NDARC 模型计算结果", "NDARC_NormModel_Results.xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return
        try:
            try:
                th_cfg = self._nm_get_thermal_cfg()
            except Exception:
                th_cfg = {"enabled": False}
            xl_path, md_path = export_normmodel_results(
                path, self.nm_dis_model, self.nm_chg_model, self.nm_sim_result, th_cfg
            )
            self._nm_log(f"[保存结果] Excel: {xl_path}")
            self._nm_log(f"[保存结果] Markdown 公式报告: {md_path}")
            QMessageBox.information(
                self, "导出成功",
                f"已导出模型计算结果与公式报告：\n1. {xl_path}\n2. {md_path}"
            )
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))
