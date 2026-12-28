# -*- coding: utf-8 -*-
"""
DataPlot_hgp_gui.py
电池产热功率、等效产热内阻与 DCR 提取 (HGP & DCR) GUI Mixin 与后台计算线程。
集成于 PlotterGUI -> SIMULATION -> 0D 统计模型（Mode 6）。
"""

import os
import re
import sys
import json
import glob
import traceback
import numpy as np
import pandas as pd
import openpyxl

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox,
    QListWidget, QListWidgetItem, QTableWidgetItem, QHeaderView, QFileDialog,
    QMessageBox, QDialog, QScrollArea
)
from PySide6.QtCore import Qt, QThread, Signal

from DataPlot_fvm3d_post import _apply_plot_font_family
from DataPlot_peukert_gui import PeukertCopyPasteTable
from DataPlot_normmodel_gui import CustomOcvSelectDialog
from DataPlot_normmodel_engine import load_builtin_ocv
from DataPlot_hgp_engine import (
    HGPAnalysisConfig,
    HGPAnalysisResult,
    COLUMN_CANDIDATES,
    TEMP_PATTERNS,
    run_hgp_analysis,
    render_hgp_view_on_fig,
    export_result_to_excel,
)


def _hgp_resource_path(rel_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    cand = os.path.join(base, rel_path)
    if os.path.exists(cand):
        return cand
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), rel_path)


class HGPWorker(QThread):
    """后台批量执行电池产热功率、等效内阻与 DCR 提取线程。"""
    log_signal = Signal(str)
    finished_signal = Signal(object, object)  # (HGPAnalysisResult, HGPAnalysisConfig)
    error_signal = Signal(str)

    def __init__(self, cfg: HGPAnalysisConfig, ocv_arrays=None):
        super().__init__()
        self.cfg = cfg
        self.ocv_arrays = ocv_arrays
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            res = run_hgp_analysis(
                self.cfg,
                ocv_arrays=self.ocv_arrays,
                progress_cb=lambda msg: self.log_signal.emit(msg),
                cancel_cb=lambda: self._cancelled,
            )
            self.finished_signal.emit(res, self.cfg)
        except InterruptedError as e:
            self.error_signal.emit(str(e))
        except Exception as e:
            self.error_signal.emit(f"{e}\n{traceback.format_exc()}")


