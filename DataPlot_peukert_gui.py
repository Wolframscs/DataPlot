# -*- coding: utf-8 -*-
"""
DataPlot_peukert_gui.py
Improved Generalized Peukert & Arrhenius Cross-Temperature Validation GUI Mixin.
Integrated into PlotterGUI under SIMULATION Mode 5.
"""

import os
import sys
import io
import re
import json
import math
import traceback
import numpy as np
import pandas as pd

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox,
    QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog,
    QMessageBox, QTextEdit, QMenu, QApplication, QInputDialog
)
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QKeySequence, QFont, QPixmap, QPainter
try:
    from PySide6.QtSvg import QSvgRenderer
except ImportError:
    QSvgRenderer = None
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

from DataPlot_fvm3d_post import _apply_plot_font_family
from DataPlot_peukert_engine import (
    CHEMISTRY_PRESETS,
    DEFAULT_LFP_EXAMPLE_ROWS,
    peukert_eq1,
    peukert_eq3,
    peukert_eq11_temp,
    fit_shepherd_ur_from_curve,
    run_peukert_pipeline,
    export_peukert_report_excel,
    export_peukert_plot_data_excel,
    export_peukert_combined_excel,
    export_peukert_input_template,
)


class PeukertCopyPasteTable(QTableWidget):
    """Enhanced QTableWidget supporting Ctrl+A, Ctrl+C (TSV), and Ctrl+V paste from Excel."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.SelectAll) or (event.key() == Qt.Key_A and event.modifiers() == Qt.ControlModifier):
            self.selectAll()
            event.accept()
            return
        if event.matches(QKeySequence.Copy) or (event.key() == Qt.Key_C and event.modifiers() == Qt.ControlModifier):
            self.copy_selection_to_clipboard()
            event.accept()
            return
        if event.matches(QKeySequence.Paste) or (event.key() == Qt.Key_V and event.modifiers() == Qt.ControlModifier):
            self.paste_from_clipboard()
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_context_menu(self, pos):
        menu = QMenu(self)
        copy_act = menu.addAction("复制选中区域 (Ctrl+C)")
        paste_act = menu.addAction("粘贴数据 (Ctrl+V)")
        menu.addSeparator()
        select_all_act = menu.addAction("全选所有单元格 (Ctrl+A)")
        copy_act.triggered.connect(self.copy_selection_to_clipboard)
        paste_act.triggered.connect(self.paste_from_clipboard)
        select_all_act.triggered.connect(self.selectAll)
        menu.exec(self.mapToGlobal(pos))

    def copy_selection_to_clipboard(self):
        ranges = self.selectedRanges()
        if not ranges:
            return
        top_row = min(r.topRow() for r in ranges)
        bottom_row = max(r.bottomRow() for r in ranges)
        left_col = min(r.leftColumn() for r in ranges)
        right_col = max(r.rightColumn() for r in ranges)
        lines = []
        for r in range(top_row, bottom_row + 1):
            row_vals = []
            for c in range(left_col, right_col + 1):
                item = self.item(r, c)
                row_vals.append(item.text() if item else "")
            lines.append("\t".join(row_vals))
        QApplication.clipboard().setText("\n".join(lines))

    def paste_from_clipboard(self):
        text = QApplication.clipboard().text()
        if not text:
            return
        lines = [line for line in text.strip("\r\n").split("\n") if line.strip()]
        if not lines:
            return

        # Skip header row if the first pasted line contains no parseable numeric values
        def _split_line(ln):
            if "\t" in ln:
                return ln.split("\t")
            if "," in ln:
                return ln.split(",")
            return ln.split()

        first_cells = [c.strip().strip('"').strip("'") for c in _split_line(lines[0]) if c.strip()]
        if first_cells:
            has_num = False
            for c_txt in first_cells:
                try:
                    float(c_txt)
                    has_num = True
                    break
                except ValueError:
                    pass
            if not has_num:
                lines = lines[1:]
                if not lines:
                    return

        start_row = max(0, self.currentRow())
        start_col = max(0, self.currentColumn())
        needed_rows = start_row + len(lines)
        while self.rowCount() < needed_rows:
            self.insertRow(self.rowCount())
        for r_offset, line in enumerate(lines):
            r = start_row + r_offset
            cells = _split_line(line)
            for c_offset, cell_val in enumerate(cells):
                c = start_col + c_offset
                if c < self.columnCount():
                    val_str = cell_val.strip().strip('"').strip("'")
                    item = self.item(r, c)
                    if item is None:
                        item = QTableWidgetItem(val_str)
                        self.setItem(r, c, item)
                    else:
                        item.setText(val_str)


class PeukertWorker(QThread):
    """Background worker thread for Pure-NumPy Peukert & Arrhenius LOTO identification."""
    progress_signal = Signal(str)
    finished_signal = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, df_input, config):
        super().__init__()
        self.df_input = df_input
        self.config = config
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _is_cancelled(self):
        return self._cancelled

    def run(self):
        try:
            res = run_peukert_pipeline(
                df_input=self.df_input,
                config=self.config,
                progress_cb=self.progress_signal.emit,
                cancel_check=self._is_cancelled,
            )
            if res is None or self._cancelled:
                self.progress_signal.emit("[Peukert] 参数辨识已中止。")
                return
            self.finished_signal.emit(res)
        except Exception as e:
            self.error_signal.emit(f"Peukert 参数辨识出错:\n{str(e)}\n\n{traceback.format_exc()}")


class PeukertMixin:
    """Mixin integrated into PlotterGUI for Mode 5: Peukert & Arrhenius LOTO Identification."""

    PEUKERT_TABLE_COLS = ["T_degC", "C_rate", "I_A", "Cap_Ah", "E_ocv_V", "u_k_V", "u_r_V"]
    PEUKERT_TABLE_HEADERS = ["T/℃", "C_rate", "I/A", "Cap/Ah", "E_ocv/V", "u_k/V", "u_r/V"]

    @staticmethod
    def _load_or_render_peukert_eq_pixmap(target_width: int = 500) -> QPixmap:
        """
        Load custom equation image if present (Peukert_Eq.svg / peukert_equations.png/.jpg
        in app dir or assets/), otherwise fall back to Matplotlib STIX mathtext rendering.
        """
        search_dirs = []
        if hasattr(sys, "_MEIPASS"):
            search_dirs.append(os.path.join(sys._MEIPASS, "SVG"))
            search_dirs.append(sys._MEIPASS)
        script_dir = os.path.dirname(os.path.abspath(__file__))
        search_dirs.append(os.path.join(script_dir, "SVG"))
        search_dirs.append(script_dir)
        search_dirs.append(os.path.join(script_dir, "assets"))

        # 1) Prioritize SVG vector equation file (Peukert Cap Model.svg)
        for d in search_dirs:
            for fname in ("Peukert Cap Model.svg", "Peukert_Eq.svg", "peukert_equations.svg"):
                fpath = os.path.join(d, fname)
                if os.path.isfile(fpath) and QSvgRenderer is not None:
                    with open(fpath, "r", encoding="utf-8") as sf:
                        svg_text = sf.read()

                    # QtSvg drops oversized pixel font-sizes (e.g. MathJax 818.1px) and misses CJK on generic 'serif'.
                    # Equivalently rescale font-size -> 40px and multiply scale(1,-1) by (val/40), keeping exact geometry.
                    def _fix_svg_text_tag(m):
                        tag = m.group(0)
                        fs_m = re.search(r'font-size="([0-9.]+)px"', tag)
                        if fs_m:
                            fs_val = float(fs_m.group(1))
                            if fs_val > 100.0:
                                sc = fs_val / 40.0
                                tag = tag.replace(f'font-size="{fs_m.group(1)}px"', 'font-size="40px"')
                                tag = tag.replace('scale(1,-1)', f'scale({sc:.4f},-{sc:.4f})')
                        tag = tag.replace('font-family="serif"', 'font-family="Microsoft YaHei"')
                        return tag

                    svg_text = re.sub(r"<text\b[^>]*>", _fix_svg_text_tag, svg_text)
                    renderer = QSvgRenderer(svg_text.encode("utf-8"))
                    if renderer.isValid():
                        sz = renderer.defaultSize()
                        vb = renderer.viewBoxF()
                        vb_w = vb.width() if vb.width() > 0 else (sz.width() if sz.width() > 0 else 30000.0)
                        vb_h = vb.height() if vb.height() > 0 else (sz.height() if sz.height() > 0 else 7500.0)
                        aspect = vb_h / vb_w
                        # 与热失控 SVG 模块统一物理字号比例 (0.016355 px/unit，保持原 Peukert 500px 字号)
                        logical_w = min(float(target_width), max(220.0, vb_w * 0.016355))
                        logical_h = max(40.0, logical_w * aspect)
                        dpr = 2.0
                        w_px = int(round(logical_w * dpr))
                        h_px = int(round(logical_h * dpr))
                        pix = QPixmap(w_px, h_px)
                        pix.fill(Qt.transparent)
                        painter = QPainter(pix)
                        painter.setRenderHint(QPainter.Antialiasing, True)
                        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                        renderer.render(painter)
                        painter.end()
                        pix.setDevicePixelRatio(dpr)
                        return pix

        # 2) Secondary: raster custom image (.png / .jpg)
        for d in search_dirs:
            for fname in ("Peukert_Eq.png", "peukert_equations.png", "peukert_equations.jpg", "peukert_equations.jpeg"):
                fpath = os.path.join(d, fname)
                if os.path.isfile(fpath):
                    pix = QPixmap(fpath)
                    if not pix.isNull():
                        if pix.width() > target_width:
                            pix = pix.scaledToWidth(target_width, Qt.SmoothTransformation)
                        return pix

        # Fallback: render with STIX serif math font (LaTeX/Times academic style, scaled to target_width)
        import matplotlib as mpl
        with mpl.rc_context({"mathtext.fontset": "stix"}):
            dpr = 2.0
            fig_w_in = max(3.6, target_width / 100.0)
            fig_h_in = fig_w_in * 0.23
            fig = Figure(figsize=(fig_w_in, fig_h_in), dpi=int(round(100 * dpr)), facecolor="#ffffff")
            FigureCanvasAgg(fig)
            ax = fig.add_axes([0, 0, 1, 1])
            ax.set_facecolor("#ffffff")
            ax.axis("off")

            cn_font = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]

            ax.text(0.02, 0.73, "经典 Peukert：", fontsize=9.0, fontweight="bold",
                    color="#1e3a8a", va="center", ha="left", fontfamily=cn_font)
            ax.text(0.24, 0.73, r"$C(i) = \frac{A}{i^n}$", fontsize=12.0,
                    color="#0f172a", va="center", ha="left", usetex=False)

            ax.text(0.46, 0.73, "广义 Peukert：", fontsize=9.0, fontweight="bold",
                    color="#1e3a8a", va="center", ha="left", fontfamily=cn_font)
            ax.text(0.68, 0.73, r"$C(i) = \frac{C_m}{1 + (i/i_0)^n}$", fontsize=12.0,
                    color="#0f172a", va="center", ha="left", usetex=False)

            ax.text(0.02, 0.25, "改进广义 Peukert 方程：", fontsize=9.0, fontweight="bold",
                    color="#1e3a8a", va="center", ha="left", fontfamily=cn_font)
            ax.text(0.37, 0.25, r"$C(i) = \frac{C_m(1 - i/i_1)}{(1 - i/i_1) + (i/i_0)^n}$", fontsize=12.5,
                    color="#0f172a", va="center", ha="left", usetex=False)

            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=int(round(100 * dpr)), facecolor="#ffffff")
            buf.seek(0)
            pix = QPixmap()
            pix.loadFromData(buf.getvalue(), "PNG")
            if not pix.isNull():
                pix.setDevicePixelRatio(dpr)
            return pix

    def _build_peukert_panel(self) -> QWidget:
        self.peukert_worker = None
        self.peukert_last_result = None
        self.peukert_last_pred_data = None

        container = QWidget()
        main_lay = QVBoxLayout(container)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(6)

        # ------------------------------------------------------------------
        # 0. Model Equations Card (LaTeX mathtext rendered, collapsible)
        # ------------------------------------------------------------------
        eq_box = QGroupBox("Peukert 容量模型")
        eq_box.setCheckable(True)
        eq_box.setChecked(True)
        eq_content = QWidget()
        eq_content_lay = QVBoxLayout(eq_content)
        eq_content_lay.setContentsMargins(2, 2, 2, 2)
        eq_content_lay.setSpacing(0)

        svg_widget = None
        try:
            from DataPlot_simulation import ResponsiveSvgWidget, load_fixed_svg_bytes
            svg_bytes = load_fixed_svg_bytes(("Peukert Cap Model.svg", "Peukert_Eq.svg", "peukert_equations.svg"), __file__)
            if svg_bytes:
                cand = ResponsiveSvgWidget(svg_bytes)
                if cand.is_valid():
                    svg_widget = cand
        except Exception:
            svg_widget = None

        if svg_widget is not None:
            self.pk_eq_lbl = svg_widget
            eq_content_lay.addWidget(svg_widget)
        else:
            self.pk_eq_lbl = QLabel()
            self.pk_eq_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.pk_eq_lbl.setStyleSheet("background-color: #ffffff; border-radius: 4px; padding: 4px 6px 4px 10px;")
            try:
                pix = self._load_or_render_peukert_eq_pixmap(target_width=500)
                if not pix.isNull():
                    self.pk_eq_lbl.setPixmap(pix)
                else:
                    raise RuntimeError("Empty pixmap")
            except Exception:
                self.pk_eq_lbl.setText(
                    "经典 Peukert: C(i) = A / i^n   |   广义 Peukert: C(i) = C_m / [1 + (i/i0)^n]\n"
                    "改进广义 Peukert 方程: C(i) = C_m(1 - i/i1) / [(1 - i/i1) + (i/i0)^n]"
                )
            eq_content_lay.addWidget(self.pk_eq_lbl)

        eq_box_lay = QVBoxLayout(eq_box)
        eq_box_lay.setContentsMargins(4, 4, 4, 4)
        eq_box_lay.addWidget(eq_content)
        eq_box.toggled.connect(eq_content.setVisible)
        main_lay.addWidget(eq_box)

        # ------------------------------------------------------------------
        # 2. Compact Summary Data Input Table (collapsible)
        # ------------------------------------------------------------------
        data_box = QGroupBox("测试参数输入表")
        data_box.setCheckable(True)
        data_box.setChecked(True)
        data_content = QWidget()
        data_lay = QVBoxLayout(data_content)
        data_lay.setContentsMargins(2, 4, 2, 2)
        data_lay.setSpacing(5)

        tbl_bar1 = QHBoxLayout()
        tbl_bar1.setSpacing(4)
        self.pk_import_btn = QPushButton("导入")
        self.pk_import_btn.setStyleSheet("background-color: #2563eb; color: white;")
        self.pk_import_btn.clicked.connect(self._import_peukert_table_file)
        tbl_bar1.addWidget(self.pk_import_btn)

        self.pk_template_btn = QPushButton("模板")
        self.pk_template_btn.clicked.connect(self._save_peukert_template)
        tbl_bar1.addWidget(self.pk_template_btn)

        self.pk_example_btn = QPushButton("示例")
        self.pk_example_btn.setStyleSheet("background-color: #0f766e; color: white;")
        self.pk_example_btn.clicked.connect(self._load_peukert_example_data)
        tbl_bar1.addWidget(self.pk_example_btn)
        data_lay.addLayout(tbl_bar1)

        tbl_bar2 = QHBoxLayout()
        tbl_bar2.setSpacing(4)
        self.pk_add_row_btn = QPushButton("添加行")
        self.pk_add_row_btn.clicked.connect(self._add_peukert_row)
        tbl_bar2.addWidget(self.pk_add_row_btn)

        self.pk_del_row_btn = QPushButton("删除行")
        self.pk_del_row_btn.clicked.connect(self._del_peukert_row)
        tbl_bar2.addWidget(self.pk_del_row_btn)

        self.pk_clear_btn = QPushButton("清空行")
        self.pk_clear_btn.clicked.connect(self._clear_peukert_table)
        tbl_bar2.addWidget(self.pk_clear_btn)

        self.pk_fit_ur_btn = QPushButton("弛豫电压拟合")
        self.pk_fit_ur_btn.setToolTip("可选：导入单条低倍率 (Cap, V) 曲线，自动拟合 u_r 并填入面板")
        self.pk_fit_ur_btn.clicked.connect(self._fit_ur_from_curve_dialog)
        tbl_bar2.addWidget(self.pk_fit_ur_btn)
        data_lay.addLayout(tbl_bar2)

        self.pk_table = PeukertCopyPasteTable(0, len(self.PEUKERT_TABLE_COLS))
        self.pk_table.setHorizontalHeaderLabels(self.PEUKERT_TABLE_HEADERS)
        self.pk_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pk_table.verticalHeader().setDefaultSectionSize(23)
        self.pk_table.setMinimumHeight(185)
        self.pk_table.setMaximumHeight(260)
        data_lay.addWidget(self.pk_table)

        tip_lbl = QLabel("必填列: T/℃、Cap/Ah 以及 C_rate 或 I/A 之一；开路电压E_ocv/截止电压u_k/弛豫电压u_r 空值时采用模型配置选项卡默认值。")
        tip_lbl.setStyleSheet("color: #475569; font-size: 12px;")
        tip_lbl.setWordWrap(True)
        data_lay.addWidget(tip_lbl)

        data_box_lay = QVBoxLayout(data_box)
        data_box_lay.setContentsMargins(4, 4, 4, 4)
        data_box_lay.addWidget(data_content)
        data_box.toggled.connect(data_content.setVisible)
        main_lay.addWidget(data_box)

        # ------------------------------------------------------------------
        # 3. Model & Identification Settings (Plain Chinese labels, no formula symbols)
        # ------------------------------------------------------------------
        cfg_box = QGroupBox("模型配置")
        cfg_box.setCheckable(True)
        cfg_box.setChecked(True)
        cfg_content = QWidget()
        cfg_grid = QGridLayout(cfg_content)
        cfg_grid.setContentsMargins(4, 4, 4, 4)
        cfg_grid.setHorizontalSpacing(6)
        cfg_grid.setVerticalSpacing(4)

        cfg_grid.addWidget(QLabel("电芯/样品:"), 0, 0)
        self.pk_sample_edit = QLineEdit("LFP")
        self.pk_sample_edit.setToolTip("图表标题前缀/导出报告/绘图数据默认文件名")
        cfg_grid.addWidget(self.pk_sample_edit, 0, 1)

        cfg_grid.addWidget(QLabel("标称容量/Ah:"), 0, 2)
        self.pk_cnom_edit = QLineEdit("")
        self.pk_cnom_edit.setPlaceholderText("空值自动推断")
        cfg_grid.addWidget(self.pk_cnom_edit, 0, 3)

        cfg_grid.addWidget(QLabel("电池体系:"), 1, 0)
        self.pk_chem_combo = QComboBox()
        self.pk_chem_combo.addItems(list(CHEMISTRY_PRESETS.keys()))
        self.pk_chem_combo.currentTextChanged.connect(self._on_peukert_chem_changed)
        cfg_grid.addWidget(self.pk_chem_combo, 1, 1)

        cfg_grid.addWidget(QLabel("临界温度/K:"), 1, 2)
        self.pk_tl_edit = QLineEdit("235.5")
        self.pk_tl_edit.textEdited.connect(self._on_peukert_preset_field_edited)
        cfg_grid.addWidget(self.pk_tl_edit, 1, 3)

        cfg_grid.addWidget(QLabel("参考温度/°C:"), 2, 0)
        self.pk_tref_edit = QLineEdit("25.0")
        cfg_grid.addWidget(self.pk_tref_edit, 2, 1)

        cfg_grid.addWidget(QLabel("容量基准倍率/C:"), 2, 2)
        self.pk_lowrate_edit = QLineEdit("")
        self.pk_lowrate_edit.setPlaceholderText("空值默认取最低倍率，建议取0.05C以下倍率")
        cfg_grid.addWidget(self.pk_lowrate_edit, 2, 3)

        # Three separate default voltage inputs: 开路电压 / 截止电压 / 弛豫电压
        volt_lay = QHBoxLayout()
        volt_lay.setSpacing(6)
        volt_lay.addWidget(QLabel("开路电压/V:"))
        self.pk_def_e_edit = QLineEdit("3.40")
        self.pk_def_e_edit.textEdited.connect(self._on_peukert_preset_field_edited)
        volt_lay.addWidget(self.pk_def_e_edit)
        volt_lay.addWidget(QLabel("截止电压/V:"))
        self.pk_def_uk_edit = QLineEdit("2.00")
        self.pk_def_uk_edit.textEdited.connect(self._on_peukert_preset_field_edited)
        volt_lay.addWidget(self.pk_def_uk_edit)
        volt_lay.addWidget(QLabel("弛豫电压/V:"))
        self.pk_def_ur_edit = QLineEdit("0.22")
        self.pk_def_ur_edit.textEdited.connect(self._on_peukert_preset_field_edited)
        volt_lay.addWidget(self.pk_def_ur_edit)
        cfg_grid.addLayout(volt_lay, 3, 0, 1, 4)

        # Compact 2-row QGridLayout: strict vertical alignment for checkboxes, labels, and equal-width inputs
        opt_grid = QGridLayout()
        opt_grid.setContentsMargins(0, 2, 0, 0)
        opt_grid.setHorizontalSpacing(4)
        opt_grid.setVerticalSpacing(4)

        self.pk_chk_single = QCheckBox("多倍率模型")
        self.pk_chk_single.setChecked(True)
        opt_grid.addWidget(self.pk_chk_single, 0, 0)

        self.pk_chk_level2 = QCheckBox("内阻/极化常数")
        self.pk_chk_level2.setChecked(True)
        opt_grid.addWidget(self.pk_chk_level2, 0, 1)

        lbl_i0 = QLabel("特征倍率范围:")
        lbl_i0.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        opt_grid.addWidget(lbl_i0, 0, 2)

        self.pk_i0_lo_edit = QLineEdit("0.05")
        self.pk_i0_lo_edit.setMinimumWidth(64)
        opt_grid.addWidget(self.pk_i0_lo_edit, 0, 3)

        sep_tilde = QLabel("~")
        sep_tilde.setAlignment(Qt.AlignCenter)
        sep_tilde.setFixedWidth(12)
        opt_grid.addWidget(sep_tilde, 0, 4)

        self.pk_i0_hi_edit = QLineEdit("100.0")
        self.pk_i0_hi_edit.setMinimumWidth(64)
        opt_grid.addWidget(self.pk_i0_hi_edit, 0, 5)

        self.pk_chk_eq11 = QCheckBox("温度相关性")
        self.pk_chk_eq11.setChecked(True)
        opt_grid.addWidget(self.pk_chk_eq11, 1, 0)

        self.pk_chk_arrh = QCheckBox("全温域交叉验证")
        self.pk_chk_arrh.setChecked(True)
        opt_grid.addWidget(self.pk_chk_arrh, 1, 1)

        lbl_i1n = QLabel("极限倍率/指数上限:")
        lbl_i1n.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        opt_grid.addWidget(lbl_i1n, 1, 2)

        self.pk_i1_hi_edit = QLineEdit("200.0")
        self.pk_i1_hi_edit.setMinimumWidth(64)
        opt_grid.addWidget(self.pk_i1_hi_edit, 1, 3)

        sep_slash = QLabel("/")
        sep_slash.setAlignment(Qt.AlignCenter)
        sep_slash.setFixedWidth(12)
        opt_grid.addWidget(sep_slash, 1, 4)

        self.pk_n_max_edit = QLineEdit("20.0")
        self.pk_n_max_edit.setMinimumWidth(64)
        opt_grid.addWidget(self.pk_n_max_edit, 1, 5)

        opt_grid.setColumnStretch(0, 0)
        opt_grid.setColumnStretch(1, 0)
        opt_grid.setColumnStretch(2, 0)
        opt_grid.setColumnStretch(3, 1)
        opt_grid.setColumnStretch(4, 0)
        opt_grid.setColumnStretch(5, 1)
        cfg_grid.addLayout(opt_grid, 4, 0, 1, 4)

        cfg_box_lay = QVBoxLayout(cfg_box)
        cfg_box_lay.setContentsMargins(4, 4, 4, 4)
        cfg_box_lay.addWidget(cfg_content)
        cfg_box.toggled.connect(cfg_content.setVisible)
        main_lay.addWidget(cfg_box)

        # ------------------------------------------------------------------
        # 4. Visualization Switcher & Multi-Condition Capacity Predictor (collapsible)
        # ------------------------------------------------------------------
        view_box = QGroupBox("计算后处理")
        view_box.setCheckable(True)
        view_box.setChecked(True)
        view_content = QWidget()
        view_grid = QGridLayout(view_content)
        view_grid.setContentsMargins(2, 4, 2, 2)
        view_grid.setHorizontalSpacing(6)
        view_grid.setVerticalSpacing(4)

        # Core Action Buttons (2 rows x 3 columns) placed inside 计算后处理
        btn_grid = QGridLayout()
        btn_grid.setSpacing(5)

        self.pk_run_btn = QPushButton("开始计算")
        self.pk_run_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold; padding: 6px;")
        self.pk_run_btn.clicked.connect(self.start_peukert_ident)
        btn_grid.addWidget(self.pk_run_btn, 0, 0)

        self.pk_stop_btn = QPushButton("终止计算")
        self.pk_stop_btn.setEnabled(False)
        self.pk_stop_btn.setStyleSheet("background-color: #dc2626; color: white; font-weight: bold; padding: 6px;")
        self.pk_stop_btn.clicked.connect(self.stop_peukert_ident)
        btn_grid.addWidget(self.pk_stop_btn, 0, 1)

        self.pk_export_all_btn = QPushButton("保存数据")
        self.pk_export_all_btn.setEnabled(False)
        self.pk_export_all_btn.setStyleSheet("background-color: #059669; color: white; font-weight: bold; padding: 6px;")
        self.pk_export_all_btn.setToolTip("一次性导出完整辨识报告、模型参数与所有绘图曲线数据 (.xlsx)")
        self.pk_export_all_btn.clicked.connect(self.export_peukert_combined)
        btn_grid.addWidget(self.pk_export_all_btn, 0, 2)

        self.pk_save_cfg_btn = QPushButton("保存配置")
        self.pk_save_cfg_btn.setStyleSheet("background-color: #7c3aed; color: white; font-weight: bold; padding: 5px;")
        self.pk_save_cfg_btn.setToolTip("将当前界面所有参数配置及测试参数输入表保存为 JSON 文件")
        self.pk_save_cfg_btn.clicked.connect(self.save_peukert_config_json)
        btn_grid.addWidget(self.pk_save_cfg_btn, 1, 0)

        self.pk_load_cfg_btn = QPushButton("导入配置")
        self.pk_load_cfg_btn.setStyleSheet("background-color: #0284c7; color: white; font-weight: bold; padding: 5px;")
        self.pk_load_cfg_btn.setToolTip("一键导入已保存的 JSON 配置文件，恢复全部参数与输入数据表")
        self.pk_load_cfg_btn.clicked.connect(self.load_peukert_config_json)
        btn_grid.addWidget(self.pk_load_cfg_btn, 1, 1)

        self.pk_import_plot_btn = QPushButton("导入绘图")
        self.pk_import_plot_btn.setEnabled(False)
        self.pk_import_plot_btn.setStyleSheet("background-color: #d97706; color: white; font-weight: bold; padding: 5px;")
        self.pk_import_plot_btn.setToolTip("将当前视图对应的曲线数据导入 GENERAL 绘图面板，自动配置 X/Y 轴、标题与范围")
        self.pk_import_plot_btn.clicked.connect(self.import_peukert_to_general)
        btn_grid.addWidget(self.pk_import_plot_btn, 1, 2)
        view_grid.addLayout(btn_grid, 0, 0, 1, 4)

        view_grid.addWidget(QLabel("绘图选择:"), 1, 0)
        self.pk_view_combo = QComboBox()
        self.pk_view_combo.addItems([
            "多倍率/单温度矩阵",
            "多倍率/单温度曲线",
            "全温域交叉验证矩阵",
            "全温域交叉验证曲线",
            "误差与容量衰减分析",
        ])
        self.pk_view_combo.currentIndexChanged.connect(self._render_peukert_current_view)
        view_grid.addWidget(self.pk_view_combo, 1, 1, 1, 3)

        view_grid.addWidget(QLabel("横轴变量:"), 2, 0)
        self.pk_xaxis_combo = QComboBox()
        self.pk_xaxis_combo.addItems(["放电倍率/C-rate", "放电电流/A"])
        self.pk_xaxis_combo.currentIndexChanged.connect(self._render_peukert_current_view)
        view_grid.addWidget(self.pk_xaxis_combo, 2, 1)

        view_grid.addWidget(QLabel("温度选择:"), 2, 2)
        self.pk_single_temp_combo = QComboBox()
        self.pk_single_temp_combo.currentIndexChanged.connect(self._render_peukert_current_view)
        view_grid.addWidget(self.pk_single_temp_combo, 2, 3)

        # Unified font family & font size controls
        pk_font_row = QHBoxLayout()
        pk_font_row.setContentsMargins(0, 2, 0, 0)
        pk_font_row.setSpacing(5)
        pk_font_row.addWidget(QLabel("统一字体:"))
        self.pk_font_family_combo = QComboBox()
        self.pk_font_family_combo.addItems([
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
        self.pk_font_family_combo.setCurrentText("Microsoft YaHei")
        self.pk_font_family_combo.currentIndexChanged.connect(self._render_peukert_current_view)
        pk_font_row.addWidget(self.pk_font_family_combo, 1)

        pk_font_row.addWidget(QLabel("统一字号:"))
        self.pk_fs_uniform_edit = QLineEdit("")
        self.pk_fs_uniform_edit.setPlaceholderText("留空按各项")
        self.pk_fs_uniform_edit.setFixedWidth(74)
        self.pk_fs_uniform_edit.setToolTip("填写数值后点击更新将统一覆盖全部文字字号；留空则按下方各项字号分别绘制")
        self.pk_fs_uniform_edit.returnPressed.connect(self._render_peukert_current_view)
        pk_font_row.addWidget(self.pk_fs_uniform_edit)
        view_grid.addLayout(pk_font_row, 3, 0, 1, 4)

        pk_fs_grid = QGridLayout()
        pk_fs_grid.setContentsMargins(0, 2, 0, 2)
        pk_fs_grid.setHorizontalSpacing(4)
        pk_fs_grid.setVerticalSpacing(4)

        pk_fs_grid.addWidget(QLabel("标题字号:"), 0, 0)
        self.pk_fs_title_edit = QLineEdit("11.0")
        self.pk_fs_title_edit.returnPressed.connect(self._render_peukert_current_view)
        pk_fs_grid.addWidget(self.pk_fs_title_edit, 0, 1)

        pk_fs_grid.addWidget(QLabel("标签字号:"), 0, 2)
        self.pk_fs_axis_edit = QLineEdit("10.5")
        self.pk_fs_axis_edit.returnPressed.connect(self._render_peukert_current_view)
        pk_fs_grid.addWidget(self.pk_fs_axis_edit, 0, 3)

        pk_fs_grid.addWidget(QLabel("刻度字号:"), 0, 4)
        self.pk_fs_tick_edit = QLineEdit("9.5")
        self.pk_fs_tick_edit.returnPressed.connect(self._render_peukert_current_view)
        pk_fs_grid.addWidget(self.pk_fs_tick_edit, 0, 5)

        pk_fs_grid.addWidget(QLabel("图例字号:"), 1, 0)
        self.pk_fs_legend_edit = QLineEdit("9.0")
        self.pk_fs_legend_edit.returnPressed.connect(self._render_peukert_current_view)
        pk_fs_grid.addWidget(self.pk_fs_legend_edit, 1, 1)

        self.pk_update_font_btn = QPushButton("更新")
        self.pk_update_font_btn.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold;")
        self.pk_update_font_btn.clicked.connect(self._render_peukert_current_view)
        pk_fs_grid.addWidget(self.pk_update_font_btn, 1, 2, 1, 4)
        view_grid.addLayout(pk_fs_grid, 4, 0, 1, 4)

        # Multi-temperature x Multi-rate batch predictor (delimited by 、)
        view_grid.addWidget(QLabel("工况预测 T/℃:"), 5, 0)
        self.pk_pred_t_edit = QLineEdit("5、15、25")
        self.pk_pred_t_edit.setPlaceholderText("多个温度以、分割，如 5、15、25")
        view_grid.addWidget(self.pk_pred_t_edit, 5, 1)

        view_grid.addWidget(QLabel("倍率/C或电流/A:"), 5, 2)
        pred_i_lay = QHBoxLayout()
        pred_i_lay.setSpacing(3)
        self.pk_pred_val_edit = QLineEdit("1、5、10")
        self.pk_pred_val_edit.setPlaceholderText("多个数值以、分割，如 1、5、10")
        self.pk_pred_unit_combo = QComboBox()
        self.pk_pred_unit_combo.addItems(["C", "A"])
        self.pk_pred_unit_combo.setFixedWidth(48)
        pred_i_lay.addWidget(self.pk_pred_val_edit)
        pred_i_lay.addWidget(self.pk_pred_unit_combo)
        view_grid.addLayout(pred_i_lay, 5, 3)

        self.pk_pred_btn = QPushButton("可用容量预测/Ah")
        self.pk_pred_btn.setEnabled(False)
        self.pk_pred_btn.clicked.connect(self._predict_peukert_point)
        view_grid.addWidget(self.pk_pred_btn, 6, 0, 1, 2)

        self.pk_pred_save_btn = QPushButton("保存容量预测/Ah")
        self.pk_pred_save_btn.setEnabled(False)
        self.pk_pred_save_btn.setStyleSheet("background-color: #0f766e; color: white; font-weight: bold;")
        self.pk_pred_save_btn.clicked.connect(self.save_peukert_pred_excel)
        view_grid.addWidget(self.pk_pred_save_btn, 6, 2, 1, 2)

        self.pk_pred_table = PeukertCopyPasteTable(0, 0)
        self.pk_pred_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.pk_pred_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pk_pred_table.verticalHeader().setDefaultSectionSize(24)
        self.pk_pred_table.setFixedHeight(85)
        view_grid.addWidget(self.pk_pred_table, 7, 0, 1, 4)

        view_box_lay = QVBoxLayout(view_box)
        view_box_lay.setContentsMargins(4, 4, 4, 4)
        view_box_lay.addWidget(view_content)
        view_box.toggled.connect(view_content.setVisible)
        main_lay.addWidget(view_box)

        # ------------------------------------------------------------------
        # 5. Summary Output Area (collapsible)
        # ------------------------------------------------------------------
        sum_box = QGroupBox("辨识参数与验证精度摘要")
        sum_box.setCheckable(True)
        sum_box.setChecked(True)
        sum_content = QWidget()
        sum_lay = QVBoxLayout(sum_content)
        sum_lay.setContentsMargins(2, 4, 2, 2)
        self.pk_summary_text = QTextEdit()
        self.pk_summary_text.setReadOnly(True)
        self.pk_summary_text.setMinimumHeight(140)
        self.pk_summary_text.setMaximumHeight(230)
        self.pk_summary_text.setFont(QFont("Consolas", 9))
        self.pk_summary_text.setPlaceholderText("关键参数与误差显示。")
        sum_lay.addWidget(self.pk_summary_text)

        sum_box_lay = QVBoxLayout(sum_box)
        sum_box_lay.setContentsMargins(4, 4, 4, 4)
        sum_box_lay.addWidget(sum_content)
        sum_box.toggled.connect(sum_content.setVisible)
        main_lay.addWidget(sum_box)

        # Leave summary input table empty on startup; click "示例" to populate built-in LFP example
        return container

    # ------------------------------------------------------------------
    # Table & Preset Helpers
    # ------------------------------------------------------------------
    def _on_peukert_chem_changed(self, text):
        if text == "自定义":
            return
        preset = CHEMISTRY_PRESETS.get(text)
        if not preset:
            return
        self.pk_tl_edit.setText(str(preset["T_L_K"]))
        self.pk_def_e_edit.setText(str(preset["E_ocv_V"]))
        self.pk_def_uk_edit.setText(str(preset["u_k_V"]))
        self.pk_def_ur_edit.setText(str(preset["u_r_V"]))

    def _on_peukert_preset_field_edited(self, _text=None):
        """Auto-switch battery chemistry preset to '自定义' when user manually edits T_L or voltages."""
        cur = self.pk_chem_combo.currentText()
        if cur == "自定义":
            return
        preset = CHEMISTRY_PRESETS.get(cur)
        if not preset:
            return
        try:
            same = (
                abs(float(self.pk_tl_edit.text().strip()) - float(preset["T_L_K"])) < 1e-6
                and abs(float(self.pk_def_e_edit.text().strip()) - float(preset["E_ocv_V"])) < 1e-6
                and abs(float(self.pk_def_uk_edit.text().strip()) - float(preset["u_k_V"])) < 1e-6
                and abs(float(self.pk_def_ur_edit.text().strip()) - float(preset["u_r_V"])) < 1e-6
            )
        except ValueError:
            same = False
        if not same:
            self.pk_chem_combo.blockSignals(True)
            self.pk_chem_combo.setCurrentText("自定义")
            self.pk_chem_combo.blockSignals(False)

    def _populate_peukert_table_from_rows(self, rows):
        self.pk_table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            for c_idx in range(len(self.PEUKERT_TABLE_COLS)):
                val = row[c_idx] if c_idx < len(row) else ""
                if val is None or (isinstance(val, float) and np.isnan(val)):
                    txt = ""
                elif isinstance(val, float):
                    txt = f"{val:g}"
                else:
                    txt = str(val)
                self.pk_table.setItem(r_idx, c_idx, QTableWidgetItem(txt))

    def _load_peukert_example_data(self, silent=False):
        self._populate_peukert_table_from_rows(DEFAULT_LFP_EXAMPLE_ROWS)
        self.pk_sample_edit.setText("LFP_k1")
        if not silent and hasattr(self, "update_status"):
            self.update_status(f"已加载 LFP 示例汇总数据（共 {len(DEFAULT_LFP_EXAMPLE_ROWS)} 行，3 个温度）。")

    def _add_peukert_row(self):
        row = self.pk_table.rowCount()
        self.pk_table.insertRow(row)
        defaults = ["25", "1", "", "", "", "", ""]
        for c, val in enumerate(defaults):
            self.pk_table.setItem(row, c, QTableWidgetItem(val))

    def _del_peukert_row(self):
        selected_rows = sorted({idx.row() for idx in self.pk_table.selectedIndexes()}, reverse=True)
        if not selected_rows:
            if self.pk_table.rowCount() > 0:
                self.pk_table.removeRow(self.pk_table.rowCount() - 1)
            return
        for r in selected_rows:
            self.pk_table.removeRow(r)

    def _clear_peukert_table(self):
        self.pk_table.setRowCount(0)

    def _import_peukert_table_file(self):
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        fpath, _ = QFileDialog.getOpenFileName(
            self, "导入 Peukert 汇总输入数据", start_dir,
            "数据文件 (*.xlsx *.xls *.csv);;Excel 文件 (*.xlsx *.xls);;CSV 文件 (*.csv)"
        )
        if not fpath:
            return
        self._last_browse_dir = os.path.dirname(fpath)
        try:
            ext = os.path.splitext(fpath)[1].lower()
            if ext == ".csv":
                df = pd.read_csv(fpath)
            else:
                xl = pd.ExcelFile(fpath)
                sheet = "Peukert_Input" if "Peukert_Input" in xl.sheet_names else xl.sheet_names[0]
                df = pd.read_excel(fpath, sheet_name=sheet)

            # Map columns flexibly
            from DataPlot_peukert_engine import COLUMN_ALIASES
            lower_cols = {str(c).strip().lower(): c for c in df.columns}
            mapped_cols = []
            for canonical in self.PEUKERT_TABLE_COLS:
                found = None
                for alias in COLUMN_ALIASES.get(canonical, []):
                    if alias in lower_cols:
                        found = lower_cols[alias]
                        break
                mapped_cols.append(found)

            rows = []
            for _, r in df.iterrows():
                row_vals = []
                for col_name in mapped_cols:
                    row_vals.append(r[col_name] if col_name is not None else "")
                rows.append(row_vals)

            self._populate_peukert_table_from_rows(rows)
            stem = os.path.splitext(os.path.basename(fpath))[0]
            self.pk_sample_edit.setText(stem)
            if hasattr(self, "update_status"):
                self.update_status(f"已导入 Peukert 输入表: {os.path.basename(fpath)}（{len(rows)} 行）")
        except Exception as e:
            QMessageBox.critical(self, "导入失败", f"读取文件失败:\n{str(e)}")

    def _save_peukert_template(self):
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        default_path = os.path.join(start_dir, "Peukert_Input_Template.xlsx")
        fpath, _ = QFileDialog.getSaveFileName(
            self, "保存 Peukert 标准输入模板", default_path, "Excel 文件 (*.xlsx)"
        )
        if not fpath:
            return
        try:
            export_peukert_input_template(fpath, include_example=True)
            QMessageBox.information(self, "模板已保存", f"标准输入模板（含 LFP 示例与填写说明）已保存至:\n{fpath}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"导出模板失败:\n{str(e)}")

    def _fit_ur_from_curve_dialog(self):
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        fpath, _ = QFileDialog.getOpenFileName(
            self, "选择单条低倍率放电曲线 (含容量列与电压列)", start_dir,
            "数据文件 (*.xlsx *.xls *.csv)"
        )
        if not fpath:
            return
        try:
            ext = os.path.splitext(fpath)[1].lower()
            df = pd.read_csv(fpath) if ext == ".csv" else pd.read_excel(fpath)
            cols = [str(c) for c in df.columns]
            cap_col, ok1 = QInputDialog.getItem(self, "选择容量列", "请选择累计放电容量列 (Ah):", cols, 0, False)
            if not ok1:
                return
            volt_col, ok2 = QInputDialog.getItem(self, "选择电压列", "请选择端电压列 (V):", cols, min(1, len(cols) - 1), False)
            if not ok2:
                return
            e_def = float(self.pk_def_e_edit.text().strip() or "3.40")
            e_val, ok3 = QInputDialog.getDouble(self, "输入满电开路电压 E_ocv", "E_ocv (V):", e_def, 1.0, 6.0, 4)
            if not ok3:
                return
            res_ur = fit_shepherd_ur_from_curve(df[cap_col].values, df[volt_col].values, E_meas=e_val)
            self.pk_def_ur_edit.setText(f"{res_ur['u_r_V']:.4f}")
            QMessageBox.information(
                self, "Eq.(7) 弛豫压降拟合完成",
                f"拟合结果:\n"
                f"  u_r = {res_ur['u_r_V']:.4f} V\n"
                f"  B   = {res_ur['B_relax']:.2f}\n"
                f"  V_RMSE = {res_ur['V_RMSE_mV']:.2f} mV\n\n"
                f"已自动更新面板默认 u_r 输入框。"
            )
        except Exception as e:
            QMessageBox.critical(self, "拟合失败", f"Eq.(7) u_r 拟合出错:\n{str(e)}")

    def _read_peukert_table_df(self):
        rows = []
        for r in range(self.pk_table.rowCount()):
            row_dict = {}
            has_any = False
            for c, col_name in enumerate(self.PEUKERT_TABLE_COLS):
                item = self.pk_table.item(r, c)
                txt = item.text().strip() if item else ""
                if txt != "":
                    has_any = True
                row_dict[col_name] = txt if txt != "" else np.nan
            if has_any:
                rows.append(row_dict)
        return pd.DataFrame(rows, columns=self.PEUKERT_TABLE_COLS)

    def _collect_peukert_config(self):
        def _f(edit, default):
            txt = edit.text().strip()
            return float(txt) if txt else default

        cnom_txt = self.pk_cnom_edit.text().strip()
        low_txt = self.pk_lowrate_edit.text().strip()
        return {
            "sample_name": self.pk_sample_edit.text().strip() or "Cell",
            "c_nom_ah": float(cnom_txt) if cnom_txt else None,
            "T_ref_degC": _f(self.pk_tref_edit, 25.0),
            "T_L_K": _f(self.pk_tl_edit, 235.5),
            "low_rate_ref": float(low_txt) if low_txt else None,
            "default_E_ocv_V": _f(self.pk_def_e_edit, 3.40),
            "default_u_k_V": _f(self.pk_def_uk_edit, 2.00),
            "default_u_r_V": _f(self.pk_def_ur_edit, 0.22),
            "run_single_temp": self.pk_chk_single.isChecked(),
            "run_level2": self.pk_chk_level2.isChecked(),
            "run_eq11": self.pk_chk_eq11.isChecked(),
            "run_arrhenius": self.pk_chk_arrh.isChecked(),
            "i0_crate_lower": _f(self.pk_i0_lo_edit, 0.05),
            "i0_crate_upper": _f(self.pk_i0_hi_edit, 100.0),
            "i1_crate_upper": _f(self.pk_i1_hi_edit, 200.0),
            "n_min": 0.2,
            "n_max": _f(self.pk_n_max_edit, 20.0),
            "ea_min": 0.0,
            "ea_max": 150.0,
        }

    # ------------------------------------------------------------------
    # Run / Stop / Callbacks
    # ------------------------------------------------------------------
    def start_peukert_ident(self):
        if self.peukert_worker is not None and self.peukert_worker.isRunning():
            return
        try:
            df_in = self._read_peukert_table_df()
            if df_in.empty:
                QMessageBox.warning(self, "提示", "输入表为空，请先导入数据、粘贴数据或点击“加载 LFP 示例”。")
                return
            cfg = self._collect_peukert_config()
        except Exception as e:
            QMessageBox.warning(self, "参数错误", f"请检查输入的数值格式:\n{str(e)}")
            return

        self.pk_run_btn.setEnabled(False)
        self.pk_stop_btn.setEnabled(True)
        self.pk_export_all_btn.setEnabled(False)
        self.pk_import_plot_btn.setEnabled(False)
        self.pk_pred_btn.setEnabled(False)
        self.pk_pred_save_btn.setEnabled(False)
        self.peukert_last_pred_data = None
        self.pk_pred_table.setRowCount(0)
        self.pk_pred_table.setColumnCount(0)
        self._adjust_peukert_pred_table_height()
        self.pk_summary_text.clear()
        self.pk_summary_text.append("正在使用纯 NumPy 求解器执行参数辨识与全温域验证...")

        self.peukert_worker = PeukertWorker(df_in, cfg)
        self.peukert_worker.progress_signal.connect(self._on_peukert_progress)
        self.peukert_worker.finished_signal.connect(self._on_peukert_finished)
        self.peukert_worker.error_signal.connect(self._on_peukert_error)
        self.peukert_worker.finished.connect(self._on_peukert_thread_done)
        self.peukert_worker.start()

    def stop_peukert_ident(self):
        if self.peukert_worker is not None and self.peukert_worker.isRunning():
            self.peukert_worker.cancel()
            self.pk_stop_btn.setEnabled(False)
            self.pk_stop_btn.setText("正在终止...")

    def _on_peukert_thread_done(self):
        self.pk_run_btn.setEnabled(True)
        self.pk_stop_btn.setEnabled(False)
        self.pk_stop_btn.setText("终止计算")

    def _on_peukert_progress(self, msg):
        if hasattr(self, "update_status"):
            self.update_status(msg)
        if hasattr(self, "logger"):
            self.logger.info(msg)

    def _on_peukert_error(self, err_msg):
        self.pk_run_btn.setEnabled(True)
        self.pk_stop_btn.setEnabled(False)
        self.pk_summary_text.setPlainText(err_msg)
        QMessageBox.critical(self, "辨识错误", err_msg[:1200])

    def _on_peukert_finished(self, result):
        self.peukert_last_result = result
        self.pk_run_btn.setEnabled(True)
        self.pk_stop_btn.setEnabled(False)
        self.pk_export_all_btn.setEnabled(True)
        self.pk_import_plot_btn.setEnabled(True)
        self.pk_pred_btn.setEnabled(result.get("full_coupled_model") is not None or bool(result.get("fit_results")))

        # Populate single-temperature selector
        self.pk_single_temp_combo.blockSignals(True)
        self.pk_single_temp_combo.clear()
        for _, t_label in result["temp_info"]:
            self.pk_single_temp_combo.addItem(t_label)
        self.pk_single_temp_combo.blockSignals(False)

        # Auto-select an available view if the current view has no data
        cur_v = self.pk_view_combo.currentIndex()
        has_single = bool(result["fit_results"])
        has_eq11 = result.get("eq11_params") is not None
        has_loto = any(f["Is_LOTO"] for f in result["loto_folds"])
        has_coupled = result.get("full_coupled_model") is not None
        if cur_v == 0 and not (has_single or has_eq11):
            target_v = 2 if has_loto else (3 if has_coupled else 0)
            self.pk_view_combo.blockSignals(True)
            self.pk_view_combo.setCurrentIndex(target_v)
            self.pk_view_combo.blockSignals(False)
        elif cur_v == 1 and not has_single:
            target_v = 0 if has_eq11 else (3 if has_coupled else 1)
            self.pk_view_combo.blockSignals(True)
            self.pk_view_combo.setCurrentIndex(target_v)
            self.pk_view_combo.blockSignals(False)

        self._update_peukert_summary_text(result)
        self._render_peukert_current_view()

    def _update_peukert_summary_text(self, res):
        lines = [f"样品: {res['sample_name']}  |  C_nom = {res['c_nom_ah']:.3f} Ah  |  求解器: Pure-NumPy LM"]
        if not res["df_summary"].empty:
            lines.append("\n[1] 单温 Eq.(8) 宏观辨识与 Level-2 内阻反演:")
            for _, r in res["df_summary"].iterrows():
                r_str = f"{r['Eq13_R_inv_mOhm']:.2f} mOhm" if pd.notna(r["Eq13_R_inv_mOhm"]) else "N/A"
                lines.append(
                    f"  {r['Temp']:5s} | C_m={r['Eq8_Cm_Ah']:.3f} Ah, i0={r['Eq8_i0_A']:.2f} A, "
                    f"i1={r['Eq8_i1_A']:.2f} A, n={r['Eq8_n']:.3f} | "
                    f"RMSE={r['Eq8_RMSE_Ah']:.4f} Ah, R2={r['Eq8_R2']:.5f}, R_inv={r_str}"
                )
        eq11 = res.get("eq11_params")
        if eq11 is not None:
            lines.append(
                f"\n[2] Eq.(11) 温度相关性 (T_L={eq11['T_L_K']:.1f} K, T_ref={eq11['T_ref_K']:.2f} K):\n"
                f"  C_mref={eq11['C_mref_Ah']:.4f} Ah, K_T={eq11['K_T']:.4f}, beta={eq11['beta']:.4f}, MPE={eq11['MPE_pct']:.3f}%"
            )
        if not res["df_loto_params"].empty:
            lines.append("\n[3] Arrhenius 全温域耦合与 LOTO 验证:")
            for _, p in res["df_loto_params"].iterrows():
                fid = p["Fold_ID"]
                sub_s = res["df_loto_summary"][res["df_loto_summary"]["Fold_ID"] == fid]
                val_s = sub_s[sub_s["Role"] == "Validate"]
                if not val_s.empty:
                    v_row = val_s.iloc[0]
                    acc = f"Val({v_row['Eval_Temp']}): RMSE={v_row['RMSE_Ah']:.4f} Ah, Err={v_row['MeanErr_pct_Cmax']:.2f}%, R2={v_row['R2']:.4f}"
                else:
                    acc = f"Joint Mean: RMSE={sub_s['RMSE_Ah'].mean():.4f} Ah, Err={sub_s['MeanErr_pct_Cmax'].mean():.2f}%"
                lines.append(
                    f"  {fid:16s} | i0_ref={p['i0_ref_A']:.1f} A, i1_ref={p['i1_ref_A']:.1f} A, n={p['n']:.2f}, "
                    f"Ea0={p['Ea0_kJ_mol']:.1f}, Ea1={p['Ea1_kJ_mol']:.1f} kJ/mol | {acc}"
                )
        self.pk_summary_text.setPlainText("\n".join(lines))

    # ------------------------------------------------------------------
    # Multi-Temperature x Multi-Rate Batch Prediction
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_multi_numbers(raw_text: str):
        """Parse numbers separated by '、', ',', '，', ';', or whitespace."""
        tokens = [t.strip() for t in re.split(r"[、,，;；\s]+", raw_text.strip()) if t.strip()]
        if not tokens:
            raise ValueError("输入为空")
        return [float(t) for t in tokens]

    def _adjust_peukert_pred_table_height(self):
        """根据预测矩阵行数动态锁定表格高度，防止折叠上方配置卡时被布局压缩裁切。"""
        row_cnt = self.pk_pred_table.rowCount()
        if row_cnt <= 0:
            self.pk_pred_table.setFixedHeight(85)
            return
        header_h = max(
            28,
            self.pk_pred_table.horizontalHeader().sizeHint().height(),
            self.pk_pred_table.horizontalHeader().height(),
        )
        row_h = self.pk_pred_table.verticalHeader().defaultSectionSize()
        new_h = min(220, max(108, header_h + row_cnt * row_h + 10))
        self.pk_pred_table.setFixedHeight(new_h)

    def _predict_peukert_point(self):
        res = self.peukert_last_result
        if not res:
            return
        try:
            t_list = self._parse_multi_numbers(self.pk_pred_t_edit.text())
            v_list = self._parse_multi_numbers(self.pk_pred_val_edit.text())
            unit = self.pk_pred_unit_combo.currentText()
            model = res.get("full_coupled_model")
            fit_res = res.get("fit_results", {})

            self.pk_pred_table.setRowCount(len(t_list))
            self.pk_pred_table.setColumnCount(len(v_list))
            t_headers = [f"{t:g}℃" for t in t_list]
            v_headers = [f"{v:g}{unit}" for v in v_list]
            self.pk_pred_table.setVerticalHeaderLabels(t_headers)
            self.pk_pred_table.setHorizontalHeaderLabels(v_headers)

            cap_mat = np.zeros((len(t_list), len(v_list)), dtype=float)
            ret_mat = np.zeros((len(t_list), len(v_list)), dtype=float)
            detail_rows = []
            mode_tag = "全温域耦合模型" if model is not None else "最近单温模型"

            for r_idx, t_c in enumerate(t_list):
                for c_idx, val in enumerate(v_list):
                    i_a = val * res["c_nom_ah"] if unit == "C" else val
                    c_rate_v = val if unit == "C" else (i_a / max(res["c_nom_ah"], 1e-9))
                    if model is not None:
                        c_pred = model.predict(i_a, t_c + 273.15)
                        ret_pct = c_pred / max(model.C_mref, 1e-9) * 100.0
                    elif fit_res:
                        nearest_lbl = min(fit_res.keys(), key=lambda k: abs(fit_res[k]["T_degC"] - t_c))
                        m8 = fit_res[nearest_lbl]["Eq8"]
                        c_pred = m8.capacity_current(i_a)
                        ret_pct = c_pred / max(m8.C_m, 1e-9) * 100.0
                    else:
                        raise RuntimeError("暂无可用的已辨识模型")
                    cap_mat[r_idx, c_idx] = c_pred
                    ret_mat[r_idx, c_idx] = ret_pct
                    detail_rows.append({
                        "T(℃)": t_c,
                        "C_rate": c_rate_v,
                        "I(A)": i_a,
                        "Cap_Pred(Ah)": c_pred,
                        "Retention(%)": ret_pct,
                        "Model": mode_tag,
                    })
                    item = QTableWidgetItem(f"{c_pred:.3f} Ah ({ret_pct:.1f}%)")
                    item.setTextAlignment(Qt.AlignCenter)
                    self.pk_pred_table.setItem(r_idx, c_idx, item)

            self._adjust_peukert_pred_table_height()

            self.peukert_last_pred_data = {
                "sample_name": res["sample_name"],
                "df_cap_matrix": pd.DataFrame(cap_mat, index=t_headers, columns=v_headers),
                "df_ret_matrix": pd.DataFrame(ret_mat, index=t_headers, columns=v_headers),
                "df_detail": pd.DataFrame(detail_rows),
            }
            self.pk_pred_save_btn.setEnabled(True)
            if hasattr(self, "update_status"):
                self.update_status(f"已完成 {len(t_list)}×{len(v_list)}={len(t_list)*len(v_list)} 组容量预测 ({mode_tag})")
        except Exception as e:
            QMessageBox.warning(self, "预测失败", f"请检查输入格式（多个数值以顿号 、 分割）:\n{str(e)}")

    def save_peukert_pred_excel(self):
        if not getattr(self, "peukert_last_pred_data", None):
            return
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        name = self.peukert_last_pred_data["sample_name"]
        default_path = os.path.join(start_dir, f"{name}_Peukert_Capacity_Prediction.xlsx")
        fpath, _ = QFileDialog.getSaveFileName(
            self, "保存可用容量预测结果", default_path, "Excel 文件 (*.xlsx)"
        )
        if not fpath:
            return
        try:
            pd_data = self.peukert_last_pred_data
            with pd.ExcelWriter(fpath, engine="openpyxl", mode="w") as writer:
                pd_data["df_cap_matrix"].to_excel(writer, sheet_name="Capacity_Matrix(Ah)", index_label="T(℃)")
                pd_data["df_ret_matrix"].to_excel(writer, sheet_name="Retention_Matrix(%)", index_label="T(℃)")
                pd_data["df_detail"].to_excel(writer, sheet_name="Prediction_Detail", index=False)
            QMessageBox.information(self, "保存成功", f"可用容量预测结果已保存至:\n{fpath}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"保存预测结果失败:\n{str(e)}")

    # ------------------------------------------------------------------
    # Export & Config JSON Save/Load Handlers
    # ------------------------------------------------------------------
    def export_peukert_combined(self):
        if not self.peukert_last_result:
            return
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        name = self.peukert_last_result["sample_name"]
        default_path = os.path.join(start_dir, f"{name}_Peukert_Results_And_PlotData.xlsx")
        fpath, _ = QFileDialog.getSaveFileName(
            self, "保存辨识报告与绘图数据", default_path, "Excel 文件 (*.xlsx)"
        )
        if not fpath:
            return
        try:
            export_peukert_combined_excel(self.peukert_last_result, fpath)
            QMessageBox.information(
                self, "保存成功",
                f"完整辨识报告、模型参数与全部绘图曲线数据已合并保存至:\n{fpath}"
            )
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"导出 Excel 失败:\n{str(e)}")

    def _serialize_peukert_state(self) -> dict:
        """Collect all UI configuration parameters and table rows into a JSON-serializable dict."""
        table_rows = []
        for r in range(self.pk_table.rowCount()):
            row_vals = []
            has_any = False
            for c in range(len(self.PEUKERT_TABLE_COLS)):
                item = self.pk_table.item(r, c)
                txt = item.text().strip() if item else ""
                if txt:
                    has_any = True
                row_vals.append(txt)
            if has_any:
                table_rows.append(row_vals)
        return {
            "schema": "DataPlot_Peukert_Config_v1",
            "config": {
                "sample_name": self.pk_sample_edit.text().strip(),
                "c_nom_ah": self.pk_cnom_edit.text().strip(),
                "chemistry": self.pk_chem_combo.currentText(),
                "T_L_K": self.pk_tl_edit.text().strip(),
                "T_ref_degC": self.pk_tref_edit.text().strip(),
                "low_rate_ref": self.pk_lowrate_edit.text().strip(),
                "default_E_ocv_V": self.pk_def_e_edit.text().strip(),
                "default_u_k_V": self.pk_def_uk_edit.text().strip(),
                "default_u_r_V": self.pk_def_ur_edit.text().strip(),
                "run_single_temp": self.pk_chk_single.isChecked(),
                "run_level2": self.pk_chk_level2.isChecked(),
                "run_eq11": self.pk_chk_eq11.isChecked(),
                "run_arrhenius": self.pk_chk_arrh.isChecked(),
                "i0_crate_lower": self.pk_i0_lo_edit.text().strip(),
                "i0_crate_upper": self.pk_i0_hi_edit.text().strip(),
                "i1_crate_upper": self.pk_i1_hi_edit.text().strip(),
                "n_max": self.pk_n_max_edit.text().strip(),
            },
            "post": {
                "view_index": self.pk_view_combo.currentIndex(),
                "xaxis_index": self.pk_xaxis_combo.currentIndex(),
                "pred_temps": self.pk_pred_t_edit.text().strip(),
                "pred_vals": self.pk_pred_val_edit.text().strip(),
                "pred_unit": self.pk_pred_unit_combo.currentText(),
                "font_family": self.pk_font_family_combo.currentText(),
                "fs_uniform": self.pk_fs_uniform_edit.text().strip(),
                "fs_title": self.pk_fs_title_edit.text().strip(),
                "fs_axis": self.pk_fs_axis_edit.text().strip(),
                "fs_tick": self.pk_fs_tick_edit.text().strip(),
                "fs_legend": self.pk_fs_legend_edit.text().strip(),
            },
            "table_columns": list(self.PEUKERT_TABLE_HEADERS),
            "table_rows": table_rows,
        }

    def _apply_peukert_state(self, data: dict):
        """Restore all UI configuration parameters and table rows from a loaded JSON dict."""
        cfg = data.get("config", {})
        if "sample_name" in cfg:
            self.pk_sample_edit.setText(str(cfg["sample_name"]))
        if "c_nom_ah" in cfg:
            self.pk_cnom_edit.setText(str(cfg["c_nom_ah"]))
        if "chemistry" in cfg:
            self.pk_chem_combo.blockSignals(True)
            idx = self.pk_chem_combo.findText(str(cfg["chemistry"]))
            self.pk_chem_combo.setCurrentIndex(idx if idx >= 0 else self.pk_chem_combo.findText("自定义"))
            self.pk_chem_combo.blockSignals(False)
        for key, edit in [
            ("T_L_K", self.pk_tl_edit),
            ("T_ref_degC", self.pk_tref_edit),
            ("low_rate_ref", self.pk_lowrate_edit),
            ("default_E_ocv_V", self.pk_def_e_edit),
            ("default_u_k_V", self.pk_def_uk_edit),
            ("default_u_r_V", self.pk_def_ur_edit),
            ("i0_crate_lower", self.pk_i0_lo_edit),
            ("i0_crate_upper", self.pk_i0_hi_edit),
            ("i1_crate_upper", self.pk_i1_hi_edit),
            ("n_max", self.pk_n_max_edit),
        ]:
            if key in cfg:
                edit.setText(str(cfg[key]))
        for key, chk in [
            ("run_single_temp", self.pk_chk_single),
            ("run_level2", self.pk_chk_level2),
            ("run_eq11", self.pk_chk_eq11),
            ("run_arrhenius", self.pk_chk_arrh),
        ]:
            if key in cfg:
                chk.setChecked(bool(cfg[key]))

        post = data.get("post", {})
        if "view_index" in post:
            v_i = int(post["view_index"])
            if 0 <= v_i < self.pk_view_combo.count():
                self.pk_view_combo.setCurrentIndex(v_i)
        if "xaxis_index" in post:
            x_i = int(post["xaxis_index"])
            if 0 <= x_i < self.pk_xaxis_combo.count():
                self.pk_xaxis_combo.setCurrentIndex(x_i)
        if "pred_temps" in post:
            self.pk_pred_t_edit.setText(str(post["pred_temps"]))
        if "pred_vals" in post:
            self.pk_pred_val_edit.setText(str(post["pred_vals"]))
        if "pred_unit" in post:
            u_i = self.pk_pred_unit_combo.findText(str(post["pred_unit"]))
            if u_i >= 0:
                self.pk_pred_unit_combo.setCurrentIndex(u_i)
        if "font_family" in post:
            f_i = self.pk_font_family_combo.findText(str(post["font_family"]))
            if f_i >= 0:
                self.pk_font_family_combo.setCurrentIndex(f_i)
        for pkey, pedit in [
            ("fs_uniform", self.pk_fs_uniform_edit),
            ("fs_title", self.pk_fs_title_edit),
            ("fs_axis", self.pk_fs_axis_edit),
            ("fs_tick", self.pk_fs_tick_edit),
            ("fs_legend", self.pk_fs_legend_edit),
        ]:
            if pkey in post:
                pedit.setText(str(post[pkey]))

        if "table_rows" in data and isinstance(data["table_rows"], list):
            self._populate_peukert_table_from_rows(data["table_rows"])

    def save_peukert_config_json(self):
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        name = self.pk_sample_edit.text().strip() or "Peukert"
        default_path = os.path.join(start_dir, f"{name}_Peukert_Config.json")
        fpath, _ = QFileDialog.getSaveFileName(
            self, "保存 Peukert 配置参数与输入表", default_path, "JSON 配置文件 (*.json)"
        )
        if not fpath:
            return
        self._last_browse_dir = os.path.dirname(fpath)
        try:
            payload = self._serialize_peukert_state()
            with open(fpath, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            QMessageBox.information(
                self, "保存成功",
                f"当前全部界面参数配置及测试参数输入表（共 {len(payload['table_rows'])} 行）已保存至:\n{fpath}"
            )
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"保存配置文件失败:\n{str(e)}")

    def load_peukert_config_json(self):
        start_dir = getattr(self, "_last_browse_dir", os.path.abspath("."))
        fpath, _ = QFileDialog.getOpenFileName(
            self, "导入 Peukert 配置文件", start_dir, "JSON 配置文件 (*.json)"
        )
        if not fpath:
            return
        self._last_browse_dir = os.path.dirname(fpath)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or ("config" not in data and "table_rows" not in data):
                raise ValueError("不是有效的 Peukert 配置文件格式。")
            self._apply_peukert_state(data)
            n_rows = len(data.get("table_rows", []))
            if hasattr(self, "update_status"):
                self.update_status(f"已一键导入 Peukert 配置与输入表: {os.path.basename(fpath)}（{n_rows} 行）")
        except Exception as e:
            QMessageBox.critical(self, "导入失败", f"导入配置文件失败:\n{str(e)}")

    # ------------------------------------------------------------------
    # Font Config & Import to General Plotting Panel
    # ------------------------------------------------------------------
    def _get_peukert_font_cfg(self) -> dict:
        def _parse_fs(edit, default, lo=5.0, hi=28.0):
            try:
                return float(np.clip(float(edit.text().strip()), lo, hi))
            except Exception:
                return default
        family = self.pk_font_family_combo.currentText() if hasattr(self, "pk_font_family_combo") else "Microsoft YaHei"
        u_txt = self.pk_fs_uniform_edit.text().strip() if hasattr(self, "pk_fs_uniform_edit") else ""
        if u_txt:
            try:
                u_val = float(np.clip(float(u_txt), 5.0, 28.0))
                return {
                    "title": u_val,
                    "axis_label": u_val,
                    "tick": u_val,
                    "legend": u_val,
                    "family": family,
                    "uniform": True,
                }
            except Exception:
                pass
        return {
            "title": _parse_fs(self.pk_fs_title_edit, 11.0),
            "axis_label": _parse_fs(self.pk_fs_axis_edit, 10.5),
            "tick": _parse_fs(self.pk_fs_tick_edit, 9.5),
            "legend": _parse_fs(self.pk_fs_legend_edit, 9.0),
            "family": family,
            "uniform": False,
        }

    def import_peukert_to_general(self, view_idx=None):
        """将指定 Peukert 视图的曲线数据整理为 General 格式并一键导入 GENERAL 绘图面板。"""
        res = self.peukert_last_result
        if not res:
            QMessageBox.warning(self, "提示", "请先完成 Peukert 参数辨识计算后再导入绘图！")
            return

        if view_idx is None or isinstance(view_idx, bool):
            view_idx = self.pk_view_combo.currentIndex()
        else:
            view_idx = int(view_idx)
        use_crate = (self.pk_xaxis_combo.currentIndex() == 0)
        x_col = "Discharge Rate/C" if use_crate else "Discharge Current/A"
        df_all = res["df_input"]
        c_nom = float(res["c_nom_ah"])
        temp_info = res["temp_info"]

        def _align_series(x_grid, series_map):
            """Merge smooth curves (interpolated cleanly onto unified X) and discrete points onto a single sorted X column."""
            all_x = [np.asarray(x_grid, dtype=float)]
            for _, (xs, _) in series_map.items():
                all_x.append(np.asarray(xs, dtype=float))
            x_u = np.unique(np.round(np.concatenate(all_x), 6))
            cols = {x_col: x_u}
            for col_name, (xs, ys) in series_map.items():
                xs_a = np.asarray(xs, dtype=float)
                ys_a = np.asarray(ys, dtype=float)
                order = np.argsort(xs_a)
                xs_s = xs_a[order]
                ys_s = ys_a[order]
                if len(xs_s) >= 20:
                    out_y = np.interp(x_u, xs_s, ys_s, left=np.nan, right=np.nan)
                else:
                    xs_r = np.round(xs_s, 6)
                    out_y = np.full(x_u.shape, np.nan, dtype=float)
                    idx_pos = np.searchsorted(x_u, xs_r)
                    valid = (idx_pos >= 0) & (idx_pos < len(x_u))
                    valid_idx = idx_pos[valid]
                    match = np.isclose(x_u[valid_idx], xs_r[valid], atol=1e-6)
                    out_y[valid_idx[match]] = ys_s[valid][match]
                cols[col_name] = out_y
            return pd.DataFrame(cols)

        # Case 1: 全温域交叉验证矩阵 (view 2) -> 仅包含 LOTO 矩阵曲线 (如 3x3 = 9 条)
        if view_idx == 2:
            loto_folds = [f for f in res["loto_folds"] if f["Is_LOTO"]]
            if not loto_folds:
                QMessageBox.warning(self, "提示", "当前无全温域 LOTO 交叉验证数据。")
                return
            max_cr = float(df_all["C_rate"].max())
            cr_grid = np.linspace(max(1e-3, float(df_all["C_rate"].min())), max_cr * 1.12, 200)
            i_grid = cr_grid * c_nom
            x_grid = cr_grid if use_crate else i_grid
            series_map = {}
            df_sum = res["df_loto_summary"]
            for r_idx, fold in enumerate(loto_folds):
                fid = fold["Fold_ID"]
                val_lbl = fold["Val_Temps"][0] if fold.get("Val_Temps") else f"F{r_idx+1}"
                model_f = res["loto_models"][fid]
                for t_degC, t_label in temp_info:
                    row_s = df_sum[(df_sum["Fold_ID"] == fid) & (df_sum["Eval_Temp"] == t_label)]
                    tag = "TRAIN" if (not row_s.empty and row_s.iloc[0]["Role"] == "Train") else "VAL"
                    c_curve = model_f.predict(i_grid, np.full_like(i_grid, t_degC + 273.15))
                    cname = f"Fold{r_idx+1}(Val {val_lbl}) @ {t_label} [{tag}]"
                    series_map[cname] = (x_grid, c_curve)
            df_out = _align_series(x_grid, series_map)
            default_y1 = list(series_map.keys())
            self.import_dataframe_to_general(
                df_out,
                x_col=x_col,
                y1_cols=default_y1,
                x_title=x_col,
                y1_title="Released Capacity/Ah",
                status_msg=f"[导入绘图] 已将 Peukert 全温域交叉验证矩阵（共 {len(series_map)} 条可选）导入 GENERAL 面板。",
                sim_mode_key="peukert",
                sim_view_idx=2,
            )
            return

        # Case 2: 全温域交叉验证曲线 (view 3) -> 仅包含各温度实验与耦合模型曲线 (如 3 温 x 2 = 6 条)
        if view_idx == 3:
            model_full = res.get("full_coupled_model")
            max_cr = float(df_all["C_rate"].max())
            cr_grid = np.linspace(max(1e-3, float(df_all["C_rate"].min())), max_cr * 1.12, 200)
            i_grid = cr_grid * c_nom
            x_grid = cr_grid if use_crate else i_grid
            series_map = {}
            for t_degC, t_label in temp_info:
                sub_ev = df_all[df_all["T_degC"] == t_degC].sort_values("I_A")
                x_ev = sub_ev["C_rate"].values if use_crate else sub_ev["I_A"].values
                series_map[f"Test @ {t_label}"] = (x_ev, sub_ev["Cap_Ah"].values)
                if model_full is not None:
                    c_pred = model_full.predict(i_grid, np.full_like(i_grid, t_degC + 273.15))
                    series_map[f"Coupled Model @ {t_label}"] = (x_grid, c_pred)
            df_out = _align_series(x_grid, series_map)
            default_y1 = list(series_map.keys())
            self.import_dataframe_to_general(
                df_out,
                x_col=x_col,
                y1_cols=default_y1,
                x_title=x_col,
                y1_title="Released Capacity/Ah",
                status_msg=f"[导入绘图] 已将 Peukert 全温域交叉验证曲线（共 {len(series_map)} 条可选）导入 GENERAL 面板。",
                sim_mode_key="peukert",
                sim_view_idx=3,
            )
            return

        # Case 3: 多倍率/单温度矩阵 (view 0: 全部温度 12 条) 或 单温度曲线 (view 1: 当前选中温度 4 条)
        if view_idx in (0, 1):
            fit_results = res["fit_results"]
            if not fit_results:
                QMessageBox.warning(self, "提示", "当前无可用的单温度拟合曲线数据。")
                return
            sel_t = self.pk_single_temp_combo.currentText()
            if view_idx == 1 and sel_t not in fit_results:
                sel_t = next(iter(fit_results.keys()))
            first_r = fit_results[sel_t] if (view_idx == 1 and sel_t in fit_results) else next(iter(fit_results.values()))
            x_grid = first_r["cr_grid"] if use_crate else first_r["i_grid"]
            series_map = {}
            default_y1 = []
            for _, t_label in temp_info:
                if t_label not in fit_results:
                    continue
                if view_idx == 1 and t_label != sel_t:
                    continue
                r = fit_results[t_label]
                x_e = r["C_rate_exp"] if use_crate else r["I_exp"]
                x_g = r["cr_grid"] if use_crate else r["i_grid"]
                k_test = f"Test @ {t_label}"
                k_c1 = f"经典 Peukert @ {t_label}"
                k_c3 = f"广义 Peukert @ {t_label}"
                k_c8 = f"改进广义 Peukert @ {t_label}"
                series_map[k_test] = (x_e, r["C_exp"])
                series_map[k_c1] = (x_g, r["c1_grid"])
                series_map[k_c3] = (x_g, r["c3_grid"])
                series_map[k_c8] = (x_g, r["c8_grid"])
                if view_idx == 1:
                    default_y1.extend([k_test, k_c1, k_c3, k_c8])
                else:
                    default_y1.extend([k_test, k_c8])
            if not default_y1:
                default_y1 = list(series_map.keys())[:4]
            df_out = _align_series(x_grid, series_map)
            self.import_dataframe_to_general(
                df_out,
                x_col=x_col,
                y1_cols=default_y1,
                x_title=x_col,
                y1_title="Released Capacity/Ah",
                status_msg=f"[导入绘图] 已将 Peukert 单温曲线（共 {len(series_map)} 条可选，默认选中 {len(default_y1)} 条）导入 GENERAL 面板。",
                sim_mode_key="peukert",
                sim_view_idx=view_idx,
            )
            return

        # Case 4: 误差与容量衰减分析 (view 4)
        df_pw = res["df_pointwise"]
        if df_pw.empty:
            QMessageBox.warning(self, "提示", "当前无逐点误差与容量衰减数据。")
            return
        series_map = {}
        y1_cols, y2_cols = [], []
        all_x = []
        for _, t_label in temp_info:
            sub = df_pw[df_pw["Temp"] == t_label].sort_values("I_A")
            if sub.empty:
                continue
            xv = sub["C_rate"].values if use_crate else sub["I_A"].values
            all_x.append(xv)
            k_ed = f"Exp Drop @ {t_label} (%)"
            k_pd = f"Pred Drop @ {t_label} (%)"
            k_res = f"Residual @ {t_label} (mAh)"
            series_map[k_ed] = (xv, sub["Drop_Exp_pct"].values)
            series_map[k_pd] = (xv, sub["Eq8_Drop_Pred_pct"].values)
            series_map[k_res] = (xv, sub["Eq8_Err_Ah"].values * 1000.0)
            y1_cols.extend([k_ed, k_pd])
            y2_cols.append(k_res)
        x_grid = np.unique(np.concatenate(all_x)) if all_x else np.array([0.0])
        df_out = _align_series(x_grid, series_map)
        self.import_dataframe_to_general(
            df_out,
            x_col=x_col,
            y1_cols=y1_cols,
            y2_cols=y2_cols,
            x_title=x_col,
            y1_title="Capacity Drop/%",
            y2_title="Residual/mAh",
            status_msg=f"[导入绘图] 已将 Peukert 误差与容量衰减曲线（共 {len(series_map)} 条可选）导入 GENERAL 面板。",
            sim_mode_key="peukert",
            sim_view_idx=4,
        )

    # ------------------------------------------------------------------
    # Matplotlib Rendering on Right Canvas
    # ------------------------------------------------------------------
    def _render_peukert_current_view(self):
        res = self.peukert_last_result
        if not res or not hasattr(self, "fig") or not hasattr(self, "canvas"):
            return

        view_idx = self.pk_view_combo.currentIndex()
        use_crate = (self.pk_xaxis_combo.currentIndex() == 0)
        x_label = "Discharge Rate /C" if use_crate else "Discharge Current /A"
        fc = self._get_peukert_font_cfg()
        _apply_plot_font_family(fc["family"])

        self.fig.clear()
        try:
            if view_idx == 0:
                self._plot_peukert_overview(res, use_crate, x_label, fc)
            elif view_idx == 1:
                self._plot_peukert_single_detail(res, use_crate, x_label, fc)
            elif view_idx == 2:
                self._plot_peukert_loto_matrix(res, use_crate, x_label, fc)
            elif view_idx == 3:
                self._plot_peukert_coupled_family(res, use_crate, x_label, fc)
            elif view_idx == 4:
                self._plot_peukert_error_analysis(res, use_crate, x_label, fc)
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                self.fig.tight_layout()
            self.canvas.draw_idle()
        except Exception as e:
            if hasattr(self, "logger"):
                self.logger.error(f"Peukert 绘图渲染异常: {str(e)}")

    def _plot_peukert_overview(self, res, use_crate, x_label, fc):
        fit_results = res["fit_results"]
        eq11 = res.get("eq11_params")
        n_temps = len(fit_results)
        n_panels = n_temps + (1 if eq11 is not None else 0)
        if n_panels == 0:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "未启用单温对比或 Eq.(11) 拟合", ha="center", va="center", fontsize=fc["title"])
            return

        ncols = 2 if n_panels > 1 else 1
        nrows = math.ceil(n_panels / ncols)
        sample = res["sample_name"]

        for idx, (_, t_label) in enumerate(res["temp_info"]):
            if t_label not in fit_results:
                continue
            r = fit_results[t_label]
            ax = self.fig.add_subplot(nrows, ncols, idx + 1)
            x_exp = r["C_rate_exp"] if use_crate else r["I_exp"]
            x_grid = r["cr_grid"] if use_crate else r["i_grid"]

            ax.scatter(x_exp, r["C_exp"], color="black", s=45, zorder=5, label=f"{sample} Test")
            ax.plot(x_grid, r["c1_grid"], "g:", lw=1.6, label=f"经典 Err={r['err1']:.2f}%")
            ax.plot(x_grid, r["c3_grid"], "b--", lw=1.8, label=f"广义 Err={r['err3']:.2f}%")
            ax.plot(
                x_grid, r["c8_grid"], "r-", lw=2.2,
                label=f"改进广义 Err={r['Eq8_stats']['RelErr_pct']:.2f}% (RMSE={r['Eq8_stats']['RMSE_Ah']:.3f}Ah)"
            )
            r_str = f" | R_inv={r['R_inv_mOhm']:.1f} mOhm" if pd.notna(r["R_inv_mOhm"]) else ""
            ax.set_title(f"{sample} @ {t_label}{r_str}", fontsize=fc["title"], fontweight="bold")
            ax.set_xlabel(x_label, fontsize=fc["axis_label"])
            ax.set_ylabel("Released Capacity /Ah", fontsize=fc["axis_label"])
            ax.tick_params(labelsize=fc["tick"])
            y_lo = max(-0.05 * float(np.max(r["C_exp"])), float(np.min(r["C_exp"])) * 0.85)
            ax.set_ylim(y_lo, float(np.max(r["C_exp"])) * 1.12)
            ax.grid(True, ls="--", alpha=0.5)
            ax.legend(loc="best", fontsize=fc["legend"])

        if eq11 is not None:
            ax4 = self.fig.add_subplot(nrows, ncols, n_temps + 1)
            curve_df = res["eq11_curve_df"]
            ax4.scatter(eq11["T_K_exp"] - 273.15, eq11["C_T_exp"], color="black", s=55, zorder=5, label="Low-Rate Test")
            ax4.plot(
                curve_df["T_degC"], curve_df["Eq11_Cap_Pred_Ah"], "r-", lw=2.2,
                label=f"温度模型 (MPE={eq11['MPE_pct']:.2f}%)"
            )
            ax4.set_title(
                f"{sample} Temperature Dependence (K_T={eq11['K_T']:.3f}, beta={eq11['beta']:.3f})",
                fontsize=fc["title"], fontweight="bold"
            )
            ax4.set_xlabel("Temperature [°C]", fontsize=fc["axis_label"])
            ax4.set_ylabel("Released Capacity /Ah", fontsize=fc["axis_label"])
            ax4.tick_params(labelsize=fc["tick"])
            ax4.grid(True, ls="--", alpha=0.5)
            ax4.legend(loc="lower right", fontsize=fc["legend"])

    def _plot_peukert_single_detail(self, res, use_crate, x_label, fc):
        fit_results = res["fit_results"]
        t_label = self.pk_single_temp_combo.currentText()
        if t_label not in fit_results:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "无可用的单温拟合结果", ha="center", va="center", fontsize=fc["title"])
            return
        r = fit_results[t_label]
        ax = self.fig.add_subplot(111)
        x_exp = r["C_rate_exp"] if use_crate else r["I_exp"]
        x_grid = r["cr_grid"] if use_crate else r["i_grid"]

        ax.scatter(x_exp, r["C_exp"], color="black", s=70, zorder=5, label=f"{res['sample_name']} Test @ {t_label}")
        ax.plot(x_grid, r["c1_grid"], "g:", lw=2.0, label=f"经典 (Err={r['err1']:.2f}%)")
        ax.plot(x_grid, r["c3_grid"], "b--", lw=2.2, label=f"广义 (Err={r['err3']:.2f}%)")
        ax.plot(
            x_grid, r["c8_grid"], "r-", lw=2.6,
            label=f"改进广义 (RMSE={r['Eq8_stats']['RMSE_Ah']:.4f} Ah, R2={r['Eq8_stats']['R2']:.5f})"
        )
        st = r["Eq8_stats"]
        r_str = f", R_inv={r['R_inv_mOhm']:.2f} mOhm" if pd.notna(r["R_inv_mOhm"]) else ""
        ax.set_title(
            f"{res['sample_name']} @ {t_label}  [C_m={st['C_m']:.3f} Ah, i0={st['i0']:.2f} A, i1={st['i1']:.2f} A, n={st['n']:.3f}{r_str}]",
            fontsize=fc["title"], fontweight="bold"
        )
        ax.set_xlabel(x_label, fontsize=fc["axis_label"])
        ax.set_ylabel("Released Capacity /Ah", fontsize=fc["axis_label"])
        ax.tick_params(labelsize=fc["tick"])
        ax.grid(True, ls="--", alpha=0.55)
        ax.legend(loc="best", fontsize=fc["legend"])

    def _plot_peukert_loto_matrix(self, res, use_crate, x_label, fc):
        loto_folds = [f for f in res["loto_folds"] if f["Is_LOTO"]]
        if not loto_folds:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "全温域 LOTO 留一验证至少需要 3 个温度点（当前数据不满足或未勾选）", ha="center", va="center", fontsize=fc["title"])
            return

        temp_info = res["temp_info"]
        nrows = len(loto_folds)
        ncols = len(temp_info)
        df_all = res["df_input"]
        df_sum = res["df_loto_summary"]
        c_nom = res["c_nom_ah"]

        max_cr = float(df_all["C_rate"].max())
        cr_grid = np.linspace(max(1e-3, float(df_all["C_rate"].min())), max_cr * 1.12, 240)
        i_grid = cr_grid * c_nom
        x_grid = cr_grid if use_crate else i_grid
        y_max = float(df_all["Cap_Ah"].max()) * 1.12

        compact = (nrows >= 4 or ncols >= 4)
        title_fs = fc["title"] if fc.get("uniform") else (max(6.5, fc["title"] - 2.0) if compact else fc["title"])
        label_fs = fc["axis_label"] if fc.get("uniform") else (max(6.5, fc["axis_label"] - 2.0) if compact else fc["axis_label"])
        tick_fs = fc["tick"] if fc.get("uniform") else (max(6.0, fc["tick"] - 1.5) if compact else fc["tick"])
        leg_fs = fc["legend"] if fc.get("uniform") else (max(6.0, fc["legend"] - 1.5) if compact else fc["legend"])

        for r_idx, fold in enumerate(loto_folds):
            fid = fold["Fold_ID"]
            fname = fold["Fold_Name"]
            val_lbl = fold["Val_Temps"][0] if fold.get("Val_Temps") else ""
            row_ylabel = f"Fold{r_idx + 1} (Val {val_lbl})\nCap(Ah)" if compact else f"{fname}\nCap /Ah"
            model = res["loto_models"][fid]
            for c_idx, (t_degC, t_label) in enumerate(temp_info):
                ax = self.fig.add_subplot(nrows, ncols, r_idx * ncols + c_idx + 1)
                sub_ev = df_all[df_all["T_degC"] == t_degC].sort_values("I_A")
                x_ev = sub_ev["C_rate"].values if use_crate else sub_ev["I_A"].values
                c_ev = sub_ev["Cap_Ah"].values
                c_curve = model.predict(i_grid, np.full_like(i_grid, t_degC + 273.15))

                row_s = df_sum[(df_sum["Fold_ID"] == fid) & (df_sum["Eval_Temp"] == t_label)].iloc[0]
                is_train = (row_s["Role"] == "Train")
                if is_train:
                    ax.set_facecolor("#F4F9F4")
                    line_color = "#1B7F3A"
                    tag = "TRAIN"
                else:
                    ax.set_facecolor("#FFF8F6")
                    line_color = "#D62728"
                    tag = "VALIDATE"

                ax.scatter(x_ev, c_ev, color="black", s=24 if compact else 38, zorder=5, label=f"Test @ {t_label}")
                ax.plot(x_grid, c_curve, color=line_color, lw=1.6 if compact else 2.0, label=f"Arrhenius [{tag}]")
                ax.set_title(
                    f"[{tag}] {t_label} | Err={row_s['MeanErr_pct_Cmax']:.2f}%"
                    if compact else
                    f"[{tag}] {t_label} | RMSE={row_s['RMSE_Ah']:.3f}Ah | Err={row_s['MeanErr_pct_Cmax']:.2f}%",
                    fontsize=title_fs, fontweight="bold" if not is_train else "normal",
                    color="#B22222" if not is_train else "#1A1A1A"
                )
                ax.set_ylim(-0.04 * y_max, y_max)
                ax.tick_params(labelsize=tick_fs)
                ax.grid(True, ls="--", alpha=0.5)
                if not compact or not is_train:
                    ax.legend(loc="lower left", fontsize=leg_fs)
                if r_idx == nrows - 1:
                    ax.set_xlabel(x_label, fontsize=label_fs)
                if c_idx == 0:
                    ax.set_ylabel(row_ylabel, fontsize=label_fs)

    def _plot_peukert_coupled_family(self, res, use_crate, x_label, fc):
        model = res.get("full_coupled_model")
        if model is None:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "未生成 Arrhenius 全温耦合模型（需 >=2 个温度并勾选 Arrhenius 验证）", ha="center", va="center", fontsize=fc["title"])
            return
        ax = self.fig.add_subplot(111)
        df_all = res["df_input"]
        df_fam = res["df_coupled_family"]
        colors = ["#2563eb", "#059669", "#dc2626", "#7c3aed", "#d97706", "#0891b2"]

        test_handles, test_labels = [], []
        model_handles, model_labels = [], []

        for idx, (t_degC, t_label) in enumerate(res["temp_info"]):
            col = colors[idx % len(colors)]
            sub_exp = df_all[df_all["T_degC"] == t_degC].sort_values("I_A")
            sub_cur = df_fam[df_fam["Temp_Label"] == t_label]
            x_exp = sub_exp["C_rate"].values if use_crate else sub_exp["I_A"].values
            x_cur = sub_cur["C_rate"].values if use_crate else sub_cur["I_A"].values
            h_test = ax.scatter(x_exp, sub_exp["Cap_Ah"].values, color=col, s=55, zorder=5)
            h_mod, = ax.plot(x_cur, sub_cur["Coupled_Cap_Pred_Ah"].values, color=col, lw=2.3)
            test_handles.append(h_test)
            test_labels.append(f"Test @ {t_label}")
            model_handles.append(h_mod)
            model_labels.append(f"Coupled Model @ {t_label}")

        ax.set_title(
            f"{res['sample_name']} Arrhenius-Coupled Family "
            f"[i0_ref={model.i0_ref:.1f}A, i1_ref={model.i1_ref:.1f}A, n={model.n:.2f}, Ea0={model.Ea0_kJ:.1f}, Ea1={model.Ea1_kJ:.1f} kJ/mol]",
            fontsize=fc["title"], fontweight="bold"
        )
        ax.set_xlabel(x_label, fontsize=fc["axis_label"])
        ax.set_ylabel("Released Capacity /Ah", fontsize=fc["axis_label"])
        ax.tick_params(labelsize=fc["tick"])
        ax.grid(True, ls="--", alpha=0.55)
        ax.legend(test_handles + model_handles, test_labels + model_labels, loc="best", fontsize=fc["legend"], ncol=2)

    def _plot_peukert_error_analysis(self, res, use_crate, x_label, fc):
        df_pw = res["df_pointwise"]
        if df_pw.empty:
            ax = self.fig.add_subplot(111)
            ax.text(0.5, 0.5, "无逐点验证数据（请先勾选单温对比）", ha="center", va="center", fontsize=fc["title"])
            return
        ax1 = self.fig.add_subplot(1, 2, 1)
        ax2 = self.fig.add_subplot(1, 2, 2)
        colors = ["#2563eb", "#059669", "#dc2626", "#7c3aed", "#d97706"]

        for idx, (_, t_label) in enumerate(res["temp_info"]):
            sub = df_pw[df_pw["Temp"] == t_label].sort_values("I_A")
            if sub.empty:
                continue
            col = colors[idx % len(colors)]
            x_vals = sub["C_rate"].values if use_crate else sub["I_A"].values
            ax1.plot(x_vals, sub["Drop_Exp_pct"].values, "o-", color=col, lw=1.6, label=f"Exp Drop @ {t_label}")
            ax1.plot(x_vals, sub["Eq8_Drop_Pred_pct"].values, "s--", color=col, lw=1.6, alpha=0.75, label=f"Pred Drop @ {t_label}")
            ax2.plot(x_vals, sub["Eq8_Err_Ah"].values * 1000.0, "o-", color=col, lw=1.8, label=f"Residual @ {t_label}")

        ax1.set_title("Capacity Drop vs Low-Rate Baseline /%", fontsize=fc["title"], fontweight="bold")
        ax1.set_xlabel(x_label, fontsize=fc["axis_label"])
        ax1.set_ylabel("Capacity Drop /%", fontsize=fc["axis_label"])
        ax1.tick_params(labelsize=fc["tick"])
        ax1.grid(True, ls="--", alpha=0.5)
        ax1.legend(loc="best", fontsize=fc["legend"])

        ax2.axhline(0.0, color="black", lw=1.0, ls="--")
        ax2.set_title("Pointwise Prediction Residual /mAh", fontsize=fc["title"], fontweight="bold")
        ax2.set_xlabel(x_label, fontsize=fc["axis_label"])
        ax2.set_ylabel("C_pred - C_exp /mAh", fontsize=fc["axis_label"])
        ax2.tick_params(labelsize=fc["tick"])
        ax2.grid(True, ls="--", alpha=0.5)
        ax2.legend(loc="best", fontsize=fc["legend"])
