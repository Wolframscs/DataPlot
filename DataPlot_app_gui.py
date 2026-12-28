APP_VERSION = "3.2.1"

import os
import sys
import queue
import logging
import gc
import threading
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout,
    QFormLayout, QLabel, QLineEdit, QPushButton, QComboBox, QRadioButton,
    QCheckBox, QListWidget, QListWidgetItem, QScrollArea, QTextEdit, QMessageBox, QFileDialog,
    QButtonGroup, QSplitter, QGroupBox, QSizePolicy, QLayout, QMenu, QApplication, QDialog, QSlider
)
from PySide6.QtCore import Qt, QTimer, Slot, QEvent, QObject, QItemSelectionModel
from PySide6.QtGui import QIcon, QFont, QTextCursor

class CustomLineEdit(QLineEdit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
    def get(self):
        return self.text()

# Redirect QLineEdit to CustomLineEdit to support Tkinter get() method
QLineEdit = CustomLineEdit

import matplotlib
matplotlib.use('QtAgg')
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas, NavigationToolbar2QT as NavigationToolbar

import pandas as pd
import openpyxl

# Import mixins with DataPlot_ prefix
from DataPlot_data_loader import DataLoaderMixin, HAS_CALAMINE
from DataPlot_battery_math import BatteryMathMixin
from DataPlot_plot_engine import PlotEngineMixin
from DataPlot_excel_exporter import ExcelExporterMixin
from DataPlot_settings_manager import SettingsMixin
from DataPlot_simulation import SimulationMixin
from DataPlot_fvm3d_gui import FVM3DMixin
from DataPlot_peukert_gui import PeukertMixin
from DataPlot_normmodel_gui import NormModelMixin
from DataPlot_hgp_gui import HGPMixin

def resource_path(relative_path):
    """ 获取资源的绝对路径，兼容开发环境与PyInstaller打包后的环境 """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

class Var:
    def __init__(self, value=None):
        self._value = value
        self._callbacks = []

    def get(self):
        return self._value

    def set(self, val):
        self._value = val
        for cb in list(self._callbacks):
            try:
                cb()
            except Exception:
                pass

    def trace_add(self, mode, callback):
        self._callbacks.append(callback)
        return callback

class CustomComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentIndexChanged.connect(self._update_combo_tooltip)
    
    def _update_combo_tooltip(self):
        self.setToolTip(self.currentText())
        
    def addItem(self, text, userData=None):
        super().addItem(text, userData)
        self.setItemData(self.count() - 1, text, Qt.ToolTipRole)
        if self.count() == 1:
            self._update_combo_tooltip()

    def addItems(self, texts):
        for text in texts:
            self.addItem(text)

    def __setitem__(self, key, value):
        if key == 'values':
            self.clear()
            self.addItems([str(v) for v in value])

    def set(self, value):
        val_str = str(value)
        idx = self.findText(val_str)
        if idx >= 0:
            self.setCurrentIndex(idx)
        else:
            self.setCurrentText(val_str)
        self._update_combo_tooltip()

class CustomListWidget(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self._callbacks = []
        self._drag_selecting = False
        self._drag_start_row = -1
        self._drag_last_row = -1
        self._drag_target_state = True
        self._drag_initial_states = None
        self.itemSelectionChanged.connect(self._on_selection_changed)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.pos())
            if item:
                if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    row = self.row(item)
                    self._drag_selecting = True
                    self._drag_start_row = row
                    self._drag_last_row = row
                    self._drag_target_state = not item.isSelected()
                    self._drag_initial_states = [
                        self.item(i).isSelected() for i in range(self.count())
                    ]
                    self.setCurrentRow(row, QItemSelectionModel.SelectionFlag.NoUpdate)
                    self.blockSignals(True)
                    item.setSelected(self._drag_target_state)
                    self.blockSignals(False)
                    self._on_selection_changed()
                    event.accept()
                    return
        self._drag_selecting = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_selecting and (event.buttons() & Qt.MouseButton.LeftButton):
            item = self.itemAt(event.pos())
            if item is not None and self._drag_initial_states is not None:
                curr_row = self.row(item)
                if curr_row != self._drag_last_row:
                    self._drag_last_row = curr_row
                    lo = min(self._drag_start_row, curr_row)
                    hi = max(self._drag_start_row, curr_row)
                    self.blockSignals(True)
                    n_items = min(self.count(), len(self._drag_initial_states))
                    for i in range(n_items):
                        it = self.item(i)
                        if it.isHidden():
                            it.setSelected(self._drag_initial_states[i])
                        elif lo <= i <= hi:
                            it.setSelected(self._drag_target_state)
                        else:
                            it.setSelected(self._drag_initial_states[i])
                    self.setCurrentRow(curr_row, QItemSelectionModel.SelectionFlag.NoUpdate)
                    self.blockSignals(False)
                    self._on_selection_changed()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_selecting:
            self._drag_selecting = False
            self._drag_start_row = -1
            self._drag_last_row = -1
            self._drag_initial_states = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _show_context_menu(self, pos):
        item = self.itemAt(pos)
        if item and not item.isSelected():
            selected_items = [self.item(i) for i in range(self.count()) if self.item(i).isSelected()]
            if not selected_items:
                item.setSelected(True)
                self._on_selection_changed()

        selected_items = [self.item(i) for i in range(self.count()) if self.item(i).isSelected()]
        menu = QMenu(self)
        if selected_items:
            rename_text = f"✏️ 重命名 ({len(selected_items)}项)" if len(selected_items) > 1 else "✏️ 重命名"
            action_rename = menu.addAction(rename_text)
            action_rename.triggered.connect(self._rename_selected_items)
            menu.addSeparator()

        if item and item.isSelected():
            action_deselect = menu.addAction("✖ 取消选择此项")
            action_deselect.triggered.connect(lambda: (item.setSelected(False), self._on_selection_changed()))
        action_invert = menu.addAction("🔄 反向选择")
        action_invert.triggered.connect(self._invert_selection)
        action_clear = menu.addAction("🗑 清空当前列表")
        action_clear.triggered.connect(self.clearSelection)
        menu.exec(self.mapToGlobal(pos))

    def _rename_selected_items(self):
        selected_items = [self.item(i) for i in range(self.count()) if self.item(i).isSelected()]
        if not selected_items:
            return
            
        import re
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        
        count = len(selected_items)
        first_text = selected_items[0].text()
        
        if count == 1:
            title = "重命名列"
            label = "请输入新的列名:"
            default_text = first_text
        else:
            title = f"批量重命名 ({count} 列)"
            label = f"已选定 {count} 列数据。\n请输入基础名称（如输入 P#1，后续列将自动递增为 P#2, P#3...）："
            default_text = first_text
            
        new_name_input, ok = QInputDialog.getText(self, title, label, QLineEdit.Normal, default_text)
        if not ok or not new_name_input.strip():
            return
            
        new_name_input = new_name_input.strip()
        
        rename_map = {}
        if count == 1:
            rename_map[selected_items[0].text()] = new_name_input
        else:
            m = re.search(r'^(.*?)(\d+)$', new_name_input)
            if m:
                prefix = m.group(1)
                start_num = int(m.group(2))
                pad = len(m.group(2))
                for idx, item in enumerate(selected_items):
                    old_name = item.text()
                    cur_num = start_num + idx
                    target_name = f"{prefix}{cur_num:0{pad}d}"
                    rename_map[old_name] = target_name
            else:
                sep = "" if new_name_input.endswith(('#', '_', '-')) else "_"
                for idx, item in enumerate(selected_items):
                    old_name = item.text()
                    target_name = f"{new_name_input}{sep}{idx + 1}"
                    rename_map[old_name] = target_name
                    
        # 通知主窗口执行重命名并刷新
        main_win = self.window()
        if hasattr(main_win, 'rename_data_columns'):
            main_win.rename_data_columns(rename_map)

    def _invert_selection(self):
        for i in range(self.count()):
            item = self.item(i)
            item.setSelected(not item.isSelected())
        self._on_selection_changed()

    def bind(self, event, callback):
        if event == '<<ListboxSelect>>':
            self._callbacks.append(callback)

    def _on_selection_changed(self):
        class MockEvent:
            def __init__(self, widget):
                self.widget = widget
        event = MockEvent(self)
        for cb in self._callbacks:
            try:
                cb(event)
            except Exception:
                pass

    def selection_clear(self, start=0, end=None):
        self.clearSelection()

    def selection_set(self, index):
        item = self.item(index)
        if item:
            item.setSelected(True)

    def curselection(self):
        indices = []
        for i in range(self.count()):
            if self.item(i).isSelected():
                indices.append(i)
        return tuple(indices)

    def get(self, index):
        item = self.item(index)
        return item.text() if item else ""

    def size(self):
        return self.count()

    def delete(self, start=0, end=None):
        self.clear()

    def insert(self, index, item_text):
        item = QListWidgetItem(item_text)
        item.setToolTip(item_text)
        self.addItem(item)

def bind_lineedit(widget, var):
    widget.setText(str(var.get() if var.get() is not None else ""))
    widget.textChanged.connect(var.set)
    var.trace_add('write', lambda: widget.setText(str(var.get())) if widget.text() != str(var.get()) else None)

def bind_checkbox(widget, var):
    widget.setChecked(bool(var.get()))
    widget.toggled.connect(var.set)
    var.trace_add('write', lambda: widget.setChecked(bool(var.get())) if widget.isChecked() != bool(var.get()) else None)

def bind_combobox(widget, var):
    def on_combobox_changed(text):
        var.set(text)
    widget.currentTextChanged.connect(on_combobox_changed)
    def on_var_changed():
        val = str(var.get() if var.get() is not None else "")
        idx = widget.findText(val)
        if idx >= 0 and widget.currentIndex() != idx:
            widget.setCurrentIndex(idx)
    var.trace_add('write', on_var_changed)
    on_var_changed()

class MultiSheetSelectDialog(QDialog):
    def __init__(self, sheet_names, current_selected=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择 Sheet (勾选需合并的表格)")
        self.resize(340, 420)
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        
        tip_lbl = QLabel("请勾选需要合并读取的 Sheet 表格:")
        tip_lbl.setWordWrap(True)
        layout.addWidget(tip_lbl)
        
        self.list_widget = QListWidget(self)
        layout.addWidget(self.list_widget)
        
        selected_set = set()
        if current_selected:
            if isinstance(current_selected, str):
                parts = [p.strip() for p in current_selected.replace(';', ',').split(',') if p.strip()]
                selected_set = set(parts)
            elif isinstance(current_selected, (list, tuple, set)):
                selected_set = set(current_selected)
                
        for name in sheet_names:
            item = QListWidgetItem(name, self.list_widget)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            if name in selected_set:
                item.setCheckState(Qt.Checked)
            else:
                item.setCheckState(Qt.Unchecked)
                
        # 全选 / 全不选 辅助按钮
        btn_box = QHBoxLayout()
        select_all_btn = QPushButton("全选")
        clear_btn = QPushButton("全不选")
        btn_box.addWidget(select_all_btn)
        btn_box.addWidget(clear_btn)
        layout.addLayout(btn_box)
        
        def select_all():
            for i in range(self.list_widget.count()):
                self.list_widget.item(i).setCheckState(Qt.Checked)
                
        def clear_all():
            for i in range(self.list_widget.count()):
                self.list_widget.item(i).setCheckState(Qt.Unchecked)
                
        select_all_btn.clicked.connect(select_all)
        clear_btn.clicked.connect(clear_all)
        
        # 底部确定与取消按钮
        action_box = QHBoxLayout()
        action_box.addStretch(1)
        ok_btn = QPushButton("确定")
        cancel_btn = QPushButton("取消")
        ok_btn.setFixedWidth(75)
        cancel_btn.setFixedWidth(75)
        action_box.addWidget(ok_btn)
        action_box.addWidget(cancel_btn)
        layout.addLayout(action_box)
        
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        
    def get_selected_sheets(self):
        res = []
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item.checkState() == Qt.Checked:
                res.append(item.text())
        return res

class LegendXSliderDialog(QDialog):
    """图例水平位置调节面板 (包含3个滑块独立调节)"""
    def __init__(self, legend_x_var, parent=None):
        super().__init__(parent)
        self.legend_x_var = legend_x_var
        self.parent_gui = parent
        self.setWindowTitle("图例水平位置调节 (X1, X2, X3)")
        self.resize(380, 230)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        
        tip_lbl = QLabel("各 Y 轴图例水平偏移位置：")
        tip_lbl.setStyleSheet("color: #475569; font-size: 13px; font-weight: bold;")
        layout.addWidget(tip_lbl)
        
        grid = QGridLayout()
        grid.setSpacing(10)
        
        self.sliders = []
        self.val_labels = []
        
        labels_text = ["Y1 图例 (X1):", "Y2 图例 (X2):", "Y3 图例 (X3):"]
        positions = self.parse_current_positions()
        
        for i in range(3):
            lbl = QLabel(labels_text[i])
            lbl.setStyleSheet("font-weight: 500; font-size: 13px; color: #1e293b;")
            grid.addWidget(lbl, i, 0)
            
            slider = QSlider(Qt.Horizontal)
            slider.setRange(-50, 150)
            slider.setSingleStep(1)
            slider.setValue(int(round(positions[i] * 100)))
            grid.addWidget(slider, i, 1)
            
            val_lbl = QLabel(f"{positions[i]:.2f}")
            val_lbl.setFixedWidth(46)
            val_lbl.setAlignment(Qt.AlignCenter)
            val_lbl.setStyleSheet("background-color: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 4px; padding: 2px 4px; font-size: 12px; font-family: monospace;")
            grid.addWidget(val_lbl, i, 2)
            
            self.sliders.append(slider)
            self.val_labels.append(val_lbl)
            
            slider.valueChanged.connect(lambda val, idx=i: self.on_slider_changed(idx, val))
            
        layout.addLayout(grid)
        
        btn_box = QHBoxLayout()
        reset_btn = QPushButton("重置默认 (0, 0.3, 0.7)")
        reset_btn.setStyleSheet("""
            QPushButton {
                background-color: #f1f5f9;
                color: #475569;
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: normal;
            }
            QPushButton:hover {
                background-color: #e2e8f0;
                color: #1e293b;
            }
        """)
        reset_btn.clicked.connect(self.reset_defaults)
        btn_box.addWidget(reset_btn)
        
        btn_box.addStretch(1)
        
        close_btn = QPushButton("完成")
        close_btn.setStyleSheet("""
            QPushButton {
                background-color: #3b82f6;
                color: white;
                border: none;
                border-radius: 6px;
                padding: 6px 20px;
                font-size: 13px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #2563eb;
            }
        """)
        close_btn.clicked.connect(self.accept)
        btn_box.addWidget(close_btn)
        
        layout.addLayout(btn_box)
        
        self._updating_var = False
        self.legend_x_var.trace_add('write', self.sync_from_var)

    def parse_current_positions(self):
        import re
        val = str(self.legend_x_var.get() or "").strip()
        tokens = re.split(r'[\s,]+', val)
        positions = []
        for t in tokens:
            try:
                positions.append(float(t))
            except ValueError:
                pass
        default_pos = [0.0, 0.3, 0.7]
        while len(positions) < 3:
            positions.append(default_pos[len(positions)])
        return positions[:3]

    def on_slider_changed(self, idx, val):
        if self._updating_var:
            return
        real_val = val / 100.0
        self.val_labels[idx].setText(f"{real_val:.2f}")
        
        v1 = self.sliders[0].value() / 100.0
        v2 = self.sliders[1].value() / 100.0
        v3 = self.sliders[2].value() / 100.0
        
        self._updating_var = True
        try:
            self.legend_x_var.set(f"{v1:.2f}, {v2:.2f}, {v3:.2f}")
            if self.parent_gui and hasattr(self.parent_gui, 'update_legend_only'):
                self.parent_gui.update_legend_only()
        finally:
            self._updating_var = False

    def sync_from_var(self, *args):
        if self._updating_var:
            return
        positions = self.parse_current_positions()
        self._updating_var = True
        try:
            for i in range(3):
                s_val = int(round(positions[i] * 100))
                s_val = max(-50, min(150, s_val))
                if self.sliders[i].value() != s_val:
                    self.sliders[i].setValue(s_val)
                self.val_labels[i].setText(f"{positions[i]:.2f}")
        finally:
            self._updating_var = False

    def reset_defaults(self):
        defaults = [0.0, 0.3, 0.7]
        self._updating_var = True
        try:
            for i in range(3):
                self.sliders[i].setValue(int(round(defaults[i] * 100)))
                self.val_labels[i].setText(f"{defaults[i]:.2f}")
            self.legend_x_var.set("0, 0.3, 0.7")
            if self.parent_gui and hasattr(self.parent_gui, 'update_legend_only'):
                self.parent_gui.update_legend_only()
        finally:
            self._updating_var = False

class CanvasResizeFilter(QObject):
    def __init__(self, gui):
        super().__init__()
        self.gui = gui

    def eventFilter(self, obj, event):
        return super().eventFilter(obj, event)

class PrependFileHandler(logging.Handler):
    """自定义日志处理器：将每条新日志写入文件第一行（最新记录始终置顶）"""
    def __init__(self, filename, encoding='utf-8', max_lines=2000):
        super().__init__()
        self.filename = filename
        self.encoding = encoding
        self.max_lines = max_lines

    def emit(self, record):
        try:
            msg = self.format(record) + '\n'
            self.acquire()
            try:
                old_lines = []
                if os.path.exists(self.filename):
                    with open(self.filename, 'r', encoding=self.encoding, errors='replace') as f:
                        old_lines = f.readlines()
                if self.max_lines and len(old_lines) >= self.max_lines:
                    old_lines = old_lines[:self.max_lines - 1]
                with open(self.filename, 'w', encoding=self.encoding) as f:
                    f.write(msg)
                    f.writelines(old_lines)
            finally:
                self.release()
        except Exception:
            self.handleError(record)


class PlotterGUI(QMainWindow, DataLoaderMixin, BatteryMathMixin, PlotEngineMixin, ExcelExporterMixin, SettingsMixin, SimulationMixin, FVM3DMixin, PeukertMixin, NormModelMixin, HGPMixin):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"DataPlot v{APP_VERSION}")
        
        for rel_ico in (os.path.join('SVG', 'BatteryData.ico'), os.path.join('SVG', 'icon.ico'), 'icon.ico'):
            icon_path = resource_path(rel_ico)
            if os.path.exists(icon_path):
                self.setWindowIcon(QIcon(icon_path))
                break
            
        self.result_df = None
        self.CHUNK_SIZE = 100000
        self.msg_queue = queue.Queue()
        
        script_dir = os.path.dirname(os.path.abspath(__file__))
        log_path = os.path.join(script_dir, 'DataPlot.log')
        # 设置日志（UTF-8 编码，每条新日志写入第一行，最新记录置顶）
        prepend_handler = PrependFileHandler(log_path, encoding='utf-8', max_lines=2000)
        prepend_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        logging.basicConfig(
            handlers=[prepend_handler],
            level=logging.INFO,
            force=True
        )
        self.logger = logging.getLogger('DataPlot')
        
        # 定义线型选项
        self.line_styles_dict = {
            '实线': '-',
            '虚线': '--',
            '点线': ':',
            '点划线': '-.',
            '无': 'None',
            '混合': '混合'
        }
        
        # 定义标记选项
        self.marker_styles_dict = {
            '无': None,
            'o (圆点)': 'o',
            's (方块)': 's',
            '^ (三角)': '^',
            'x (叉号)': 'x',
            '* (星号)': '*',
            '+ (加号)': '+',
            'd (菱形)': 'd',
            'v (倒三角)': 'v',
            '混合': '混合'
        }
        
        self.mixed_line_styles_list = ['-', '--', ':', '-.']
        self.mixed_markers_list = ['o', 's', '^', 'x', '*', '+', 'd', 'v']

        self.line_styles = []
        self.color_schemes = []
        self.markers = []
        self.marker_size_var = Var("5")
        self.markevery_var = Var("1")
        
        self.version = APP_VERSION
        self._update_timer = None
        self._last_plot_time = 0
        self._is_loading_settings = False
        self._is_syncing_x = False
        
        # Initialize Variables using Var wrapper
        self.auto_downsample = Var(True)
        self.max_plot_points = Var("None")
        self.legend_font_size = Var("18")
        self.legend_cols = Var("1")
        self.x_settings = []
        for i in range(3):
            self.x_settings.append({
                'col': Var(""),
                'min': Var(""),
                'max': Var(""),
                'title': Var("Time/s"),
                'title_visible': Var(True)
            })
        self.x_min_var = self.x_settings[0]['min']
        self.x_max_var = self.x_settings[0]['max']
        
        self.file_type = Var("raw")
        self.file_path = Var("")
        self.sheet_name = Var("")
        self.merge_sheets_var = Var(False)
        self.skip_rows_var = Var("3")
        self.start_skip_var = Var("8")
        self.start_row = Var("1")
        
        self.cycle_col = Var("")
        self.step_col = Var("")
        self.time_col = Var("")
        self.voltage_col = Var("")
        self.current_col = Var("")
        self.cycle_compare_var = Var(False)
        self.cycle_compare_range_var = Var("1, max, 10")
        self.time_step_var = Var("10")
        self.filter_type_var = Var("无")
        self.filter_window_var = Var("15")
        self.sg_poly_var = Var("2")
        self.compare_x_var = Var("循环时间（计算）")
        self.current_compare_type = Var("regular")
        self.cc_polarity_var = Var("正")
        self.dqdv_min_var = Var("")
        self.dqdv_max_var = Var("")
        self.dqdv_title_var = Var("")
        self.dqdv_vmin_var = Var("")
        self.dqdv_vmax_var = Var("")
        self.dqdv_npts_var = Var("100")
        self.dqdv_stat_var = Var("None")
        self.dqdv_mode_var = Var("去重")
        self.voltage_scale_var = Var("1")
        self.current_scale_var = Var("1")
        self.x_axis = self.x_settings[0]['col']
        
        self.cycle_filter = Var("全部")
        self.step_filter = Var("全部")
        self.time_filter_min_var = Var("")
        self.time_filter_max_var = Var("")
        self.time_filter_mode_var = Var("区间内")
        
        self.font_family = Var("Microsoft YaHei")
        self.legend_y = Var("1.02")
        self.legend_x_positions_str = Var("0, 0.3, 0.7")
        self.legend_visible = Var(True)
        self.font_size = Var("18")
        self.frame_width = Var("1.5")
        self.line_width = Var("1.5")
        
        # Settings Panel Font & Layout
        self.panel_font_family = Var("Microsoft YaHei")
        self.panel_font_size = Var("13")
        self.panel_width_var = Var("560")
        self.canvas_width_var = Var("1000")
        self.win_height_pct_var = Var("0.85")
        self.canvas_bg_var = Var("默认(白色)")
        
        # Advanced margin variables
        self.adv_left_margin_mult = Var("4.5")
        self.adv_left_margin_min_px = Var("80")
        self.adv_left_margin_min_pct = Var("0.08")
        self.adv_label_pad_var = Var("10")
        
        self.adv_y3_margin_mult = Var("9.5")
        self.adv_y3_margin_min_px = Var("170")
        self.adv_y3_max_right_pct = Var("0.8")
        
        self.adv_y2_margin_mult = Var("4.0")
        self.adv_y2_margin_min_px = Var("75")
        self.adv_y2_max_right_pct = Var("0.9")
        
        self.adv_y1_margin_mult = Var("1.5")
        self.adv_y1_margin_min_px = Var("20")
        self.adv_y1_max_right_pct = Var("0.97")
        
        self.y_settings = []
        default_y_configs = [
            {'min': '20', 'max': '60', 'title': 'Temperature/℃'},
            {'min': '20', 'max': '60', 'title': 'Temperature/℃'},
            {'min': '0', 'max': '150', 'title': 'HeatingPower/W'}
        ]
        for i in range(3):
            config = default_y_configs[i]
            settings = {
                'min': Var(config['min']),
                'max': Var(config['max']),
                'title': Var(config['title']),
                'title_visible': Var(True)
            }
            self.y_settings.append(settings)

        self.init_ui()
        self.load_settings()
        QTimer.singleShot(0, self.apply_loaded_panel_and_canvas_width)
        self._last_file_type = self.file_type.get()
        
        self.update_file_type()
        self.update_font_and_plot()
        
        # Connect Variable Traces
        self.font_family.trace_add('write', lambda *args: self.update_font_and_plot())
        self.font_size.trace_add('write', lambda *args: self.update_font_and_plot())
        self.panel_font_family.trace_add('write', lambda *args: self.update_panel_font())
        self.panel_font_size.trace_add('write', lambda *args: self.update_panel_font())
        self.legend_y.trace_add('write', lambda *args: self.update_legend_only())
        self.legend_x_positions_str.trace_add('write', lambda *args: self.update_legend_only())
        self.legend_font_size.trace_add('write', lambda *args: self.update_legend_only())
        self.legend_cols.trace_add('write', lambda *args: self.update_legend_only())
        self.compare_x_var.trace_add('write', self.sync_compare_x)
        self.x_axis.trace_add('write', self.sync_regular_x)
        self.current_compare_type.trace_add('write', self.on_compare_type_changed)
        
        QTimer.singleShot(100, self.check_queue)
        self.logger.info("应用程序启动成功")

    def init_ui(self):
        from PySide6.QtWidgets import QApplication
        screen = QApplication.primaryScreen()
        if screen:
            screen_geometry = screen.availableGeometry()
            width = int(screen_geometry.width() * 0.85)
            height = int(screen_geometry.height() * 0.85)
            width = max(1200, min(width, int(screen_geometry.width() * 0.95)))
            height = max(580, min(height, int(screen_geometry.height() * 0.85)))
            self.resize(width, height)
        else:
            self.resize(1280, 680)
        self.setMinimumSize(950, 500)
        
        self.setStyleSheet("""
            QWidget {
                font-family: "Microsoft YaHei", "Segoe UI", Arial;
                font-size: 13px;
                color: #2c3e50;
            }
            QMainWindow {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #cbe5ff, stop:1 #f0f7ff);
            }
            QScrollArea {
                background: transparent;
            }
            QScrollArea > QWidget > QWidget {
                background: transparent;
            }
            QSplitter {
                background: transparent;
            }
            QWidget#controlWidget {
                background: transparent;
            }
            QGroupBox {
                font-weight: bold;
                font-size: 14px;
                border: 1px solid #e2e8f0;
                border-radius: 8px;
                margin-top: 12px;
                padding-top: 14px;
                background-color: #ffffff;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 8px;
                color: #1e293b;
            }
            QGroupBox::indicator {
                width: 14px;
                height: 14px;
            }
            QPushButton {
                background-color: #3b82f6;
                color: white;
                border-radius: 6px;
                border: none;
                padding: 6px 14px;
                font-weight: bold;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: #2563eb;
            }
            QPushButton:pressed {
                background-color: #1d4ed8;
            }
            QPushButton:disabled {
                background-color: #cbd5e1;
                color: #94a3b8;
            }
            QLineEdit, QComboBox {
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                padding: 5px 8px;
                background-color: #ffffff;
                font-size: 13px;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 1px solid #3b82f6;
                outline: none;
            }
            QListWidget {
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                background-color: #ffffff;
                padding: 4px;
            }
            QListWidget::item {
                padding: 1px 6px;
                border-radius: 4px;
            }
            QListWidget::item:selected {
                background-color: #eff6ff;
                color: #2563eb;
            }
            QTextEdit {
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                background-color: #ffffff;
                color: #2c3e50;
                font-family: 'Consolas', 'Fira Code', Monaco, monospace;
                font-size: 14px;
                padding: 8px;
            }
            QScrollBar:vertical {
                border: none;
                background: #f1f5f9;
                width: 8px;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical {
                background: #cbd5e1;
                border-radius: 4px;
            }
            QScrollBar::handle:vertical:hover {
                background: #94a3b8;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                border: none;
                background: none;
            }
            QSlider::groove:horizontal {
                border: none;
                height: 4px;
                background: #cbd5e1;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #3b82f6;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #2563eb;
                border: 2px solid #ffffff;
                width: 14px;
                height: 14px;
                margin-top: -5px;
                margin-bottom: -5px;
                border-radius: 7px;
            }
            QSlider::handle:horizontal:hover {
                background: #1d4ed8;
                width: 16px;
                height: 16px;
                margin-top: -6px;
                margin-bottom: -6px;
                border-radius: 8px;
            }
            QSlider::handle:horizontal:pressed {
                background: #1e40af;
            }
        """)

        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        
        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(10, 10, 10, 10)
        
        splitter = QSplitter(Qt.Horizontal, central_widget)
        self.splitter = splitter
        self.splitter.setCollapsible(0, False)
        self.splitter.setCollapsible(1, False)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.splitterMoved.connect(self.on_splitter_moved)
        main_layout.addWidget(splitter)
        
        # Left Panel (Controls) Scroll Area
        left_scroll = QScrollArea(splitter)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setMinimumWidth(350)
        splitter.addWidget(left_scroll)
        
        control_widget = QWidget()
        control_widget.setObjectName("controlWidget")
        control_widget.setMinimumWidth(340)
        self.control_widget = control_widget
        left_scroll.setWidget(control_widget)
        
        control_layout = QVBoxLayout(control_widget)
        control_layout.setContentsMargins(5, 5, 5, 5)
        
        # 1. File Type Selector
        file_type_groupbox = QGroupBox("文件类型")
        file_type_layout = QHBoxLayout(file_type_groupbox)
        
        self.file_type_group = QButtonGroup(self)
        self.radio_raw = QRadioButton("FLOEFD")
        self.radio_processed = QRadioButton("GENERAL")
        self.radio_battery = QRadioButton("BATTERY")
        self.radio_simulation = QRadioButton("SIMULATION")
        
        file_type_layout.addWidget(self.radio_raw)
        file_type_layout.addWidget(self.radio_processed)
        file_type_layout.addWidget(self.radio_battery)
        file_type_layout.addWidget(self.radio_simulation)
        
        self.file_type_group.addButton(self.radio_raw, 0)
        self.file_type_group.addButton(self.radio_processed, 1)
        self.file_type_group.addButton(self.radio_battery, 2)
        self.file_type_group.addButton(self.radio_simulation, 3)
        
        # Radio Sync
        def on_radio_toggled(btn, checked):
            if checked:
                val = "raw" if btn == self.radio_raw else "processed" if btn == self.radio_processed else "battery" if btn == self.radio_battery else "simulation"
                self.file_type.set(val)
                self.update_file_type()
        
        self.radio_raw.toggled.connect(lambda c: on_radio_toggled(self.radio_raw, c))
        self.radio_processed.toggled.connect(lambda c: on_radio_toggled(self.radio_processed, c))
        self.radio_battery.toggled.connect(lambda c: on_radio_toggled(self.radio_battery, c))
        self.radio_simulation.toggled.connect(lambda c: on_radio_toggled(self.radio_simulation, c))
        
        # Set default selection
        if self.file_type.get() == "raw":
            self.radio_raw.setChecked(True)
        elif self.file_type.get() == "processed":
            self.radio_processed.setChecked(True)
        elif self.file_type.get() == "simulation":
            self.radio_simulation.setChecked(True)
        else:
            self.radio_battery.setChecked(True)
            
        control_layout.addWidget(file_type_groupbox)
        
        # 2. Input Configuration Grid
        self.input_groupbox = QGroupBox("输入配置")
        self.input_groupbox.setCheckable(True)
        self.input_groupbox.setChecked(True)
        input_groupbox = self.input_groupbox
        
        input_content = QWidget()
        input_grid = QGridLayout(input_content)
        input_grid.setContentsMargins(0, 5, 0, 0)
        
        input_grid.addWidget(QLabel("文件路径:"), 0, 0)
        self.file_entry = QLineEdit()
        bind_lineedit(self.file_entry, self.file_path)
        input_grid.addWidget(self.file_entry, 0, 1)
        
        self.browse_btn = QPushButton("浏览")
        self.browse_btn.setFixedWidth(75)
        self.browse_btn.clicked.connect(self.browse_file)
        input_grid.addWidget(self.browse_btn, 0, 2)
        
        input_grid.addWidget(QLabel("表格名称:"), 1, 0)
        
        sheet_container = QWidget()
        sheet_layout = QHBoxLayout(sheet_container)
        sheet_layout.setContentsMargins(0, 0, 0, 0)
        sheet_layout.setSpacing(4)
        
        self.sheet_combo = CustomComboBox()
        bind_combobox(self.sheet_combo, self.sheet_name)
        sheet_layout.addWidget(self.sheet_combo, 1)
        
        self.sheet_select_btn = QPushButton("多选...")
        self.sheet_select_btn.setToolTip("勾选并合并 Excel 中的任意一个或多个 Sheet")
        self.sheet_select_btn.setFixedWidth(70)
        self.sheet_select_btn.clicked.connect(self.open_multi_sheet_dialog)
        sheet_layout.addWidget(self.sheet_select_btn, 0)
        
        self.process_btn = QPushButton("读取")
        self.process_btn.setFixedWidth(60)
        self.process_btn.clicked.connect(self.process_data)
        sheet_layout.addWidget(self.process_btn, 0)
        
        self.floefd_clear_btn = QPushButton("清洗")
        self.floefd_clear_btn.setFixedWidth(60)
        self.floefd_clear_btn.setToolTip("读取指定的 FLOEFD Sheet 并按 SKIP、NULL 清洗数据后保存至 FLOEFD_Plot_Data.xlsx")
        self.floefd_clear_btn.clicked.connect(self.clean_and_export_floefd)
        sheet_layout.addWidget(self.floefd_clear_btn, 0)
        
        input_grid.addWidget(sheet_container, 1, 1, 1, 2)
        
        # Row 2: Sub-parameters (IniRow, SKIP, NULL, 数据上限)
        sub_param_widget = QWidget()
        sub_param_layout = QHBoxLayout(sub_param_widget)
        sub_param_layout.setContentsMargins(0, 0, 0, 0)
        sub_param_layout.setSpacing(4)
        
        sub_param_layout.addWidget(QLabel("IniRow:"))
        self.start_row_entry = QLineEdit()
        self.start_row_entry.setMinimumWidth(35)
        bind_lineedit(self.start_row_entry, self.start_row)
        sub_param_layout.addWidget(self.start_row_entry, 1)
        
        self.skip_label = QLabel("SKIP:")
        self.skip_entry = QLineEdit()
        self.skip_entry.setMinimumWidth(35)
        bind_lineedit(self.skip_entry, self.skip_rows_var)
        sub_param_layout.addWidget(self.skip_label)
        sub_param_layout.addWidget(self.skip_entry, 1)
        
        self.null_label = QLabel("NULL:")
        self.null_entry = QLineEdit()
        self.null_entry.setMinimumWidth(35)
        bind_lineedit(self.null_entry, self.start_skip_var)
        sub_param_layout.addWidget(self.null_label)
        sub_param_layout.addWidget(self.null_entry, 1)
        
        # Add "数据上限" next to NULL
        self.max_plot_points_label = QLabel("上限:")
        self.max_plot_points_combo = CustomComboBox()
        self.max_plot_points_combo.addItems(["5e4", "10e4", "20e4", "50e4", "100e4", "None"])
        self.max_plot_points_combo.setMinimumWidth(75)
        bind_combobox(self.max_plot_points_combo, self.max_plot_points)
        self.max_plot_points_combo.currentIndexChanged.connect(lambda: self.update_plot())
        sub_param_layout.addWidget(self.max_plot_points_label)
        sub_param_layout.addWidget(self.max_plot_points_combo, 1)
        
        input_grid.addWidget(sub_param_widget, 2, 0, 1, 2)
        
        self.csv2xlsx_btn = QPushButton("csv2xls")
        self.csv2xlsx_btn.setFixedWidth(75)
        self.csv2xlsx_btn.clicked.connect(self.convert_csv_to_xlsx)
        input_grid.addWidget(self.csv2xlsx_btn, 2, 2)
        
        input_box_lay = QVBoxLayout(input_groupbox)
        input_box_lay.setContentsMargins(10, 0, 10, 10)
        input_box_lay.addWidget(input_content)
        input_groupbox.toggled.connect(input_content.setVisible)
        
        control_layout.addWidget(input_groupbox)
        
        # 3. Battery Data Configuration GroupBox
        self.battery_filter_frame = QGroupBox("电池数据配置")
        self.battery_filter_frame.setCheckable(True)
        self.battery_filter_frame.setChecked(True)
        
        battery_content = QWidget()
        battery_grid = QGridLayout(battery_content)
        battery_grid.setContentsMargins(0, 5, 0, 0)
        battery_grid.setColumnStretch(0, 0)
        battery_grid.setColumnStretch(1, 0)
        battery_grid.setColumnStretch(2, 0)
        battery_grid.setColumnStretch(3, 0)
        battery_grid.setColumnStretch(4, 0)
        battery_grid.setColumnStretch(5, 1)
        
        # Row 0: Voltage Column, Current Column, Scale
        battery_grid.addWidget(QLabel("电压列:"), 0, 0)
        self.voltage_col_combo = CustomComboBox()
        self.voltage_col_combo.setMinimumWidth(88)
        self.voltage_col_combo.setMaximumWidth(108)
        bind_combobox(self.voltage_col_combo, self.voltage_col)
        self.voltage_col_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        battery_grid.addWidget(self.voltage_col_combo, 0, 1)
        
        battery_grid.addWidget(QLabel("电流列:"), 0, 2)
        self.current_col_combo = CustomComboBox()
        self.current_col_combo.setMinimumWidth(88)
        self.current_col_combo.setMaximumWidth(108)
        bind_combobox(self.current_col_combo, self.current_col)
        self.current_col_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        battery_grid.addWidget(self.current_col_combo, 0, 3)
        
        battery_grid.addWidget(QLabel("比例因子:"), 0, 4)
        scale_widget = QWidget()
        scale_layout = QHBoxLayout(scale_widget)
        scale_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout.setSpacing(4)
        scale_layout.setAlignment(Qt.AlignLeft)
        
        self.voltage_scale_entry = QLineEdit()
        self.voltage_scale_entry.setFixedWidth(45)
        bind_lineedit(self.voltage_scale_entry, self.voltage_scale_var)
        self.voltage_scale_entry.textChanged.connect(lambda: self.delayed_update())
        self.voltage_scale_entry.returnPressed.connect(lambda: self.delayed_update())
        
        self.current_scale_entry = QLineEdit()
        self.current_scale_entry.setFixedWidth(45)
        bind_lineedit(self.current_scale_entry, self.current_scale_var)
        self.current_scale_entry.textChanged.connect(lambda: self.delayed_update())
        self.current_scale_entry.returnPressed.connect(lambda: self.delayed_update())
        
        scale_layout.addWidget(self.voltage_scale_entry)
        scale_layout.addWidget(QLabel("/"))
        scale_layout.addWidget(self.current_scale_entry)
        scale_layout.addStretch()
        battery_grid.addWidget(scale_widget, 0, 5)

        # Row 1: Cycle Column, Step Column, Time Column
        battery_grid.addWidget(QLabel("循环列:"), 1, 0)
        self.cycle_col_combo = CustomComboBox()
        self.cycle_col_combo.setMinimumWidth(88)
        self.cycle_col_combo.setMaximumWidth(108)
        bind_combobox(self.cycle_col_combo, self.cycle_col)
        self.cycle_col_combo.currentIndexChanged.connect(self.on_cycle_col_changed)
        battery_grid.addWidget(self.cycle_col_combo, 1, 1)
        
        battery_grid.addWidget(QLabel("工步列:"), 1, 2)
        self.step_col_combo = CustomComboBox()
        self.step_col_combo.setMinimumWidth(88)
        self.step_col_combo.setMaximumWidth(108)
        bind_combobox(self.step_col_combo, self.step_col)
        self.step_col_combo.currentIndexChanged.connect(self.on_step_col_changed)
        battery_grid.addWidget(self.step_col_combo, 1, 3)
        
        battery_grid.addWidget(QLabel("时间列:"), 1, 4)
        self.time_col_combo = CustomComboBox()
        bind_combobox(self.time_col_combo, self.time_col)
        self.time_col_combo.currentIndexChanged.connect(self.on_time_col_changed)
        battery_grid.addWidget(self.time_col_combo, 1, 5)
        
        # Row 2: Cycle Filter, Step Filter
        battery_grid.addWidget(QLabel("循环筛选:"), 2, 0)
        self.cycle_filter_combo = CustomComboBox()
        self.cycle_filter_combo.setMinimumWidth(88)
        self.cycle_filter_combo.setMaximumWidth(108)
        bind_combobox(self.cycle_filter_combo, self.cycle_filter)
        self.cycle_filter_combo.currentIndexChanged.connect(lambda: self.on_cycle_filter_changed())
        battery_grid.addWidget(self.cycle_filter_combo, 2, 1)
        
        battery_grid.addWidget(QLabel("工步筛选:"), 2, 2)
        self.step_filter_combo = CustomComboBox()
        self.step_filter_combo.setMinimumWidth(88)
        self.step_filter_combo.setMaximumWidth(108)
        bind_combobox(self.step_filter_combo, self.step_filter)
        self.step_filter_combo.currentIndexChanged.connect(lambda: self.on_step_filter_changed())
        battery_grid.addWidget(self.step_filter_combo, 2, 3)

        # Row 2, Col 4-5: 时间筛选 (tmin ~ tmax 与模式选择)
        battery_grid.addWidget(QLabel("时间筛选:"), 2, 4)
        time_filter_widget = QWidget()
        time_filter_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        time_filter_lay = QHBoxLayout(time_filter_widget)
        time_filter_lay.setContentsMargins(0, 0, 0, 0)
        time_filter_lay.setSpacing(2)

        self.time_filter_min_entry = QLineEdit()
        self.time_filter_min_entry.setPlaceholderText("tmin")
        self.time_filter_min_entry.setToolTip("最小时间/s（工步选具体时为工步时长，选全部时为循环时长）")
        self.time_filter_min_entry.setMinimumWidth(42)
        self.time_filter_min_entry.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        bind_lineedit(self.time_filter_min_entry, self.time_filter_min_var)
        self.time_filter_min_entry.textChanged.connect(lambda: self.delayed_update())
        self.time_filter_min_entry.returnPressed.connect(lambda: self.delayed_update())
        time_filter_lay.addWidget(self.time_filter_min_entry, 1)

        time_filter_lay.addWidget(QLabel("~"), 0)

        self.time_filter_max_entry = QLineEdit()
        self.time_filter_max_entry.setPlaceholderText("tmax")
        self.time_filter_max_entry.setToolTip("最大时间/s（工步选具体时为工步时长，选全部时为循环时长）")
        self.time_filter_max_entry.setMinimumWidth(42)
        self.time_filter_max_entry.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        bind_lineedit(self.time_filter_max_entry, self.time_filter_max_var)
        self.time_filter_max_entry.textChanged.connect(lambda: self.delayed_update())
        self.time_filter_max_entry.returnPressed.connect(lambda: self.delayed_update())
        time_filter_lay.addWidget(self.time_filter_max_entry, 1)

        self.time_filter_mode_combo = CustomComboBox()
        self.time_filter_mode_combo.addItems(["区间内", "< tmin", "> tmax", "区间外"])
        bind_combobox(self.time_filter_mode_combo, self.time_filter_mode_var)
        self.time_filter_mode_combo.setToolTip("时间筛选模式：区间内(tmin~tmax)、小于tmin、大于tmax、区间外(反向)")
        self.time_filter_mode_combo.setFixedWidth(76)
        self.time_filter_mode_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        time_filter_lay.addWidget(self.time_filter_mode_combo, 0)

        battery_grid.addWidget(time_filter_widget, 2, 5)
        
        battery_box_lay = QVBoxLayout(self.battery_filter_frame)
        battery_box_lay.setContentsMargins(10, 0, 10, 10)
        battery_box_lay.addWidget(battery_content)
        self.battery_filter_frame.toggled.connect(battery_content.setVisible)
        
        control_layout.addWidget(self.battery_filter_frame)
        
        # 4. Cycle Compare Configuration GroupBox
        self.cycle_compare_frame = QGroupBox("启用循环对比")
        self.cycle_compare_frame.setCheckable(True)
        self.cycle_compare_frame.setChecked(bool(self.cycle_compare_var.get()))
        
        compare_content = QWidget()
        compare_content.setVisible(self.cycle_compare_frame.isChecked())
        compare_grid = QGridLayout(compare_content)
        compare_grid.setContentsMargins(0, 5, 0, 0)
        
        compare_grid.addWidget(QLabel("对比范围:"), 0, 0)
        self.cycle_range_entry = QLineEdit()
        bind_lineedit(self.cycle_range_entry, self.cycle_compare_range_var)
        self.cycle_range_entry.returnPressed.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.cycle_range_entry, 0, 1)
        
        compare_grid.addWidget(QLabel("步长(Time):"), 0, 2)
        self.time_step_entry = QLineEdit()
        self.time_step_entry.setFixedWidth(50)
        bind_lineedit(self.time_step_entry, self.time_step_var)
        self.time_step_entry.returnPressed.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.time_step_entry, 0, 3)
        
        compare_grid.addWidget(QLabel("CC极性:"), 0, 4)
        self.cc_polarity_combo = CustomComboBox()
        self.cc_polarity_combo.addItems(["正", "负"])
        bind_combobox(self.cc_polarity_combo, self.cc_polarity_var)
        self.cc_polarity_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.cc_polarity_combo, 0, 5)
        
        compare_grid.addWidget(QLabel("滤波方式:"), 1, 0)
        self.filter_type_combo = CustomComboBox()
        self.filter_type_combo.addItems(["无", "Savitzky-Golay", "移动平均", "中值滤波", "高斯滤波", "指数平滑"])
        bind_combobox(self.filter_type_combo, self.filter_type_var)
        self.filter_type_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.filter_type_combo, 1, 1)
        
        compare_grid.addWidget(QLabel("窗口大小:"), 1, 2)
        self.filter_window_entry = QLineEdit()
        self.filter_window_entry.setFixedWidth(50)
        bind_lineedit(self.filter_window_entry, self.filter_window_var)
        self.filter_window_entry.returnPressed.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.filter_window_entry, 1, 3)
        
        compare_grid.addWidget(QLabel("SG阶数:"), 1, 4)
        self.sg_poly_combo = CustomComboBox()
        self.sg_poly_combo.addItems(["2", "3", "4"])
        bind_combobox(self.sg_poly_combo, self.sg_poly_var)
        self.sg_poly_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.sg_poly_combo, 1, 5)
        
        compare_grid.addWidget(QLabel("循环X轴:"), 2, 0)
        self.compare_x_combo = CustomComboBox()
        bind_combobox(self.compare_x_combo, self.compare_x_var)
        self.compare_x_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        compare_grid.addWidget(self.compare_x_combo, 2, 1)
        
        compare_type_widget = QWidget()
        compare_type_layout = QHBoxLayout(compare_type_widget)
        compare_type_layout.setContentsMargins(0, 0, 0, 0)
        self.compare_type_group = QButtonGroup(self)
        self.radio_regular = QRadioButton("常规对比")
        self.radio_dqdv = QRadioButton("dQ/dV")
        self.radio_dvdq = QRadioButton("dV/dQ")
        compare_type_layout.addWidget(self.radio_regular)
        compare_type_layout.addWidget(self.radio_dqdv)
        compare_type_layout.addWidget(self.radio_dvdq)
        self.compare_type_group.addButton(self.radio_regular, 0)
        self.compare_type_group.addButton(self.radio_dqdv, 1)
        self.compare_type_group.addButton(self.radio_dvdq, 2)
        
        def on_compare_type_toggled(btn, checked):
            if checked:
                val = "regular" if btn == self.radio_regular else "dqdv" if btn == self.radio_dqdv else "dvdq"
                self.current_compare_type.set(val)
                if val == "dqdv":
                    v_col = self.voltage_col.get() if hasattr(self, 'voltage_col') and self.voltage_col.get() else "电压"
                    for idx in range(self.compare_x_combo.count()):
                        txt = self.compare_x_combo.itemText(idx)
                        if "电压" in txt or "voltage" in txt.lower() or txt == v_col:
                            self.compare_x_combo.setCurrentIndex(idx)
                            break
                elif val == "dvdq":
                    for idx in range(self.compare_x_combo.count()):
                        txt = self.compare_x_combo.itemText(idx)
                        if "容量" in txt or "capacity" in txt.lower():
                            self.compare_x_combo.setCurrentIndex(idx)
                            break
                self.on_compare_type_changed()
                self.delayed_update()
        
        self.radio_regular.toggled.connect(lambda c: on_compare_type_toggled(self.radio_regular, c))
        self.radio_dqdv.toggled.connect(lambda c: on_compare_type_toggled(self.radio_dqdv, c))
        self.radio_dvdq.toggled.connect(lambda c: on_compare_type_toggled(self.radio_dvdq, c))
        self.radio_regular.setChecked(True)
        
        compare_grid.addWidget(compare_type_widget, 2, 2, 1, 4)
        
        # Row 3 Y axis inputs
        compare_y_widget = QWidget()
        compare_y_layout = QHBoxLayout(compare_y_widget)
        compare_y_layout.setContentsMargins(0, 0, 0, 0)
        compare_y_layout.setSpacing(4)
        
        lbl_ymin = QLabel("Ymin:")
        lbl_ymin.setFixedWidth(38)
        compare_y_layout.addWidget(lbl_ymin)
        self.dqdv_min_entry = QLineEdit()
        self.dqdv_min_entry.setFixedWidth(55)
        bind_lineedit(self.dqdv_min_entry, self.dqdv_min_var)
        self.dqdv_min_entry.returnPressed.connect(lambda: self.update_plot())
        compare_y_layout.addWidget(self.dqdv_min_entry)
        
        lbl_ymax = QLabel("Ymax:")
        lbl_ymax.setFixedWidth(38)
        compare_y_layout.addWidget(lbl_ymax)
        self.dqdv_max_entry = QLineEdit()
        self.dqdv_max_entry.setFixedWidth(55)
        bind_lineedit(self.dqdv_max_entry, self.dqdv_max_var)
        self.dqdv_max_entry.returnPressed.connect(lambda: self.update_plot())
        compare_y_layout.addWidget(self.dqdv_max_entry)
        
        lbl_compare_title = QLabel("标题:")
        lbl_compare_title.setFixedWidth(42)
        compare_y_layout.addWidget(lbl_compare_title)
        self.dqdv_title_entry = QLineEdit()
        self.dqdv_title_entry.setFixedWidth(123)
        bind_lineedit(self.dqdv_title_entry, self.dqdv_title_var)
        self.dqdv_title_entry.returnPressed.connect(lambda: self.update_plot())
        compare_y_layout.addWidget(self.dqdv_title_entry)
        
        self.compare_apply_btn = QPushButton("应用")
        self.compare_apply_btn.setFixedWidth(68)
        self.compare_apply_btn.clicked.connect(self.update_plot)
        compare_y_layout.addWidget(self.compare_apply_btn)
        
        compare_grid.addWidget(QLabel("循环Y轴:"), 3, 0)
        compare_grid.addWidget(compare_y_widget, 3, 1, 1, 5)

        # Row 4 dQ/dV sampling grid & stat inputs (Vmin, Vmax, Npts, Stat)
        dqdv_grid_widget = QWidget()
        dqdv_grid_layout = QHBoxLayout(dqdv_grid_widget)
        dqdv_grid_layout.setContentsMargins(0, 0, 0, 0)
        dqdv_grid_layout.setSpacing(4)

        lbl_vmin = QLabel("Vmin:")
        lbl_vmin.setFixedWidth(38)
        dqdv_grid_layout.addWidget(lbl_vmin)
        self.dqdv_vmin_entry = QLineEdit()
        self.dqdv_vmin_entry.setFixedWidth(55)
        self.dqdv_vmin_entry.setPlaceholderText("默认")
        bind_lineedit(self.dqdv_vmin_entry, self.dqdv_vmin_var)
        self.dqdv_vmin_entry.returnPressed.connect(lambda: self.update_plot())
        dqdv_grid_layout.addWidget(self.dqdv_vmin_entry)

        lbl_vmax = QLabel("Vmax:")
        lbl_vmax.setFixedWidth(38)
        dqdv_grid_layout.addWidget(lbl_vmax)
        self.dqdv_vmax_entry = QLineEdit()
        self.dqdv_vmax_entry.setFixedWidth(55)
        self.dqdv_vmax_entry.setPlaceholderText("默认")
        bind_lineedit(self.dqdv_vmax_entry, self.dqdv_vmax_var)
        self.dqdv_vmax_entry.returnPressed.connect(lambda: self.update_plot())
        dqdv_grid_layout.addWidget(self.dqdv_vmax_entry)

        lbl_sample = QLabel("采样点:")
        lbl_sample.setFixedWidth(42)
        dqdv_grid_layout.addWidget(lbl_sample)
        
        self.dqdv_mode_combo = CustomComboBox()
        self.dqdv_mode_combo.addItems(["去重", "原始", "对比"])
        self.dqdv_mode_combo.setFixedWidth(64)
        bind_combobox(self.dqdv_mode_combo, self.dqdv_mode_var)
        self.dqdv_mode_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        dqdv_grid_layout.addWidget(self.dqdv_mode_combo)

        self.dqdv_npts_entry = QLineEdit()
        self.dqdv_npts_entry.setFixedWidth(55)
        bind_lineedit(self.dqdv_npts_entry, self.dqdv_npts_var)
        self.dqdv_npts_entry.returnPressed.connect(lambda: self.update_plot())
        dqdv_grid_layout.addWidget(self.dqdv_npts_entry)

        self.dqdv_stat_combo = CustomComboBox()
        self.dqdv_stat_combo.addItems(["None", "均值", "方差"])
        self.dqdv_stat_combo.setFixedWidth(68)
        bind_combobox(self.dqdv_stat_combo, self.dqdv_stat_var)
        self.dqdv_stat_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        dqdv_grid_layout.addWidget(self.dqdv_stat_combo)

        compare_grid.addWidget(QLabel("dQ/dV配置:"), 4, 0)
        compare_grid.addWidget(dqdv_grid_widget, 4, 1, 1, 5)
        
        compare_box_lay = QVBoxLayout(self.cycle_compare_frame)
        compare_box_lay.setContentsMargins(10, 0, 10, 10)
        compare_box_lay.addWidget(compare_content)
        
        def on_compare_group_toggled(checked):
            if self.cycle_compare_var.get() != checked:
                self.cycle_compare_var.set(checked)
            compare_content.setVisible(checked)
            self.on_cycle_compare_toggle()

        self.cycle_compare_frame.toggled.connect(on_compare_group_toggled)
        self.cycle_compare_var.trace_add('write', lambda *args: self.cycle_compare_frame.setChecked(bool(self.cycle_compare_var.get())))
        
        control_layout.addWidget(self.cycle_compare_frame)
        
        # 5. Plot Frame (direct layout inside left layout, collapsible)
        self.plot_frame = QGroupBox("绘图选项")
        self.plot_frame.setCheckable(True)
        self.plot_frame.setChecked(True)
        
        plot_content = QWidget()
        plot_layout = QVBoxLayout(plot_content)
        plot_layout.setContentsMargins(0, 5, 0, 0)

        # Simulation-to-General quick switcher bar (shown only when imported from Simulation)
        self.gen_sim_bar = QWidget()
        gen_sim_lay = QHBoxLayout(self.gen_sim_bar)
        gen_sim_lay.setContentsMargins(2, 0, 2, 4)
        gen_sim_lay.setSpacing(6)
        gen_sim_lay.addWidget(QLabel("模式选择:"))
        self.gen_sim_mode_combo = CustomComboBox()
        self.gen_sim_mode_combo.currentIndexChanged.connect(self._on_gen_sim_mode_changed)
        gen_sim_lay.addWidget(self.gen_sim_mode_combo, 1)
        gen_sim_lay.addWidget(QLabel("绘图选择:"))
        self.gen_sim_view_combo = CustomComboBox()
        self.gen_sim_view_combo.currentIndexChanged.connect(self._on_gen_sim_view_changed)
        gen_sim_lay.addWidget(self.gen_sim_view_combo, 1)
        self.gen_sim_bar.setVisible(False)
        self._gen_sim_active = False
        plot_layout.addWidget(self.gen_sim_bar)
        
        # X Axis selection & bounds (optimized to a single horizontal layout)
        x_axis_widget = QWidget()
        self.x_axis_widget = x_axis_widget
        x_axis_layout = QHBoxLayout(x_axis_widget)
        x_axis_layout.setContentsMargins(2, 0, 2, 0)
        x_axis_layout.setSpacing(6)
        
        lbl_x = QLabel("X轴:")
        lbl_x.setFixedWidth(24)
        x_axis_layout.addWidget(lbl_x)
        self.x_combo = CustomComboBox()
        self.x_combo.setFixedWidth(113)
        bind_combobox(self.x_combo, self.x_axis)
        self.x_combo.currentIndexChanged.connect(lambda: self.delayed_update())
        x_axis_layout.addWidget(self.x_combo)
        
        lbl_min = QLabel("Min:")
        lbl_min.setFixedWidth(32)
        x_axis_layout.addWidget(lbl_min)
        self.x_min_entry = QLineEdit()
        bind_lineedit(self.x_min_entry, self.x_min_var)
        self.x_min_entry.returnPressed.connect(lambda: self.update_plot())
        x_axis_layout.addWidget(self.x_min_entry, 1)
        
        lbl_max = QLabel("Max:")
        lbl_max.setFixedWidth(32)
        x_axis_layout.addWidget(lbl_max)
        self.x_max_entry = QLineEdit()
        bind_lineedit(self.x_max_entry, self.x_max_var)
        self.x_max_entry.returnPressed.connect(lambda: self.update_plot())
        x_axis_layout.addWidget(self.x_max_entry, 1)
        
        lbl_title = QLabel("标题:")
        lbl_title.setFixedWidth(32)
        x_axis_layout.addWidget(lbl_title)
        self.x_title = QLineEdit("Time/s")
        bind_lineedit(self.x_title, self.x_settings[0]['title'])
        self.x_title.textChanged.connect(lambda: self.delayed_update())
        self.x_title.returnPressed.connect(lambda: self.update_plot())
        x_axis_layout.addWidget(self.x_title, 1)
        
        plot_layout.addWidget(x_axis_widget)
        
        # Y Axis list boxes
        y_axis_widget = QWidget()
        y_axis_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        y_axis_layout = QHBoxLayout(y_axis_widget)
        y_axis_layout.setContentsMargins(0, 0, 0, 0)
        
        self.y_listboxes = []
        self.y_filter_entries = []
        self.y_selections = [[], [], []]
        self.x_combos = []
        self.x_combo_widgets = []
        
        for i in range(3):
            pane = QWidget()
            pane.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
            pane_lay = QVBoxLayout(pane)
            pane_lay.setContentsMargins(2, 2, 2, 2)
            
            # X{i+1} dropdown (for General mode)
            x_pane = QWidget()
            x_lay = QHBoxLayout(x_pane)
            x_lay.setContentsMargins(0, 0, 0, 2)
            x_lay.setSpacing(4)
            x_lbl = QLabel(f"X{i+1}:")
            x_lbl.setFixedWidth(24)
            x_lay.addWidget(x_lbl)
            
            x_combo = CustomComboBox()
            bind_combobox(x_combo, self.x_settings[i]['col'])
            x_combo.currentIndexChanged.connect(lambda: self.delayed_update())
            x_lay.addWidget(x_combo)
            pane_lay.addWidget(x_pane)
            self.x_combos.append(x_combo)
            self.x_combo_widgets.append(x_pane)
            
            header_lay = QHBoxLayout()
            header_lay.setContentsMargins(0, 0, 0, 0)
            lbl = QLabel(f"Y{i+1}:")
            lbl.setFixedWidth(24)
            header_lay.addWidget(lbl)

            filter_entry = QLineEdit()
            filter_entry.setPlaceholderText("筛选(!排除)")
            filter_entry.setToolTip("输入关键词筛选列名；支持空格多条件及 !排除（例如: 25 !Test 表示含25且不含Test）")
            filter_entry.textChanged.connect(lambda text, idx=i: self.filter_y_listbox(idx, text))
            header_lay.addWidget(filter_entry)
            self.y_filter_entries.append(filter_entry)

            pane_lay.addLayout(header_lay)
            
            listbox = CustomListWidget()
            listbox.bind('<<ListboxSelect>>', self.on_selection_change)
            listbox.setMinimumHeight(100)
            listbox.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
            pane_lay.addWidget(listbox)
            self.y_listboxes.append(listbox)
            y_axis_layout.addWidget(pane, 3) # Stretch factor 3 for listbox columns
            
        y_buttons_widget = QWidget()
        y_buttons_lay = QVBoxLayout(y_buttons_widget)
        y_buttons_lay.setContentsMargins(0, 0, 0, 0)
        
        self.clear_btn = QPushButton("清除")
        self.clear_btn.setFixedWidth(60)
        self.clear_btn.clicked.connect(self.clear_all_selections)
        y_buttons_lay.addWidget(self.clear_btn)
        
        self.select_all_btn = QPushButton("全选")
        self.select_all_btn.setFixedWidth(60)
        self.select_all_btn.clicked.connect(self.select_all_y)
        y_buttons_lay.addWidget(self.select_all_btn)
        
        self.plot_btn = QPushButton("绘制")
        self.plot_btn.setFixedWidth(60)
        self.plot_btn.clicked.connect(self.delayed_update)
        y_buttons_lay.addWidget(self.plot_btn)
        
        self.save_btn = QPushButton("保存")
        self.save_btn.setFixedWidth(60)
        self.save_btn.clicked.connect(self.save_plot_data)
        y_buttons_lay.addWidget(self.save_btn)
        
        y_axis_layout.addWidget(y_buttons_widget, 1) # Stretch factor 1 for button column
        plot_layout.addWidget(y_axis_widget)
        
        # Y Range Configuration (Collapsible)
        y_range_groupbox = QGroupBox("坐标轴范围")
        y_range_groupbox.setCheckable(True)
        y_range_groupbox.setChecked(True)
        
        y_range_content = QWidget()
        y_range_content_lay = QGridLayout(y_range_content)
        y_range_content_lay.setContentsMargins(0, 5, 0, 0)

        def create_title_visibility_btn(var, axis_type='y', axis_idx=0):
            btn = QPushButton("显示")
            btn.setFixedWidth(46)
            btn.setFixedHeight(26)
            btn.setCheckable(True)
            btn.setChecked(bool(var.get()))
            
            def update_style(checked):
                btn.setText("显示" if checked else "隐藏")
                if checked:
                    btn.setStyleSheet("""
                        QPushButton {
                            background-color: #3b82f6;
                            color: white;
                            border: none;
                            border-radius: 4px;
                            font-size: 12px;
                            font-weight: normal;
                            padding: 0;
                        }
                        QPushButton:hover {
                            background-color: #2563eb;
                        }
                    """)
                    btn.setToolTip("标题当前已显示，点击可隐藏")
                else:
                    btn.setStyleSheet("""
                        QPushButton {
                            background-color: #f1f5f9;
                            color: #94a3b8;
                            border: 1px solid #cbd5e1;
                            border-radius: 4px;
                            font-size: 12px;
                            font-weight: normal;
                            padding: 0;
                        }
                        QPushButton:hover {
                            background-color: #e2e8f0;
                        }
                    """)
                    btn.setToolTip("标题当前已隐藏，点击可显示")
                    
            def on_clicked():
                new_val = not bool(var.get())
                var.set(new_val)
                
            def on_var_changed(*args):
                val = bool(var.get())
                btn.blockSignals(True)
                btn.setChecked(val)
                update_style(val)
                btn.blockSignals(False)
                if axis_type == 'y':
                    self.update_y_axis(axis_idx)
                else:
                    self.delayed_update()
                    
            btn.clicked.connect(on_clicked)
            var.trace_add('write', on_var_changed)
            update_style(bool(var.get()))
            return btn
        
        self.x_range_row_widgets = []
        self.x_title_vis_btns = []
        self.y_title_vis_btns = []
        for i in range(3):
            row_x = i * 2
            row_y = i * 2 + 1
            
            # X{i+1} 范围行
            lbl_x_min = QLabel(f"X{i+1}轴范围 Min:")
            xmin_entry = QLineEdit()
            xmin_entry.setFixedWidth(50)
            bind_lineedit(xmin_entry, self.x_settings[i]['min'])
            
            lbl_x_max = QLabel("Max:")
            xmax_entry = QLineEdit()
            xmax_entry.setFixedWidth(50)
            bind_lineedit(xmax_entry, self.x_settings[i]['max'])
            
            lbl_x_title = QLabel("标题:")
            xtitle_entry = QLineEdit()
            bind_lineedit(xtitle_entry, self.x_settings[i]['title'])

            btn_x_vis = create_title_visibility_btn(self.x_settings[i]['title_visible'], axis_type='x', axis_idx=i)
            
            y_range_content_lay.addWidget(lbl_x_min, row_x, 0)
            y_range_content_lay.addWidget(xmin_entry, row_x, 1)
            y_range_content_lay.addWidget(lbl_x_max, row_x, 2)
            y_range_content_lay.addWidget(xmax_entry, row_x, 3)
            y_range_content_lay.addWidget(lbl_x_title, row_x, 4)
            y_range_content_lay.addWidget(xtitle_entry, row_x, 5)
            y_range_content_lay.addWidget(btn_x_vis, row_x, 6)
            
            self.x_range_row_widgets.extend([lbl_x_min, xmin_entry, lbl_x_max, xmax_entry, lbl_x_title, xtitle_entry, btn_x_vis])
            self.x_title_vis_btns.append(btn_x_vis)
            
            self.x_settings[i]['min'].trace_add('write', lambda *args, axis=i: self.delayed_update())
            self.x_settings[i]['max'].trace_add('write', lambda *args, axis=i: self.delayed_update())
            self.x_settings[i]['title'].trace_add('write', lambda *args, axis=i: self.delayed_update())
            
            # Y{i+1} 范围行
            lbl_y_min = QLabel(f"Y{i+1}轴范围 Min:")
            ymin_entry = QLineEdit()
            ymin_entry.setFixedWidth(50)
            bind_lineedit(ymin_entry, self.y_settings[i]['min'])
            
            lbl_y_max = QLabel("Max:")
            ymax_entry = QLineEdit()
            ymax_entry.setFixedWidth(50)
            bind_lineedit(ymax_entry, self.y_settings[i]['max'])
            
            lbl_y_title = QLabel("标题:")
            ytitle_entry = QLineEdit()
            bind_lineedit(ytitle_entry, self.y_settings[i]['title'])

            btn_y_vis = create_title_visibility_btn(self.y_settings[i]['title_visible'], axis_type='y', axis_idx=i)
            
            y_range_content_lay.addWidget(lbl_y_min, row_y, 0)
            y_range_content_lay.addWidget(ymin_entry, row_y, 1)
            y_range_content_lay.addWidget(lbl_y_max, row_y, 2)
            y_range_content_lay.addWidget(ymax_entry, row_y, 3)
            y_range_content_lay.addWidget(lbl_y_title, row_y, 4)
            y_range_content_lay.addWidget(ytitle_entry, row_y, 5)
            y_range_content_lay.addWidget(btn_y_vis, row_y, 6)
            self.y_title_vis_btns.append(btn_y_vis)
            
            self.y_settings[i]['min'].trace_add('write', lambda *args, axis=i: self.update_y_axis(axis))
            self.y_settings[i]['max'].trace_add('write', lambda *args, axis=i: self.update_y_axis(axis))
            self.y_settings[i]['title'].trace_add('write', lambda *args, axis=i: self.update_y_axis(axis))
            
        y_range_box_lay = QVBoxLayout(y_range_groupbox)
        y_range_box_lay.setContentsMargins(10, 0, 10, 10)
        y_range_box_lay.addWidget(y_range_content)
        y_range_groupbox.toggled.connect(y_range_content.setVisible)
        
        plot_layout.addWidget(y_range_groupbox)

        # Combined Plot Configuration GroupBox (Collapsible)
        plot_config_groupbox = QGroupBox("绘图配置")
        plot_config_groupbox.setCheckable(True)
        plot_config_groupbox.setChecked(True)
        
        plot_config_content = QWidget()
        plot_config_content_lay = QGridLayout(plot_config_content)
        plot_config_content_lay.setContentsMargins(0, 5, 0, 0)
        
        plot_config_content_lay.setColumnStretch(0, 0)
        plot_config_content_lay.setColumnStretch(1, 1)
        plot_config_content_lay.setColumnStretch(2, 0)
        plot_config_content_lay.setColumnStretch(3, 1)
        plot_config_content_lay.setColumnStretch(4, 0)
        plot_config_content_lay.setColumnStretch(5, 1)

        # Row 0: 垂直位置, 水平位置, 显示图例 (按钮形式，位于最右侧)
        plot_config_content_lay.addWidget(QLabel("垂直位置:"), 0, 0)
        
        legend_y_widget = QWidget()
        legend_y_lay = QHBoxLayout(legend_y_widget)
        legend_y_lay.setContentsMargins(0, 0, 0, 0)
        legend_y_lay.setSpacing(6)
        
        self.legend_y_slider = QSlider(Qt.Horizontal)
        self.legend_y_slider.setRange(-50, 150)
        self.legend_y_slider.setSingleStep(1)
        self.legend_y_slider.setToolTip("鼠标拖动滑块实时调节图例垂直位置")
        
        self.legend_y_entry = QLineEdit()
        self.legend_y_entry.setFixedWidth(48)
        self.legend_y_entry.setFixedHeight(26)
        self.legend_y_entry.setAlignment(Qt.AlignCenter)
        self.legend_y_entry.setStyleSheet("""
            QLineEdit {
                background-color: #ffffff;
                color: #1e293b;
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                padding: 2px 4px;
                font-size: 12px;
                font-weight: 500;
            }
        """)
        self.legend_y_entry.setToolTip("图例垂直位置数值 (支持直接输入回车)")
        
        legend_y_lay.addWidget(self.legend_y_slider)
        legend_y_lay.addWidget(self.legend_y_entry)
        plot_config_content_lay.addWidget(legend_y_widget, 0, 1)

        def on_slider_y_changed(val):
            y_val = val / 100.0
            str_val = f"{y_val:.2f}"
            if self.legend_y_entry.text() != str_val:
                self.legend_y_entry.blockSignals(True)
                self.legend_y_entry.setText(str_val)
                self.legend_y_entry.blockSignals(False)
            if self.legend_y.get() != str_val:
                self.legend_y.set(str_val)
        self.legend_y_slider.valueChanged.connect(on_slider_y_changed)

        def on_entry_y_changed():
            try:
                val = float(self.legend_y_entry.text().strip())
                slider_val = int(round(val * 100))
                slider_val = max(-50, min(150, slider_val))
                if self.legend_y_slider.value() != slider_val:
                    self.legend_y_slider.blockSignals(True)
                    self.legend_y_slider.setValue(slider_val)
                    self.legend_y_slider.blockSignals(False)
                self.legend_y.set(f"{val:.2f}")
            except ValueError:
                pass
        self.legend_y_entry.editingFinished.connect(on_entry_y_changed)

        def sync_legend_y_from_var(*args):
            try:
                val = float(self.legend_y.get())
                str_val = f"{val:.2f}"
                if self.legend_y_entry.text() != str_val:
                    self.legend_y_entry.blockSignals(True)
                    self.legend_y_entry.setText(str_val)
                    self.legend_y_entry.blockSignals(False)
                slider_val = int(round(val * 100))
                slider_val = max(-50, min(150, slider_val))
                if self.legend_y_slider.value() != slider_val:
                    self.legend_y_slider.blockSignals(True)
                    self.legend_y_slider.setValue(slider_val)
                    self.legend_y_slider.blockSignals(False)
            except Exception:
                pass
        self.legend_y.trace_add('write', sync_legend_y_from_var)
        sync_legend_y_from_var()

        plot_config_content_lay.addWidget(QLabel("水平位置:"), 0, 2)
        self.legend_x_btn = QPushButton()
        self.legend_x_btn.setFixedHeight(26)
        self.legend_x_btn.setCursor(Qt.PointingHandCursor)
        self.legend_x_btn.setToolTip("点击展开/收起各Y轴图例水平位置调节滑块")
        self.legend_x_btn.setStyleSheet("""
            QPushButton {
                background-color: #ffffff;
                color: #1e293b;
                border: 1px solid #cbd5e1;
                border-radius: 6px;
                padding: 2px 6px;
                font-size: 12px;
                font-weight: 500;
                text-align: center;
            }
            QPushButton:hover {
                background-color: #f8fafc;
                border-color: #3b82f6;
            }
        """)
        
        self.legend_x_entry = self.legend_x_btn
        plot_config_content_lay.addWidget(self.legend_x_btn, 0, 3, 1, 2)

        self.legend_visible_btn = QPushButton("显示图例")
        self.legend_visible_btn.setCheckable(True)
        self.legend_visible_btn.setToolTip("点击切换图例显示/隐藏")

        def update_legend_btn_style(checked):
            if checked:
                self.legend_visible_btn.setStyleSheet("background-color: #3b82f6; color: white;")
            else:
                self.legend_visible_btn.setStyleSheet("background-color: #f1f5f9; color: #64748b; border: 1px solid #cbd5e1;")

        def on_legend_btn_toggled(checked):
            self.legend_visible.set(checked)
            update_legend_btn_style(checked)
            self.toggle_legend()

        self.legend_visible_btn.toggled.connect(on_legend_btn_toggled)

        def sync_legend_btn(*args):
            val = bool(self.legend_visible.get())
            self.legend_visible_btn.blockSignals(True)
            self.legend_visible_btn.setChecked(val)
            update_legend_btn_style(val)
            self.legend_visible_btn.blockSignals(False)

        self.legend_visible.trace_add('write', sync_legend_btn)
        sync_legend_btn()
        plot_config_content_lay.addWidget(self.legend_visible_btn, 0, 5)

        # Row 1: 嵌入式图例水平位置折叠卡片面板 (默认折叠隐藏，附着在水平位置输入框下方)
        self.legend_x_panel = QFrame()
        self.legend_x_panel.setObjectName("legend_x_panel")
        self.legend_x_panel.setStyleSheet("""
            QFrame#legend_x_panel {
                background-color: #f8fafc;
                border: 1px solid #cbd5e1;
                border-radius: 6px;
            }
        """)
        legend_x_panel_lay = QVBoxLayout(self.legend_x_panel)
        legend_x_panel_lay.setContentsMargins(10, 8, 10, 8)
        legend_x_panel_lay.setSpacing(6)

        # 卡片顶部提示与快捷重置/收起按钮
        header_lay = QHBoxLayout()
        header_lay.setContentsMargins(0, 0, 0, 0)
        lbl_hint = QLabel("图例水平位置:")
        lbl_hint.setStyleSheet("color: #475569; font-size: 12px; font-weight: bold;")
        header_lay.addWidget(lbl_hint)
        header_lay.addStretch(1)

        btn_reset_x = QPushButton("重置 (0, 0.3, 0.7)")
        btn_reset_x.setCursor(Qt.PointingHandCursor)
        btn_reset_x.setStyleSheet("""
            QPushButton {
                background-color: #ffffff;
                color: #475569;
                border: 1px solid #cbd5e1;
                border-radius: 4px;
                padding: 2px 8px;
                font-size: 12px;
                font-weight: normal;
            }
            QPushButton:hover {
                background-color: #e2e8f0;
                color: #1e293b;
            }
        """)
        header_lay.addWidget(btn_reset_x)

        btn_close_panel = QPushButton("收起 ▲")
        btn_close_panel.setCursor(Qt.PointingHandCursor)
        btn_close_panel.setStyleSheet("""
            QPushButton {
                background-color: #ffffff;
                color: #64748b;
                border: 1px solid #cbd5e1;
                border-radius: 4px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: normal;
            }
            QPushButton:hover {
                background-color: #e2e8f0;
                color: #1e293b;
            }
        """)
        header_lay.addWidget(btn_close_panel)
        legend_x_panel_lay.addLayout(header_lay)

        # 3个滑块区域 (Grid 布局)
        slider_grid = QGridLayout()
        slider_grid.setContentsMargins(0, 2, 0, 2)
        slider_grid.setSpacing(8)

        self.legend_x_sliders = []
        self.legend_x_val_labels = []
        x_labels = ["Y1图例 (X1):", "Y2图例 (X2):", "Y3图例 (X3):"]
        init_pos = self.parse_legend_x_positions()

        self._updating_legend_x_ui = False

        for i in range(3):
            lbl_axis = QLabel(x_labels[i])
            lbl_axis.setFixedWidth(75)
            lbl_axis.setStyleSheet("font-size: 12px; color: #334155; font-weight: 500;")
            slider_grid.addWidget(lbl_axis, i, 0)

            slider = QSlider(Qt.Horizontal)
            slider.setRange(-50, 150)
            slider.setSingleStep(1)
            slider.setValue(int(round(init_pos[i] * 100)))
            slider.setToolTip(f"拖动调节 {x_labels[i]} 水平偏移")
            slider_grid.addWidget(slider, i, 1)

            lbl_val = QLabel(f"{init_pos[i]:.2f}")
            lbl_val.setFixedWidth(46)
            lbl_val.setAlignment(Qt.AlignCenter)
            lbl_val.setStyleSheet("background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; padding: 2px 4px; font-size: 12px; font-family: monospace; color: #1e293b;")
            slider_grid.addWidget(lbl_val, i, 2)

            self.legend_x_sliders.append(slider)
            self.legend_x_val_labels.append(lbl_val)

            def make_on_slider_change(idx):
                def handler(val):
                    if self._updating_legend_x_ui:
                        return
                    real_val = val / 100.0
                    self.legend_x_val_labels[idx].setText(f"{real_val:.2f}")

                    v1 = self.legend_x_sliders[0].value() / 100.0
                    v2 = self.legend_x_sliders[1].value() / 100.0
                    v3 = self.legend_x_sliders[2].value() / 100.0
                    
                    self._updating_legend_x_ui = True
                    try:
                        self.legend_x_positions_str.set(f"{v1:.2f}, {v2:.2f}, {v3:.2f}")
                        self.update_legend_only()
                    finally:
                        self._updating_legend_x_ui = False
                return handler

            slider.valueChanged.connect(make_on_slider_change(i))

        legend_x_panel_lay.addLayout(slider_grid)
        self.legend_x_panel.setVisible(False)
        plot_config_content_lay.addWidget(self.legend_x_panel, 1, 0, 1, 6)

        def update_legend_x_btn_text(*args):
            positions = self.parse_legend_x_positions()
            arrow = "▲" if self.legend_x_panel.isVisible() else "▼"
            self.legend_x_btn.setText(f"{positions[0]:.2f}, {positions[1]:.2f}, {positions[2]:.2f}  {arrow}")
            
            if not self._updating_legend_x_ui:
                self._updating_legend_x_ui = True
                try:
                    for i in range(3):
                        s_val = int(round(positions[i] * 100))
                        s_val = max(-50, min(150, s_val))
                        if self.legend_x_sliders[i].value() != s_val:
                            self.legend_x_sliders[i].blockSignals(True)
                            self.legend_x_sliders[i].setValue(s_val)
                            self.legend_x_sliders[i].blockSignals(False)
                        self.legend_x_val_labels[i].setText(f"{positions[i]:.2f}")
                finally:
                    self._updating_legend_x_ui = False

        self.legend_x_positions_str.trace_add('write', update_legend_x_btn_text)
        update_legend_x_btn_text()

        def toggle_legend_x_panel():
            new_vis = not self.legend_x_panel.isVisible()
            self.legend_x_panel.setVisible(new_vis)
            update_legend_x_btn_text()

        self.legend_x_btn.clicked.connect(toggle_legend_x_panel)
        btn_close_panel.clicked.connect(lambda: (self.legend_x_panel.setVisible(False), update_legend_x_btn_text()))

        def reset_legend_x_defaults():
            defaults = [0.0, 0.3, 0.7]
            self._updating_legend_x_ui = True
            try:
                for i in range(3):
                    self.legend_x_sliders[i].setValue(int(round(defaults[i] * 100)))
                    self.legend_x_val_labels[i].setText(f"{defaults[i]:.2f}")
                self.legend_x_positions_str.set("0, 0.3, 0.7")
                self.update_legend_only()
            finally:
                self._updating_legend_x_ui = False
            update_legend_x_btn_text()

        btn_reset_x.clicked.connect(reset_legend_x_defaults)

        # Row 2: 标记尺寸, 标记间隔, 重置配置
        plot_config_content_lay.addWidget(QLabel("标记尺寸:"), 2, 0)
        self.marker_size_entry = QLineEdit()
        bind_lineedit(self.marker_size_entry, self.marker_size_var)
        self.marker_size_entry.returnPressed.connect(lambda: self.update_plot())
        plot_config_content_lay.addWidget(self.marker_size_entry, 2, 1)
        self.marker_size_var.trace_add('write', lambda *args: self.update_plot())

        plot_config_content_lay.addWidget(QLabel("标记间隔:"), 2, 2)
        self.markevery_entry = QLineEdit()
        bind_lineedit(self.markevery_entry, self.markevery_var)
        self.markevery_entry.returnPressed.connect(lambda: self.update_plot())
        plot_config_content_lay.addWidget(self.markevery_entry, 2, 3, 1, 2)
        self.markevery_var.trace_add('write', lambda *args: self.update_plot())

        self.reset_plot_config_btn = QPushButton("重置配置")
        self.reset_plot_config_btn.clicked.connect(self.reset_plot_config)
        plot_config_content_lay.addWidget(self.reset_plot_config_btn, 2, 5)

        # Row 3: 图例字体, 图例列数, 图例字号
        plot_config_content_lay.addWidget(QLabel("图例字体:"), 3, 0)
        self.font_combo = CustomComboBox()
        self.font_combo.addItems(["Microsoft YaHei", "SimHei", "SimSun", "KaiTi", "FangSong", "Arial", "Calibri", "Times New Roman", "Segoe UI", "Tahoma"])
        bind_combobox(self.font_combo, self.font_family)
        plot_config_content_lay.addWidget(self.font_combo, 3, 1)

        plot_config_content_lay.addWidget(QLabel("图例列数:"), 3, 2)
        self.legend_cols_combo = CustomComboBox()
        self.legend_cols_combo.addItems(["1", "2", "3", "4", "5"])
        bind_combobox(self.legend_cols_combo, self.legend_cols)
        plot_config_content_lay.addWidget(self.legend_cols_combo, 3, 3)

        plot_config_content_lay.addWidget(QLabel("图例字号:"), 3, 4)
        self.legend_size_entry = QLineEdit()
        bind_lineedit(self.legend_size_entry, self.legend_font_size)
        self.legend_size_entry.returnPressed.connect(lambda: self.update_plot())
        plot_config_content_lay.addWidget(self.legend_size_entry, 3, 5)

        # Row 4: 轴线宽度, 曲线宽度, 轴线字号
        plot_config_content_lay.addWidget(QLabel("轴线宽度:"), 4, 0)
        self.frame_width_combo = CustomComboBox()
        self.frame_width_combo.addItems(["0.5", "1.0", "1.5", "2.0", "2.5", "3.0", "3.5", "4.0", "4.5", "5.0"])
        bind_combobox(self.frame_width_combo, self.frame_width)
        plot_config_content_lay.addWidget(self.frame_width_combo, 4, 1)

        plot_config_content_lay.addWidget(QLabel("曲线宽度:"), 4, 2)
        self.line_width_combo = CustomComboBox()
        self.line_width_combo.addItems(["0.5", "1.0", "1.5", "2.0", "2.5", "3.0", "3.5", "4.0", "4.5", "5.0"])
        bind_combobox(self.line_width_combo, self.line_width)
        plot_config_content_lay.addWidget(self.line_width_combo, 4, 3)

        plot_config_content_lay.addWidget(QLabel("轴线字号:"), 4, 4)
        self.font_size_entry = QLineEdit()
        bind_lineedit(self.font_size_entry, self.font_size)
        self.font_size_entry.returnPressed.connect(lambda: self.update_plot())
        plot_config_content_lay.addWidget(self.font_size_entry, 4, 5)

        # Color schemes mapping
        default_colors = [
            'blue', 'green', 'purple', 'orange', 'pink', 
            'gray', 'olive', 'cyan', 'brown', 'red',
            'teal', 'magenta', 'yellow', 'navy', 'maroon',
            'lime', 'turquoise', 'tan', 'gold', 'indigo',
            'violet', 'salmon', 'darkgreen', 'darkblue', 'darkred'
        ]
        self.default_cmap = ListedColormap(default_colors, name='Default')

        self.color_schemes_dict = {
            'Default': self.default_cmap,
            'Tab10': plt.cm.tab10,
            'Tab20': plt.cm.tab20,
            'Set1': plt.cm.Set1,
            'Set2': plt.cm.Set2,
            'Set3': plt.cm.Set3,
            'Paired': plt.cm.Paired,
            'Dark2': plt.cm.Dark2,
            'Accent': plt.cm.Accent,
            'Pastel1': plt.cm.Pastel1,
            'Pastel2': plt.cm.Pastel2
        }

        # Y1-Y3 line styles, markers and colors (1:1:1 equal proportions)
        self.line_styles.clear()
        self.color_schemes.clear()
        self.markers.clear()

        for i in range(3):
            row = 5 + i
            
            # Y1-Y3 Line Style (Cols 0, 1)
            style_var = Var('点划线' if i == 2 else ('虚线' if i == 1 else '实线'))
            style_combo = CustomComboBox()
            style_combo.addItems(list(self.line_styles_dict.keys()))
            bind_combobox(style_combo, style_var)
            plot_config_content_lay.addWidget(QLabel(f"Y{i+1}线型:"), row, 0)
            plot_config_content_lay.addWidget(style_combo, row, 1)
            self.line_styles.append(style_var)
            style_var.trace_add('write', lambda *args: self.update_plot())
            
            # Y1-Y3 Marker (Cols 2, 3)
            marker_var = Var('无')
            marker_combo = CustomComboBox()
            marker_combo.addItems(list(self.marker_styles_dict.keys()))
            bind_combobox(marker_combo, marker_var)
            plot_config_content_lay.addWidget(QLabel(f"Y{i+1}标记:"), row, 2)
            plot_config_content_lay.addWidget(marker_combo, row, 3)
            self.markers.append(marker_var)
            marker_var.trace_add('write', lambda *args: self.update_plot())

            # Y1-Y3 Color (Cols 4, 5) - All default to 'Default'
            scheme_var = Var('Default')
            scheme_combo = CustomComboBox()
            scheme_combo.addItems(list(self.color_schemes_dict.keys()))
            bind_combobox(scheme_combo, scheme_var)
            plot_config_content_lay.addWidget(QLabel(f"Y{i+1}配色:"), row, 4)
            plot_config_content_lay.addWidget(scheme_combo, row, 5)
            self.color_schemes.append(scheme_var)
            scheme_var.trace_add('write', lambda *args: self.update_plot())
            
        plot_config_box_lay = QVBoxLayout(plot_config_groupbox)
        plot_config_box_lay.setContentsMargins(10, 0, 10, 10)
        plot_config_box_lay.addWidget(plot_config_content)
        plot_config_groupbox.toggled.connect(plot_config_content.setVisible)
        
        plot_layout.addWidget(plot_config_groupbox)
        
        plot_box_lay = QVBoxLayout(self.plot_frame)
        plot_box_lay.setContentsMargins(10, 0, 10, 10)
        plot_box_lay.addWidget(plot_content)
        self.plot_frame.toggled.connect(plot_content.setVisible)
        
        control_layout.addWidget(self.plot_frame)
        
        # 5.5 Advanced Configuration GroupBox (Collapsible, default collapsed)
        self.adv_groupbox = QGroupBox("高级配置")
        self.adv_groupbox.setCheckable(True)
        self.adv_groupbox.setChecked(False) # Collapsed by default
        
        adv_content = QWidget()
        adv_grid = QGridLayout(adv_content)
        adv_grid.setContentsMargins(0, 5, 0, 0)
        adv_grid.setColumnStretch(0, 0)
        adv_grid.setColumnStretch(1, 1)
        adv_grid.setColumnStretch(2, 0)
        adv_grid.setColumnStretch(3, 1)
        adv_grid.setColumnStretch(4, 0)
        adv_grid.setColumnStretch(5, 1)
        
        # Row 0: Left Margin
        adv_grid.addWidget(QLabel("左侧边距 倍数:"), 0, 0)
        self.adv_left_mult_entry = QLineEdit()
        bind_lineedit(self.adv_left_mult_entry, self.adv_left_margin_mult)
        self.adv_left_mult_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_left_mult_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_left_mult_entry, 0, 1)
        
        adv_grid.addWidget(QLabel("最小像素:"), 0, 2)
        self.adv_left_min_px_entry = QLineEdit()
        bind_lineedit(self.adv_left_min_px_entry, self.adv_left_margin_min_px)
        self.adv_left_min_px_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_left_min_px_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_left_min_px_entry, 0, 3)
        
        adv_grid.addWidget(QLabel("最小比例:"), 0, 4)
        self.adv_left_min_pct_entry = QLineEdit()
        bind_lineedit(self.adv_left_min_pct_entry, self.adv_left_margin_min_pct)
        self.adv_left_min_pct_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_left_min_pct_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_left_min_pct_entry, 0, 5)
        
        # Row 1: Y3 Right Margin
        adv_grid.addWidget(QLabel("Y3右边距 倍数:"), 1, 0)
        self.adv_y3_mult_entry = QLineEdit()
        bind_lineedit(self.adv_y3_mult_entry, self.adv_y3_margin_mult)
        self.adv_y3_mult_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y3_mult_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y3_mult_entry, 1, 1)
        
        adv_grid.addWidget(QLabel("最小像素:"), 1, 2)
        self.adv_y3_min_px_entry = QLineEdit()
        bind_lineedit(self.adv_y3_min_px_entry, self.adv_y3_margin_min_px)
        self.adv_y3_min_px_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y3_min_px_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y3_min_px_entry, 1, 3)
        
        adv_grid.addWidget(QLabel("最大比例:"), 1, 4)
        self.adv_y3_max_pct_entry = QLineEdit()
        bind_lineedit(self.adv_y3_max_pct_entry, self.adv_y3_max_right_pct)
        self.adv_y3_max_pct_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y3_max_pct_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y3_max_pct_entry, 1, 5)
        
        # Row 2: Y2 Right Margin
        adv_grid.addWidget(QLabel("Y2右边距 倍数:"), 2, 0)
        self.adv_y2_mult_entry = QLineEdit()
        bind_lineedit(self.adv_y2_mult_entry, self.adv_y2_margin_mult)
        self.adv_y2_mult_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y2_mult_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y2_mult_entry, 2, 1)
        
        adv_grid.addWidget(QLabel("最小像素:"), 2, 2)
        self.adv_y2_min_px_entry = QLineEdit()
        bind_lineedit(self.adv_y2_min_px_entry, self.adv_y2_margin_min_px)
        self.adv_y2_min_px_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y2_min_px_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y2_min_px_entry, 2, 3)
        
        adv_grid.addWidget(QLabel("最大比例:"), 2, 4)
        self.adv_y2_max_pct_entry = QLineEdit()
        bind_lineedit(self.adv_y2_max_pct_entry, self.adv_y2_max_right_pct)
        self.adv_y2_max_pct_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y2_max_pct_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y2_max_pct_entry, 2, 5)
        
        # Row 3: Y1 Right Margin
        adv_grid.addWidget(QLabel("Y1右边距 倍数:"), 3, 0)
        self.adv_y1_mult_entry = QLineEdit()
        bind_lineedit(self.adv_y1_mult_entry, self.adv_y1_margin_mult)
        self.adv_y1_mult_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y1_mult_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y1_mult_entry, 3, 1)
        
        adv_grid.addWidget(QLabel("最小像素:"), 3, 2)
        self.adv_y1_min_px_entry = QLineEdit()
        bind_lineedit(self.adv_y1_min_px_entry, self.adv_y1_margin_min_px)
        self.adv_y1_min_px_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y1_min_px_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y1_min_px_entry, 3, 3)
        
        adv_grid.addWidget(QLabel("最大比例:"), 3, 4)
        self.adv_y1_max_pct_entry = QLineEdit()
        bind_lineedit(self.adv_y1_max_pct_entry, self.adv_y1_max_right_pct)
        self.adv_y1_max_pct_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_y1_max_pct_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_y1_max_pct_entry, 3, 5)
        
        # Row 4: Panel Font Family, Size & Width
        adv_grid.addWidget(QLabel("面板字体:"), 4, 0)
        self.panel_font_combo = CustomComboBox()
        self.panel_font_combo.addItems(["Microsoft YaHei", "SimHei", "SimSun", "KaiTi", "FangSong", "Arial", "Calibri", "Times New Roman", "Segoe UI", "Tahoma"])
        bind_combobox(self.panel_font_combo, self.panel_font_family)
        adv_grid.addWidget(self.panel_font_combo, 4, 1)
        
        adv_grid.addWidget(QLabel("面板字号:"), 4, 2)
        self.panel_size_combo = CustomComboBox()
        self.panel_size_combo.addItems(["10", "11", "12", "13", "14", "15", "16", "17", "18"])
        bind_combobox(self.panel_size_combo, self.panel_font_size)
        adv_grid.addWidget(self.panel_size_combo, 4, 3)

        adv_grid.addWidget(QLabel("面板宽度:"), 4, 4)
        self.panel_width_entry = QLineEdit()
        bind_lineedit(self.panel_width_entry, self.panel_width_var)
        self.panel_width_entry.editingFinished.connect(self.on_panel_width_entry_changed)
        self.panel_width_entry.returnPressed.connect(self.on_panel_width_entry_changed)
        adv_grid.addWidget(self.panel_width_entry, 4, 5)

        # Row 5: Canvas Width & Canvas Background (Auto-applied)
        adv_grid.addWidget(QLabel("画布宽度:"), 5, 0)
        self.canvas_width_entry = QLineEdit()
        bind_lineedit(self.canvas_width_entry, self.canvas_width_var)
        self.canvas_width_entry.editingFinished.connect(self.on_canvas_width_entry_changed)
        self.canvas_width_entry.returnPressed.connect(self.on_canvas_width_entry_changed)
        adv_grid.addWidget(self.canvas_width_entry, 5, 1)

        adv_grid.addWidget(QLabel("画布背景:"), 5, 2)
        self.canvas_bg_combo = CustomComboBox()
        self.canvas_bg_combo.addItems(["默认(白色)", "灰色", "黑色"])
        bind_combobox(self.canvas_bg_combo, self.canvas_bg_var)
        self.canvas_bg_var.trace_add('write', lambda *args: [self.apply_canvas_background(), self.update_plot()])
        adv_grid.addWidget(self.canvas_bg_combo, 5, 3)

        adv_grid.addWidget(QLabel("标题间距:"), 5, 4)
        self.adv_label_pad_entry = QLineEdit()
        bind_lineedit(self.adv_label_pad_entry, self.adv_label_pad_var)
        self.adv_label_pad_entry.textChanged.connect(lambda: self.delayed_update())
        self.adv_label_pad_entry.returnPressed.connect(lambda: self.update_plot())
        adv_grid.addWidget(self.adv_label_pad_entry, 5, 5)

        # Row 6: Window Height Ratio
        adv_grid.addWidget(QLabel("窗口高度比例:"), 6, 0)
        self.win_height_pct_entry = QLineEdit()
        bind_lineedit(self.win_height_pct_entry, self.win_height_pct_var)
        self.win_height_pct_entry.editingFinished.connect(lambda: self.apply_loaded_panel_and_canvas_width())
        self.win_height_pct_entry.returnPressed.connect(lambda: self.apply_loaded_panel_and_canvas_width())
        adv_grid.addWidget(self.win_height_pct_entry, 6, 1)

        # Row 7: Buttons Layout (默认设置 & 保存设置)
        btn_layout = QHBoxLayout()
        self.adv_reset_btn = QPushButton("默认设置")
        self.adv_reset_btn.clicked.connect(self.reset_advanced_settings)
        btn_layout.addWidget(self.adv_reset_btn)

        self.adv_save_btn = QPushButton("保存设置")
        self.adv_save_btn.clicked.connect(self.save_advanced_settings)
        btn_layout.addWidget(self.adv_save_btn)

        adv_grid.addLayout(btn_layout, 7, 0, 1, 6)
        
        adv_box_lay = QVBoxLayout(self.adv_groupbox)
        adv_box_lay.setContentsMargins(10, 0, 10, 10)
        adv_box_lay.addWidget(adv_content)
        self.adv_groupbox.toggled.connect(adv_content.setVisible)
        adv_content.setVisible(False) # Collapsed by default
        
        control_layout.addWidget(self.adv_groupbox)

        # 5.6 Simulation Panel (for 1D TR and future models)
        self.setup_simulation_ui(control_layout)

        # 6. Status console widget
        console_groupbox = QGroupBox("状态日志")
        console_groupbox.setCheckable(True)
        console_groupbox.setChecked(True)
        
        console_content = QWidget()
        console_lay = QVBoxLayout(console_content)
        console_lay.setContentsMargins(0, 5, 0, 0)
        
        self.status_text = QTextEdit()
        self.status_text.setReadOnly(True)
        self.status_text.setFixedHeight(120)
        console_lay.addWidget(self.status_text)
        
        console_box_lay = QVBoxLayout(console_groupbox)
        console_box_lay.setContentsMargins(10, 0, 10, 10)
        console_box_lay.addWidget(console_content)
        console_groupbox.toggled.connect(console_content.setVisible)
        
        control_layout.addWidget(console_groupbox)

        # Right Panel (Matplotlib Canvas)
        plot_display_widget = QWidget(splitter)
        self.plot_display_widget = plot_display_widget
        self.canvas_resize_filter = CanvasResizeFilter(self)
        plot_display_widget.installEventFilter(self.canvas_resize_filter)
        plot_display_lay = QVBoxLayout(plot_display_widget)
        plot_display_lay.setContentsMargins(5, 5, 5, 5)
        
        self.fig = plt.figure(figsize=(10, 8))
        self.ax = self.fig.add_subplot(111)
        self.ax.set_xticks([])
        self.ax.set_yticks([])
        self.canvas = FigureCanvas(self.fig)
        plot_display_lay.addWidget(self.canvas)
        
        # Navigation toolbar
        self.toolbar = NavigationToolbar(self.canvas, plot_display_widget)
        plot_display_lay.addWidget(self.toolbar)
        
        self.axes = {'y1': self.ax}
        self.current_axes = {'y1': self.ax}
        
        splitter.addWidget(plot_display_widget)
        splitter.setSizes([520, 700])   # Left panel width 520, right canvas width 700
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        self.resize(1280, 680)

    def check_queue(self):
        """检查消息队列以在主线程中安全地更新 UI"""
        try:
            while True:
                msg = self.msg_queue.get_nowait()
                msg_type = msg.get('type')
                if msg_type == 'status':
                    message = msg.get('message')
                    clear = msg.get('clear', False)
                    self.update_status(message, clear=clear)
                elif msg_type == 'done':
                    df = msg.get('df')
                    self.result_df = df
                    
                    cols_list = list(df.columns)
                    self.cycle_col_combo['values'] = cols_list
                    self.step_col_combo['values'] = cols_list
                    self.time_col_combo['values'] = cols_list
                    self.voltage_col_combo['values'] = cols_list
                    self.current_col_combo['values'] = cols_list
                    
                    self.cycle_col.set(msg.get('cycle_default', ''))
                    self.step_col.set(msg.get('step_default', ''))
                    self.time_col.set(msg.get('time_default', ''))
                    self.voltage_col.set(msg.get('voltage_default', ''))
                    self.current_col.set(msg.get('current_default', ''))
                    
                    self.cycle_filter_combo['values'] = msg.get('cycles', ['全部'])
                    self.cycle_filter_combo.set('全部')
                    
                    self.step_filter_combo['values'] = msg.get('steps', ['全部'])
                    self.step_filter_combo.set('全部')
                    
                    self.update_listboxes()
                    self._gen_sim_active = False
                    if hasattr(self, 'gen_sim_bar'):
                        self.gen_sim_bar.setVisible(False)
                    self.update_status(msg.get('message', "文件读取和处理完成"))
                    self.set_buttons_state(True)
                elif msg_type == 'raw_done':
                    df = msg.get('df')
                    self.result_df = df
                    self.update_listboxes()
                    self._gen_sim_active = False
                    if hasattr(self, 'gen_sim_bar'):
                        self.gen_sim_bar.setVisible(False)
                    self.update_status(msg.get('message', "数据处理完成"))
                    self.set_buttons_state(True)
                elif msg_type == 'time_diff_done':
                    self.update_listboxes()
                    self.update_status(msg.get('message'))
                    self.set_buttons_state(True)
                    self.delayed_update()
                elif msg_type == 'error':
                    error_msg = msg.get('message')
                    self.update_status(error_msg, clear=True)
                    self.set_buttons_state(True)
                self.msg_queue.task_done()
        except queue.Empty:
            pass
        QTimer.singleShot(100, self.check_queue)

    def set_buttons_state(self, enabled=True):
        """控制交互按钮状态与光标形状，避免重复并发操作"""
        self.process_btn.setEnabled(enabled)
        self.browse_btn.setEnabled(enabled)
        if hasattr(self, 'battery_calc_btn'):
            self.battery_calc_btn.setEnabled(enabled)
        self.clear_btn.setEnabled(enabled)
        self.select_all_btn.setEnabled(enabled)
        self.plot_btn.setEnabled(enabled)
        self.save_btn.setEnabled(enabled)
        self.csv2xlsx_btn.setEnabled(enabled)
        if hasattr(self, 'floefd_clear_btn'):
            self.floefd_clear_btn.setEnabled(enabled)
        if hasattr(self, 'compare_apply_btn'):
            self.compare_apply_btn.setEnabled(enabled)
        
        if enabled:
            self.unsetCursor()
        else:
            self.setCursor(Qt.WaitCursor)

    def update_file_type(self):
        if not hasattr(self, 'battery_filter_frame') or not hasattr(self, 'cycle_compare_frame') or not hasattr(self, 'sheet_combo'):
            return
        current_type = self.file_type.get()
        if not hasattr(self, '_last_file_type') or current_type != self._last_file_type:
            self._last_file_type = current_type
            if current_type == "raw":
                self.skip_rows_var.set("3")
                self.start_skip_var.set("8")
                self.start_row.set("1")
            else:
                self.skip_rows_var.set("0")
                self.start_skip_var.set("0")
                self.start_row.set("1")

            if current_type in ("raw", "processed", "battery") and not getattr(self, '_importing_sim_to_general', False):
                if hasattr(self, 'x_settings'):
                    for xs_item in self.x_settings:
                        xs_item['min'].set('')
                        xs_item['max'].set('')
                        xs_item['title'].set('Time/s')
                if hasattr(self, 'x_title') and hasattr(self.x_title, 'setText'):
                    self.x_title.setText('Time/s')

                if current_type == "battery":
                    self.y_settings[0]['min'].set('20')
                    self.y_settings[0]['max'].set('60')
                    self.y_settings[0]['title'].set('Temperature/℃')
                    
                    self.y_settings[1]['min'].set('0')
                    self.y_settings[1]['max'].set('600')
                    self.y_settings[1]['title'].set('Current/A')
                    
                    self.y_settings[2]['min'].set('2')
                    self.y_settings[2]['max'].set('4')
                    self.y_settings[2]['title'].set('Voltage/V')
                else:
                    self.y_settings[0]['min'].set('20')
                    self.y_settings[0]['max'].set('60')
                    self.y_settings[0]['title'].set('Temperature/℃')
                    
                    self.y_settings[1]['min'].set('20')
                    self.y_settings[1]['max'].set('60')
                    self.y_settings[1]['title'].set('Temperature/℃')
                    
                    self.y_settings[2]['min'].set('0')
                    self.y_settings[2]['max'].set('150')
                    self.y_settings[2]['title'].set('HeatingPower/W')

        # Visibility controls
        is_sim = (self.file_type.get() == "simulation")
        if not is_sim:
            if hasattr(self, 'stop_fvm3d_playback'):
                self.stop_fvm3d_playback()
            if hasattr(self, '_unbind_fvm3d_cursor_events'):
                self._unbind_fvm3d_cursor_events()
        if hasattr(self, 'sim_frame'):
            self.sim_frame.setVisible(is_sim)
        if hasattr(self, 'input_groupbox'):
            self.input_groupbox.setVisible(not is_sim)
        if hasattr(self, 'plot_frame'):
            self.plot_frame.setVisible(not is_sim)
        if hasattr(self, 'adv_groupbox'):
            self.adv_groupbox.setVisible(not is_sim)

        if self.file_type.get() == "battery":
            self.battery_filter_frame.setVisible(True)
            self.cycle_compare_frame.setVisible(True)
        else:
            self.battery_filter_frame.setVisible(False)
            self.cycle_compare_frame.setVisible(False)

        # FLOEFD Clear 按钮可见性
        if hasattr(self, 'floefd_clear_btn'):
            self.floefd_clear_btn.setVisible(self.file_type.get() == "raw")

        # General 面板多 X 轴与原单行 X 轴可见性
        is_general = (self.file_type.get() == "processed")
        if hasattr(self, 'gen_sim_bar'):
            self.gen_sim_bar.setVisible(is_general and bool(getattr(self, '_gen_sim_active', False)))
        if hasattr(self, 'x_axis_widget'):
            self.x_axis_widget.setVisible(not is_general and not is_sim)
        if hasattr(self, 'x_combo_widgets'):
            for w in self.x_combo_widgets:
                w.setVisible(is_general)
        if hasattr(self, 'x_range_row_widgets'):
            for w in self.x_range_row_widgets:
                w.setVisible(is_general)

    def open_multi_sheet_dialog(self):
        filename = self.file_path.get()
        if not filename or not os.path.exists(filename):
            QMessageBox.warning(self, "提示", "请先选择一个有效的 Excel 文件！")
            return
            
        if not (filename.endswith('.xlsx') or filename.endswith('.xls')):
            QMessageBox.warning(self, "提示", "当前选择的文件不是 Excel 表格！")
            return
            
        try:
            engine = 'calamine' if HAS_CALAMINE else None
            excel_file = pd.ExcelFile(filename, engine=engine)
            sheet_names = list(excel_file.sheet_names)
            excel_file.close()
        except Exception as e:
            QMessageBox.critical(self, "错误", f"无法读取 Excel Sheet 列表: {str(e)}")
            return
            
        if not sheet_names:
            QMessageBox.warning(self, "提示", "Excel 文件中没有发现任何 Sheet 表格！")
            return
            
        cur_sheet = self.sheet_name.get()
        dlg = MultiSheetSelectDialog(sheet_names, current_selected=cur_sheet, parent=self)
        if dlg.exec() == QDialog.Accepted:
            selected_sheets = dlg.get_selected_sheets()
            if not selected_sheets:
                QMessageBox.warning(self, "提示", "未勾选任何 Sheet，保留原设置。")
                return
            
            combo_val = ", ".join(selected_sheets)
            
            idx = self.sheet_combo.findText(combo_val)
            if idx < 0:
                self.sheet_combo.addItem(combo_val)
            self.sheet_combo.setCurrentText(combo_val)
            self.sheet_name.set(combo_val)
            
            if len(selected_sheets) > 1:
                self.sheet_select_btn.setText(f"已选({len(selected_sheets)})")
                self.update_status(f"已选中 {len(selected_sheets)} 个 Sheet 进行合并读取: {combo_val}")
            else:
                self.sheet_select_btn.setText("多选...")
                self.update_status(f"已选择 Sheet: {combo_val}")

    def on_selection_change(self, event):
        """当任何Listbox的选择改变时更新状态"""
        widget = event.widget
        for i, listbox in enumerate(self.y_listboxes):
            if listbox == widget:
                selected_items = [listbox.get(idx) for idx in listbox.curselection()]
                self.y_selections[i] = selected_items
                break
        self.delayed_update()

    def on_compare_type_changed(self, *args):
        ctype = self.current_compare_type.get()
        if ctype == 'dqdv':
            self.dqdv_title_var.set("dQ/dV(Ah/V)")
        elif ctype == 'dvdq':
            self.dqdv_title_var.set("dV/dQ(V/Ah)")
        else:
            self.dqdv_title_var.set("")

        is_dqdv = (ctype in ['dqdv', 'dvdq']) and (self.file_type.get() == "battery" and bool(self.cycle_compare_var.get()))
        was_dqdv = getattr(self, '_in_dqdv_mode', False)

        if is_dqdv and not was_dqdv:
            # 刚进入 dQ/dV 或 dV/dQ 模式：备份当前的 Y2 右边距默认值，并自动调整为 0.87
            self._prev_adv_y2_max_right_pct = self.adv_y2_max_right_pct.get()
            self.adv_y2_max_right_pct.set("0.87")
            self._in_dqdv_mode = True
        elif not is_dqdv and was_dqdv:
            # 退出 dQ/dV 模式：自动恢复之前的默认值
            prev_val = getattr(self, '_prev_adv_y2_max_right_pct', "0.9")
            self.adv_y2_max_right_pct.set(prev_val)
            self._in_dqdv_mode = False

    def on_cycle_col_changed(self, event=None):
        if self.result_df is not None and hasattr(self, 'cycle_col_combo'):
            cycle_col_name = self.cycle_col_combo.currentText()
            if hasattr(self, 'cycle_col'):
                self.cycle_col.set(cycle_col_name)
            if cycle_col_name in self.result_df.columns:
                try:
                    unique_vals = self.result_df[cycle_col_name].dropna().unique()
                    def safe_sort_key(val):
                        try:
                            return (0, float(val))
                        except (ValueError, TypeError):
                            return (1, str(val))
                    unique_vals = sorted(unique_vals, key=safe_sort_key)
                    cycles = ['全部']
                    for x in unique_vals:
                        try:
                            if float(x).is_integer():
                                cycles.append(str(int(x)))
                            else:
                                cycles.append(str(x))
                        except ValueError:
                            cycles.append(str(x))
                except Exception:
                    cycles = ['全部'] + [str(x) for x in self.result_df[cycle_col_name].dropna().unique()]
                self.cycle_filter_combo['values'] = cycles
                self.cycle_filter_combo.set('全部')
                
                time_col_name = self.time_col_combo.currentText() if hasattr(self, 'time_col_combo') else None
                step_col_name = self.step_col_combo.currentText() if hasattr(self, 'step_col_combo') else None
                self.recompute_all_time_diffs(self.result_df, time_col_name, cycle_col_name, step_col_name)
                self.update_listboxes()
                self.delayed_update()

    def on_step_col_changed(self, event=None):
        if self.result_df is not None and hasattr(self, 'step_col_combo'):
            step_col_name = self.step_col_combo.currentText()
            if hasattr(self, 'step_col'):
                self.step_col.set(step_col_name)
            if step_col_name in self.result_df.columns:
                steps = ['全部'] + [str(x) for x in self.result_df[step_col_name].dropna().unique()]
                self.step_filter_combo['values'] = steps
                self.step_filter_combo.set('全部')

                time_col_name = self.time_col_combo.currentText() if hasattr(self, 'time_col_combo') else None
                cycle_col_name = self.cycle_col_combo.currentText() if hasattr(self, 'cycle_col_combo') else None
                self.recompute_all_time_diffs(self.result_df, time_col_name, cycle_col_name, step_col_name)
                self.update_listboxes()
                self.delayed_update()

    def on_time_col_changed(self, event=None):
        if self.result_df is not None and hasattr(self, 'time_col_combo'):
            time_col_name = self.time_col_combo.currentText()
            if hasattr(self, 'time_col'):
                self.time_col.set(time_col_name)
            self._time_col_just_changed = True
            if time_col_name in self.result_df.columns:
                base_time_name = time_col_name.replace('_时间差(s)', '')
                new_col_name = f"{base_time_name}_时间差(s)"
                self.set_buttons_state(False)
                self.update_status(f"正在后台计算 {time_col_name} 的时间差(s)...")
                threading.Thread(target=self._bg_calc_time_diff, args=(time_col_name, new_col_name), daemon=True).start()
                return
            self.update_listboxes()
            self.delayed_update()

    def clear_canvas_and_update(self):
        if hasattr(self, 'fig'):
            self.fig.clf()
            self.ax = self.fig.add_subplot(111)
            self.ax.set_xticks([])
            self.ax.set_yticks([])
            self.canvas.draw()
        self.update_listboxes()
        self.delayed_update()

    def clear_all_selections(self):
        """清除所有选择"""
        for i, listbox in enumerate(self.y_listboxes):
            listbox.selection_clear()
            self.y_selections[i] = []
        if hasattr(self, 'fig'):
            self.fig.clf()
            self.ax = self.fig.add_subplot(111)
            self.ax.set_xticks([])
            self.ax.set_yticks([])
            self.canvas.draw()

    def select_all_y(self):
        """全部选择Y1"""
        is_general = (self.file_type.get() == "processed")
        x_col = self.x_settings[0]['col'].get() if is_general and hasattr(self, 'x_settings') and len(self.x_settings) > 0 else self.x_axis.get()
        if not x_col:
            return
        
        self.clear_all_selections()
        
        listbox = self.y_listboxes[0]
        for i in range(listbox.size()):
            if listbox.get(i) != x_col:
                listbox.selection_set(i)
        self.y_selections[0] = [listbox.get(i) for i in listbox.curselection()]
        self.update_plot()

    def filter_y_listbox(self, idx, text):
        """筛选 Y1/Y2/Y3 列表框中的列名，支持空格多条件及 !keyword 反向排除"""
        if hasattr(self, 'y_listboxes') and idx < len(self.y_listboxes):
            listbox = self.y_listboxes[idx]
            raw = str(text).strip()
            tokens = [t.strip() for t in raw.split() if t.strip()]
            inc_terms = []
            exc_terms = []
            for tok in tokens:
                if tok.startswith('!') or tok.startswith('！'):
                    kw = tok[1:].strip().lower()
                    if kw:
                        exc_terms.append(kw)
                else:
                    inc_terms.append(tok.lower())
            for row in range(listbox.count()):
                item = listbox.item(row)
                if item:
                    name_low = item.text().lower()
                    show = True
                    if inc_terms and not all(k in name_low for k in inc_terms):
                        show = False
                    if show and exc_terms and any(k in name_low for k in exc_terms):
                        show = False
                    item.setHidden(not show)

    def rename_data_columns(self, rename_map):
        """对选中的数据列进行重命名，并同步更新 DataFrame、Y1~Y3 列表框、选中项以及绘图图例"""
        if not rename_map:
            return
            
        # 1. 更新当前 DataFrame 中的列名
        if hasattr(self, 'result_df') and self.result_df is not None:
            self.result_df.rename(columns=rename_map, inplace=True)
            
        # 2. 更新所有 Y 列表框中的文本与 tooltip
        if hasattr(self, 'y_listboxes'):
            for listbox in self.y_listboxes:
                listbox.blockSignals(True)
                try:
                    for row in range(listbox.count()):
                        item = listbox.item(row)
                        if item and item.text() in rename_map:
                            new_val = rename_map[item.text()]
                            item.setText(new_val)
                            item.setToolTip(new_val)
                finally:
                    listbox.blockSignals(False)
                    
        # 3. 同步更新当前各 Y 轴的选中列表
        if hasattr(self, 'y_selections'):
            for i in range(len(self.y_selections)):
                self.y_selections[i] = [rename_map.get(col, col) for col in self.y_selections[i]]
                
        # 4. 同步更新 X 轴下拉框
        if hasattr(self, 'x_combos'):
            for xc in self.x_combos:
                cur_text = xc.currentText()
                if cur_text in rename_map:
                    new_val = rename_map[cur_text]
                    xc.blockSignals(True)
                    try:
                        items = [xc.itemText(idx) for idx in range(xc.count())]
                        for idx, txt in enumerate(items):
                            if txt in rename_map:
                                xc.setItemText(idx, rename_map[txt])
                        xc.set(new_val)
                    finally:
                        xc.blockSignals(False)
                        
        if hasattr(self, 'x_combo') and self.x_combo:
            cur_text = self.x_combo.currentText()
            if cur_text in rename_map:
                new_val = rename_map[cur_text]
                self.x_combo.blockSignals(True)
                try:
                    items = [self.x_combo.itemText(idx) for idx in range(self.x_combo.count())]
                    for idx, txt in enumerate(items):
                        if txt in rename_map:
                            self.x_combo.setItemText(idx, rename_map[txt])
                    self.x_combo.set(new_val)
                finally:
                    self.x_combo.blockSignals(False)
                    
        # 5. 立即重新渲染图表，更新图例
        self.update_plot()
        self.update_status(f"已成功重命名 {len(rename_map)} 列数据")

    def safe_float_convert(self, value, default=0.0):
        """安全地转换浮点数"""
        try:
            return float(value)
        except (ValueError, TypeError):
            return default

    def validate_data(self):
        """验证数据有效性"""
        if not hasattr(self, 'result_df') or self.result_df is None:
            return False
        if not any(self.y_selections):
            return False
        return True

    def clear_memory(self):
        """清理内存"""
        try:
            if hasattr(self, 'result_df'):
                del self.result_df
            if hasattr(self, 'fig'):
                plt.close('all')
            gc.collect()
        except Exception as e:
            print(f"清理内存时出错: {str(e)}")

    def __del__(self):
        self.clear_memory()

    def update_status(self, message, clear=False):
        """更新状态信息并强制自动滚动到底部"""
        if clear:
            self.status_text.clear()
        self.status_text.append(message)
        cursor = self.status_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.status_text.setTextCursor(cursor)
        self.status_text.ensureCursorVisible()
        sb = self.status_text.verticalScrollBar()
        if sb:
            sb.setValue(sb.maximum())
        QApplication.processEvents()

    def update_listboxes(self):
        """更新所有列表框的内容"""
        try:
            self.result_df = self.result_df.dropna(axis=1, how='all')
            cols_to_drop = []
            for col in self.result_df.columns:
                if self.result_df[col].dtype == 'object':
                    non_nulls = self.result_df[col].dropna()
                    if len(non_nulls) > 0:
                        sample = non_nulls.head(1000).astype(str).str.strip()
                        if (sample != '').any():
                            continue
                        if non_nulls.astype(str).str.strip().eq('').all():
                            cols_to_drop.append(col)
            if cols_to_drop:
                self.result_df = self.result_df.drop(columns=cols_to_drop)
            
            if self.file_type.get() == "battery":
                time_col_name = self.time_col.get() if hasattr(self, 'time_col') else None
                cycle_col_name = self.cycle_col.get() if hasattr(self, 'cycle_col') else None
                step_col_name = self.step_col.get() if hasattr(self, 'step_col') else None
                if time_col_name and time_col_name in self.result_df.columns:
                    self.recompute_all_time_diffs(self.result_df, time_col_name, cycle_col_name, step_col_name)

            self.result_df['Index'] = self.result_df.index
            columns = ['Index'] + [col for col in self.result_df.columns if col != 'Index']
            
            is_compare = (self.file_type.get() == "battery" and self.cycle_compare_var.get())
            if is_compare:
                if '容量（计算）' not in columns:
                    columns.append('容量（计算）')
                if '循环时间（计算）' not in columns:
                    columns.append('循环时间（计算）')
                    
            if self.file_type.get() == "battery":
                step_val = self.step_filter_combo.currentText() if hasattr(self, 'step_filter_combo') else self.step_filter.get()
                if step_val != "全部" and step_val != "":
                    if '工步时间（计算）' not in columns:
                        columns.append('工步时间（计算）')
            
            self.x_combo.blockSignals(True)
            try:
                self.x_combo['values'] = columns
            finally:
                self.x_combo.blockSignals(False)

            if hasattr(self, 'x_combos'):
                for i, xc in enumerate(self.x_combos):
                    xc.blockSignals(True)
                    try:
                        xc['values'] = columns
                        cur = self.x_settings[i]['col'].get() if (hasattr(self, 'x_settings') and i < len(self.x_settings)) else ""
                        if not cur or cur not in columns:
                            if columns:
                                self.x_settings[i]['col'].set(columns[0])
                                xc.set(columns[0])
                        else:
                            xc.set(cur)
                    finally:
                        xc.blockSignals(False)

            if is_compare:
                self.compare_x_combo.blockSignals(True)
                try:
                    self.compare_x_combo['values'] = columns
                    target_cmp_x = self.compare_x_var.get()
                    if not target_cmp_x or target_cmp_x not in columns:
                        target_cmp_x = '循环时间（计算）'
                    self.compare_x_combo.set(target_cmp_x)
                    self.compare_x_var.set(target_cmp_x)
                finally:
                    self.compare_x_combo.blockSignals(False)
            
            if self.file_type.get() == "battery" and hasattr(self, 'time_col') and self.time_col.get():
                time_col_name = self.time_col.get()
                base_time_name = time_col_name.replace('_时间差(s)', '')
                time_diff_col = f"{base_time_name}_时间差(s)"

                if is_compare:
                    cur_cmp_x = self.compare_x_var.get()
                    if cur_cmp_x and cur_cmp_x in columns:
                        self.x_combo.set(cur_cmp_x)
                    else:
                        self.x_combo.set('循环时间（计算）')
                else:
                    target_x = None
                    if getattr(self, '_time_col_just_changed', False):
                        if time_diff_col in columns:
                            target_x = time_diff_col
                        elif time_col_name in columns:
                            target_x = time_col_name
                        self._time_col_just_changed = False

                    if not target_x:
                        prev_x = getattr(self, '_prev_regular_x_col', '')
                        if prev_x and prev_x in columns:
                            target_x = prev_x
                        elif self.x_axis.get() and self.x_axis.get() in columns:
                            target_x = self.x_axis.get()
                        elif time_diff_col in columns:
                            target_x = time_diff_col
                        elif time_col_name in columns:
                            target_x = time_col_name
                        else:
                            target_x = columns[0]

                    self.x_combo.set(target_x)
                    self.x_axis.set(target_x)
            else:
                self.x_combo.set(columns[0])
            
            saved_selections = [list(sel) for sel in self.y_selections]
            for i, listbox in enumerate(self.y_listboxes):
                listbox.blockSignals(True)
                try:
                    listbox.delete()
                    target_sel = saved_selections[i] if i < len(saved_selections) else []
                    new_sel = []
                    filter_txt = self.y_filter_entries[i].text().strip().lower() if (hasattr(self, 'y_filter_entries') and i < len(self.y_filter_entries)) else ""
                    for col in self.result_df.columns:
                        if col != 'Index':
                            listbox.insert('end', col)
                            idx = listbox.count() - 1
                            item = listbox.item(idx)
                            if item:
                                if col in target_sel:
                                    item.setSelected(True)
                                    new_sel.append(col)
                                if filter_txt and filter_txt not in col.lower():
                                    item.setHidden(True)
                    self.y_selections[i] = new_sel
                finally:
                    listbox.blockSignals(False)
                    
        except Exception as e:
            self.update_status(f"更新列表失败: {str(e)}")

    def reset_plot_config(self):
        """重置图表与图例配置参数"""
        self.font_family.set("Microsoft YaHei")
        self.font_size.set("18")
        self.legend_font_size.set("18")
        self.legend_cols.set("1")
        self.frame_width.set("1.5")
        self.line_width.set("1.5")
        self.legend_visible.set(True)
        self.legend_y.set("1.02")
        self.legend_x_positions_str.set("0, 0.3, 0.7")
        if len(self.line_styles) >= 3:
            self.line_styles[0].set("实线")
            self.line_styles[1].set("虚线")
            self.line_styles[2].set("点划线")
        if len(self.color_schemes) >= 3:
            self.color_schemes[0].set("Tab10")
            self.color_schemes[1].set("Set1")
            self.color_schemes[2].set("Dark2")
        if len(self.markers) >= 3:
            self.markers[0].set("无")
            self.markers[1].set("无")
            self.markers[2].set("无")
        self.marker_size_var.set("5")
        self.markevery_var.set("1")
        if hasattr(self, 'x_settings'):
            for s in self.x_settings:
                if 'title_visible' in s:
                    s['title_visible'].set(True)
        if hasattr(self, 'y_settings'):
            for s in self.y_settings:
                if 'title_visible' in s:
                    s['title_visible'].set(True)
        self.update_font_and_plot()

    def update_panel_font(self):
        """更新左侧配置面板字号与字体类型"""
        font_fam = self.panel_font_family.get() if hasattr(self, 'panel_font_family') and self.panel_font_family.get() else 'Microsoft YaHei'
        font_sz = self.panel_font_size.get() if hasattr(self, 'panel_font_size') and self.panel_font_size.get() else '13'
        try:
            font_sz_int = int(font_sz)
        except ValueError:
            font_sz_int = 13
        
        style = f"""
            QWidget#controlWidget, QWidget#controlWidget QLabel, QWidget#controlWidget QLineEdit, 
            QWidget#controlWidget QComboBox, QWidget#controlWidget QCheckBox, QWidget#controlWidget QRadioButton, 
            QWidget#controlWidget QPushButton, QWidget#controlWidget QGroupBox, QWidget#controlWidget QListWidget {{
                font-family: "{font_fam}", "Microsoft YaHei", sans-serif;
                font-size: {font_sz_int}px;
            }}
            QWidget#controlWidget QGroupBox {{
                font-weight: bold;
                font-size: {font_sz_int + 1}px;
            }}
        """
        if hasattr(self, 'control_widget') and self.control_widget:
            self.control_widget.setStyleSheet(style)

    def get_default_panel_width(self):
        """默认面板宽度为 560px"""
        return 560

    def nativeEvent(self, eventType, message):
        """Windows 原生事件：通过 WM_SIZING 精确检测用户拖拽的是哪一侧窗口边框"""
        try:
            if eventType == b'windows_generic_MSG':
                import ctypes
                import ctypes.wintypes
                msg = ctypes.wintypes.MSG.from_address(int(message))
                WM_SIZING = 0x0214
                WM_EXITSIZEMOVE = 0x0232
                if msg.message == WM_SIZING:
                    # wParam: 1=LEFT, 2=RIGHT, 3=TOP, 4=TOPLEFT,
                    # 5=TOPRIGHT, 6=BOTTOM, 7=BOTTOMLEFT, 8=BOTTOMRIGHT
                    self._native_left_border_drag = msg.wParam in (1, 4, 7)
                elif msg.message == WM_EXITSIZEMOVE:
                    self._native_left_border_drag = False
        except Exception:
            pass
        return super().nativeEvent(eventType, message)

    def resizeEvent(self, event):
        """窗口外框拖拽时的 splitter 布局调整与高度比例同步：
        - 拖动左外框 → 面板宽度变化，画布不动
        - 拖动右外框 → Qt stretch factor (0,1) 自动处理，画布变化，面板不动
        - 拖动上下外框 → 实时计算窗口高度占屏幕可用高度比例并同步显示
        """
        super().resizeEvent(event)
        if getattr(self, '_is_syncing_splitter', False):
            return
        if self.isMaximized():
            return

        old_sz = event.oldSize()
        new_sz = event.size()
        if not old_sz.isValid() or old_sz.width() <= 0:
            return

        dw = new_sz.width() - old_sz.width()
        dh = new_sz.height() - old_sz.height()

        if dw != 0 and hasattr(self, 'splitter') and self.splitter:
            is_left_drag = getattr(self, '_native_left_border_drag', False)

            if is_left_drag:
                # 拖动左外框：Qt 默认会把增量给画布（stretch=1），
                # 我们需要反转：把增量给面板，画布宽度保持不变
                target_c = int(getattr(self, '_saved_canvas_width', 1000))
                handle_w = self.splitter.handleWidth()
                # 20 为 main_layout 的左右 margin (10+10)
                new_p = max(200, new_sz.width() - target_c - handle_w - 20)

                self._is_syncing_splitter = True
                try:
                    self.splitter.setSizes([new_p, target_c])
                finally:
                    self._is_syncing_splitter = False

                self._saved_panel_width = new_p
            else:
                # 拖动右外框：Qt stretch factor (0,1) 已自动处理，
                # 只需读取 splitter 的实际尺寸来更新内存中的跟踪值
                sizes = self.splitter.sizes()
                if sizes and len(sizes) >= 2:
                    self._saved_panel_width = sizes[0]
                    self._saved_canvas_width = sizes[1]

        if dw != 0 or dh != 0:
            self._sync_size_display()

    def _sync_size_display(self):
        """同步面板/画布宽度及窗口高度比例显示到输入框"""
        p = int(getattr(self, '_saved_panel_width', 560))
        c = int(getattr(self, '_saved_canvas_width', 1000))
        if hasattr(self, 'panel_width_var'):
            self.panel_width_var.set(str(p))
        if hasattr(self, 'canvas_width_var'):
            self.canvas_width_var.set(str(c))
        if hasattr(self, 'panel_width_entry') and self.panel_width_entry:
            if not self.panel_width_entry.hasFocus() and self.panel_width_entry.text() != str(p):
                self.panel_width_entry.setText(str(p))
        if hasattr(self, 'canvas_width_entry') and self.canvas_width_entry:
            if not self.canvas_width_entry.hasFocus() and self.canvas_width_entry.text() != str(c):
                self.canvas_width_entry.setText(str(c))

        screen = QApplication.primaryScreen()
        if screen and not self.isMaximized():
            geo = screen.availableGeometry()
            if geo.height() > 0:
                pct = round(self.height() / geo.height(), 2)
                pct = max(0.20, min(1.00, pct))
                pct_str = f"{pct:.2f}"
                if hasattr(self, 'win_height_pct_var'):
                    self.win_height_pct_var.set(pct_str)
                if hasattr(self, 'win_height_pct_entry') and self.win_height_pct_entry:
                    if not self.win_height_pct_entry.hasFocus() and self.win_height_pct_entry.text() != pct_str:
                        self.win_height_pct_entry.setText(pct_str)

    def on_splitter_moved(self, pos, index):
        if getattr(self, '_is_syncing_splitter', False):
            return
        if hasattr(self, 'splitter') and self.splitter:
            sizes = self.splitter.sizes()
            if sizes and len(sizes) >= 2:
                panel_w, canvas_w = sizes[0], sizes[1]
                saved_p = getattr(self, '_saved_panel_width', 560)
                if abs(panel_w - saved_p) >= 2:
                    self._saved_panel_width = panel_w
                    self._saved_canvas_width = canvas_w
                    
                    self._is_syncing_splitter = True
                    try:
                        self.splitter.setStretchFactor(0, 0)
                        self.splitter.setStretchFactor(1, 1)
                        if hasattr(self, 'panel_width_var'):
                            self.panel_width_var.set(str(panel_w))
                        if hasattr(self, 'canvas_width_var'):
                            self.canvas_width_var.set(str(canvas_w))
                        if hasattr(self, 'panel_width_entry') and self.panel_width_entry:
                            self.panel_width_entry.setText(str(panel_w))
                        if hasattr(self, 'canvas_width_entry') and self.canvas_width_entry:
                            self.canvas_width_entry.setText(str(canvas_w))
                    finally:
                        self._is_syncing_splitter = False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            if hasattr(self, 'splitter') and self.splitter:
                self._apply_proportional_splitter_sizes()

    def _apply_proportional_splitter_sizes(self):
        """窗口最大化或状态改变时：按当前面板与画布的比值，结合当前屏幕/窗口尺寸重新分配宽度"""
        if not hasattr(self, 'splitter') or not self.splitter:
            return
            
        cur_p = int(getattr(self, '_saved_panel_width', 560))
        cur_c = int(getattr(self, '_saved_canvas_width', 1000))
        
        self._is_syncing_splitter = True
        try:
            if self.isMaximized():
                from PySide6.QtWidgets import QApplication
                screen_geom = QApplication.primaryScreen().availableGeometry()
                avail_w = max(1000, screen_geom.width() - 40)
                total_saved = max(1, cur_p + cur_c)
                ratio = cur_p / total_saved
                
                new_p = int(avail_w * ratio)
                new_c = avail_w - new_p
            else:
                new_p = cur_p
                new_c = cur_c

            self.splitter.setSizes([new_p, new_c])
            self.splitter.setStretchFactor(0, 0)
            self.splitter.setStretchFactor(1, 1)

            if hasattr(self, 'panel_width_var'):
                self.panel_width_var.set(str(new_p))
            if hasattr(self, 'canvas_width_var'):
                self.canvas_width_var.set(str(new_c))
        finally:
            self._is_syncing_splitter = False

        if hasattr(self, 'on_window_resize'):
            self.on_window_resize()

    def on_step_filter_changed(self):
        """工步筛选改变：更新X轴下拉列，并立刻重新绘制当前视图"""
        if hasattr(self, 'step_filter_combo') and self.step_filter_combo:
            self.step_filter.set(self.step_filter_combo.currentText())
        self.update_file_type()
        if self.file_type.get() == "battery" and self.cycle_compare_var.get():
            step_val = self.step_filter.get()
            if step_val == "全部":
                self.compare_x_var.set("循环时间（计算）")
            # 如果 step_val != "全部"，100% 保留用户在 compare_x_var 中自主选择的列（例如 "容量（计算）"），绝不清空或重置为循环时间！
        self.update_plot()

    def on_cycle_filter_changed(self):
        """循环筛选改变：立刻重绘当前视图"""
        if hasattr(self, 'cycle_filter_combo') and self.cycle_filter_combo:
            self.cycle_filter.set(self.cycle_filter_combo.currentText())
        self.update_plot()

    def save_advanced_settings(self):
        """点击高级设置面板中的【保存设置】按钮：将高级设置参数写入 settings.json 持久化保存"""
        try:
            p_val = int(self.panel_width_var.get())
            if p_val >= 200:
                self._saved_panel_width = p_val
        except ValueError:
            pass

        try:
            c_val = int(self.canvas_width_var.get())
            if c_val >= 200:
                self._saved_canvas_width = c_val
        except ValueError:
            pass

        self.on_panel_width_entry_changed()
        self.on_canvas_width_entry_changed()

        # 设置标志，让 save_settings 这一次更新布局尺寸
        self._update_layout_on_next_save = True
        if hasattr(self, 'save_settings'):
            self.save_settings()
        self.update_status("高级设置已保存成功")

    def on_panel_width_entry_changed(self):
        """修改【面板宽度】输入框：保持画布宽度不变，调整主窗口总宽度以匹配新面板宽度"""
        if getattr(self, '_is_syncing_splitter', False):
            return
        try:
            new_panel_w = int(self.panel_width_var.get())
            if new_panel_w >= 200 and hasattr(self, 'splitter') and self.splitter:
                try:
                    cur_c = int(self.canvas_width_var.get())
                except Exception:
                    cur_c = 1000
                
                self._saved_panel_width = new_panel_w
                self._saved_canvas_width = cur_c

                self._is_syncing_splitter = True
                try:
                    if not self.isMaximized():
                        self.resize(new_panel_w + cur_c, self.height())
                    self.splitter.setSizes([new_panel_w, cur_c])
                    self.splitter.setStretchFactor(0, 0)
                    self.splitter.setStretchFactor(1, 1)
                finally:
                    self._is_syncing_splitter = False

                if hasattr(self, 'on_window_resize'):
                    self.on_window_resize()
        except ValueError:
            pass

    def on_canvas_width_entry_changed(self):
        """修改【画布宽度】输入框：保持面板宽度不变，调整主窗口总宽度以匹配新画布宽度"""
        if getattr(self, '_is_syncing_splitter', False):
            return
        try:
            new_canvas_w = int(self.canvas_width_var.get())
            if new_canvas_w >= 200 and hasattr(self, 'splitter') and self.splitter:
                try:
                    cur_p = int(self.panel_width_var.get())
                except Exception:
                    cur_p = 560

                self._saved_panel_width = cur_p
                self._saved_canvas_width = new_canvas_w

                self._is_syncing_splitter = True
                try:
                    if not self.isMaximized():
                        self.resize(cur_p + new_canvas_w, self.height())
                    self.splitter.setSizes([cur_p, new_canvas_w])
                    self.splitter.setStretchFactor(0, 0)
                    self.splitter.setStretchFactor(1, 1)
                finally:
                    self._is_syncing_splitter = False

                if hasattr(self, 'on_window_resize'):
                    self.on_window_resize()
        except ValueError:
            pass

    def center_on_screen(self):
        """将主窗口中心与当前显示器屏幕中心对齐，高度始终使用 win_height_pct 比例"""
        try:
            screen = QApplication.primaryScreen()
            if screen:
                geo = screen.availableGeometry()
                win_geo = self.frameGeometry()
                
                pct = self.safe_float_convert(self.win_height_pct_var.get() if hasattr(self, 'win_height_pct_var') else '0.85', 0.85)
                target_h = int(geo.height() * pct)

                max_allowed_w = int(geo.width() * 0.95)
                new_w = min(win_geo.width(), max_allowed_w)
                new_h = min(target_h, int(geo.height() * 0.95))
                
                if not self.isMaximized():
                    self.resize(new_w, new_h)
                    win_geo = self.frameGeometry()

                center_x = geo.left() + (geo.width() - win_geo.width()) // 2
                center_y = geo.top() + (geo.height() - win_geo.height()) // 2
                self.move(max(geo.left(), center_x), max(geo.top(), center_y))
        except Exception as e:
            if hasattr(self, 'logger'):
                self.logger.error(f"窗口居中失败: {str(e)}")

    def apply_loaded_panel_and_canvas_width(self):
        """加载 settings.json 后：应用保存的面板宽度、画布宽度，高度使用 win_height_pct 比例，并居中屏幕"""
        if not hasattr(self, 'splitter') or not self.splitter:
            return
        pw = int(getattr(self, '_saved_panel_width', 560))
        cw = int(getattr(self, '_saved_canvas_width', 1000))
        self._is_syncing_splitter = True
        try:
            screen = QApplication.primaryScreen()
            if screen:
                geo = screen.availableGeometry()
                total_w = min(pw + cw + self.splitter.handleWidth() + 20, int(geo.width() * 0.95))
                pct = self.safe_float_convert(self.win_height_pct_var.get() if hasattr(self, 'win_height_pct_var') else '0.85', 0.85)
                total_h = int(geo.height() * pct)
            else:
                total_w = pw + cw + 20
                total_h = 750

            if not self.isMaximized():
                self.resize(total_w, total_h)
            self.splitter.setSizes([pw, cw])
            self.splitter.setStretchFactor(0, 0)
            self.splitter.setStretchFactor(1, 1)
            if hasattr(self, 'panel_width_var'):
                self.panel_width_var.set(str(pw))
            if hasattr(self, 'canvas_width_var'):
                self.canvas_width_var.set(str(cw))
            if hasattr(self, 'panel_width_entry') and self.panel_width_entry:
                if self.panel_width_entry.text() != str(pw):
                    self.panel_width_entry.setText(str(pw))
            if hasattr(self, 'canvas_width_entry') and self.canvas_width_entry:
                if self.canvas_width_entry.text() != str(cw):
                    self.canvas_width_entry.setText(str(cw))
            self.center_on_screen()
        finally:
            self._is_syncing_splitter = False

    def apply_advanced_settings(self):
        """点击高级配置中的应用按钮：立即应用高级参数设置"""
        self.on_panel_width_entry_changed()
        self.on_canvas_width_entry_changed()
        if hasattr(self, 'apply_canvas_background'):
            self.apply_canvas_background()
        self.update_plot()

    def reset_advanced_settings(self):
        self.adv_left_margin_mult.set("4.5")
        self.adv_left_margin_min_px.set("80")
        self.adv_left_margin_min_pct.set("0.08")
        self.adv_label_pad_var.set("10")
        
        self.adv_y3_margin_mult.set("9.5")
        self.adv_y3_margin_min_px.set("170")
        self.adv_y3_max_right_pct.set("0.8")
        
        self.adv_y2_margin_mult.set("4.0")
        self.adv_y2_margin_min_px.set("75")
        self.adv_y2_max_right_pct.set("0.9")
        
        self.adv_y1_margin_mult.set("1.5")
        self.adv_y1_margin_min_px.set("20")
        self.adv_y1_max_right_pct.set("0.97")
        
        self.panel_font_family.set("Microsoft YaHei")
        self.panel_font_size.set("13")
        self.win_height_pct_var.set("0.85")
        self.canvas_bg_var.set("默认(白色)")
        
        def_panel_w = 560
        def_canvas_w = 1000
        self._saved_panel_width = def_panel_w
        self._saved_canvas_width = def_canvas_w
        self._last_browse_dir = os.path.abspath(".")
        
        self.panel_width_var.set(str(def_panel_w))
        self.canvas_width_var.set(str(def_canvas_w))
        if hasattr(self, 'panel_width_entry') and self.panel_width_entry:
            self.panel_width_entry.setText(str(def_panel_w))
        if hasattr(self, 'canvas_width_entry') and self.canvas_width_entry:
            self.canvas_width_entry.setText(str(def_canvas_w))
            
        self._is_syncing_splitter = True
        try:
            total_w = def_panel_w + def_canvas_w + (self.splitter.handleWidth() if hasattr(self, 'splitter') and self.splitter else 5) + 20
            if not self.isMaximized():
                self.resize(total_w, self.height())
            if hasattr(self, 'splitter') and self.splitter:
                self.splitter.setSizes([def_panel_w, def_canvas_w])
            self.center_on_screen()
        finally:
            self._is_syncing_splitter = False
                
        self.update_panel_font()
        self.apply_canvas_background()
        self.update_plot()

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, '_has_shown_once', False):
            self._has_shown_once = True
            def_p = int(getattr(self, '_saved_panel_width', 560))
            def_c = int(getattr(self, '_saved_canvas_width', 1000))
            self._is_syncing_splitter = True
            try:
                total_w = def_p + def_c + (self.splitter.handleWidth() if hasattr(self, 'splitter') and self.splitter else 5) + 20
                if not self.isMaximized():
                    self.resize(total_w, self.height())
                if hasattr(self, 'splitter') and self.splitter:
                    self.splitter.setSizes([def_p, def_c])
                if hasattr(self, 'panel_width_var'):
                    self.panel_width_var.set(str(def_p))
                if hasattr(self, 'canvas_width_var'):
                    self.canvas_width_var.set(str(def_c))
                if hasattr(self, 'panel_width_entry') and self.panel_width_entry:
                    self.panel_width_entry.setText(str(def_p))
                if hasattr(self, 'canvas_width_entry') and self.canvas_width_entry:
                    self.canvas_width_entry.setText(str(def_c))
                self.center_on_screen()
            finally:
                self._is_syncing_splitter = False

    def _sync_gen_sim_bar(self, active_mode_key: str, active_view_idx: int):
        """同步 GENERAL 面板顶部的仿真模式/视图快捷切换栏。"""
        if not hasattr(self, 'gen_sim_bar'):
            return
        self._gen_sim_active = True
        modes = []
        if getattr(self, 'peukert_last_result', None):
            modes.append(("peukert", "Peukert 容量估计"))
        if getattr(self, 'sim_results', None):
            modes.append(("sim1d", "1D 热失控仿真"))
        if getattr(self, 'fvm3d_last_result', None):
            modes.append(("fvm3d", "3D 瞬态热仿真"))
        if not modes:
            self._gen_sim_active = False
            self.gen_sim_bar.setVisible(False)
            return

        self._gen_sim_mode_keys = [k for k, _ in modes]
        self.gen_sim_mode_combo.blockSignals(True)
        try:
            self.gen_sim_mode_combo.clear()
            for _, label in modes:
                self.gen_sim_mode_combo.addItem(label)
            m_idx = self._gen_sim_mode_keys.index(active_mode_key) if active_mode_key in self._gen_sim_mode_keys else 0
            self.gen_sim_mode_combo.setCurrentIndex(m_idx)
        finally:
            self.gen_sim_mode_combo.blockSignals(False)

        self._populate_gen_sim_views(active_mode_key, active_view_idx)
        self.gen_sim_bar.setVisible(self.file_type.get() == "processed")

    def _populate_gen_sim_views(self, mode_key: str, view_idx: int = 0):
        if mode_key == "peukert":
            views = [
                "多倍率/单温度矩阵",
                "多倍率/单温度曲线",
                "全温域交叉验证矩阵",
                "全温域交叉验证曲线",
                "误差与容量衰减分析",
            ]
        elif mode_key == "sim1d":
            views = [
                "厚度方向各测点温度",
                "反应物平均浓度",
                "反应物平均反应速率",
                "反应物最大反应速率",
                "全域放热与加热功率",
                "全部时程曲线",
            ]
        elif mode_key == "fvm3d":
            views = [
                "1D 温度/产热功率曲线",
                "1D 空间温差演化曲线",
                "全部 1D 演化曲线",
            ]
        else:
            views = []
        self.gen_sim_view_combo.blockSignals(True)
        try:
            self.gen_sim_view_combo.clear()
            self.gen_sim_view_combo.addItems(views)
            if views:
                self.gen_sim_view_combo.setCurrentIndex(max(0, min(len(views) - 1, int(view_idx))))
        finally:
            self.gen_sim_view_combo.blockSignals(False)

    def _on_gen_sim_mode_changed(self, idx: int):
        keys = getattr(self, '_gen_sim_mode_keys', [])
        if idx < 0 or idx >= len(keys):
            return
        mode_key = keys[idx]
        self._populate_gen_sim_views(mode_key, 0)
        self._on_gen_sim_view_changed(0)

    def _on_gen_sim_view_changed(self, v_idx: int):
        keys = getattr(self, '_gen_sim_mode_keys', [])
        m_idx = self.gen_sim_mode_combo.currentIndex()
        if m_idx < 0 or m_idx >= len(keys) or v_idx < 0:
            return
        mode_key = keys[m_idx]
        if mode_key == "peukert" and hasattr(self, 'import_peukert_to_general'):
            self.import_peukert_to_general(view_idx=v_idx)
        elif mode_key == "sim1d" and hasattr(self, 'import_sim1d_to_general'):
            self.import_sim1d_to_general(view_idx=v_idx)
        elif mode_key == "fvm3d" and hasattr(self, 'import_fvm3d_to_general'):
            self.import_fvm3d_to_general(view_idx=v_idx)

    def import_dataframe_to_general(
        self,
        df,
        x_col: str,
        y1_cols: list,
        y2_cols: list = None,
        x_title: str = "",
        y1_title: str = "",
        y2_title: str = "",
        status_msg: str = "",
        sim_mode_key: str = None,
        sim_view_idx: int = 0,
    ):
        """将仿真曲线 DataFrame 直接导入 GENERAL 绘图面板并自动设置 X/Y 选中列、标题与范围。"""
        import numpy as np
        if df is None or df.empty:
            QMessageBox.warning(self, "提示", "当前没有可导入绘图的有效曲线数据。")
            return

        if hasattr(self, 'stop_fvm3d_playback'):
            self.stop_fvm3d_playback()
        if hasattr(self, '_unbind_fvm3d_cursor_events'):
            self._unbind_fvm3d_cursor_events()

        # 切换到 GENERAL 模式（标记为仿真导入绘图，避免触发默认轴范围重置）
        self._importing_sim_to_general = True
        try:
            if hasattr(self, 'radio_processed'):
                self.radio_processed.setChecked(True)
            self.file_type.set("processed")
            self.update_file_type()
        finally:
            self._importing_sim_to_general = False

        # 清空旧的 Y 轴筛选文本，防止切换视图后残留旧筛选条件
        if hasattr(self, 'y_filter_entries'):
            for fe in self.y_filter_entries:
                fe.blockSignals(True)
                try:
                    fe.clear()
                finally:
                    fe.blockSignals(False)

        # 载入 DataFrame 并刷新列选项
        self.result_df = df.copy()
        self.update_listboxes()

        # 设置 X 轴列（同步单 X 与 General 多 X）
        if x_col in self.result_df.columns:
            self.x_axis.set(x_col)
            if hasattr(self, 'x_combo'):
                self.x_combo.set(x_col)
            if hasattr(self, 'x_combos'):
                for i, xc in enumerate(self.x_combos):
                    xc.blockSignals(True)
                    try:
                        if hasattr(self, 'x_settings') and i < len(self.x_settings):
                            self.x_settings[i]['col'].set(x_col)
                        xc.set(x_col)
                    finally:
                        xc.blockSignals(False)

        # 计算并更新 X 轴范围与标题
        def _auto_range(cols):
            vals = []
            for c in cols:
                if c in self.result_df.columns:
                    arr = pd.to_numeric(self.result_df[c], errors='coerce').dropna().to_numpy(dtype=float)
                    if arr.size > 0:
                        vals.append(arr)
            if not vals:
                return None, None
            all_v = np.concatenate(vals)
            vmin, vmax = float(np.nanmin(all_v)), float(np.nanmax(all_v))
            if np.isclose(vmin, vmax):
                pad = max(1.0, abs(vmin) * 0.1)
                return vmin - pad, vmax + pad
            pad = (vmax - vmin) * 0.08
            return vmin - pad, vmax + pad

        def _fmt_bound(v):
            if abs(v) >= 100:
                return f"{v:.1f}"
            if abs(v) >= 1:
                return f"{v:.2f}"
            return f"{v:.3g}"

        if x_col in self.result_df.columns:
            x_arr = pd.to_numeric(self.result_df[x_col], errors='coerce').dropna().to_numpy(dtype=float)
            if x_arr.size > 0:
                xmin, xmax = float(np.nanmin(x_arr)), float(np.nanmax(x_arr))
                if np.isclose(xmin, xmax):
                    xmax = xmin + 1.0
                if hasattr(self, 'x_settings'):
                    for xs_item in self.x_settings:
                        xs_item['min'].set(_fmt_bound(xmin))
                        xs_item['max'].set(_fmt_bound(xmax))
                        xs_item['title'].set(x_title or x_col)
        if x_title:
            if hasattr(self, 'x_title') and hasattr(self.x_title, 'setText'):
                self.x_title.setText(x_title)
            elif hasattr(self, 'x_title') and hasattr(self.x_title, 'set'):
                self.x_title.set(x_title)

        # 清空并按目标列选中 Y1 / Y2，同时同步 self.y_selections
        y2_cols = list(y2_cols) if y2_cols else []
        y1_set = set(y1_cols or [])
        y2_set = set(y2_cols)
        synced_selections = [[], [], []]
        for idx_lb, lb in enumerate(self.y_listboxes):
            lb.blockSignals(True)
            try:
                lb.clearSelection()
                target_set = y1_set if idx_lb == 0 else (y2_set if idx_lb == 1 else set())
                if target_set:
                    for row_i in range(lb.count()):
                        it = lb.item(row_i)
                        if it and it.text() in target_set:
                            it.setSelected(True)
                            synced_selections[idx_lb].append(it.text())
            finally:
                lb.blockSignals(False)
        if hasattr(self, 'y_selections'):
            for idx_s in range(min(len(self.y_selections), 3)):
                self.y_selections[idx_s] = synced_selections[idx_s]

        # 自动更新 Y1 / Y2 范围与标题
        if len(self.y_settings) > 0:
            y1_lo, y1_hi = _auto_range(y1_cols or [])
            if y1_lo is not None and y1_hi is not None:
                self.y_settings[0]['min'].set(_fmt_bound(y1_lo))
                self.y_settings[0]['max'].set(_fmt_bound(y1_hi))
            if y1_title:
                self.y_settings[0]['title'].set(y1_title)
        if len(self.y_settings) > 1:
            if y2_cols:
                y2_lo, y2_hi = _auto_range(y2_cols)
                if y2_lo is not None and y2_hi is not None:
                    self.y_settings[1]['min'].set(_fmt_bound(y2_lo))
                    self.y_settings[1]['max'].set(_fmt_bound(y2_hi))
                if y2_title:
                    self.y_settings[1]['title'].set(y2_title)
            else:
                self.y_settings[1]['min'].set("")
                self.y_settings[1]['max'].set("")

        if sim_mode_key:
            self._sync_gen_sim_bar(sim_mode_key, sim_view_idx)
        if status_msg:
            self.update_status(status_msg)
        self.update_plot(force=True)

    def closeEvent(self, event):
        """窗口关闭时的清理工作"""
        try:
            if hasattr(self, 'stop_fvm3d_playback'):
                self.stop_fvm3d_playback()
            for w_attr in ('tr_id_worker', 'sim_worker', 'arc_id_worker', 'fvm3d_worker', 'peukert_worker', 'normmodel_worker', 'hgp_worker'):
                w = getattr(self, w_attr, None)
                if w is not None and hasattr(w, 'isRunning') and w.isRunning():
                    try:
                        if hasattr(w, 'cancel'):
                            w.cancel()
                    except Exception:
                        pass
            self.clear_memory()
            logging.shutdown()
            event.accept()
            os._exit(0)
        except Exception as e:
            print(f"关闭程序时出错: {str(e)}")
            event.accept()
            os._exit(1)