class HGPMixin:
    """DataPlot 0D 电池产热功率与 DCR 提取模块 (HGP & DCR) Mixin。"""

    def _hgp_make_collapsible_box(self, title: str, checked: bool = True):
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

    def _build_hgp_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.hgp_worker = None
        self.hgp_files = []
        self.hgp_loaded_columns = []
        self.hgp_result: HGPAnalysisResult = None
        self.hgp_last_cfg: HGPAnalysisConfig = None
        self.hgp_ocv_path = ""
        self.hgp_ocv_sheet = None
        self.hgp_ocv_soc_col = "SOC"
        self.hgp_ocv_val_col = "avOCV"
        self.hgp_last_data_dir = ""
        self.hgp_last_ocv_dir = ""

        # ── 0. 核心方程卡片（加载 SVG/HGP.svg，随宽度等比缩放） ──
        eq_box, eq_lay = self._hgp_make_collapsible_box("产热功率与 DCR 物理拆解方程", checked=True)
        svg_loaded = False
        try:
            from DataPlot_simulation import ResponsiveSvgWidget, load_fixed_svg_bytes
            svg_bytes = load_fixed_svg_bytes(("HGP.svg",), __file__)
            if svg_bytes:
                w_svg = ResponsiveSvgWidget(svg_bytes)
                if w_svg.is_valid():
                    eq_lay.addWidget(w_svg)
                    svg_loaded = True
        except Exception:
            svg_loaded = False
        if not svg_loaded:
            lbl_eq = QLabel(
                "不可逆产热功率:  P_heat = (U - OCV(SOC)) · I\n"
                "等效产热内阻:    R_eq,cell = (∫P_heat dt / ∫I² dt) × 1000  [mΩ]\n"
                "纯 JR 物理拆解:  R_eq,JR = R_eq,cell - R_struct,   DCR_JR = DCR_cell - R_struct"
            )
            lbl_eq.setStyleSheet(
                "background:#ffffff; color:#0f172a; padding:8px; border:1px solid #cbd5e1; "
                "border-radius:4px; font-family:'Microsoft YaHei', Consolas, monospace; font-size:11.5px;"
            )
            eq_lay.addWidget(lbl_eq)
        layout.addWidget(eq_box)

        # ── 1. 测试文件与 OCV 导入 ──
        io_box, io_lay = self._hgp_make_collapsible_box("数据与 OCV 导入", checked=True)

        row_fbtn = QHBoxLayout()
        btn_add_files = QPushButton("添加文件")
        btn_add_files.clicked.connect(self._hgp_add_files)
        btn_scan_dir = QPushButton("扫描目录")
        btn_scan_dir.clicked.connect(self._hgp_scan_directory)
        btn_clr_files = QPushButton("清空列表")
        btn_clr_files.clicked.connect(self._hgp_clear_files)
        for b in (btn_add_files, btn_scan_dir, btn_clr_files):
            row_fbtn.addWidget(b, 1)
        io_lay.addLayout(row_fbtn)

        self.hgp_file_list = QListWidget()
        self.hgp_file_list.setFixedHeight(96)
        self.hgp_file_list.setToolTip("已选充放电测试文件列表（双击可移除单条）")
        self.hgp_file_list.itemDoubleClicked.connect(self._hgp_remove_file_item)
        io_lay.addWidget(self.hgp_file_list)

        row_ocv = QHBoxLayout()
        row_ocv.setSpacing(4)
        row_ocv.addWidget(QLabel("OCV 来源:"))
        self.hgp_ocv_src_combo = QComboBox()
        self.hgp_ocv_src_combo.addItem("自定义 OCV 文件", "custom")
        self.hgp_ocv_src_combo.addItem("LFP 示例 OCV (0.05C)", "LFP")
        self.hgp_ocv_src_combo.addItem("NMC 示例 OCV (0.05C)", "NMC")
        self.hgp_ocv_src_combo.addItem("NCA 示例 OCV (0.05C)", "NCA")
        self.hgp_ocv_src_combo.currentIndexChanged.connect(self._hgp_on_ocv_src_changed)
        btn_sel_ocv = QPushButton("选择OCV")
        btn_sel_ocv.setToolTip("弹窗选择自定义 SOC-OCV 标定文件 (xlsx/csv)")
        btn_sel_ocv.clicked.connect(self._hgp_select_ocv_file)
        btn_prev_ocv = QPushButton("预览")
        btn_prev_ocv.setToolTip("在右侧画布预览当前选中的 SOC-OCV 曲线")
        btn_prev_ocv.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:4px 10px; border-radius:4px;"
        )
        btn_prev_ocv.clicked.connect(self._hgp_preview_ocv)
        row_ocv.addWidget(self.hgp_ocv_src_combo, 1)
        row_ocv.addWidget(btn_sel_ocv)
        row_ocv.addWidget(btn_prev_ocv)
        io_lay.addLayout(row_ocv)

        row_sheet = QHBoxLayout()
        row_sheet.setSpacing(4)
        row_sheet.addWidget(QLabel("目标 Sheet:"))
        self.hgp_sheet_combo = QComboBox()
        self.hgp_sheet_combo.setEditable(True)
        self.hgp_sheet_combo.addItem("(自动探测)", "")
        self.hgp_sheet_combo.setToolTip("添加 Excel 文件后自动列出所有 Sheet，选择后点击「加载表头」读取列与工步")
        self.hgp_sheet_combo.currentIndexChanged.connect(self._hgp_on_sheet_changed)
        btn_load_hdr = QPushButton("加载表头")
        btn_load_hdr.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:4px 10px; border-radius:4px;"
        )
        btn_load_hdr.clicked.connect(self._hgp_load_headers)
        row_sheet.addWidget(self.hgp_sheet_combo, 1)
        row_sheet.addWidget(btn_load_hdr)
        io_lay.addLayout(row_sheet)

        g_scale = QGridLayout()
        g_scale.setSpacing(4)
        g_scale.setColumnStretch(1, 1)
        g_scale.setColumnStretch(3, 1)
        self.hgp_vscale_edit = QLineEdit("1.0")
        self.hgp_vscale_edit.setToolTip("电压换算系数：原始 V 填 1.0，mV 填 0.001")
        self.hgp_iscale_edit = QLineEdit("1.0")
        self.hgp_iscale_edit.setToolTip("电流换算系数：原始 A 填 1.0，mA 填 0.001")
        self.hgp_group_regex_edit = QLineEdit("")
        self.hgp_group_regex_edit.setPlaceholderText("留空按文件名首段自动分组")
        self.hgp_group_regex_edit.setToolTip("正则表达式提取电芯分组名（如从 QWF-1# 提取 QWF）；留空则自动识别")
        g_scale.addWidget(QLabel("电压系数:"), 0, 0)
        g_scale.addWidget(self.hgp_vscale_edit, 0, 1)
        g_scale.addWidget(QLabel("电流系数:"), 0, 2)
        g_scale.addWidget(self.hgp_iscale_edit, 0, 3)
        g_scale.addWidget(QLabel("分组正则:"), 1, 0)
        g_scale.addWidget(self.hgp_group_regex_edit, 1, 1, 1, 3)
        io_lay.addLayout(g_scale)
        layout.addWidget(io_box)

        # ── 1.5 数据列与工步映射（显式下拉选择，避免盲目自动识别） ──
        map_box, map_lay = self._hgp_make_collapsible_box("数据列与工步映射", checked=True)
        g_map = QGridLayout()
        g_map.setSpacing(4)
        g_map.setColumnStretch(1, 1)
        g_map.setColumnStretch(3, 1)

        def _make_col_combo(tip: str = "") -> QComboBox:
            cb = QComboBox()
            cb.addItem("Null")
            if tip:
                cb.setToolTip(tip)
            return cb

        self.hgp_col_cycle = _make_col_combo("循环号所在列（可选，选 Null 则视为单循环）")
        self.hgp_col_step_type = _make_col_combo("工步状态/工步类型所在列")
        self.hgp_col_step_type.currentIndexChanged.connect(self._hgp_refresh_step_values)
        self.hgp_col_time_rel = _make_col_combo("工步相对时间列（优先使用）")
        self.hgp_col_time_abs = _make_col_combo("绝对测试时间列（备用）")
        self.hgp_col_voltage = _make_col_combo("电芯端电压列（必选）")
        self.hgp_col_current = _make_col_combo("电芯电流列（必选）")
        self.hgp_col_raw_cap = _make_col_combo("原始实测容量列（可选，默认 Null；选中后随明细表一并保存）")
        self.hgp_col_raw_energy = _make_col_combo("原始实测能量列（可选，默认 Null；选中后随明细表一并保存）")

        self.hgp_chg_step_combo = QComboBox()
        self.hgp_chg_step_combo.setEditable(True)
        self.hgp_chg_step_combo.addItem("Auto Keywords")
        self.hgp_chg_step_combo.setToolTip("从「工步状态列」提取的唯一工步名称中指定充电工步，或保留 Auto Keywords")

        self.hgp_dch_step_combo = QComboBox()
        self.hgp_dch_step_combo.setEditable(True)
        self.hgp_dch_step_combo.addItem("Auto Keywords")
        self.hgp_dch_step_combo.setToolTip("从「工步状态列」提取的唯一工步名称中指定放电工步，或保留 Auto Keywords")

        for txt, w, r, c in [
            ("循环号列:",       self.hgp_col_cycle,       0, 0),
            ("工步状态列:",     self.hgp_col_step_type,   0, 2),
            ("相对时间列:",     self.hgp_col_time_rel,    1, 0),
            ("绝对时间列:",     self.hgp_col_time_abs,    1, 2),
            ("电压列:",         self.hgp_col_voltage,     2, 0),
            ("电流列:",         self.hgp_col_current,     2, 2),
            ("实测容量(可选):", self.hgp_col_raw_cap,     3, 0),
            ("实测能量(可选):", self.hgp_col_raw_energy,  3, 2),
            ("充电工步:",       self.hgp_chg_step_combo,  4, 0),
            ("放电工步:",       self.hgp_dch_step_combo,  4, 2),
        ]:
            g_map.addWidget(QLabel(txt), r, c)
            g_map.addWidget(w, r, c + 1)
        map_lay.addLayout(g_map)

        row_thdr = QHBoxLayout()
        row_thdr.setSpacing(4)
        row_thdr.addWidget(QLabel("温度列(可多选):"))
        self.hgp_temp_filter_edit = QLineEdit()
        self.hgp_temp_filter_edit.setPlaceholderText("筛选(支持 !排除)")
        self.hgp_temp_filter_edit.setToolTip("输入关键词筛选温度列，支持空格分隔多关键词及 !关键词 反向排除")
        self.hgp_temp_filter_edit.textChanged.connect(self._hgp_filter_temp_checks)
        row_thdr.addWidget(self.hgp_temp_filter_edit, 1)
        btn_t_all = QPushButton("全选")
        btn_t_all.setFixedWidth(48)
        btn_t_all.clicked.connect(lambda: self._hgp_set_all_temps(True))
        btn_t_clr = QPushButton("清空")
        btn_t_clr.setFixedWidth(48)
        btn_t_clr.clicked.connect(lambda: self._hgp_set_all_temps(False))
        row_thdr.addWidget(btn_t_all)
        row_thdr.addWidget(btn_t_clr)
        map_lay.addLayout(row_thdr)

        self.hgp_temp_checks = {}
        self.hgp_temp_scroll = QScrollArea()
        self.hgp_temp_scroll.setWidgetResizable(True)
        self.hgp_temp_scroll.setFixedHeight(96)
        self.hgp_temp_scroll.setStyleSheet(
            "QScrollArea { background:#ffffff; border:1px solid #cbd5e1; border-radius:4px; }"
        )
        self.hgp_temp_container = QWidget()
        self.hgp_temp_container.setStyleSheet("background:#ffffff;")
        self.hgp_temp_grid = QGridLayout(self.hgp_temp_container)
        self.hgp_temp_grid.setContentsMargins(6, 4, 6, 4)
        self.hgp_temp_grid.setHorizontalSpacing(8)
        self.hgp_temp_grid.setVerticalSpacing(3)
        self.hgp_temp_grid.setColumnStretch(0, 1)
        self.hgp_temp_grid.setColumnStretch(1, 1)
        self.hgp_temp_scroll.setWidget(self.hgp_temp_container)
        self.hgp_temp_scroll.setToolTip("勾选需要提取最高温与温升的温度通道（双列排布，支持上方关键词筛选）")
        map_lay.addWidget(self.hgp_temp_scroll)
        layout.addWidget(map_box)

        # ── 2. 循环、容量与 DCR 参数配置 ──
        cfg_box, cfg_lay = self._hgp_make_collapsible_box("循环、容量与 DCR 参数配置", checked=True)
        g_cfg = QGridLayout()
        g_cfg.setSpacing(5)
        g_cfg.setColumnStretch(1, 1)
        g_cfg.setColumnStretch(3, 1)

        self.hgp_cycles_edit = QLineEdit("2")
        self.hgp_cycles_edit.setPlaceholderText("如 2 或 2,3 或 all")

        self.hgp_step_mode_combo = QComboBox()
        self.hgp_step_mode_combo.addItem("关键字优先", "keyword_then_current")
        self.hgp_step_mode_combo.addItem("仅关键字", "keyword")
        self.hgp_step_mode_combo.addItem("仅电流符号", "current")

        self.hgp_soc_init_combo = QComboBox()
        self.hgp_soc_init_combo.addItem("OCV 查表", "ocv_lookup")
        self.hgp_soc_init_combo.addItem("充电0/放电1", "fixed")

        self.hgp_cap_mode_combo = QComboBox()
        self.hgp_cap_mode_combo.addItem("手动指定容量", "manual")
        self.hgp_cap_mode_combo.addItem("充放独立自洽", "auto_soc_corrected")
        self.hgp_cap_mode_combo.addItem("统一放电容量", "unified_dch")
        self.hgp_cap_mode_combo.addItem("充放均值容量", "unified_avg")
        self.hgp_cap_mode_combo.currentIndexChanged.connect(self._hgp_on_cfg_mode_changed)

        self.hgp_cap_manual_edit = QLineEdit("")
        self.hgp_cap_manual_edit.setPlaceholderText("如 325 或 充/放")
        self.hgp_cap_manual_edit.setEnabled(True)

        self.hgp_rstruct_edit = QLineEdit("0.0")
        self.hgp_rstruct_edit.setToolTip("结构件电阻 R_struct (mΩ)：可填单值如 0.1116，或 JSON 字典如 {\"QWF\":0.1116,\"QYF\":0.1116}")

        self.hgp_dcr_src_combo = QComboBox()
        self.hgp_dcr_src_combo.addItem("充放电工步", "working_step")
        self.hgp_dcr_src_combo.addItem("独立脉冲循环", "pulse_cycle")
        self.hgp_dcr_src_combo.currentIndexChanged.connect(self._hgp_on_cfg_mode_changed)

        self.hgp_dcr_pts_edit = QLineEdit("first, 10")
        self.hgp_dcr_pts_edit.setToolTip("DCR 采样点列表，如 first, 0.1, 1, 10")

        self._hgp_cached_cap_manual = ""
        self._hgp_cached_pulse_cyc = "3 / 4"
        self.hgp_pulse_cyc_edit = QLineEdit("Null")
        self.hgp_pulse_cyc_edit.setToolTip("脉冲放电循环 / 脉冲充电循环（仅独立脉冲循环模式生效）")
        self.hgp_pulse_cyc_edit.setEnabled(False)

        self.hgp_export_mode_combo = QComboBox()
        self.hgp_export_mode_combo.addItem("汇总 Excel", "summary_only")
        self.hgp_export_mode_combo.addItem("汇总 Excel+Sheet 明细", "sheets_in_one_xlsx")
        self.hgp_export_mode_combo.addItem("独立 Excel+Sheet 明细", "per_file_xlsx")

        for txt, w, r, c in [
            ("提取循环号:",    self.hgp_cycles_edit,       0, 0),
            ("工步识别:",      self.hgp_step_mode_combo,   0, 2),
            ("起始SOC:",       self.hgp_soc_init_combo,    1, 0),
            ("容量基准:",      self.hgp_cap_mode_combo,    1, 2),
            ("手动容量/Ah:",   self.hgp_cap_manual_edit,   2, 0),
            ("结构件电阻/mΩ:", self.hgp_rstruct_edit,      2, 2),
            ("DCR 来源:",      self.hgp_dcr_src_combo,     3, 0),
            ("DCR 采样点:",    self.hgp_dcr_pts_edit,      3, 2),
            ("脉冲放/充循环:", self.hgp_pulse_cyc_edit,    4, 0),
            ("明细导出模式:",  self.hgp_export_mode_combo, 4, 2),
        ]:
            g_cfg.addWidget(QLabel(txt), r, c)
            g_cfg.addWidget(w, r, c + 1)
        cfg_lay.addLayout(g_cfg)

        self.hgp_merge_chk = QCheckBox("合并同一循环连续同向工步 (如 CC + CV 合并)")
        self.hgp_merge_chk.setChecked(False)
        cfg_lay.addWidget(self.hgp_merge_chk)
        layout.addWidget(cfg_box)

        # ── 3. 计算后处理（2x3 均宽操作栏 + 5 种视图 + 字体字号控制） ──
        post_box, post_lay = self._hgp_make_collapsible_box("计算后处理", checked=True)

        row_p1 = QHBoxLayout()
        self.hgp_run_btn = QPushButton("开始计算")
        self.hgp_run_btn.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        self.hgp_run_btn.clicked.connect(self.start_hgp_analysis)
        self.hgp_stop_btn = QPushButton("终止计算")
        self.hgp_stop_btn.setStyleSheet(
            "background-color:#dc2626; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        self.hgp_stop_btn.setEnabled(False)
        self.hgp_stop_btn.clicked.connect(self.stop_hgp_analysis)
        btn_save_xl = QPushButton("保存数据")
        btn_save_xl.setStyleSheet(
            "background-color:#059669; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_save_xl.clicked.connect(self._hgp_export_excel)
        for b in (self.hgp_run_btn, self.hgp_stop_btn, btn_save_xl):
            row_p1.addWidget(b, 1)
        post_lay.addLayout(row_p1)

        row_p2 = QHBoxLayout()
        btn_save_cfg = QPushButton("保存配置")
        btn_save_cfg.setStyleSheet(
            "background-color:#7c3aed; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_save_cfg.clicked.connect(self._hgp_save_config_json)
        btn_load_cfg = QPushButton("导入配置")
        btn_load_cfg.setStyleSheet(
            "background-color:#0284c7; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_load_cfg.clicked.connect(self._hgp_load_config_json)
        btn_to_gen = QPushButton("导入绘图")
        btn_to_gen.setStyleSheet(
            "background-color:#d97706; color:white; font-weight:bold; padding:6px; border-radius:4px;"
        )
        btn_to_gen.clicked.connect(self.import_hgp_to_general)
        for b in (btn_save_cfg, btn_load_cfg, btn_to_gen):
            row_p2.addWidget(b, 1)
        post_lay.addLayout(row_p2)

        row_v = QHBoxLayout()
        row_v.addWidget(QLabel("绘图选择:"))
        self.hgp_view_combo = QComboBox()
        for lbl, vk in [
            ("等效产热内阻拆解 (整电芯 vs 纯JR)", "jr_struct_bar"),
            ("DCR 对比 (整电芯 vs 纯JR)", "dcr_compare"),
            ("单电芯电压/OCV与产热曲线", "cell_curves"),
            ("单电芯多路温度曲线", "cell_temps"),
            ("多循环内阻演化趋势", "cycle_trend"),
        ]:
            self.hgp_view_combo.addItem(lbl, vk)
        self.hgp_view_combo.currentIndexChanged.connect(self._hgp_update_plot)
        row_v.addWidget(self.hgp_view_combo, 1)
        post_lay.addLayout(row_v)

        row_cc = QHBoxLayout()
        row_cc.setSpacing(4)
        row_cc.addWidget(QLabel("电芯选择:"))
        self.hgp_cell_combo = QComboBox()
        self.hgp_cell_combo.currentIndexChanged.connect(self._hgp_on_cell_changed)
        row_cc.addWidget(self.hgp_cell_combo, 1)
        row_cc.addWidget(QLabel("循环选择:"))
        self.hgp_cyc_combo = QComboBox()
        self.hgp_cyc_combo.currentIndexChanged.connect(self._hgp_update_plot)
        row_cc.addWidget(self.hgp_cyc_combo, 1)
        post_lay.addLayout(row_cc)

        row_fnt = QHBoxLayout()
        row_fnt.setSpacing(4)
        row_fnt.addWidget(QLabel("统一字体:"))
        self.hgp_font_combo = QComboBox()
        self.hgp_font_combo.addItems(["Microsoft YaHei", "SimHei", "SimSun", "Times New Roman", "Arial"])
        self.hgp_font_combo.setMinimumWidth(80)
        row_fnt.addWidget(self.hgp_font_combo, 1)
        row_fnt.addWidget(QLabel("统一字号:"))
        self.hgp_fs_unified = QLineEdit()
        self.hgp_fs_unified.setPlaceholderText("留空按...")
        row_fnt.addWidget(self.hgp_fs_unified, 1)
        btn_upd = QPushButton("更新绘图")
        btn_upd.setStyleSheet(
            "background-color:#2563eb; color:white; font-weight:bold; padding:5px 10px; border-radius:4px;"
        )
        btn_upd.clicked.connect(self._hgp_update_plot)
        row_fnt.addWidget(btn_upd)
        post_lay.addLayout(row_fnt)

        row_fs = QHBoxLayout()
        row_fs.setSpacing(4)
        row_fs.addWidget(QLabel("标题:"))
        self.hgp_fs_title = QLineEdit("11.0")
        row_fs.addWidget(self.hgp_fs_title, 1)
        row_fs.addWidget(QLabel("标签:"))
        self.hgp_fs_label = QLineEdit("10.5")
        row_fs.addWidget(self.hgp_fs_label, 1)
        row_fs.addWidget(QLabel("刻度:"))
        self.hgp_fs_tick = QLineEdit("9.5")
        row_fs.addWidget(self.hgp_fs_tick, 1)
        row_fs.addWidget(QLabel("图例:"))
        self.hgp_fs_legend = QLineEdit("9.0")
        row_fs.addWidget(self.hgp_fs_legend, 1)
        post_lay.addLayout(row_fs)
        layout.addWidget(post_box)

        # ── 4. 汇总结果表（可 Ctrl+C 复制至 Excel） ──
        tbl_box, tbl_lay = self._hgp_make_collapsible_box("汇总结果表 (Ctrl+C 可复制)", checked=True)
        row_ts = QHBoxLayout()
        row_ts.addWidget(QLabel("结果表切换:"))
        self.hgp_tbl_src_combo = QComboBox()
        self.hgp_tbl_src_combo.addItem("电芯明细汇总 (Summary)", "summary")
        self.hgp_tbl_src_combo.addItem("分组均值汇总 (Group_Summary)", "group")
        self.hgp_tbl_src_combo.addItem("DCR 明细汇总 (DCR_Summary)", "dcr")
        self.hgp_tbl_src_combo.currentIndexChanged.connect(self._hgp_refresh_result_table)
        row_ts.addWidget(self.hgp_tbl_src_combo, 1)
        tbl_lay.addLayout(row_ts)

        self.hgp_result_table = PeukertCopyPasteTable(0, 0)
        self.hgp_result_table.verticalHeader().setVisible(False)
        self.hgp_result_table.setFixedHeight(165)
        tbl_lay.addWidget(self.hgp_result_table)
        layout.addWidget(tbl_box)

        layout.addStretch(1)
        return panel

    # --------------------------------------------------------------------------
    # 基础辅助与文件/OCV 交互
    # --------------------------------------------------------------------------
    def _hgp_log(self, msg: str):
        if hasattr(self, "update_status"):
            self.update_status(msg)
        elif hasattr(self, "status_text"):
            self.status_text.append(msg)

    def _hgp_get_fontsizes(self):
        uni = self.hgp_fs_unified.text().strip()
        if uni:
            try:
                v = float(uni)
                return v, v, v, v
            except Exception:
                pass
        try:
            return (
                float(self.hgp_fs_title.text()),
                float(self.hgp_fs_label.text()),
                float(self.hgp_fs_tick.text()),
                float(self.hgp_fs_legend.text()),
            )
        except Exception:
            return 11.0, 10.5, 9.5, 9.0

    def _hgp_refresh_file_list(self):
        self.hgp_file_list.clear()
        for fp in self.hgp_files:
            self.hgp_file_list.addItem(os.path.basename(fp))
            self.hgp_file_list.item(self.hgp_file_list.count() - 1).setToolTip(fp)

    def _hgp_get_browse_dir(self, prefer_ocv: bool = False) -> str:
        cands = (
            [getattr(self, "hgp_last_ocv_dir", ""), getattr(self, "hgp_last_data_dir", ""), getattr(self, "_last_browse_dir", "")]
            if prefer_ocv else
            [getattr(self, "hgp_last_data_dir", ""), getattr(self, "hgp_last_ocv_dir", ""), getattr(self, "_last_browse_dir", "")]
        )
        for d in cands:
            if d and os.path.isdir(d):
                return d
        return ""

    def _hgp_add_files(self):
        start_dir = self._hgp_get_browse_dir(prefer_ocv=False)
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择电池充放电测试文件", start_dir, "数据文件 (*.xlsx *.xls *.csv)"
        )
        if not paths:
            return
        self.hgp_last_data_dir = os.path.dirname(os.path.abspath(paths[0]))
        if hasattr(self, "save_settings") and not getattr(self, "_is_loading_settings", False):
            self.save_settings()
        added = 0
        for p in paths:
            if p not in self.hgp_files:
                self.hgp_files.append(p)
                added += 1
        self._hgp_refresh_file_list()
        self._hgp_log(f"[HGP & DCR] 新增 {added} 个文件，当前共 {len(self.hgp_files)} 个待分析文件。")
        if self.hgp_files:
            self._hgp_populate_sheets_from_first_file()

    def _hgp_scan_directory(self):
        start_dir = self._hgp_get_browse_dir(prefer_ocv=False)
        folder = QFileDialog.getExistingDirectory(self, "选择包含充放电测试数据的目录", start_dir)
        if not folder:
            return
        self.hgp_last_data_dir = os.path.abspath(folder)
        if hasattr(self, "save_settings") and not getattr(self, "_is_loading_settings", False):
            self.save_settings()
        ex_kws = ["OCV", "对比", "汇总", "~$"]
        found = []
        for pat in ("*.xlsx", "*.xls", "*.csv"):
            for fp in sorted(glob.glob(os.path.join(folder, pat))):
                bn = os.path.basename(fp)
                if not any(k in bn for k in ex_kws) and fp not in self.hgp_files:
                    found.append(fp)
        self.hgp_files.extend(found)
        self._hgp_refresh_file_list()
        self._hgp_log(f"[HGP & DCR] 扫描目录 {folder}，新增 {len(found)} 个有效测试文件。")
        if self.hgp_files:
            self._hgp_populate_sheets_from_first_file()

    def _hgp_clear_files(self):
        self.hgp_files = []
        self.hgp_loaded_columns = []
        self._hgp_refresh_file_list()
        self.hgp_sheet_combo.blockSignals(True)
        self.hgp_sheet_combo.clear()
        self.hgp_sheet_combo.addItem("(自动探测)", "")
        self.hgp_sheet_combo.blockSignals(False)
        self._hgp_log("[HGP & DCR] 已清空待分析文件列表。")

    def _hgp_remove_file_item(self, item):
        row = self.hgp_file_list.row(item)
        if 0 <= row < len(self.hgp_files):
            removed = self.hgp_files.pop(row)
            self._hgp_refresh_file_list()
            self._hgp_log(f"[HGP & DCR] 已移除文件: {os.path.basename(removed)}")

    # --------------------------------------------------------------------------
    # Sheet、表头列与工步自动探测填充
    # --------------------------------------------------------------------------
    def _hgp_get_selected_sheet(self):
        txt = self.hgp_sheet_combo.currentText().strip()
        if not txt or txt in ("(自动探测)", "(CSV)"):
            return None
        return txt

    def _hgp_populate_sheets_from_first_file(self):
        if not self.hgp_files:
            return
        fp = self.hgp_files[0]
        ext = os.path.splitext(fp)[1].lower()
        sheets = []
        try:
            if ext == ".csv":
                sheets = ["(CSV)"]
            elif ext == ".xlsx":
                wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
                try:
                    sheets = list(wb.sheetnames)
                finally:
                    wb.close()
            else:
                with pd.ExcelFile(fp) as xl:
                    sheets = list(xl.sheet_names)
        except Exception as e:
            self._hgp_log(f"[HGP & DCR] 读取 Sheet 列表失败 ({os.path.basename(fp)}): {e}")
            return

        prev = self._hgp_get_selected_sheet()
        self.hgp_sheet_combo.blockSignals(True)
        self.hgp_sheet_combo.clear()
        for sh in sheets:
            self.hgp_sheet_combo.addItem(sh, sh)
        # 默认优先选中常见数据明细 Sheet
        sel_idx = 0
        if prev and prev in sheets:
            sel_idx = sheets.index(prev)
        else:
            for pref in ("record", "记录", "详细数据", "Detail", "Data"):
                for i, sh in enumerate(sheets):
                    if pref.lower() in sh.lower():
                        sel_idx = i
                        break
                else:
                    continue
                break
        if sheets:
            self.hgp_sheet_combo.setCurrentIndex(sel_idx)
        self.hgp_sheet_combo.blockSignals(False)
        self._hgp_load_headers()

    def _hgp_on_sheet_changed(self):
        if self.hgp_files:
            self._hgp_load_headers()

    def _hgp_match_default_col(self, key: str, cols):
        cands = COLUMN_CANDIDATES.get(key, [])
        col_map = {str(c).strip(): c for c in cols}
        for cand in cands:
            if cand in col_map:
                return col_map[cand]
        norm_map = {re.sub(r"\s+", "", str(c)).lower(): c for c in cols}
        for cand in cands:
            nc = re.sub(r"\s+", "", cand).lower()
            if nc in norm_map:
                return norm_map[nc]
        return None

    def _hgp_load_headers(self):
        if not self.hgp_files:
            QMessageBox.information(self, "提示", "请先添加至少 1 个测试数据文件。")
            return
        fp = self.hgp_files[0]
        ext = os.path.splitext(fp)[1].lower()
        sh = self._hgp_get_selected_sheet()
        cols = []
        try:
            if ext == ".csv":
                df0 = pd.read_csv(fp, nrows=0)
                cols = [str(c) for c in df0.columns]
            elif ext == ".xlsx":
                wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
                try:
                    ws = wb[sh] if (sh and sh in wb.sheetnames) else wb.worksheets[0]
                    first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
                    cols = [str(v) for v in first_row if v is not None and str(v).strip() != ""]
                finally:
                    wb.close()
            else:
                df0 = pd.read_excel(fp, sheet_name=sh or 0, nrows=0)
                cols = [str(c) for c in df0.columns]
        except Exception as e:
            self._hgp_log(f"[HGP & DCR] 读取表头失败: {e}")
            return

        self.hgp_loaded_columns = cols
        combos = [
            ("cycle",      self.hgp_col_cycle,      True),
            ("step_type",  self.hgp_col_step_type,  True),
            ("time_rel",   self.hgp_col_time_rel,   True),
            ("time_abs",   self.hgp_col_time_abs,   True),
            ("voltage",    self.hgp_col_voltage,    True),
            ("current",    self.hgp_col_current,    True),
            ("raw_cap",    self.hgp_col_raw_cap,    False),
            ("raw_energy", self.hgp_col_raw_energy, False),
        ]
        for key, cmb, auto_match in combos:
            cmb.blockSignals(True)
            cmb.clear()
            cmb.addItem("Null")
            for c in cols:
                cmb.addItem(c)
            if auto_match:
                m = self._hgp_match_default_col(key, cols)
                if m and m in cols:
                    cmb.setCurrentText(m)
                else:
                    cmb.setCurrentIndex(0)
            else:
                cmb.setCurrentIndex(0)  # 容量与能量列默认 Null
            cmb.blockSignals(False)

        # 填充双列可多选温度复选框（自动勾选匹配温度命名模式的列）
        self._hgp_rebuild_temp_checks(cols)
        n_t = len(self._hgp_get_checked_temp_cols())

        self._hgp_refresh_step_values()
        self._hgp_log(
            f"[HGP & DCR] 已加载表头 ({os.path.basename(fp)} / {sh or '首Sheet'})：共 {len(cols)} 列，自动勾选 {n_t} 个温度列。"
        )

    def _hgp_refresh_step_values(self):
        step_col = self.hgp_col_step_type.currentText().strip()
        self.hgp_chg_step_combo.blockSignals(True)
        self.hgp_dch_step_combo.blockSignals(True)
        self.hgp_chg_step_combo.clear()
        self.hgp_dch_step_combo.clear()
        self.hgp_chg_step_combo.addItem("Auto Keywords")
        self.hgp_dch_step_combo.addItem("Auto Keywords")

        if self.hgp_files and step_col and step_col.lower() not in ("null", "(none)"):
            fp = self.hgp_files[0]
            ext = os.path.splitext(fp)[1].lower()
            sh = self._hgp_get_selected_sheet()
            uniq_steps = []
            try:
                if ext == ".csv":
                    ser = pd.read_csv(fp, usecols=[step_col])[step_col]
                else:
                    try:
                        ser = pd.read_excel(fp, sheet_name=sh or 0, usecols=[step_col], engine="calamine")[step_col]
                    except Exception:
                        ser = pd.read_excel(fp, sheet_name=sh or 0, usecols=[step_col])[step_col]
                seen = set()
                for v in ser.dropna().astype(str):
                    sv = v.strip()
                    if sv and sv not in seen:
                        seen.add(sv)
                        uniq_steps.append(sv)
            except Exception:
                uniq_steps = []
            for st in uniq_steps:
                self.hgp_chg_step_combo.addItem(st)
                self.hgp_dch_step_combo.addItem(st)

        self.hgp_chg_step_combo.setCurrentIndex(0)
        self.hgp_dch_step_combo.setCurrentIndex(0)
        self.hgp_chg_step_combo.blockSignals(False)
        self.hgp_dch_step_combo.blockSignals(False)

    def _hgp_rebuild_temp_checks(self, cols):
        self.hgp_temp_container.setUpdatesEnabled(False)
        try:
            while self.hgp_temp_grid.count():
                self.hgp_temp_grid.takeAt(0)
            for old_cb in self.hgp_temp_checks.values():
                old_cb.hide()
                old_cb.setParent(None)
                old_cb.deleteLater()
            self.hgp_temp_checks = {}
            for c in cols:
                cb = QCheckBox(c, self.hgp_temp_container)
                cb.setVisible(False)
                cb.setToolTip(c)
                is_temp = any(p.match(c.strip()) for p in TEMP_PATTERNS)
                cb.setChecked(is_temp)
                self.hgp_temp_checks[c] = cb
            self._hgp_filter_temp_checks()
        finally:
            self.hgp_temp_container.setUpdatesEnabled(True)

    def _hgp_filter_temp_checks(self):
        # 移除布局中的旧引用（不销毁控件），按筛选结果紧凑重排为双列
        self.hgp_temp_container.setUpdatesEnabled(False)
        try:
            while self.hgp_temp_grid.count():
                self.hgp_temp_grid.takeAt(0)
            kw_txt = self.hgp_temp_filter_edit.text().strip() if hasattr(self, "hgp_temp_filter_edit") else ""
            tokens = [t.strip() for t in re.split(r"[\s,，;；]+", kw_txt) if t.strip()]
            inc_kws = [t.lower() for t in tokens if not t.startswith("!")]
            exc_kws = [t[1:].lower() for t in tokens if t.startswith("!") and len(t) > 1]

            vis_idx = 0
            for col_name, cb in self.hgp_temp_checks.items():
                low = col_name.lower()
                ok_inc = all(k in low for k in inc_kws) if inc_kws else True
                ok_exc = all(k not in low for k in exc_kws) if exc_kws else True
                show = ok_inc and ok_exc
                if show:
                    self.hgp_temp_grid.addWidget(cb, vis_idx // 2, vis_idx % 2)
                    cb.setVisible(True)
                    vis_idx += 1
                else:
                    cb.setVisible(False)
            self.hgp_temp_grid.setRowStretch((vis_idx + 1) // 2, 1)
        finally:
            self.hgp_temp_container.setUpdatesEnabled(True)

    def _hgp_set_all_temps(self, checked: bool):
        for cb in self.hgp_temp_checks.values():
            if not cb.isHidden():
                cb.setChecked(checked)

    def _hgp_get_checked_temp_cols(self):
        return [c for c, cb in self.hgp_temp_checks.items() if cb.isChecked()]

    def _hgp_update_custom_ocv_label(self):
        if self.hgp_ocv_path and os.path.exists(self.hgp_ocv_path):
            bn = os.path.basename(self.hgp_ocv_path)
            self.hgp_ocv_src_combo.setItemText(0, f"自定义: {bn}")
            self.hgp_ocv_src_combo.setToolTip(
                f"当前自定义 OCV: {self.hgp_ocv_path}\n"
                f"Sheet={self.hgp_ocv_sheet or '首Sheet'}, SOC={self.hgp_ocv_soc_col}, OCV={self.hgp_ocv_val_col}"
            )
        else:
            self.hgp_ocv_src_combo.setItemText(0, "自定义 OCV 文件")
            self.hgp_ocv_src_combo.setToolTip("选择内置示例 OCV 或点击右侧「选择OCV」导入自定义标定文件")

    def _hgp_apply_saved_settings(self, settings: dict):
        """从全局 settings.json 恢复上次的目录与 OCV 选择记忆。"""
        self.hgp_last_data_dir = str(settings.get("hgp_last_data_dir", "") or "")
        self.hgp_last_ocv_dir = str(settings.get("hgp_last_ocv_dir", "") or "")
        saved_ocv_path = str(settings.get("hgp_ocv_path", "") or "")
        if saved_ocv_path and os.path.exists(saved_ocv_path):
            self.hgp_ocv_path = saved_ocv_path
            self.hgp_ocv_sheet = settings.get("hgp_ocv_sheet", None)
            self.hgp_ocv_soc_col = str(settings.get("hgp_ocv_soc_col", "SOC") or "SOC")
            self.hgp_ocv_val_col = str(settings.get("hgp_ocv_val_col", "avOCV") or "avOCV")
        self._hgp_update_custom_ocv_label()
        saved_src = settings.get("hgp_ocv_source", None)
        if saved_src:
            idx = self.hgp_ocv_src_combo.findData(saved_src)
            if idx >= 0:
                self.hgp_ocv_src_combo.blockSignals(True)
                self.hgp_ocv_src_combo.setCurrentIndex(idx)
                self.hgp_ocv_src_combo.blockSignals(False)

    def _hgp_on_ocv_src_changed(self):
        if hasattr(self, "save_settings") and not getattr(self, "_is_loading_settings", False):
            self.save_settings()

    def _hgp_select_ocv_file(self):
        start_dir = self._hgp_get_browse_dir(prefer_ocv=True)
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 SOC-OCV 标定文件", start_dir, "数据文件 (*.xlsx *.xls *.csv)"
        )
        if not path:
            return
        try:
            dlg = CustomOcvSelectDialog(path, self)
            if dlg.exec() != QDialog.Accepted:
                return
            sh, soc_col, ocv_col = dlg.get_selection()
            self.hgp_ocv_path = path
            self.hgp_ocv_sheet = sh
            self.hgp_ocv_soc_col = soc_col
            self.hgp_ocv_val_col = ocv_col
            self.hgp_last_ocv_dir = os.path.dirname(os.path.abspath(path))
            self._hgp_update_custom_ocv_label()
            self.hgp_ocv_src_combo.blockSignals(True)
            self.hgp_ocv_src_combo.setCurrentIndex(0)
            self.hgp_ocv_src_combo.blockSignals(False)
            if hasattr(self, "save_settings") and not getattr(self, "_is_loading_settings", False):
                self.save_settings()
            self._hgp_log(f"[HGP & DCR] 已绑定 OCV 文件: {os.path.basename(path)} (SOC={soc_col}, OCV={ocv_col})")
        except Exception as e:
            QMessageBox.critical(self, "OCV 读取失败", str(e))

    def _hgp_preview_ocv(self):
        """在右侧画布预览当前选中的 SOC-OCV 标定曲线。"""
        if not hasattr(self, "fig") or not hasattr(self, "canvas"):
            return
        ocv_src = self.hgp_ocv_src_combo.currentData()
        try:
            if ocv_src == "custom":
                if not self.hgp_ocv_path or not os.path.exists(self.hgp_ocv_path):
                    QMessageBox.information(self, "提示", "请先点击「选择OCV」导入自定义 SOC-OCV 文件。")
                    return
                ext = os.path.splitext(self.hgp_ocv_path)[1].lower()
                df_o = (
                    pd.read_csv(self.hgp_ocv_path) if ext == ".csv"
                    else pd.read_excel(self.hgp_ocv_path, sheet_name=self.hgp_ocv_sheet or 0)
                )
                s_arr = pd.to_numeric(df_o[self.hgp_ocv_soc_col], errors="coerce").to_numpy(dtype=float)
                v_arr = pd.to_numeric(df_o[self.hgp_ocv_val_col], errors="coerce").to_numpy(dtype=float)
                mask = np.isfinite(s_arr) & np.isfinite(v_arr)
                s_arr, v_arr = s_arr[mask], v_arr[mask]
                if np.nanmax(s_arr) > 1.5:
                    s_arr = s_arr / 100.0
                order = np.argsort(s_arr)
                s_arr, v_arr = s_arr[order], v_arr[order]
                src_label = f"自定义 OCV ({os.path.basename(self.hgp_ocv_path)})"
            else:
                npz_path = _hgp_resource_path(os.path.join("SVG", "NormModel_Examples.npz"))
                s_arr, v_arr = load_builtin_ocv(ocv_src, npz_path)
                src_label = f"{ocv_src} 示例 OCV (0.05C)"

            if len(s_arr) < 2:
                QMessageBox.warning(self, "提示", "OCV 有效数据点不足，无法预览。")
                return

            _apply_plot_font_family(self.hgp_font_combo.currentText())
            fs_t, fs_l, fs_k, fs_g = self._hgp_get_fontsizes()
            self.fig.clear()
            ax = self.fig.add_subplot(111)
            ax.plot(s_arr * 100.0, v_arr, "-o", color="#2563eb", lw=1.8, ms=3.0 if len(s_arr) <= 120 else 0.0,
                    label=f"{src_label} ({len(s_arr)} 点)")
            ax.set_xlabel("荷电状态 SOC / %", fontsize=fs_l)
            ax.set_ylabel("开路电压 OCV / V", fontsize=fs_l)
            ax.set_title(
                f"OCV(SOC) 标定曲线预览  |  SOC: {s_arr[0]*100:.1f}%~{s_arr[-1]*100:.1f}%, "
                f"OCV: {np.nanmin(v_arr):.3f}~{np.nanmax(v_arr):.3f} V",
                fontsize=fs_t, fontweight="bold",
            )
            ax.grid(True, ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g, loc="best")
            ax.tick_params(labelsize=fs_k)
            self.fig.tight_layout()
            self.canvas.draw()
            self._hgp_log(
                f"[HGP & DCR] 已预览 {src_label}：共 {len(s_arr)} 点，"
                f"SOC=[{s_arr[0]*100:.2f}%, {s_arr[-1]*100:.2f}%]，OCV=[{np.nanmin(v_arr):.4f}, {np.nanmax(v_arr):.4f}] V。"
            )
        except Exception as e:
            QMessageBox.critical(self, "OCV 预览失败", str(e))

    def _hgp_on_cfg_mode_changed(self):
        is_manual = self.hgp_cap_mode_combo.currentData() == "manual"
        if is_manual:
            self.hgp_cap_manual_edit.setEnabled(True)
            if self.hgp_cap_manual_edit.text().strip().upper() == "NULL":
                self.hgp_cap_manual_edit.setText(getattr(self, "_hgp_cached_cap_manual", ""))
        else:
            cur_cap = self.hgp_cap_manual_edit.text().strip()
            if cur_cap and cur_cap.upper() != "NULL":
                self._hgp_cached_cap_manual = cur_cap
            self.hgp_cap_manual_edit.setText("Null")
            self.hgp_cap_manual_edit.setEnabled(False)

        is_pulse = self.hgp_dcr_src_combo.currentData() == "pulse_cycle"
        if is_pulse:
            self.hgp_pulse_cyc_edit.setEnabled(True)
            cur_p = self.hgp_pulse_cyc_edit.text().strip()
            if not cur_p or cur_p.upper() == "NULL":
                self.hgp_pulse_cyc_edit.setText(getattr(self, "_hgp_cached_pulse_cyc", "3 / 4"))
        else:
            cur_p = self.hgp_pulse_cyc_edit.text().strip()
            if cur_p and cur_p.upper() != "NULL":
                self._hgp_cached_pulse_cyc = cur_p
            self.hgp_pulse_cyc_edit.setText("Null")
            self.hgp_pulse_cyc_edit.setEnabled(False)

    # --------------------------------------------------------------------------
    # 构建配置 & 后台计算线程
    # --------------------------------------------------------------------------
    def _hgp_build_config(self):
        if not self.hgp_files:
            raise ValueError("请先通过「添加文件」或「扫描目录」选择至少 1 个测试数据文件。")

        ocv_src = self.hgp_ocv_src_combo.currentData()
        ocv_arrays = None
        if ocv_src == "custom":
            if not self.hgp_ocv_path or not os.path.exists(self.hgp_ocv_path):
                raise ValueError("请先选择有效的 SOC-OCV 标定文件，或切换为内置示例 OCV。")
        else:
            npz_path = _hgp_resource_path(os.path.join("SVG", "NormModel_Examples.npz"))
            ocv_arrays = load_builtin_ocv(ocv_src, npz_path)

        cyc_txt = self.hgp_cycles_edit.text().strip()
        if not cyc_txt or cyc_txt.lower() == "all":
            cycles = "all"
        else:
            cycles = [int(float(tok)) for tok in re.split(r"[,，、/\s;；]+", cyc_txt) if tok.strip()]

        dcr_pts = []
        for tok in re.split(r"[,，、/\s;；]+", self.hgp_dcr_pts_edit.text().strip()):
            if not tok.strip():
                continue
            dcr_pts.append("first" if tok.strip().lower() == "first" else float(tok.strip()))
        if not dcr_pts:
            dcr_pts = ["first", 10.0]

        cap_manual = cap_chg = cap_dch = None
        if self.hgp_cap_mode_combo.currentData() == "manual":
            cm_txt = self.hgp_cap_manual_edit.text().strip()
            parts = [p.strip() for p in re.split(r"[/,，、\s]+", cm_txt) if p.strip()]
            if len(parts) == 1:
                cap_manual = float(parts[0])
            elif len(parts) >= 2:
                cap_chg, cap_dch = float(parts[0]), float(parts[1])
            else:
                raise ValueError("手动容量模式下请填写电芯容量 (Ah)，如 325 或 325/324。")

        rs_txt = self.hgp_rstruct_edit.text().strip() or "0.0"
        if rs_txt.startswith("{"):
            r_struct = json.loads(rs_txt)
        else:
            r_struct = float(rs_txt)

        p_dch, p_chg = 3, 4
        if self.hgp_dcr_src_combo.currentData() == "pulse_cycle":
            p_txt = self.hgp_pulse_cyc_edit.text().strip()
            if p_txt and p_txt.upper() != "NULL":
                p_parts = [p.strip() for p in re.split(r"[/,，、\s]+", p_txt) if p.strip()]
                if len(p_parts) >= 1:
                    p_dch = int(float(p_parts[0]))
                if len(p_parts) >= 2:
                    p_chg = int(float(p_parts[1]))

        # 显式列映射与温度列勾选
        col_overrides = {}
        temp_cols_sel = None
        raw_cap_col = None
        raw_energy_col = None
        if self.hgp_loaded_columns:
            for k, cmb in [
                ("cycle", self.hgp_col_cycle),
                ("step_type", self.hgp_col_step_type),
                ("time_rel", self.hgp_col_time_rel),
                ("time_abs", self.hgp_col_time_abs),
                ("voltage", self.hgp_col_voltage),
                ("current", self.hgp_col_current),
            ]:
                val = cmb.currentText().strip()
                col_overrides[k] = val if val else "Null"
            if col_overrides.get("voltage", "").lower() in ("", "null", "(none)") or col_overrides.get("current", "").lower() in ("", "null", "(none)"):
                raise ValueError("请在「数据列与工步映射」中明确选择「电压列」和「电流列」。")
            rc_val = self.hgp_col_raw_cap.currentText().strip()
            raw_cap_col = None if (not rc_val or rc_val.lower() in ("null", "(none)")) else rc_val
            re_val = self.hgp_col_raw_energy.currentText().strip()
            raw_energy_col = None if (not re_val or re_val.lower() in ("null", "(none)")) else re_val
            temp_cols_sel = self._hgp_get_checked_temp_cols()

        chg_step_sel = self.hgp_chg_step_combo.currentText().strip()
        dch_step_sel = self.hgp_dch_step_combo.currentText().strip()
        extra_kw = {}
        if chg_step_sel and chg_step_sel != "Auto Keywords":
            extra_kw["charge_keywords"] = [chg_step_sel]
        if dch_step_sel and dch_step_sel != "Auto Keywords":
            extra_kw["discharge_keywords"] = [dch_step_sel]

        cfg = HGPAnalysisConfig(
            input_path=list(self.hgp_files),
            sheet_name=self._hgp_get_selected_sheet(),
            ocv_path=self.hgp_ocv_path if ocv_src == "custom" else "",
            ocv_sheet=self.hgp_ocv_sheet,
            ocv_soc_col=self.hgp_ocv_soc_col,
            ocv_val_col=self.hgp_ocv_val_col,
            detail_export_mode=self.hgp_export_mode_combo.currentData() or "summary_only",
            group_regex=self.hgp_group_regex_edit.text().strip() or None,
            column_overrides=col_overrides,
            raw_cap_col=raw_cap_col,
            raw_energy_col=raw_energy_col,
            temp_columns=temp_cols_sel,
            voltage_scale=float(self.hgp_vscale_edit.text().strip() or "1.0"),
            current_scale=float(self.hgp_iscale_edit.text().strip() or "1.0"),
            cycles=cycles,
            step_detect_mode=self.hgp_step_mode_combo.currentData() or "keyword_then_current",
            merge_consecutive_same_mode=bool(self.hgp_merge_chk.isChecked()),
            soc_init_mode=self.hgp_soc_init_combo.currentData() or "ocv_lookup",
            cap_mode=self.hgp_cap_mode_combo.currentData() or "manual",
            cap_manual=cap_manual,
            cap_chg_manual=cap_chg,
            cap_dch_manual=cap_dch,
            dcr_source=self.hgp_dcr_src_combo.currentData() or "working_step",
            dcr_points=dcr_pts,
            pulse_dch_cycle=p_dch,
            pulse_chg_cycle=p_chg,
            r_struct_mohm=r_struct,
            **extra_kw,
        )
        return cfg, ocv_arrays

    def start_hgp_analysis(self):
        try:
            cfg, ocv_arrays = self._hgp_build_config()
        except Exception as e:
            QMessageBox.warning(self, "参数错误", str(e))
            return

        self.hgp_run_btn.setEnabled(False)
        self.hgp_stop_btn.setEnabled(True)
        self.hgp_worker = HGPWorker(cfg, ocv_arrays=ocv_arrays)
        self.hgp_worker.log_signal.connect(self._hgp_log)
        self.hgp_worker.finished_signal.connect(self._hgp_on_finished)
        self.hgp_worker.error_signal.connect(self._hgp_on_error)
        self.hgp_worker.start()

    def stop_hgp_analysis(self):
        if self.hgp_worker is not None and self.hgp_worker.isRunning():
            self.hgp_worker.cancel()
            self._hgp_log("[HGP & DCR] 正在请求中止后台计算...")

    def _hgp_on_finished(self, result: HGPAnalysisResult, cfg: HGPAnalysisConfig):
        self.hgp_run_btn.setEnabled(True)
        self.hgp_stop_btn.setEnabled(False)
        self.hgp_result = result
        self.hgp_last_cfg = cfg

        self.hgp_cell_combo.blockSignals(True)
        self.hgp_cell_combo.clear()
        for cid in result.cell_details.keys():
            self.hgp_cell_combo.addItem(str(cid), cid)
        self.hgp_cell_combo.blockSignals(False)
        self._hgp_on_cell_changed()

        self._hgp_refresh_result_table()
        self._hgp_update_plot()

        n_rows = len(result.summary_df)
        self._hgp_log(f"[HGP & DCR] 计算完成：共提取 {len(result.cell_details)} 颗电芯、{n_rows} 条循环记录。")
        if result.warnings:
            for w in result.warnings:
                self._hgp_log(w)

    def _hgp_on_error(self, err_msg: str):
        self.hgp_run_btn.setEnabled(True)
        self.hgp_stop_btn.setEnabled(False)
        self._hgp_log(f"[HGP & DCR 错误] {err_msg}")
        QMessageBox.warning(self, "计算失败", err_msg.splitlines()[0])

    def _hgp_on_cell_changed(self):
        if self.hgp_result is None or not self.hgp_result.cell_details:
            return
        cid = self.hgp_cell_combo.currentData()
        self.hgp_cyc_combo.blockSignals(True)
        self.hgp_cyc_combo.clear()
        if cid in self.hgp_result.cell_details:
            for ck in self.hgp_result.cell_details[cid].keys():
                self.hgp_cyc_combo.addItem(str(ck), ck)
        self.hgp_cyc_combo.blockSignals(False)
        self._hgp_update_plot()

    # --------------------------------------------------------------------------
    # 结果表渲染、绘图与导入 GENERAL
    # --------------------------------------------------------------------------
    def _hgp_refresh_result_table(self):
        if self.hgp_result is None:
            self.hgp_result_table.setRowCount(0)
            self.hgp_result_table.setColumnCount(0)
            return
        src = self.hgp_tbl_src_combo.currentData()
        df = (
            self.hgp_result.group_summary_df if src == "group"
            else (self.hgp_result.dcr_df if src == "dcr" else self.hgp_result.summary_df)
        )
        if df is None or df.empty:
            self.hgp_result_table.setRowCount(0)
            self.hgp_result_table.setColumnCount(0)
            return
        self.hgp_result_table.setRowCount(len(df))
        self.hgp_result_table.setColumnCount(df.shape[1])
        self.hgp_result_table.setHorizontalHeaderLabels([str(c) for c in df.columns])
        for r in range(len(df)):
            for c in range(df.shape[1]):
                val = df.iat[r, c]
                if isinstance(val, (float, np.floating)):
                    txt = "-" if np.isnan(val) else (f"{val:.4f}" if abs(val) < 10 else f"{val:.2f}")
                else:
                    txt = "" if pd.isna(val) else str(val)
                it = QTableWidgetItem(txt)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setTextAlignment(Qt.AlignCenter)
                self.hgp_result_table.setItem(r, c, it)
        self.hgp_result_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)

    def _hgp_update_plot(self):
        if not hasattr(self, "fig") or not hasattr(self, "canvas"):
            return
        if self.hgp_result is None or self.hgp_last_cfg is None:
            return
        _apply_plot_font_family(self.hgp_font_combo.currentText())
        vk = self.hgp_view_combo.currentData() or "jr_struct_bar"
        render_hgp_view_on_fig(
            self.fig,
            self.hgp_result,
            self.hgp_last_cfg,
            view_key=vk,
            cell_id=self.hgp_cell_combo.currentData(),
            cyc_key=self.hgp_cyc_combo.currentData(),
            fontsizes=self._hgp_get_fontsizes(),
        )
        self.canvas.draw()

    def import_hgp_to_general(self):
        """将当前选中视图的数据一键导入 GENERAL 面板深度绘图。"""
        if self.hgp_result is None or self.hgp_result.summary_df.empty:
            QMessageBox.warning(self, "提示", "请先点击「开始计算」生成结果后再导入绘图。")
            return
        vk = self.hgp_view_combo.currentData() or "jr_struct_bar"
        if vk in ("cell_curves", "cell_temps"):
            cid = self.hgp_cell_combo.currentData() or next(iter(self.hgp_result.cell_details))
            ck = self.hgp_cyc_combo.currentData() or next(iter(self.hgp_result.cell_details[cid]))
            pack = self.hgp_result.cell_details[cid][ck]
            sdf = pack.get("discharge") if (pack.get("discharge") is not None and not pack["discharge"].empty) else pack.get("charge")
            if sdf is None or sdf.empty:
                QMessageBox.warning(self, "提示", "当前电芯无可用时序数据。")
                return
            df_out = sdf.copy()
            if vk == "cell_temps":
                t_cols = (pack.get("dc_metrics") or pack.get("cc_metrics") or {}).get("temp_cols", [])
                y1 = [c for c in t_cols if c in df_out.columns] or ["U_V"]
                self.import_dataframe_to_general(df_out, x_col="t_s", y1_cols=y1, x_title="Time/s", y1_title="Temperature/℃")
            else:
                self.import_dataframe_to_general(df_out, x_col="t_s", y1_cols=["U_V", "OCV_V"], x_title="Time/s", y1_title="Voltage/V")
            return

        df_s = self.hgp_result.summary_df.copy()
        df_s.insert(0, "Index", np.arange(1, len(df_s) + 1))
        if vk == "dcr_compare":
            y1 = [c for c in df_s.columns if "DCR_" in c and "整电芯" in c][:4]
            self.import_dataframe_to_general(df_s, x_col="Index", y1_cols=y1, x_title="Cell Index", y1_title="DCR/mΩ")
        elif vk == "cycle_trend":
            self.import_dataframe_to_general(
                df_s, x_col="循环号", y1_cols=["放电Req_整电芯/mΩ", "放电Req_纯JR/mΩ"],
                x_title="Cycle", y1_title="Req/mΩ"
            )
        else:
            self.import_dataframe_to_general(
                df_s, x_col="Index",
                y1_cols=["充电Req_整电芯/mΩ", "充电Req_纯JR/mΩ", "放电Req_整电芯/mΩ", "放电Req_纯JR/mΩ"],
                x_title="Cell Index", y1_title="Req/mΩ"
            )

    # --------------------------------------------------------------------------
    # Excel 导出与 JSON 配置保存/恢复
    # --------------------------------------------------------------------------
    def _hgp_export_excel(self):
        if self.hgp_result is None or self.hgp_last_cfg is None:
            QMessageBox.warning(self, "提示", "请先完成计算后再保存数据。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出产热与 DCR 分析结果", "HGP_DCR_Results.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            cfg_exp = HGPAnalysisConfig.from_dict(self.hgp_last_cfg.to_dict())
            cfg_exp.detail_export_mode = self.hgp_export_mode_combo.currentData() or "summary_only"
            if cfg_exp.detail_export_mode == "per_file_xlsx":
                detail_dir = os.path.join(os.path.dirname(path), "HGP_Details")
                os.makedirs(detail_dir, exist_ok=True)
                cfg_exp.output_xlsx = os.path.join(detail_dir, os.path.basename(path))
                cfg_exp.detail_output_dir = detail_dir
            else:
                cfg_exp.output_xlsx = path
                cfg_exp.detail_output_dir = os.path.join(os.path.dirname(path), "HGP_Details")
            saved = export_result_to_excel(self.hgp_result, cfg_exp)
            if cfg_exp.detail_export_mode == "per_file_xlsx":
                n_cells = max(len(saved) - 1, 0)
                msg_log = (
                    f"[HGP & DCR] 导出成功：共 {len(saved)} 个 Excel 已保存至 {cfg_exp.detail_output_dir} "
                    f"（含汇总文件 {os.path.basename(cfg_exp.output_xlsx)} 及 {n_cells} 个独立电芯明细）"
                )
            else:
                msg_log = f"[HGP & DCR] 导出成功：共 {len(saved)} 个 Excel 文件，路径: {cfg_exp.output_xlsx}"
            self._hgp_log(msg_log)
        except Exception as e:
            QMessageBox.critical(self, "导出失败", str(e))

    def _hgp_save_config_json(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存 HGP & DCR 配置", "HGP_DCR_Config.json", "JSON (*.json)")
        if not path:
            return
        payload = {
            "type": "DataPlot_HGP_Config",
            "files": self.hgp_files,
            "ocv_source": self.hgp_ocv_src_combo.currentData(),
            "ocv_path": self.hgp_ocv_path,
            "ocv_sheet": self.hgp_ocv_sheet,
            "ocv_soc_col": self.hgp_ocv_soc_col,
            "ocv_val_col": self.hgp_ocv_val_col,
            "vscale": self.hgp_vscale_edit.text(),
            "iscale": self.hgp_iscale_edit.text(),
            "sheet": self._hgp_get_selected_sheet() or "",
            "group_regex": self.hgp_group_regex_edit.text(),
            "col_cycle": self.hgp_col_cycle.currentText(),
            "col_step_type": self.hgp_col_step_type.currentText(),
            "col_time_rel": self.hgp_col_time_rel.currentText(),
            "col_time_abs": self.hgp_col_time_abs.currentText(),
            "col_voltage": self.hgp_col_voltage.currentText(),
            "col_current": self.hgp_col_current.currentText(),
            "col_raw_cap": self.hgp_col_raw_cap.currentText(),
            "col_raw_energy": self.hgp_col_raw_energy.currentText(),
            "chg_step": self.hgp_chg_step_combo.currentText(),
            "dch_step": self.hgp_dch_step_combo.currentText(),
            "temp_cols": self._hgp_get_checked_temp_cols(),
            "cycles": self.hgp_cycles_edit.text(),
            "step_mode": self.hgp_step_mode_combo.currentData(),
            "soc_init": self.hgp_soc_init_combo.currentData(),
            "cap_mode": self.hgp_cap_mode_combo.currentData(),
            "cap_manual": self.hgp_cap_manual_edit.text(),
            "r_struct": self.hgp_rstruct_edit.text(),
            "dcr_src": self.hgp_dcr_src_combo.currentData(),
            "dcr_pts": self.hgp_dcr_pts_edit.text(),
            "pulse_cyc": self.hgp_pulse_cyc_edit.text(),
            "export_mode": self.hgp_export_mode_combo.currentData(),
            "merge_same": bool(self.hgp_merge_chk.isChecked()),
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        self._hgp_log(f"[HGP & DCR] 配置已保存至 {path}")

    def _hgp_load_config_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入 HGP & DCR 配置", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                p = json.load(f)
            self.hgp_files = [fp for fp in p.get("files", []) if isinstance(fp, str)]
            self._hgp_refresh_file_list()
            idx_o = self.hgp_ocv_src_combo.findData(p.get("ocv_source", "custom"))
            if idx_o >= 0:
                self.hgp_ocv_src_combo.setCurrentIndex(idx_o)
            self.hgp_ocv_path = str(p.get("ocv_path", ""))
            self.hgp_ocv_sheet = p.get("ocv_sheet", None)
            self.hgp_ocv_soc_col = str(p.get("ocv_soc_col", "SOC"))
            self.hgp_ocv_val_col = str(p.get("ocv_val_col", "avOCV"))
            self._hgp_update_custom_ocv_label()
            self.hgp_vscale_edit.setText(str(p.get("vscale", "1.0")))
            self.hgp_iscale_edit.setText(str(p.get("iscale", "1.0")))
            if self.hgp_files and os.path.exists(self.hgp_files[0]):
                self._hgp_populate_sheets_from_first_file()
            sh_saved = str(p.get("sheet", ""))
            if sh_saved:
                ix_s = self.hgp_sheet_combo.findText(sh_saved)
                if ix_s >= 0:
                    self.hgp_sheet_combo.setCurrentIndex(ix_s)
                else:
                    self.hgp_sheet_combo.setCurrentText(sh_saved)
            for cmb, k in [
                (self.hgp_col_cycle, "col_cycle"),
                (self.hgp_col_step_type, "col_step_type"),
                (self.hgp_col_time_rel, "col_time_rel"),
                (self.hgp_col_time_abs, "col_time_abs"),
                (self.hgp_col_voltage, "col_voltage"),
                (self.hgp_col_current, "col_current"),
                (self.hgp_col_raw_cap, "col_raw_cap"),
                (self.hgp_col_raw_energy, "col_raw_energy"),
                (self.hgp_chg_step_combo, "chg_step"),
                (self.hgp_dch_step_combo, "dch_step"),
            ]:
                sv = p.get(k)
                if sv:
                    ix_c = cmb.findText(str(sv))
                    if ix_c >= 0:
                        cmb.setCurrentIndex(ix_c)
                    elif cmb.isEditable():
                        cmb.setCurrentText(str(sv))
            if "temp_cols" in p and isinstance(p["temp_cols"], list):
                tset = set(p["temp_cols"])
                for cname, cb in self.hgp_temp_checks.items():
                    cb.setChecked(cname in tset)
            self.hgp_group_regex_edit.setText(str(p.get("group_regex", "")))
            self.hgp_cycles_edit.setText(str(p.get("cycles", "2")))
            for cmb, key in [
                (self.hgp_step_mode_combo, "step_mode"),
                (self.hgp_soc_init_combo, "soc_init"),
                (self.hgp_cap_mode_combo, "cap_mode"),
                (self.hgp_dcr_src_combo, "dcr_src"),
                (self.hgp_export_mode_combo, "export_mode"),
            ]:
                ix = cmb.findData(p.get(key))
                if ix >= 0:
                    cmb.setCurrentIndex(ix)
            self.hgp_cap_manual_edit.setText(str(p.get("cap_manual", "")))
            self.hgp_rstruct_edit.setText(str(p.get("r_struct", "0.0")))
            self.hgp_dcr_pts_edit.setText(str(p.get("dcr_pts", "first, 10")))
            self.hgp_pulse_cyc_edit.setText(str(p.get("pulse_cyc", "3 / 4")))
            self.hgp_merge_chk.setChecked(bool(p.get("merge_same", False)))
            self._hgp_log(f"[HGP & DCR] 已恢复配置: {os.path.basename(path)}")
        except Exception as e:
            QMessageBox.critical(self, "导入失败", str(e))
