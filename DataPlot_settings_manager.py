import json
import os
import sys

def get_settings_file_path():
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, 'settings.json')

class SettingsMixin:
    def save_settings(self):
        """保存当前设置到 JSON 文件（不更新 panel_width/canvas_width/canvas_height，
        这三个尺寸只有点击【保存设置】按钮时通过 save_advanced_settings 更新）"""
        browse_dir = getattr(self, '_last_browse_dir', '')
        if not browse_dir and hasattr(self, 'file_path') and self.file_path.get():
            fp = self.file_path.get()
            if os.path.exists(fp):
                browse_dir = os.path.dirname(fp)
            elif os.path.exists(os.path.dirname(fp)):
                browse_dir = os.path.dirname(fp)
        if not browse_dir:
            browse_dir = os.path.abspath(".")

        settings_path = get_settings_file_path()

        # 读取现有 settings.json 中保存的布局尺寸，默认保留不变
        existing_pw, existing_cw = 560, 1000
        try:
            with open(settings_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
                existing_pw = existing.get('panel_width', 560)
                existing_cw = existing.get('canvas_width', 1000)
        except Exception:
            pass

        # 只有 save_advanced_settings 设置了此标志，才用当前内存值覆盖布局尺寸
        if getattr(self, '_update_layout_on_next_save', False):
            try:
                existing_pw = max(200, int(getattr(self, '_saved_panel_width', existing_pw)))
            except Exception:
                pass
            try:
                existing_cw = max(300, int(getattr(self, '_saved_canvas_width', existing_cw)))
            except Exception:
                pass
            self._update_layout_on_next_save = False

        settings = {
            'font_family': self.font_family.get(),
            'font_size': self.font_size.get(),
            'legend_y': self.legend_y.get(),
            'legend_x_positions': self.legend_x_positions_str.get(),
            'frame_width': self.frame_width.get(),
            'line_width': self.line_width.get(),
            'auto_downsample': self.auto_downsample.get(),
            'max_plot_points': self.max_plot_points.get(),
            'legend_font_size': self.legend_font_size.get(),
            'legend_cols': self.legend_cols.get(),
            
            # X & Y axes configurations
            'x_min': self.x_min_var.get(),
            'x_max': self.x_max_var.get(),
            'x_title': (self.x_title.text() if hasattr(self.x_title, 'text') else (self.x_title.get() if hasattr(self.x_title, 'get') else str(self.x_title))) if hasattr(self, 'x_title') else 'Time/s',
            'x1_min': self.x_settings[0]['min'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 0 else '',
            'x1_max': self.x_settings[0]['max'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 0 else '',
            'x1_title': self.x_settings[0]['title'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 0 else 'Time/s',
            'x1_title_visible': self.x_settings[0]['title_visible'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 0 and 'title_visible' in self.x_settings[0] else True,
            'x2_min': self.x_settings[1]['min'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 1 else '',
            'x2_max': self.x_settings[1]['max'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 1 else '',
            'x2_title': self.x_settings[1]['title'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 1 else 'Time/s',
            'x2_title_visible': self.x_settings[1]['title_visible'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 1 and 'title_visible' in self.x_settings[1] else True,
            'x3_min': self.x_settings[2]['min'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 2 else '',
            'x3_max': self.x_settings[2]['max'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 2 else '',
            'x3_title': self.x_settings[2]['title'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 2 else 'Time/s',
            'x3_title_visible': self.x_settings[2]['title_visible'].get() if hasattr(self, 'x_settings') and len(self.x_settings) > 2 and 'title_visible' in self.x_settings[2] else True,
            
            'y1_min': self.y_settings[0]['min'].get() if len(self.y_settings) > 0 else '20',
            'y1_max': self.y_settings[0]['max'].get() if len(self.y_settings) > 0 else '60',
            'y1_title': self.y_settings[0]['title'].get() if len(self.y_settings) > 0 else 'Temperature/℃',
            'y1_title_visible': self.y_settings[0]['title_visible'].get() if len(self.y_settings) > 0 and 'title_visible' in self.y_settings[0] else True,
            
            'y2_min': self.y_settings[1]['min'].get() if len(self.y_settings) > 1 else '20',
            'y2_max': self.y_settings[1]['max'].get() if len(self.y_settings) > 1 else '60',
            'y2_title': self.y_settings[1]['title'].get() if len(self.y_settings) > 1 else 'Temperature/℃',
            'y2_title_visible': self.y_settings[1]['title_visible'].get() if len(self.y_settings) > 1 and 'title_visible' in self.y_settings[1] else True,
            
            'y3_min': self.y_settings[2]['min'].get() if len(self.y_settings) > 2 else '0',
            'y3_max': self.y_settings[2]['max'].get() if len(self.y_settings) > 2 else '150',
            'y3_title': self.y_settings[2]['title'].get() if len(self.y_settings) > 2 else 'HeatingPower/W',
            'y3_title_visible': self.y_settings[2]['title_visible'].get() if len(self.y_settings) > 2 and 'title_visible' in self.y_settings[2] else True,
            
            # Advanced margin variables
            'adv_left_margin_mult': self.adv_left_margin_mult.get(),
            'adv_left_margin_min_px': self.adv_left_margin_min_px.get(),
            'adv_left_margin_min_pct': self.adv_left_margin_min_pct.get(),
            'adv_label_pad': self.adv_label_pad_var.get() if hasattr(self, 'adv_label_pad_var') else '10',
            
            'adv_y3_margin_mult': self.adv_y3_margin_mult.get(),
            'adv_y3_margin_min_px': self.adv_y3_margin_min_px.get(),
            'adv_y3_max_right_pct': self.adv_y3_max_right_pct.get(),
            
            'adv_y2_margin_mult': self.adv_y2_margin_mult.get(),
            'adv_y2_margin_min_px': self.adv_y2_margin_min_px.get(),
            'adv_y2_max_right_pct': self.adv_y2_max_right_pct.get(),
            
            'adv_y1_margin_mult': self.adv_y1_margin_mult.get(),
            'adv_y1_margin_min_px': self.adv_y1_margin_min_px.get(),
            'adv_y1_max_right_pct': self.adv_y1_max_right_pct.get(),
            
            'y1_style': self.line_styles[0].get() if len(self.line_styles) > 0 else '实线',
            'y2_style': self.line_styles[1].get() if len(self.line_styles) > 1 else '虚线',
            'y3_style': self.line_styles[2].get() if len(self.line_styles) > 2 else '点划线',
            'y1_scheme': self.color_schemes[0].get() if len(self.color_schemes) > 0 else 'Default',
            'y2_scheme': self.color_schemes[1].get() if len(self.color_schemes) > 1 else 'Default',
            'y3_scheme': self.color_schemes[2].get() if len(self.color_schemes) > 2 else 'Default',
            'y1_marker': self.markers[0].get() if len(self.markers) > 0 else '无',
            'y2_marker': self.markers[1].get() if len(self.markers) > 1 else '无',
            'y3_marker': self.markers[2].get() if len(self.markers) > 2 else '无',
            'marker_size': self.marker_size_var.get() if hasattr(self, 'marker_size_var') else '5',
            'markevery': self.markevery_var.get() if hasattr(self, 'markevery_var') else '1',
            'dqdv_vmin': self.dqdv_vmin_var.get() if hasattr(self, 'dqdv_vmin_var') else '',
            'dqdv_vmax': self.dqdv_vmax_var.get() if hasattr(self, 'dqdv_vmax_var') else '',
            'dqdv_npts': self.dqdv_npts_var.get() if hasattr(self, 'dqdv_npts_var') else '100',
            'dqdv_stat': self.dqdv_stat_var.get() if hasattr(self, 'dqdv_stat_var') else 'None',
            'dqdv_mode': self.dqdv_mode_var.get() if hasattr(self, 'dqdv_mode_var') else '去重',
            'filter_type': self.filter_type_var.get() if hasattr(self, 'filter_type_var') else '无',
            'merge_sheets': self.merge_sheets_var.get() if hasattr(self, 'merge_sheets_var') else False,

            # Time duration filter settings
            'time_filter_min': self.time_filter_min_var.get() if hasattr(self, 'time_filter_min_var') else '',
            'time_filter_max': self.time_filter_max_var.get() if hasattr(self, 'time_filter_max_var') else '',
            'time_filter_mode': self.time_filter_mode_var.get() if hasattr(self, 'time_filter_mode_var') else '区间内',
            
            # Panel font, background and layout width/height configurations
            'panel_font_family': self.panel_font_family.get() if hasattr(self, 'panel_font_family') else 'Microsoft YaHei',
            'panel_font_size': self.panel_font_size.get() if hasattr(self, 'panel_font_size') else '13',
            'panel_width': existing_pw,
            'canvas_width': existing_cw,
            'win_height_pct': self.win_height_pct_var.get() if hasattr(self, 'win_height_pct_var') else '0.85',
            'canvas_bg': self.canvas_bg_var.get() if hasattr(self, 'canvas_bg_var') else '默认(白色)',
            'last_browse_dir': browse_dir,
            # HGP & DCR 模块目录与 OCV 记忆
            'hgp_last_data_dir': getattr(self, 'hgp_last_data_dir', ''),
            'hgp_last_ocv_dir': getattr(self, 'hgp_last_ocv_dir', ''),
            'hgp_ocv_source': self.hgp_ocv_src_combo.currentData() if hasattr(self, 'hgp_ocv_src_combo') else 'custom',
            'hgp_ocv_path': getattr(self, 'hgp_ocv_path', ''),
            'hgp_ocv_sheet': getattr(self, 'hgp_ocv_sheet', None),
            'hgp_ocv_soc_col': getattr(self, 'hgp_ocv_soc_col', 'SOC'),
            'hgp_ocv_val_col': getattr(self, 'hgp_ocv_val_col', 'avOCV'),
        }
        try:
            with open(settings_path, 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=4, ensure_ascii=False)
        except Exception as e:
            self.logger.error(f"保存设置失败: {str(e)}")

    def load_settings(self):
        """加载保存的设置"""
        self._is_loading_settings = True
        settings_path = get_settings_file_path()
        try:
            with open(settings_path, 'r', encoding='utf-8') as f:
                settings = json.load(f)
                self.font_family.set(settings.get('font_family', 'Microsoft YaHei'))
                self.font_size.set(settings.get('font_size', '18'))
                self.legend_y.set(settings.get('legend_y', '1.02'))
                self.legend_x_positions_str.set(settings.get('legend_x_positions', "0, 0.3, 0.6"))
                self.frame_width.set(settings.get('frame_width', '1.5'))
                self.line_width.set(settings.get('line_width', '1.5'))
                self.auto_downsample.set(settings.get('auto_downsample', True))
                max_pts = settings.get('max_plot_points', 'None')
                if max_pts not in ["5e4", "10e4", "20e4", "50e4", "100e4", "None"]:
                    max_pts = 'None'
                self.max_plot_points.set(max_pts)
                self.legend_font_size.set(settings.get('legend_font_size', '18'))
                self.legend_cols.set(settings.get('legend_cols', '1'))
                
                if len(self.line_styles) > 0:
                    self.line_styles[0].set(settings.get('y1_style', '实线'))
                if len(self.line_styles) > 1:
                    self.line_styles[1].set(settings.get('y2_style', '虚线'))
                if len(self.line_styles) > 2:
                    self.line_styles[2].set(settings.get('y3_style', '点划线'))
                if len(self.color_schemes) > 0:
                    self.color_schemes[0].set(settings.get('y1_scheme', 'Default'))
                if len(self.color_schemes) > 1:
                    self.color_schemes[1].set(settings.get('y2_scheme', 'Default'))
                if len(self.color_schemes) > 2:
                    self.color_schemes[2].set(settings.get('y3_scheme', 'Default'))
                if len(self.markers) > 0:
                    self.markers[0].set(settings.get('y1_marker', '无'))
                if len(self.markers) > 1:
                    self.markers[1].set(settings.get('y2_marker', '无'))
                if len(self.markers) > 2:
                    self.markers[2].set(settings.get('y3_marker', '无'))
                if hasattr(self, 'marker_size_var'):
                    self.marker_size_var.set(settings.get('marker_size', '5'))
                if hasattr(self, 'markevery_var'):
                    self.markevery_var.set(settings.get('markevery', '1'))
                if hasattr(self, 'dqdv_vmin_var'):
                    self.dqdv_vmin_var.set(settings.get('dqdv_vmin', ''))
                if hasattr(self, 'dqdv_vmax_var'):
                    self.dqdv_vmax_var.set(settings.get('dqdv_vmax', ''))
                if hasattr(self, 'dqdv_npts_var'):
                    self.dqdv_npts_var.set(settings.get('dqdv_npts', '100'))
                if hasattr(self, 'dqdv_stat_var'):
                    self.dqdv_stat_var.set(settings.get('dqdv_stat', 'None'))
                if hasattr(self, 'dqdv_mode_var'):
                    self.dqdv_mode_var.set(settings.get('dqdv_mode', '去重'))
                if hasattr(self, 'filter_type_var'):
                    self.filter_type_var.set(settings.get('filter_type', '无'))
                if hasattr(self, 'merge_sheets_var'):
                    self.merge_sheets_var.set(settings.get('merge_sheets', False))

                if hasattr(self, 'time_filter_min_var'):
                    self.time_filter_min_var.set(settings.get('time_filter_min', ''))
                if hasattr(self, 'time_filter_max_var'):
                    self.time_filter_max_var.set(settings.get('time_filter_max', ''))
                if hasattr(self, 'time_filter_mode_var'):
                    mode_val = settings.get('time_filter_mode', '区间内')
                    if mode_val == '保留区间':
                        mode_val = '区间内'
                    self.time_filter_mode_var.set(mode_val)
                
                # Load X & Y axes configs
                self.x_min_var.set(settings.get('x_min', ''))
                self.x_max_var.set(settings.get('x_max', ''))
                if hasattr(self, 'x_title') and 'x_title' in settings:
                    self.x_title.setText(settings['x_title'])
                if hasattr(self, 'x_settings'):
                    if len(self.x_settings) > 0:
                        self.x_settings[0]['min'].set(settings.get('x1_min', settings.get('x_min', '')))
                        self.x_settings[0]['max'].set(settings.get('x1_max', settings.get('x_max', '')))
                        self.x_settings[0]['title'].set(settings.get('x1_title', settings.get('x_title', 'Time/s')))
                        if 'title_visible' in self.x_settings[0]:
                            self.x_settings[0]['title_visible'].set(settings.get('x1_title_visible', True))
                    if len(self.x_settings) > 1:
                        self.x_settings[1]['min'].set(settings.get('x2_min', ''))
                        self.x_settings[1]['max'].set(settings.get('x2_max', ''))
                        self.x_settings[1]['title'].set(settings.get('x2_title', 'Time/s'))
                        if 'title_visible' in self.x_settings[1]:
                            self.x_settings[1]['title_visible'].set(settings.get('x2_title_visible', True))
                    if len(self.x_settings) > 2:
                        self.x_settings[2]['min'].set(settings.get('x3_min', ''))
                        self.x_settings[2]['max'].set(settings.get('x3_max', ''))
                        self.x_settings[2]['title'].set(settings.get('x3_title', 'Time/s'))
                        if 'title_visible' in self.x_settings[2]:
                            self.x_settings[2]['title_visible'].set(settings.get('x3_title_visible', True))
                
                if len(self.y_settings) > 0:
                    self.y_settings[0]['min'].set(settings.get('y1_min', '20'))
                    self.y_settings[0]['max'].set(settings.get('y1_max', '60'))
                    self.y_settings[0]['title'].set(settings.get('y1_title', 'Temperature/℃'))
                    if 'title_visible' in self.y_settings[0]:
                        self.y_settings[0]['title_visible'].set(settings.get('y1_title_visible', True))
                if len(self.y_settings) > 1:
                    self.y_settings[1]['min'].set(settings.get('y2_min', '20'))
                    self.y_settings[1]['max'].set(settings.get('y2_max', '60'))
                    self.y_settings[1]['title'].set(settings.get('y2_title', 'Temperature/℃'))
                    if 'title_visible' in self.y_settings[1]:
                        self.y_settings[1]['title_visible'].set(settings.get('y2_title_visible', True))
                if len(self.y_settings) > 2:
                    self.y_settings[2]['min'].set(settings.get('y3_min', '0'))
                    self.y_settings[2]['max'].set(settings.get('y3_max', '150'))
                    self.y_settings[2]['title'].set(settings.get('y3_title', 'HeatingPower/W'))
                    if 'title_visible' in self.y_settings[2]:
                        self.y_settings[2]['title_visible'].set(settings.get('y3_title_visible', True))
                    
                # Load advanced margin variables
                self.adv_left_margin_mult.set(settings.get('adv_left_margin_mult', '4.5'))
                self.adv_left_margin_min_px.set(settings.get('adv_left_margin_min_px', '80'))
                self.adv_left_margin_min_pct.set(settings.get('adv_left_margin_min_pct', '0.08'))
                if hasattr(self, 'adv_label_pad_var'):
                    self.adv_label_pad_var.set(settings.get('adv_label_pad', '10'))
                
                self.adv_y3_margin_mult.set(settings.get('adv_y3_margin_mult', '9.5'))
                self.adv_y3_margin_min_px.set(settings.get('adv_y3_margin_min_px', '170'))
                self.adv_y3_max_right_pct.set(settings.get('adv_y3_max_right_pct', '0.8'))
                
                self.adv_y2_margin_mult.set(settings.get('adv_y2_margin_mult', '4.0'))
                self.adv_y2_margin_min_px.set(settings.get('adv_y2_margin_min_px', '75'))
                self.adv_y2_max_right_pct.set(settings.get('adv_y2_max_right_pct', '0.9'))
                
                self.adv_y1_margin_mult.set(settings.get('adv_y1_margin_mult', '1.5'))
                self.adv_y1_margin_min_px.set(settings.get('adv_y1_margin_min_px', '20'))
                self.adv_y1_max_right_pct.set(settings.get('adv_y1_max_right_pct', '0.97'))

                # Load settings panel font & width
                if hasattr(self, 'panel_font_family'):
                    self.panel_font_family.set(settings.get('panel_font_family', 'Microsoft YaHei'))
                if hasattr(self, 'panel_font_size'):
                    self.panel_font_size.set(settings.get('panel_font_size', '13'))
                if hasattr(self, 'update_panel_font'):
                    self.update_panel_font()

                if hasattr(self, 'canvas_bg_var'):
                    self.canvas_bg_var.set(settings.get('canvas_bg', '默认(白色)'))

                pw = int(settings.get('panel_width', 560))
                cw = int(settings.get('canvas_width', 1000))
                if pw < 200:
                    pw = 560
                if cw < 300:
                    cw = 1000
                self._saved_panel_width = pw
                self._saved_canvas_width = cw
                self._last_browse_dir = settings.get('last_browse_dir', '')
                if hasattr(self, 'win_height_pct_var'):
                    self.win_height_pct_var.set(settings.get('win_height_pct', '0.85'))
                if hasattr(self, 'panel_width_var'):
                    self.panel_width_var.set(str(pw))
                if hasattr(self, 'canvas_width_var'):
                    self.canvas_width_var.set(str(cw))
                if hasattr(self, 'apply_loaded_panel_and_canvas_width'):
                    self.apply_loaded_panel_and_canvas_width()
                if hasattr(self, '_hgp_apply_saved_settings'):
                    self._hgp_apply_saved_settings(settings)
        except FileNotFoundError:
            pass  # 使用默认设置
        except Exception as e:
            self.logger.error(f"加载设置失败: {str(e)}")
        finally:
            self._is_loading_settings = False
