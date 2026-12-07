import os
import time
import threading
import pandas as pd
import openpyxl

from PySide6.QtWidgets import QMessageBox, QFileDialog
from PySide6.QtCore import QTimer

try:
    from python_calamine import CalamineWorkbook
    HAS_CALAMINE = True
except ImportError:
    HAS_CALAMINE = False

class DataLoaderMixin:
    def process_data(self):
        """处理Excel/CSV数据"""
        try:
            file_path = self.file_path.get()
            if not os.path.exists(file_path):
                self.update_status("错误：文件不存在", clear=True)
                return
                
            self.set_buttons_state(False)
            
            file_type = self.file_type.get()
            sheet_name = self.sheet_name.get()
            start_row_str = self.start_row.get()
            
            threading.Thread(
                target=self._bg_process_data,
                args=(file_path, file_type, sheet_name, start_row_str),
                daemon=True
            ).start()
            
        except Exception as e:
            error_msg = f"启动处理线程失败: {str(e)}"
            self.logger.error(error_msg)
            self.update_status(error_msg, clear=True)
            self.set_buttons_state(True)

    def _read_single_or_multi_excel_sheet(self, file_path, sheet_name_input, start_row=0, skiprows=0):
        """通用 Excel 读取函数：支持单 Sheet 或多 Sheet 合并读取"""
        all_sheets = []
        try:
            engine = 'calamine' if HAS_CALAMINE else None
            excel_file = pd.ExcelFile(file_path, engine=engine)
            all_sheets = list(excel_file.sheet_names)
            excel_file.close()
        except Exception:
            try:
                wb = openpyxl.load_workbook(file_path, read_only=True)
                all_sheets = list(wb.sheetnames)
                wb.close()
            except Exception:
                all_sheets = []

        if not all_sheets:
            raise ValueError("无法解析 Excel 中的 Sheet 结构")

        input_str = str(sheet_name_input).strip()
        is_merge_checked = hasattr(self, 'merge_sheets_var') and bool(self.merge_sheets_var.get())
        
        # 判断要读取的 Sheet 列表
        is_all = (
            is_merge_checked or
            input_str == "[全部Sheet合并]" or 
            "[全部" in input_str or 
            input_str.lower() in ["all", "全部", "[all]"]
        )
        
        if is_all:
            target_sheets = all_sheets
        elif ',' in input_str or ';' in input_str:
            parts = [p.strip() for p in input_str.replace(';', ',').split(',') if p.strip()]
            target_sheets = [s for s in parts if s in all_sheets]
            if not target_sheets:
                target_sheets = [all_sheets[0]]
        elif input_str in all_sheets:
            target_sheets = [input_str]
        else:
            target_sheets = [all_sheets[0]]

        if len(target_sheets) > 1:
            self.msg_queue.put({
                'type': 'status', 
                'message': f"准备合并读取 {len(target_sheets)} 个 Sheet ({', '.join(target_sheets[:3])}{'...' if len(target_sheets)>3 else ''})..."
            })

        dfs = []
        for s_idx, s_name in enumerate(target_sheets):
            if len(target_sheets) > 1:
                self.msg_queue.put({
                    'type': 'status', 
                    'message': f"正在读取 Sheet ({s_idx+1}/{len(target_sheets)}): '{s_name}'..."
                })
            
            df_s = None
            # 优先使用 Polars 快速读取
            try:
                import polars as pl
                read_opts = {}
                eff_header = skiprows if skiprows > 0 else start_row
                if eff_header > 0:
                    read_opts['header_row'] = eff_header
                df_pl = pl.read_excel(
                    file_path,
                    sheet_name=s_name,
                    read_options=read_opts
                )
                df_s = pd.DataFrame(df_pl.to_dict(as_series=False))
                df_s.columns = [col.replace('__UNNAMED__', 'Unnamed: ') if str(col).startswith('__UNNAMED__') else col for col in df_s.columns]
                df_s = df_s.dropna(how='all')
            except Exception:
                df_s = None

            # 备选 A: Calamine / pandas
            if df_s is None:
                use_cal = HAS_CALAMINE
                if use_cal:
                    try:
                        skip_arg = skiprows if skiprows > 0 else (start_row if start_row > 0 else None)
                        df_s = pd.read_excel(
                            file_path,
                            sheet_name=s_name,
                            skiprows=skip_arg,
                            engine='calamine'
                        )
                        df_s = df_s.dropna(how='all')
                    except Exception:
                        use_cal = False
                
                # 备选 B: openpyxl read-only 模式
                if not use_cal:
                    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
                    sheet = wb[s_name] if s_name in wb.sheetnames else wb.active
                    data = []
                    header = None
                    eff_start = skiprows if skiprows > 0 else start_row
                    for r_idx, row in enumerate(sheet.iter_rows(values_only=True)):
                        if r_idx < eff_start:
                            continue
                        if r_idx == eff_start:
                            header = list(row)
                        else:
                            data.append(row)
                    df_s = pd.DataFrame(data, columns=header)
                    df_s = df_s.dropna(how='all')
                    wb.close()

            if df_s is not None and not df_s.empty:
                dfs.append(df_s)

        if not dfs:
            raise ValueError("未能从 Excel 的指定的 Sheet 中读取到有效数据")

        if len(dfs) == 1:
            return dfs[0]
        else:
            merged_df = pd.concat(dfs, ignore_index=True)
            self.msg_queue.put({
                'type': 'status', 
                'message': f"成功将 {len(dfs)} 个 Sheet 的数据合并为 1 个表 (共 {len(merged_df)} 行)"
            })
            return merged_df

    def _bg_process_data(self, file_path, file_type, sheet_name, start_row_str):
        """后台线程处理函数，避免阻塞 UI 主线程"""
        try:
            try:
                skip_rows = int(self.skip_rows_var.get())
            except ValueError:
                skip_rows = 0
                
            try:
                start_skip = int(self.start_skip_var.get())
            except ValueError:
                start_skip = 0

            if file_type == "raw":
                self.msg_queue.put({'type': 'status', 'message': "开始读取原始Excel文件...", 'clear': True})
                try:
                    start_time = time.time()
                    df = self._read_single_or_multi_excel_sheet(file_path, sheet_name, skiprows=skip_rows)
                    
                    if start_skip > 0:
                        df = df.iloc[start_skip:].reset_index(drop=True)
                    
                    def clean_column_name(col):
                        col = str(col).strip()
                        if '温度' in col:
                            prefix_t = col[:col.find('温度')].strip()
                            if prefix_t:
                                return prefix_t
                        if '（' not in col and '(' not in col:
                            return col
                        
                        parts = col.split()
                        if len(parts) > 1 and parts[-1].isdigit():
                            number = parts[-1]
                            prefix = ' '.join(parts[:-1])
                            if '（' in prefix or '(' in prefix:
                                pos1 = prefix.find('（')
                                pos2 = prefix.find('(')
                                if pos1 == -1: pos1 = len(prefix)
                                if pos2 == -1: pos2 = len(prefix)
                                pos = min(pos1, pos2)
                                prefix = prefix[:pos]
                            return f"{prefix.strip()} {number}"
                        else:
                            pos1 = col.find('（')
                            pos2 = col.find('(')
                            if pos1 == -1: pos1 = len(col)
                            if pos2 == -1: pos2 = len(col)
                            pos = min(pos1, pos2)
                            return col[:pos].strip()
                    
                    df.columns = [clean_column_name(col) for col in df.columns]
                    
                    result_df = pd.DataFrame()
                    result_df['Time'] = df.iloc[:, 0]
                    
                    # Only read the first column as Time, and subsequent non-time, non-empty columns as data
                    seen_cols = {'Time'}
                    for col_idx in range(1, len(df.columns)):
                        col = df.columns[col_idx]
                        col_str = str(col).lower().strip()
                        if 'unnamed' in col_str or col_str == '':
                            continue
                        if any(x in col_str for x in ['时间', 'time', 'ʱ', '[s]', '(s)']):
                            continue
                        unique_col = col
                        dup_idx = 2
                        while unique_col in seen_cols:
                            unique_col = f"{col}_{dup_idx}"
                            dup_idx += 1
                        seen_cols.add(unique_col)
                        result_df[unique_col] = df.iloc[:, col_idx]
                    
                    # Convert all columns to numeric types
                    for col in result_df.columns:
                        result_df[col] = pd.to_numeric(result_df[col], errors='coerce')
                    
                    end_time = time.time()
                    elapsed_time = end_time - start_time
                    self.msg_queue.put({'type': 'status', 'message': f"文件读取完成，耗时: {elapsed_time:.2f}秒"})
                    
                    self.msg_queue.put({'type': 'status', 'message': "数据读取与清洗完成"})
                    self.msg_queue.put({'type': 'raw_done', 'df': result_df, 'message': "数据读取与清洗完成"})
                    
                except Exception as e:
                    self.msg_queue.put({'type': 'error', 'message': f"读取Excel文件失败: {str(e)}"})
                    return

            elif file_type == "battery":
                self.msg_queue.put({'type': 'status', 'message': "开始读取电池数据...", 'clear': True})
                try:
                    start_time = time.time()
                    file_ext = os.path.splitext(file_path)[1].lower()
                    
                    try:
                        start_row = int(start_row_str) - 1
                        if start_row < 0:
                            start_row = 0
                    except ValueError:
                        start_row = 0
                    
                    start_row = start_row + skip_rows

                    if file_ext == '.csv':
                        self.msg_queue.put({'type': 'status', 'message': "正在读取CSV文件..."})
                        df = None
                        
                        try:
                            self.msg_queue.put({'type': 'status', 'message': "尝试使用 Polars 极速读取..."})
                            import polars as pl
                            df_pl = pl.read_csv(file_path, skip_rows=start_row, ignore_errors=True, infer_schema_length=10000)
                            df = pd.DataFrame(df_pl.to_dict(as_series=False))
                            if not df.empty:
                                end_time = time.time()
                                self.msg_queue.put({'type': 'status', 'message': f"使用 Polars 成功读取文件，耗时: {end_time - start_time:.2f}秒"})
                        except ImportError:
                            self.msg_queue.put({'type': 'status', 'message': "未安装 Polars，切换至 Pandas 兼容模式..."})
                        except Exception as pl_err:
                            self.msg_queue.put({'type': 'status', 'message': f"Polars 读取失败（可能编码非 UTF-8 或格式不符）: {str(pl_err)}，切换至 Pandas 兼容模式..."})
                            df = None
                        
                        if df is None:
                            try:
                                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                                    total_lines = sum(1 for _ in f)
                                self.msg_queue.put({'type': 'status', 'message': f"文件总行数: {total_lines}"})
                            except Exception:
                                total_lines = None
                            
                            encodings = ['utf-8', 'gb18030', 'gbk', 'gb2312', 'ascii']
                            
                            for encoding in encodings:
                                try:
                                    self.msg_queue.put({'type': 'status', 'message': f"尝试使用 {encoding} 编码读取..."})
                                    chunks = []
                                    for i, chunk in enumerate(pd.read_csv(file_path, encoding=encoding, 
                                                                         chunksize=self.CHUNK_SIZE, 
                                                                         skiprows=start_row if start_row > 0 else None)):
                                        chunks.append(chunk)
                                        if total_lines:
                                            current_rows = min((i + 1) * self.CHUNK_SIZE, total_lines)
                                            progress = min(100, current_rows / total_lines * 100)
                                            self.msg_queue.put({'type': 'status', 'message': f"读取进度: {progress:.1f}% ({current_rows}/{total_lines}行)"})
                                    
                                    df = pd.concat(chunks, ignore_index=True)
                                    if not df.empty:
                                        end_time = time.time()
                                        self.msg_queue.put({'type': 'status', 'message': f"使用 {encoding} 编码成功读取文件，耗时: {end_time - start_time:.2f}秒"})
                                        break
                                except Exception as e:
                                    self.msg_queue.put({'type': 'status', 'message': f"使用 {encoding} 编码读取失败: {str(e)}"})
                                    continue
                                    
                        if df is None:
                            self.msg_queue.put({'type': 'error', 'message': "读取电池CSV文件失败，所有编码尝试均已失败。"})
                            return
                        df = df.dropna(how='all')
                    else:
                        self.msg_queue.put({'type': 'status', 'message': "正在读取Excel文件...", 'clear': True})
                        start_time = time.time()
                        df = self._read_single_or_multi_excel_sheet(file_path, sheet_name, start_row=start_row)

                    if df is not None and start_skip > 0:
                        df = df.iloc[start_skip:].reset_index(drop=True)

                    cycle_default = None
                    step_default = None
                    time_default = None
                    voltage_default = None
                    current_default = None
                    
                    for col in df.columns:
                        col_lower = str(col).lower()
                        if cycle_default is None and any(x in col_lower for x in ['循环序号', '循环号', '循环', 'cycle']):
                            cycle_default = col
                        if time_default is None and any(x in col_lower for x in ['时间', 'time']):
                            if not col_lower.endswith('_时间差(s)'):
                                time_default = col
                        if voltage_default is None and (any(x in col_lower for x in ['电压', 'voltage', 'volt', 'u(v)']) or col_lower in ['u', 'v']):
                            voltage_default = col
                        if current_default is None and (any(x in col_lower for x in ['电流', 'current', 'curr', 'i(a)', 'i(ma)']) or col_lower in ['i']):
                            current_default = col

                    # Order of priority keywords for step_default auto-matching
                    step_priority_keywords = ['工作模式', '工步状态', '工作状态', '工步类型', '工步名称', 'mode', 'state', 'status', 'phase', 'stage', '工步号', '工步', '过程号', '过程', 'step']
                    for kw in step_priority_keywords:
                        if step_default:
                            break
                        for col in df.columns:
                            if kw in str(col).lower():
                                step_default = col
                                break

                    if not cycle_default and len(df.columns) > 0:
                        cycle_default = df.columns[0]
                    if not step_default and len(df.columns) > 0:
                        step_default = df.columns[min(1, len(df.columns)-1)]
                    if not time_default and len(df.columns) > 0:
                        time_default = df.columns[min(2, len(df.columns)-1)]
                    if not voltage_default and len(df.columns) > 0:
                        voltage_default = df.columns[min(3, len(df.columns)-1)]
                    if not current_default and len(df.columns) > 0:
                        current_default = df.columns[min(4, len(df.columns)-1)]

                    import pandas.api.types as ptypes
                    import warnings
                    self.msg_queue.put({'type': 'status', 'message': "正在转换默认时间列并计算时间差(s)..."})
                    
                    if time_default and time_default in df.columns:
                        df = self.recompute_all_time_diffs(df, time_default, cycle_default, step_default)

                    self.msg_queue.put({'type': 'status', 'message': "正在生成工步 and 循环筛选项..."})
                    cycles = ['全部']
                    if cycle_default:
                        try:
                            unique_vals = df[cycle_default].dropna().unique()
                            def safe_sort_key(val):
                                try:
                                    return (0, float(val))
                                except (ValueError, TypeError):
                                    return (1, str(val))
                            unique_vals = sorted(unique_vals, key=safe_sort_key)
                            for x in unique_vals:
                                try:
                                    if float(x).is_integer():
                                        cycles.append(str(int(x)))
                                    else:
                                        cycles.append(str(x))
                                except ValueError:
                                    cycles.append(str(x))
                        except Exception:
                            cycles = ['全部'] + [str(x) for x in df[cycle_default].dropna().unique()]
                            
                    steps = ['全部']
                    if step_default:
                        try:
                            steps = ['全部'] + [str(x) for x in df[step_default].dropna().unique()]
                        except Exception:
                            pass

                    end_time = time.time()
                    self.msg_queue.put({
                        'type': 'done', 
                        'df': df,
                        'cycles': cycles,
                        'steps': steps,
                        'cycle_default': cycle_default,
                        'step_default': step_default,
                        'time_default': time_default,
                        'voltage_default': voltage_default,
                        'current_default': current_default,
                        'message': f"文件读取完成，耗时: {end_time - start_time:.2f}秒，共读取 {len(df)} 行数据"
                    })
                    
                except Exception as e:
                    self.msg_queue.put({'type': 'error', 'message': f"读取电池数据失败: {str(e)}"})
                    return
            
            else:
                try:
                    start_row = int(start_row_str) - 1
                    if start_row < 0:
                        start_row = 0
                except ValueError:
                    start_row = 0
                
                start_row = start_row + skip_rows
                
                file_ext = os.path.splitext(file_path)[1].lower()
                if file_ext == '.csv':
                    self.msg_queue.put({'type': 'status', 'message': "开始读取CSV文件...", 'clear': True})
                    start_time = time.time()
                    try:
                        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                            total_lines = sum(1 for _ in f)
                        self.msg_queue.put({'type': 'status', 'message': f"文件总行数: {total_lines}"})
                    except Exception:
                        total_lines = None
                    
                    encodings = ['utf-8', 'gb18030', 'gbk', 'gb2312', 'ascii']
                    result_df = None
                    
                    for encoding in encodings:
                        try:
                            self.msg_queue.put({'type': 'status', 'message': f"尝试使用 {encoding} 编码读取..."})
                            chunks = []
                            for i, chunk in enumerate(pd.read_csv(file_path, encoding=encoding, 
                                                                chunksize=self.CHUNK_SIZE, 
                                                                skiprows=start_row if start_row > 0 else None)):
                                chunks.append(chunk)
                                if total_lines:
                                    current_rows = min((i + 1) * self.CHUNK_SIZE, total_lines)
                                    progress = min(100, current_rows / total_lines * 100)
                                    self.msg_queue.put({'type': 'status', 'message': f"读取进度: {progress:.1f}% ({current_rows}/{total_lines}行)"})
                            
                            result_df = pd.concat(chunks, ignore_index=True)
                            if not result_df.empty:
                                end_time = time.time()
                                self.msg_queue.put({'type': 'status', 'message': f"使用 {encoding} 编码成功读取文件，耗时: {end_time - start_time:.2f}秒"})
                                break
                        except Exception as e:
                            self.msg_queue.put({'type': 'status', 'message': f"使用 {encoding} 编码读取失败: {str(e)}"})
                            continue
                    
                    if result_df is not None:
                        if start_skip > 0:
                            result_df = result_df.iloc[start_skip:].reset_index(drop=True)
                        self.msg_queue.put({'type': 'done', 'df': result_df, 'message': f"CSV文件读取完成，共读取 {len(result_df)} 行数据"})
                    else:
                        self.msg_queue.put({'type': 'error', 'message': "读取CSV文件失败，所有编码尝试均已失败。"})
                            
                elif file_ext in ['.xlsx', '.xls']:
                    self.msg_queue.put({'type': 'status', 'message': "开始读取Excel文件...", 'clear': True})
                    try:
                        start_time = time.time()
                        result_df = self._read_single_or_multi_excel_sheet(file_path, sheet_name, start_row=start_row)
                        end_time = time.time()
                        if result_df is not None:
                            if start_skip > 0:
                                result_df = result_df.iloc[start_skip:].reset_index(drop=True)
                            self.msg_queue.put({'type': 'done', 'df': result_df, 'message': f"文件读取完成，耗时: {end_time - start_time:.2f}秒，共读取 {len(result_df)} 行数据"})
                    except Exception as e:
                        self.msg_queue.put({'type': 'error', 'message': f"读取Excel文件失败: {str(e)}"})
                        return
                else:
                    self.msg_queue.put({'type': 'error', 'message': "错误：不支持的文件格式"})
                    return
        except Exception as e:
            self.msg_queue.put({'type': 'error', 'message': f"后台处理发生未知错误: {str(e)}"})

    def _bg_calc_time_diff(self, time_col_name, new_col_name):
        try:
            cycle_col_name = self.cycle_col.get() if hasattr(self, 'cycle_col') else None
            step_col_name = self.step_col.get() if hasattr(self, 'step_col') else None
            
            self.result_df = self.recompute_all_time_diffs(self.result_df, time_col_name, cycle_col_name, step_col_name)
                        
            self.msg_queue.put({
                'type': 'time_diff_done',
                'message': f"计算 {time_col_name} 时间差(s)完成"
            })
        except Exception as e:
            self.msg_queue.put({
                'type': 'error',
                'message': f"计算时间差失败: {str(e)}"
            })

    def browse_file(self):
        if self.file_type.get() == "raw":
            filter_str = "Excel files (*.xlsx);;All files (*.*)"
        else:
            filter_str = "Excel/CSV files (*.xlsx *.csv);;Excel files (*.xlsx);;CSV files (*.csv);;All files (*.*)"
            
        initial_dir = getattr(self, '_last_browse_dir', '')
        if not initial_dir or not os.path.exists(initial_dir):
            if hasattr(self, 'file_path') and self.file_path.get():
                cur_file = self.file_path.get()
                if os.path.exists(cur_file):
                    initial_dir = os.path.dirname(cur_file)
                elif os.path.exists(os.path.dirname(cur_file)):
                    initial_dir = os.path.dirname(cur_file)
            if not initial_dir or not os.path.exists(initial_dir):
                initial_dir = os.path.abspath(".")

        filename, _ = QFileDialog.getOpenFileName(self, "选择文件", initial_dir, filter_str)
        if filename:
            self.file_path.set(filename)
            self._last_browse_dir = os.path.dirname(filename)
            if hasattr(self, 'save_settings'):
                self.save_settings()
            try:
                if filename.endswith('.xlsx') or filename.endswith('.xls'):
                    engine = 'calamine' if HAS_CALAMINE else None
                    excel_file = pd.ExcelFile(filename, engine=engine)
                    sheet_names = list(excel_file.sheet_names)
                    excel_file.close()
                    if sheet_names:
                        combo_options = sheet_names
                        if hasattr(self.sheet_combo, 'clear'):
                            self.sheet_combo.clear()
                            self.sheet_combo.addItems(combo_options)
                        else:
                            self.sheet_combo['values'] = combo_options
                        
                        default_sheet = sheet_names[0]
                        for s_name in sheet_names:
                            if 'data' in s_name.lower() or '数据' in s_name:
                                default_sheet = s_name
                                break
                        self.sheet_combo.set(default_sheet)
                    if hasattr(self, 'sheet_select_btn'):
                        self.sheet_select_btn.setText("多选...")
                        self.sheet_select_btn.setEnabled(True)
                    self.sheet_combo.setEnabled(True)
                else:
                    self.sheet_combo.setEnabled(False)
            except Exception as e:
                QMessageBox.critical(self, "错误", f"读取Excel文件失败: {str(e)}")

    def update_y_options(self):
        """更新Y轴选项"""
        columns = self.result_df.columns.tolist()
        self.x_combo['values'] = columns
        self.x_combo.set(columns[0])
        
        for listbox in self.y_listboxes:
            listbox.delete()
            for col in columns[1:]:
                listbox.insert('end', col)

    def convert_csv_to_xlsx(self):
        """将选中的 CSV 文件转换为 XLSX 文件"""
        file_path = self.file_path.get()
        if not file_path:
            QMessageBox.warning(self, "警告", "请先选择需要转换的 CSV 文件！")
            return
            
        file_ext = os.path.splitext(file_path)[1].lower()
        if file_ext != '.csv':
            QMessageBox.warning(self, "警告", "当前选择的文件不是 CSV 格式！")
            return
            
        self.set_buttons_state(False)
        threading.Thread(target=self._bg_convert_csv_to_xlsx, args=(file_path,), daemon=True).start()

    def _bg_convert_csv_to_xlsx(self, file_path):
        import polars as pl
        import xlsxwriter
        
        filename = os.path.basename(file_path)
        self.msg_queue.put({'type': 'status', 'message': f"开始转换 CSV: {filename}...", 'clear': True})
        
        try:
            start_time = time.time()
            excel_file = os.path.splitext(file_path)[0] + ".xlsx"
            
            MAX_EXCEL_ROWS = 1048575
            workbook = xlsxwriter.Workbook(excel_file, {'constant_memory': True, 'strings_to_numbers': True})
            
            reader = pl.read_csv_batched(file_path, batch_size=MAX_EXCEL_ROWS, ignore_errors=True, infer_schema_length=10000)
            sheet_idx = 1
            total_rows_written = 0
            current_sheet_rows = 0
            worksheet = None
            headers = None
            
            while True:
                batches = reader.next_batches(1)
                if not batches:
                    break
                df = batches[0]
                
                if headers is None:
                    headers = df.columns
                    worksheet = workbook.add_worksheet(f"Sheet{sheet_idx}")
                    worksheet.write_row(0, 0, headers)
                
                for row in df.iter_rows():
                    if current_sheet_rows >= MAX_EXCEL_ROWS:
                        sheet_idx += 1
                        worksheet = workbook.add_worksheet(f"Sheet{sheet_idx}")
                        worksheet.write_row(0, 0, headers)
                        current_sheet_rows = 0
                        self.msg_queue.put({'type': 'status', 'message': f"当前工作表已满，已创建 Sheet{sheet_idx}..."})
                        
                    worksheet.write_row(current_sheet_rows + 1, 0, row)
                    current_sheet_rows += 1
                    total_rows_written += 1
                    
                self.msg_queue.put({'type': 'status', 'message': f"已处理并写入数据：共 {total_rows_written:,} 行"})
                
            if worksheet is None:
                worksheet = workbook.add_worksheet("Sheet1")
                
            self.msg_queue.put({'type': 'status', 'message': f"正在压缩并保存 XLSX 文件..."})
            workbook.close()
            
            elapsed = time.time() - start_time
            msg = f"转换完成！已保存为：{os.path.basename(excel_file)}\n共写入 {total_rows_written:,} 行，耗时: {elapsed:.2f}秒"
            self.msg_queue.put({'type': 'status', 'message': msg})
            
            QTimer.singleShot(0, lambda: QMessageBox.information(self, "成功", f"CSV 转换 Excel 成功！\n保存至：{excel_file}\n耗时: {elapsed:.2f}秒"))
            QTimer.singleShot(0, lambda: self.file_path.set(excel_file))
            QTimer.singleShot(0, self.update_file_type)
            
        except Exception as e:
            error_msg = f"CSV 转换失败: {str(e)}"
            if hasattr(self, 'logger') and self.logger:
                self.logger.error(error_msg)
            self.msg_queue.put({'type': 'error', 'message': error_msg})
            QTimer.singleShot(0, lambda msg=error_msg: QMessageBox.critical(self, "错误", msg))
        finally:
            QTimer.singleShot(0, lambda: self.set_buttons_state(True))

    def save_processed_raw_xlsx(self):
        """将读取并清洗后的 FLOEFD 原始数据保存为 xlsx 文件"""
        if self.result_df is None:
            QMessageBox.warning(self, "警告", "当前无有效数据，请先载入并读取数据！")
            return
        
        file_path = self.file_path.get()
        if not file_path:
            QMessageBox.warning(self, "警告", "未获取到输入文件路径！")
            return
            
        try:
            save_path = os.path.splitext(file_path)[0] + '_processed.xlsx'
            self.set_buttons_state(False)
            self.update_status(f"正在后台保存清洗后的 Excel 文件到: {save_path}...")
            
            threading.Thread(
                target=self._bg_save_processed_xlsx,
                args=(save_path,),
                daemon=True
            ).start()
        except Exception as e:
            QMessageBox.critical(self, "错误", f"启动保存线程失败: {str(e)}")
            self.set_buttons_state(True)

    def _bg_save_processed_xlsx(self, save_path):
        try:
            # 使用 xlsxwriter 引擎保存 DataFrame 到 Excel 格式，并启用 ZIP64 支持防止超大文件报错
            with pd.ExcelWriter(save_path, engine='xlsxwriter', engine_kwargs={'options': {'use_zip64': True}}) as writer:
                self.result_df.to_excel(writer, sheet_name='Sheet1', index=False)
            
            self.msg_queue.put({
                'type': 'status',
                'message': f"数据处理后成功保存到：{save_path}"
            })
            QTimer.singleShot(0, lambda: QMessageBox.information(self, "成功", f"数据已成功保存至：\n{os.path.basename(save_path)}"))
        except Exception as e:
            error_msg = f"保存 Excel 失败: {str(e)}"
            self.logger.error(error_msg)
            self.msg_queue.put({'type': 'error', 'message': error_msg})
    def clean_and_export_floefd(self):
        """读取指定 FLOEFD sheet 文件，按照 SKIP、NULL 清洗数据，并按照 FLOEFD 模式点击保存的格式输出至 FLOEFD_Plot_Data.xlsx"""
        file_path = self.file_path.get()
        if not file_path or not os.path.exists(file_path):
            QMessageBox.warning(self, "警告", "请先选择有效的 FLOEFD 输入文件！")
            return
            
        sheet_name = self.sheet_name.get()
        if not sheet_name:
            QMessageBox.warning(self, "警告", "请先选择需要清洗的表格名称(Sheet)！")
            return
            
        try:
            try:
                skip_rows = int(self.skip_rows_var.get())
            except ValueError:
                skip_rows = 3
            try:
                start_skip = int(self.start_skip_var.get())
            except ValueError:
                start_skip = 8

            self.set_buttons_state(False)
            self.update_status(f"正在后台清洗并导出 FLOEFD 数据: {os.path.basename(file_path)} [{sheet_name}]...")
            
            threading.Thread(
                target=self._bg_clean_and_export_floefd,
                args=(file_path, sheet_name, skip_rows, start_skip),
                daemon=True
            ).start()
        except Exception as e:
            QMessageBox.critical(self, "错误", f"启动清洗导出线程失败: {str(e)}")
            self.set_buttons_state(True)

    def _bg_clean_and_export_floefd(self, file_path, sheet_name, skip_rows, start_skip):
        try:
            start_time = time.time()
            df = self._read_single_or_multi_excel_sheet(file_path, sheet_name, skiprows=skip_rows)
            
            if start_skip > 0:
                df = df.iloc[start_skip:].reset_index(drop=True)
                
            def clean_column_name(col):
                col = str(col).strip()
                if '温度' in col:
                    prefix_t = col[:col.find('温度')].strip()
                    if prefix_t:
                        return prefix_t
                if '（' not in col and '(' not in col:
                    return col
                parts = col.split()
                if len(parts) > 1 and parts[-1].isdigit():
                    number = parts[-1]
                    prefix = ' '.join(parts[:-1])
                    if '（' in prefix or '(' in prefix:
                        pos1 = prefix.find('（')
                        pos2 = prefix.find('(')
                        if pos1 == -1: pos1 = len(prefix)
                        if pos2 == -1: pos2 = len(prefix)
                        pos = min(pos1, pos2)
                        prefix = prefix[:pos]
                    return f"{prefix.strip()} {number}"
                else:
                    pos1 = col.find('（')
                    pos2 = col.find('(')
                    if pos1 == -1: pos1 = len(col)
                    if pos2 == -1: pos2 = len(col)
                    pos = min(pos1, pos2)
                    return col[:pos].strip()

            df.columns = [clean_column_name(col) for col in df.columns]
            
            result_df = pd.DataFrame()
            result_df['Time'] = df.iloc[:, 0]
            
            seen_cols = {'Time'}
            for col_idx in range(1, len(df.columns)):
                col = df.columns[col_idx]
                col_str = str(col).lower().strip()
                if 'unnamed' in col_str or col_str == '':
                    continue
                if any(x in col_str for x in ['时间', 'time', 'ʱ', '[s]', '(s)']):
                    continue
                unique_col = col
                dup_idx = 2
                while unique_col in seen_cols:
                    unique_col = f"{col}_{dup_idx}"
                    dup_idx += 1
                seen_cols.add(unique_col)
                result_df[unique_col] = df.iloc[:, col_idx]
                
            for col in result_df.columns:
                result_df[col] = pd.to_numeric(result_df[col], errors='coerce')
                
            # 清洗列名为保存格式（去除“温度”等冗余后缀）
            save_df = result_df.copy()
            cleaned_cols = []
            for col in save_df.columns:
                if col == 'Time':
                    cleaned_cols.append('Time')
                else:
                    c = self.clean_legend_label(col) if hasattr(self, 'clean_legend_label') else col
                    cleaned_cols.append(c)
            save_df.columns = cleaned_cols
            
            # 确定保存文件路径：与输入文件同名并添加 _Post_时间戳.xlsx
            save_dir = os.path.dirname(os.path.abspath(file_path)) if file_path else "."
            base_name = os.path.splitext(os.path.basename(file_path))[0] if file_path else "FLOEFD_Plot_Data"
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            file_name = os.path.join(save_dir, f"{base_name}_Post_{timestamp}.xlsx")
            
            next_sheet = "sheet1"
            if os.path.exists(file_name):
                try:
                    wb = openpyxl.load_workbook(file_name, read_only=True, keep_links=False)
                    sheet_names = wb.sheetnames
                    wb.close()
                    
                    import re
                    max_num = 0
                    for name in sheet_names:
                        match = re.match(r'^sheet(\d+)$', name, re.IGNORECASE)
                        if match:
                            num = int(match.group(1))
                            if num > max_num:
                                max_num = num
                    next_sheet = f"sheet{max_num + 1}"
                except Exception as e:
                    if hasattr(self, 'logger') and self.logger:
                        self.logger.error(f"读取已有 Excel 的 sheet 结构失败: {str(e)}")
            
            if os.path.exists(file_name):
                with pd.ExcelWriter(file_name, mode='a', engine='openpyxl', if_sheet_exists='replace') as writer:
                    save_df.to_excel(writer, sheet_name=next_sheet, index=False)
            else:
                with pd.ExcelWriter(file_name, mode='w', engine='openpyxl') as writer:
                    save_df.to_excel(writer, sheet_name=next_sheet, index=False)
                    
            elapsed = time.time() - start_time
            msg = f"FLOEFD 数据清洗完成并保存至：\n{os.path.abspath(file_name)} 中的 {next_sheet}\n写入 {len(save_df):,} 行，耗时: {elapsed:.2f}秒"
            self.msg_queue.put({'type': 'status', 'message': f"数据清洗完成并保存至 {os.path.basename(file_name)} [{next_sheet}]"})
            
            # 同时更新 UI 内存数据供绘图
            self.msg_queue.put({'type': 'raw_done', 'df': result_df, 'message': "数据读取与清洗完成"})
            
            QTimer.singleShot(0, lambda: QMessageBox.information(self, "成功", msg))
        except Exception as e:
            error_msg = f"FLOEFD 数据清洗保存失败: {str(e)}"
            if hasattr(self, 'logger') and self.logger:
                self.logger.error(error_msg)
            self.msg_queue.put({'type': 'error', 'message': error_msg})
            QTimer.singleShot(0, lambda: QMessageBox.critical(self, "错误", error_msg))
        finally:
            QTimer.singleShot(0, lambda: self.set_buttons_state(True))

