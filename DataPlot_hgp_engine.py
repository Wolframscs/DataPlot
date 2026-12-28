# -*- coding: utf-8 -*-
"""
DataPlot_hgp_engine.py
通用电池产热功率 (HGP)、等效产热内阻与直流内阻 (DCR) 批量提取分析核心引擎（纯 NumPy，零 SciPy）。
集成于 DataPlot -> SIMULATION -> 0D 统计模型 -> 产热功率与 DCR 提取 (HGP & DCR)。
"""

from __future__ import annotations

import os
import re
import glob
import warnings
import datetime as dt_mod
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter


# ==============================================================================
# 1. 配置数据类与结果容器
# ==============================================================================

@dataclass
class HGPAnalysisConfig:
    """通用产热与 DCR 提取配置对象（可与 PyQt UI 表单双向映射及 JSON 序列化）。"""
    input_path: Union[str, List[str]] = ""
    file_patterns: List[str] = field(default_factory=lambda: ["*.xlsx", "*.xls", "*.csv"])
    exclude_keywords: List[str] = field(default_factory=lambda: ["OCV", "对比", "汇总", "~$"])
    sheet_name: Optional[str] = None
    ocv_path: str = ""
    ocv_sheet: Optional[str] = None
    ocv_soc_col: str = "SOC"
    ocv_val_col: str = "avOCV"
    output_xlsx: Optional[str] = None
    detail_export_mode: str = "summary_only"  # summary_only | sheets_in_one_xlsx | per_file_xlsx
    detail_output_dir: Optional[str] = None

    group_regex: Optional[str] = None
    column_overrides: Dict[str, str] = field(default_factory=dict)
    raw_cap_col: Optional[str] = None
    raw_energy_col: Optional[str] = None
    temp_columns: Optional[List[str]] = None
    voltage_scale: float = 1.0
    current_scale: float = 1.0
    time_unit_scale: float = 1.0

    cycles: Union[str, List[int]] = field(default_factory=lambda: [2])
    step_detect_mode: str = "keyword_then_current"
    charge_keywords: List[str] = field(
        default_factory=lambda: ["恒功率充电", "恒流充电", "恒流恒压充电", "CC_Chg", "CP_Chg", "CCCV_Chg", "充电"]
    )
    discharge_keywords: List[str] = field(
        default_factory=lambda: ["恒功率放电", "恒流放电", "CP_DChg", "CC_DChg", "放电"]
    )
    rest_keywords: List[str] = field(default_factory=lambda: ["静置", "搁置", "Rest", "OCV"])
    exclude_step_keywords: List[str] = field(default_factory=lambda: ["脉冲", "DCR", "HPPC"])
    merge_consecutive_same_mode: bool = False
    min_step_points: int = 5
    min_step_cap_ah: float = 0.5

    soc_init_mode: str = "ocv_lookup"
    fixed_soc0_chg: float = 0.0
    fixed_soc0_dch: float = 1.0
    cap_mode: str = "auto_soc_corrected"
    cap_manual: Optional[float] = None
    cap_chg_manual: Optional[float] = None
    cap_dch_manual: Optional[float] = None
    soc_overflow_tol: float = 1e-4

    dcr_source: str = "working_step"
    dcr_points: List[Union[str, float]] = field(default_factory=lambda: ["first", 10.0])
    dcr_min_current_abs: float = 1.0
    dcr_min_current_ratio: float = 0.2
    pulse_dch_cycle: int = 3
    pulse_dch_keywords: List[str] = field(default_factory=lambda: ["放电DC", "脉冲放电", "恒流放电"])
    pulse_chg_cycle: int = 4
    pulse_chg_keywords: List[str] = field(default_factory=lambda: ["充电CC", "脉冲充电", "恒流充电"])

    r_struct_mohm: Union[float, Dict[str, float]] = 0.0

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "HGPAnalysisConfig":
        valid_fields = cls.__dataclass_fields__.keys()
        filtered = {k: v for k, v in d.items() if k in valid_fields}
        return cls(**filtered)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class HGPAnalysisResult:
    """标准化分析输出容器（供 DataPlot_QT 表格展示、画布渲染与 GENERAL 导入）。"""
    summary_df: pd.DataFrame
    group_summary_df: pd.DataFrame
    dcr_df: pd.DataFrame
    cell_details: Dict[str, Dict[str, Any]]
    warnings: List[str]


# ==============================================================================
# 2. 智能列映射、时间解析与 OCV 纯 NumPy 插值
# ==============================================================================

COLUMN_CANDIDATES: Dict[str, List[str]] = {
    "cycle": ["循环号", "循环序号", "Cycle", "Cycle_Index", "Cycle ID", "循环"],
    "step_id": ["工步号", "工步序号", "Step", "Step_Index", "Step ID"],
    "step_type": ["工步状态", "工步类型", "Step_Type", "Step_Name", "Status", "工步名称", "状态"],
    "voltage": ["电压(V)", "实际电压(V)", "电压(mV)", "Voltage(V)", "Voltage(mV)", "Voltage", "V(V)", "V", "U"],
    "current": ["电流(A)", "实际电流(A)", "电流(mA)", "Current(A)", "Current(mA)", "Current", "I(A)", "I"],
    "time_rel": [
        "工步时间", "相对时间(h:min:s.ms)", "相对时间", "Step_Time", "Step Time",
        "工步时间(s)", "工步时间(ms)", "工步时间(min)", "时间(s)", "Time(s)",
    ],
    "time_abs": ["测试时间", "绝对时间", "Date_Time", "DateTime", "Test_Time", "Test Time", "时间戳", "系统时间"],
}

TEMP_PATTERNS = [
    re.compile(r"^AuxT\d+", re.IGNORECASE),
    re.compile(r"^温度\d*.*"),
    re.compile(r"^T\d+(\(.*\))?$", re.IGNORECASE),
    re.compile(r"^Temp\d*.*", re.IGNORECASE),
    re.compile(r"^电芯温度.*"),
]


def resolve_columns(
    df: pd.DataFrame,
    overrides: Dict[str, str],
    temp_columns: Optional[List[str]],
) -> Tuple[Dict[str, Optional[str]], List[str]]:
    cols = [str(c).strip() for c in df.columns]
    col_map_raw = {str(c).strip(): c for c in df.columns}
    resolved: Dict[str, Optional[str]] = {}

    for key, candidates in COLUMN_CANDIDATES.items():
        if key in overrides:
            target = overrides[key]
            if not target or str(target).strip().lower() in ("(none)", "null", "none"):
                resolved[key] = None
                continue
            if target not in df.columns:
                raise KeyError(f"手动指定的列 '{key}' -> '{target}' 不存在，实际列为: {list(df.columns)}")
            resolved[key] = target
            continue

        found = None
        for cand in candidates:
            if cand in col_map_raw:
                found = col_map_raw[cand]
                break
        if found is None:
            norm_map = {re.sub(r"\s+", "", c).lower(): orig for c, orig in col_map_raw.items()}
            for cand in candidates:
                nc = re.sub(r"\s+", "", cand).lower()
                if nc in norm_map:
                    found = norm_map[nc]
                    break
        resolved[key] = found

    if resolved["voltage"] is None or resolved["current"] is None:
        raise KeyError(
            f"未能自动识别电压或电流列！识别结果={resolved}，文件表头={cols}。"
        )

    if temp_columns is not None:
        t_cols = [c for c in temp_columns if c in df.columns]
    else:
        t_cols = []
        for orig_c in df.columns:
            sc = str(orig_c).strip()
            if any(p.match(sc) for p in TEMP_PATTERNS):
                t_cols.append(orig_c)

    return resolved, t_cols


def parse_single_time_value(val: Any, unit_scale: float = 1.0) -> float:
    if pd.isna(val):
        return np.nan
    if isinstance(val, (int, float, np.number)):
        return float(val) * unit_scale
    if isinstance(val, dt_mod.timedelta):
        return val.total_seconds()
    if isinstance(val, dt_mod.time):
        return val.hour * 3600.0 + val.minute * 60.0 + val.second + val.microsecond * 1e-6
    if isinstance(val, (dt_mod.datetime, pd.Timestamp)):
        return val.timestamp()

    s = str(val).strip()
    if not s:
        return np.nan
    try:
        return float(s) * unit_scale
    except ValueError:
        pass

    m_day = re.match(r"^(\d+)\s*[天dD]\s*(\d+):(\d+):([\d.]+)$", s)
    if m_day:
        d, h, m, sec = m_day.groups()
        return float(d) * 86400.0 + float(h) * 3600.0 + float(m) * 60.0 + float(sec)

    parts = s.split(":")
    if len(parts) == 4:
        try:
            return float(parts[0]) * 86400.0 + float(parts[1]) * 3600.0 + float(parts[2]) * 60.0 + float(parts[3])
        except ValueError:
            pass
    elif len(parts) == 3:
        try:
            return float(parts[0]) * 3600.0 + float(parts[1]) * 60.0 + float(parts[2])
        except ValueError:
            pass
    elif len(parts) == 2:
        try:
            return float(parts[0]) * 60.0 + float(parts[1])
        except ValueError:
            pass
    return np.nan


def parse_time_series_sec(
    df_slice: pd.DataFrame,
    rel_col: Optional[str],
    abs_col: Optional[str],
    unit_scale: float = 1.0,
) -> np.ndarray:
    t_arr = None
    if rel_col is not None and rel_col in df_slice.columns:
        col_l = str(rel_col).lower()
        eff_scale = unit_scale
        if unit_scale == 1.0:
            if "(ms)" in col_l or "毫秒" in col_l:
                eff_scale = 0.001
            elif "(min)" in col_l or "分钟" in col_l:
                eff_scale = 60.0
        vals = df_slice[rel_col]
        if pd.api.types.is_numeric_dtype(vals):
            t_arr = vals.to_numpy(dtype=float) * eff_scale
        else:
            t_arr = np.array([parse_single_time_value(v, eff_scale) for v in vals], dtype=float)
        if np.isnan(t_arr).any() or (len(t_arr) > 1 and np.nanmax(t_arr) <= np.nanmin(t_arr)):
            t_arr = None

    if t_arr is None and abs_col is not None and abs_col in df_slice.columns:
        ts = pd.to_datetime(df_slice[abs_col].astype(str).str.strip(), format="mixed", errors="coerce")
        if not ts.isna().any():
            t_arr = (ts - ts.iloc[0]).dt.total_seconds().to_numpy(dtype=float)

    if t_arr is None:
        raise ValueError("无法解析有效时间列，请检查时间列格式。")

    return t_arr - t_arr[0]


def detect_sheet_name(filepath: str, preferred: Optional[str]) -> Union[str, int]:
    if preferred:
        return preferred
    wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
    try:
        names = wb.sheetnames
        for cand in ["DetailData", "记录层", "record", "Record", "明细数据", "Detail"]:
            if cand in names:
                return cand
        best_name = names[0]
        best_rows = -1
        for n in names:
            r_cnt = wb[n].max_row or 0
            if r_cnt > best_rows:
                best_rows = r_cnt
                best_name = n
        return best_name
    finally:
        wb.close()


def load_dataframe_from_file(filepath: str, cfg: HGPAnalysisConfig) -> pd.DataFrame:
    ext = os.path.splitext(filepath)[1].lower()
    if ext == ".csv":
        for enc in ("utf-8-sig", "gbk", "utf-8", "latin1"):
            try:
                return pd.read_csv(filepath, encoding=enc)
            except UnicodeDecodeError:
                continue
        raise UnicodeDecodeError("csv", b"", 0, 1, f"无法解码 CSV 文件: {filepath}")
    sheet = detect_sheet_name(filepath, cfg.sheet_name)
    with pd.ExcelFile(filepath) as xl:
        return xl.parse(sheet)


def build_ocv_interpolators_from_arrays(
    soc_arr: np.ndarray,
    ocv_arr: np.ndarray,
) -> Tuple[Callable[[np.ndarray], np.ndarray], Callable[[float], float], Tuple[float, float]]:
    """纯 NumPy 构建 OCV(SOC) 与 SOC(OCV) 双向插值器（边界自动钳位）。"""
    soc = np.asarray(soc_arr, dtype=float)
    ocv = np.asarray(ocv_arr, dtype=float)
    mask = np.isfinite(soc) & np.isfinite(ocv)
    soc, ocv = soc[mask], ocv[mask]
    if len(soc) < 2:
        raise ValueError("OCV 曲线有效点数不足（至少需要 2 个点）。")
    if float(np.nanmax(soc)) > 1.5:
        soc = soc / 100.0

    order = np.argsort(soc)
    soc, ocv = soc[order], ocv[order]
    soc_u, idx_u = np.unique(soc, return_index=True)
    ocv_u = ocv[idx_u]

    ocv_uni, uidx = np.unique(ocv_u, return_index=True)
    soc_uni = soc_u[uidx]

    def ocv_of_soc(s_val):
        return np.interp(np.asarray(s_val, dtype=float), soc_u, ocv_u, left=float(ocv_u[0]), right=float(ocv_u[-1]))

    def soc_of_ocv(v_val):
        return float(np.interp(float(v_val), ocv_uni, soc_uni, left=float(soc_u[0]), right=float(soc_u[-1])))

    return ocv_of_soc, soc_of_ocv, (float(soc_u[0]), float(soc_u[-1]))


def load_ocv_interpolators(
    ocv_path: str,
    soc_col: str = "SOC",
    ocv_col: str = "avOCV",
    ocv_sheet: Optional[str] = None,
) -> Tuple[Callable[[np.ndarray], np.ndarray], Callable[[float], float], Tuple[float, float]]:
    if not ocv_path or not os.path.exists(ocv_path):
        raise FileNotFoundError(f"未找到 OCV 标定文件: {ocv_path}")
    ext = os.path.splitext(ocv_path)[1].lower()
    if ext == ".csv":
        ocv_df = pd.read_csv(ocv_path)
    else:
        with pd.ExcelFile(ocv_path) as xl:
            sh = ocv_sheet if (ocv_sheet and ocv_sheet in xl.sheet_names) else xl.sheet_names[0]
            ocv_df = xl.parse(sh)

    cols = list(ocv_df.columns)
    s_col = soc_col if soc_col in cols else next((c for c in cols if "soc" in str(c).lower()), cols[0])
    v_col = ocv_col if ocv_col in cols else next(
        (c for c in cols if any(k in str(c).lower() for k in ("ocv", "volt", "电压")) and c != s_col),
        cols[min(1, len(cols) - 1)],
    )
    soc = pd.to_numeric(ocv_df[s_col], errors="coerce").to_numpy(dtype=float)
    ocv = pd.to_numeric(ocv_df[v_col], errors="coerce").to_numpy(dtype=float)
    return build_ocv_interpolators_from_arrays(soc, ocv)


def infer_cell_and_group(filepath_or_name: str, group_regex: Optional[str]) -> Tuple[str, str]:
    base = os.path.splitext(os.path.basename(filepath_or_name))[0]
    m_e = re.match(r"^(E\d{3}-\d{4})", base)
    cell_id = m_e.group(1) if m_e else base

    if group_regex:
        mg = re.search(group_regex, base)
        return cell_id, (mg.group(1) if mg and mg.groups() else (mg.group(0) if mg else "DEFAULT"))

    if m_e:
        return cell_id, cell_id.split("-")[0]
    upper = base.upper()
    if "QWF" in upper:
        return cell_id, "QWF"
    if "QYF" in upper:
        return cell_id, "QYF"
    m_pre = re.match(r"^([A-Za-z0-9]+)[-_]", base)
    return cell_id, (m_pre.group(1) if m_pre else "DEFAULT")


def get_r_struct(r_struct_cfg: Union[float, Dict[str, float]], cell_id: str, group_id: str) -> float:
    if isinstance(r_struct_cfg, (int, float, np.number)):
        return float(r_struct_cfg)
    if isinstance(r_struct_cfg, dict):
        if cell_id in r_struct_cfg:
            return float(r_struct_cfg[cell_id])
        if group_id in r_struct_cfg:
            return float(r_struct_cfg[group_id])
        for k, v in r_struct_cfg.items():
            if k != "default" and (k in cell_id or k in group_id):
                return float(v)
        return float(r_struct_cfg.get("default", 0.0))
    return 0.0


# ==============================================================================
# 3. 循环、工步识别与核心产热 / DCR 计算
# ==============================================================================

def _match_keywords(text: str, keywords: List[str]) -> bool:
    s = str(text).strip()
    return any(kw in s for kw in keywords)


def _split_contiguous_blocks(indices: np.ndarray) -> List[np.ndarray]:
    if len(indices) == 0:
        return []
    breaks = np.where(np.diff(indices) > 1)[0] + 1
    return np.split(indices, breaks)


def find_mode_steps(
    df_cycle: pd.DataFrame,
    col_map: Dict[str, Optional[str]],
    cfg: HGPAnalysisConfig,
    mode: str,
) -> pd.DataFrame:
    st_col = col_map["step_type"]
    i_col = col_map["current"]
    keywords = cfg.charge_keywords if mode == "charge" else cfg.discharge_keywords

    selected = pd.DataFrame()
    use_kw = cfg.step_detect_mode in ("keyword", "keyword_then_current") and st_col is not None

    if use_kw:
        st_series = df_cycle[st_col].astype(str)
        mask_kw = st_series.apply(lambda x: _match_keywords(x, keywords))
        if cfg.exclude_step_keywords:
            mask_ex = st_series.apply(lambda x: _match_keywords(x, cfg.exclude_step_keywords))
            mask_kw = mask_kw & (~mask_ex)
        cand = df_cycle[mask_kw]
        if not cand.empty:
            if cfg.merge_consecutive_same_mode:
                selected = cand.copy()
            else:
                blocks = _split_contiguous_blocks(cand.index.to_numpy())
                best_blk = max(blocks, key=len)
                selected = df_cycle.loc[best_blk].copy()

    if selected.empty and cfg.step_detect_mode in ("current", "keyword_then_current"):
        i_vals = pd.to_numeric(df_cycle[i_col], errors="coerce").to_numpy(dtype=float) * cfg.current_scale
        th = max(0.5, cfg.dcr_min_current_abs)
        mask_i = (i_vals > th) if mode == "charge" else (i_vals < -th)
        idx_all = df_cycle.index.to_numpy()[mask_i]
        blocks = _split_contiguous_blocks(idx_all)
        blocks = [b for b in blocks if len(b) >= cfg.min_step_points]
        if blocks:
            best_blk = max(blocks, key=len)
            selected = df_cycle.loc[best_blk].copy()

    return selected


def locate_rest_voltage(
    df_all: pd.DataFrame,
    step_df: pd.DataFrame,
    col_map: Dict[str, Optional[str]],
    cfg: HGPAnalysisConfig,
) -> Tuple[float, str]:
    v_col = col_map["voltage"]
    i_col = col_map["current"]
    u0 = float(pd.to_numeric(step_df[v_col].iloc[0], errors="coerce")) * cfg.voltage_scale
    i0 = abs(float(pd.to_numeric(step_df[i_col].iloc[0], errors="coerce")) * cfg.current_scale)
    if i0 < 1e-3:
        return u0, "step_0s_zero_current"
    first_pos = df_all.index.get_loc(step_df.index[0])
    if isinstance(first_pos, slice):
        first_pos = first_pos.start
    if first_pos > 0:
        v_prev = float(pd.to_numeric(df_all[v_col].iloc[first_pos - 1], errors="coerce")) * cfg.voltage_scale
        return v_prev, "prev_row_rest_end"
    return u0, "fallback_step_first_row"


def compute_dcr_from_step(
    df_all: pd.DataFrame,
    step_df: pd.DataFrame,
    col_map: Dict[str, Optional[str]],
    cfg: HGPAnalysisConfig,
    is_charge: bool,
    r_struct: float,
) -> Dict[str, Any]:
    t_rel = parse_time_series_sec(step_df, col_map["time_rel"], col_map["time_abs"], cfg.time_unit_scale)
    v_arr = pd.to_numeric(step_df[col_map["voltage"]], errors="coerce").to_numpy(dtype=float) * cfg.voltage_scale
    i_abs = np.abs(pd.to_numeric(step_df[col_map["current"]], errors="coerce").to_numpy(dtype=float) * cfg.current_scale)

    v0, v0_src = locate_rest_voltage(df_all, step_df, col_map, cfg)
    nonzero_i = i_abs[i_abs > cfg.dcr_min_current_abs]
    if len(nonzero_i) == 0:
        raise ValueError("DCR 工步中无有效通流采样点。")

    i_med = float(np.median(nonzero_i))
    i_thresh = max(cfg.dcr_min_current_abs, cfg.dcr_min_current_ratio * i_med)
    valid_idx = np.where(i_abs >= i_thresh)[0]
    if len(valid_idx) == 0:
        valid_idx = np.where(i_abs > cfg.dcr_min_current_abs)[0]

    sign = 1.0 if is_charge else -1.0
    out: Dict[str, Any] = {
        "V0_V": v0,
        "V0_source": v0_src,
        "I_median_A": i_med,
        "I_thresh_A": i_thresh,
    }

    for pt in cfg.dcr_points:
        if isinstance(pt, str) and pt.lower() == "first":
            idx = int(valid_idx[0])
            tag = "first"
        else:
            target_s = float(pt)
            idx = int(valid_idx[np.argmin(np.abs(t_rel[valid_idx] - target_s))])
            tag = f"{target_s:g}s"

        t_act = float(t_rel[idx])
        v_act = float(v_arr[idx])
        i_act = float(i_abs[idx])
        dcr_cell = sign * (v_act - v0) / i_act * 1000.0
        dcr_jr = dcr_cell - r_struct

        out[f"t_{tag}_s"] = t_act
        out[f"V_{tag}_V"] = v_act
        out[f"I_{tag}_A"] = i_act
        out[f"DCR_cell_{tag}_mOhm"] = dcr_cell
        out[f"DCR_JR_{tag}_mOhm"] = dcr_jr

    return out


def compute_step_hgp(
    df_all: pd.DataFrame,
    step_df: pd.DataFrame,
    col_map: Dict[str, Optional[str]],
    temp_cols: List[str],
    cfg: HGPAnalysisConfig,
    ocv_fn: Callable[[np.ndarray], np.ndarray],
    soc_fn: Callable[[float], float],
    ocv_soc_bounds: Tuple[float, float],
    is_charge: bool,
    cap_override: Optional[float],
    r_struct: float,
    cell_id: str,
    cycle_num: int,
) -> Tuple[pd.DataFrame, Dict[str, Any], List[str]]:
    warn_list: List[str] = []
    mode_cn = "充电" if is_charge else "放电"

    t = parse_time_series_sec(step_df, col_map["time_rel"], col_map["time_abs"], cfg.time_unit_scale)
    dt = np.diff(t, prepend=t[0])
    dt = np.where(dt > 0, dt, 0.0)

    u = pd.to_numeric(step_df[col_map["voltage"]], errors="coerce").to_numpy(dtype=float) * cfg.voltage_scale
    i_abs = np.abs(pd.to_numeric(step_df[col_map["current"]], errors="coerce").to_numpy(dtype=float) * cfg.current_scale)
    i_signed = i_abs if is_charge else -i_abs
    p_elec = u * i_signed
    de_wh = u * i_abs * dt / 3600.0

    cap_cum = np.cumsum(i_abs * dt / 3600.0)
    ener_cum = np.cumsum(de_wh)
    q_step = float(cap_cum[-1])
    e_step = float(ener_cum[-1])
    t_total = float(t[-1] - t[0])

    v0_rest, v0_src = locate_rest_voltage(df_all, step_df, col_map, cfg)
    if cfg.soc_init_mode == "ocv_lookup":
        soc0 = float(soc_fn(v0_rest))
    else:
        soc0 = float(cfg.fixed_soc0_chg if is_charge else cfg.fixed_soc0_dch)

    if cap_override is not None and cap_override > 0:
        cap_ref = float(cap_override)
    else:
        denom = max((1.0 - soc0) if is_charge else soc0, 1e-6)
        cap_ref = q_step / denom

    soc_raw = (soc0 + cap_cum / cap_ref) if is_charge else (soc0 - cap_cum / cap_ref)
    soc_min_raw = float(np.nanmin(soc_raw))
    soc_max_raw = float(np.nanmax(soc_raw))
    tol = cfg.soc_overflow_tol
    lo_bound, hi_bound = ocv_soc_bounds

    soc_warn_flag = ""
    if soc_max_raw > hi_bound + tol or soc_min_raw < lo_bound - tol:
        n_over = int(np.sum((soc_raw > hi_bound + tol) | (soc_raw < lo_bound - tol)))
        pct_over = n_over / len(soc_raw) * 100.0
        msg = (
            f"[Warning] {cell_id} 循环{cycle_num} {mode_cn} SOC 越界！"
            f"cap_mode={cfg.cap_mode}, SOC0={soc0:.4f}, Cap_ref={cap_ref:.2f}Ah, Q_step={q_step:.2f}Ah -> "
            f"积分SOC=[{soc_min_raw:.4f}, {soc_max_raw:.4f}] (超限 {n_over}/{len(soc_raw)}, {pct_over:.1f}%)。"
        )
        warn_list.append(msg)
        warnings.warn(msg, UserWarning, stacklevel=2)
        soc_warn_flag = f"SOC越界[{soc_min_raw:.4f},{soc_max_raw:.4f}]"

    soc_clipped = np.clip(soc_raw, lo_bound, hi_bound)
    ocv = np.asarray(ocv_fn(soc_clipped), dtype=float)

    p_heat = (u - ocv) * i_signed
    eh_cum = np.cumsum(p_heat * dt)
    eh_total = float(eh_cum[-1])
    ph_avg = eh_total / t_total if t_total > 0 else np.nan

    int_i2_dt = float(np.sum((i_abs ** 2) * dt))
    i_rms = float(np.sqrt(int_i2_dt / t_total)) if t_total > 0 else np.nan

    with np.errstate(divide="ignore", invalid="ignore"):
        r_heat_inst_mohm = np.where(i_abs > 1e-3, p_heat / (i_abs ** 2) * 1000.0, np.nan)

    r_avg_cell = float(np.nanmean(r_heat_inst_mohm))
    r_eq_cell = (eh_total / int_i2_dt * 1000.0) if int_i2_dt > 0 else np.nan
    r_eq_jr = r_eq_cell - r_struct if np.isfinite(r_eq_cell) else np.nan

    p_struct = (i_rms ** 2) * (r_struct * 1e-3) if np.isfinite(i_rms) else np.nan
    p_jr = ph_avg - p_struct if (np.isfinite(ph_avg) and np.isfinite(p_struct)) else np.nan
    struct_heat_ratio = (p_struct / ph_avg) if (np.isfinite(p_struct) and ph_avg > 0) else np.nan

    temp_stats: Dict[str, float] = {}
    t_max_all = np.nan
    detail_dict: Dict[str, Any] = {
        "t_s": t,
        "dt_s": dt,
        "U_V": u,
        "I_A": i_signed,
        "P_elec_W": p_elec,
        "Cap_Ah": cap_cum,
        "Energy_Wh": ener_cum,
        "SOC_raw": soc_raw,
        "SOC": soc_clipped,
        "OCV_V": ocv,
        "P_heat_W": p_heat,
        "EH_J": eh_cum,
        "R_heat_cell_mOhm": r_heat_inst_mohm,
        "R_heat_JR_mOhm": r_heat_inst_mohm - r_struct,
    }
    if cfg.raw_cap_col and cfg.raw_cap_col in step_df.columns:
        detail_dict["Raw_Cap"] = pd.to_numeric(step_df[cfg.raw_cap_col], errors="coerce").to_numpy(dtype=float)
    if cfg.raw_energy_col and cfg.raw_energy_col in step_df.columns:
        detail_dict["Raw_Energy"] = pd.to_numeric(step_df[cfg.raw_energy_col], errors="coerce").to_numpy(dtype=float)
    max_candidates = []
    for tc in temp_cols:
        t_vals = pd.to_numeric(step_df[tc], errors="coerce").to_numpy(dtype=float)
        detail_dict[str(tc)] = t_vals
        if not np.isnan(t_vals).all():
            tmax = float(np.nanmax(t_vals))
            temp_stats[f"{tc}_max"] = tmax
            temp_stats[f"{tc}_dT"] = (
                float(t_vals[-1] - t_vals[0]) if (np.isfinite(t_vals[-1]) and np.isfinite(t_vals[0])) else np.nan
            )
            max_candidates.append(tmax)
    if max_candidates:
        t_max_all = float(np.nanmax(max_candidates))

    metrics = {
        "time_s": t_total,
        "cap_step_Ah": q_step,
        "cap_ref_Ah": cap_ref,
        "energy_Wh": e_step,
        "V0_rest_V": v0_rest,
        "V0_source": v0_src,
        "SOC0": soc0,
        "SOC_end_raw": float(soc_raw[-1]),
        "SOC_warning": soc_warn_flag,
        "EH_J": eh_total,
        "PH_cell_W": ph_avg,
        "PH_struct_W": p_struct,
        "PH_JR_W": p_jr,
        "struct_heat_ratio": struct_heat_ratio,
        "I_rms_A": i_rms,
        "R_avg_cell_mOhm": r_avg_cell,
        "R_eq_cell_mOhm": r_eq_cell,
        "R_eq_JR_mOhm": r_eq_jr,
        "T_max_C": t_max_all,
        "temp_cols": [str(tc) for tc in temp_cols],
        **temp_stats,
    }
    return pd.DataFrame(detail_dict), metrics, warn_list


def _discover_files(cfg: HGPAnalysisConfig) -> List[str]:
    if isinstance(cfg.input_path, list):
        files = [f for f in cfg.input_path if os.path.isfile(f)]
    elif os.path.isfile(cfg.input_path):
        files = [cfg.input_path]
    elif os.path.isdir(cfg.input_path):
        files = []
        for pat in cfg.file_patterns:
            files.extend(glob.glob(os.path.join(cfg.input_path, pat)))
    else:
        raise FileNotFoundError(f"输入路径不存在: {cfg.input_path}")

    filtered = []
    for f in sorted(set(files)):
        bn = os.path.basename(f)
        if any(ex in bn for ex in cfg.exclude_keywords):
            continue
        filtered.append(f)
    if not filtered:
        raise FileNotFoundError("未找到符合条件的电池测试数据文件。")
    return filtered


def process_single_dataframe(
    df: pd.DataFrame,
    cell_id: str,
    group_id: str,
    cfg: HGPAnalysisConfig,
    ocv_fn: Callable[[np.ndarray], np.ndarray],
    soc_fn: Callable[[float], float],
    ocv_soc_bounds: Tuple[float, float],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any], List[str]]:
    df = df.reset_index(drop=True)
    col_map, temp_cols = resolve_columns(df, cfg.column_overrides, cfg.temp_columns)
    r_struct = get_r_struct(cfg.r_struct_mohm, cell_id, group_id)

    cyc_col = col_map["cycle"]
    if cyc_col is None:
        all_cycles = [1]
        df["_virtual_cycle"] = 1
        cyc_col = "_virtual_cycle"
    else:
        avail = sorted(pd.to_numeric(df[cyc_col], errors="coerce").dropna().astype(int).unique().tolist())
        if isinstance(cfg.cycles, str) and cfg.cycles.lower() == "all":
            all_cycles = avail
        else:
            all_cycles = [int(c) for c in cfg.cycles if int(c) in avail]

    if not all_cycles:
        raise ValueError(f"{cell_id}: 未找到指定循环 {cfg.cycles}")

    pulse_dcr_dch = None
    pulse_dcr_chg = None
    if cfg.dcr_source == "pulse_cycle":
        df_pd = df[pd.to_numeric(df[cyc_col], errors="coerce") == cfg.pulse_dch_cycle]
        df_pc = df[pd.to_numeric(df[cyc_col], errors="coerce") == cfg.pulse_chg_cycle]
        st_col = col_map["step_type"]
        if st_col is not None and not df_pd.empty:
            m_pd = df_pd[st_col].astype(str).apply(lambda x: _match_keywords(x, cfg.pulse_dch_keywords))
            if m_pd.any():
                blks = _split_contiguous_blocks(df_pd[m_pd].index.to_numpy())
                pulse_dcr_dch = compute_dcr_from_step(df, df.loc[blks[-1]], col_map, cfg, False, r_struct)
        if st_col is not None and not df_pc.empty:
            m_pc = df_pc[st_col].astype(str).apply(lambda x: _match_keywords(x, cfg.pulse_chg_keywords))
            if m_pc.any():
                blks = _split_contiguous_blocks(df_pc[m_pc].index.to_numpy())
                pulse_dcr_chg = compute_dcr_from_step(df, df.loc[blks[-1]], col_map, cfg, True, r_struct)

    summary_rows: List[Dict[str, Any]] = []
    dcr_rows: List[Dict[str, Any]] = []
    detail_bundle: Dict[str, Any] = {}
    all_warnings: List[str] = []

    for cyc in all_cycles:
        df_c = df[pd.to_numeric(df[cyc_col], errors="coerce") == cyc]
        cc_raw = find_mode_steps(df_c, col_map, cfg, "charge")
        dc_raw = find_mode_steps(df_c, col_map, cfg, "discharge")
        if cc_raw.empty and dc_raw.empty:
            continue

        cap_chg_ov: Optional[float] = None
        cap_dch_ov: Optional[float] = None
        if cfg.cap_mode == "manual":
            cap_chg_ov = cfg.cap_chg_manual if cfg.cap_chg_manual is not None else cfg.cap_manual
            cap_dch_ov = cfg.cap_dch_manual if cfg.cap_dch_manual is not None else cfg.cap_manual
            if cap_chg_ov is None and cap_dch_ov is None:
                raise ValueError("手动容量模式必须指定容量数值 (Ah)。")
        elif cfg.cap_mode in ("unified_dch", "unified_avg"):
            est_caps = {}
            for m_key, s_df, is_c in [("chg", cc_raw, True), ("dch", dc_raw, False)]:
                if s_df.empty:
                    continue
                t_tmp = parse_time_series_sec(s_df, col_map["time_rel"], col_map["time_abs"], cfg.time_unit_scale)
                dt_tmp = np.diff(t_tmp, prepend=t_tmp[0])
                dt_tmp = np.where(dt_tmp > 0, dt_tmp, 0.0)
                i_tmp = np.abs(pd.to_numeric(s_df[col_map["current"]], errors="coerce").to_numpy(dtype=float) * cfg.current_scale)
                q_tmp = float(np.sum(i_tmp * dt_tmp / 3600.0))
                v0_tmp, _ = locate_rest_voltage(df, s_df, col_map, cfg)
                s0_tmp = float(soc_fn(v0_tmp)) if cfg.soc_init_mode == "ocv_lookup" else (
                    cfg.fixed_soc0_chg if is_c else cfg.fixed_soc0_dch
                )
                denom = max((1.0 - s0_tmp) if is_c else s0_tmp, 1e-6)
                est_caps[m_key] = q_tmp / denom
            shared = est_caps.get("dch", est_caps.get("chg")) if cfg.cap_mode == "unified_dch" else float(np.mean(list(est_caps.values())))
            cap_chg_ov = shared
            cap_dch_ov = shared

        cc_df, cc_m, w_cc = (None, None, [])
        dc_df, dc_m, w_dc = (None, None, [])
        if not cc_raw.empty:
            cc_df, cc_m, w_cc = compute_step_hgp(
                df, cc_raw, col_map, temp_cols, cfg, ocv_fn, soc_fn, ocv_soc_bounds,
                True, cap_chg_ov, r_struct, cell_id, cyc,
            )
            all_warnings.extend(w_cc)
        if not dc_raw.empty:
            dc_df, dc_m, w_dc = compute_step_hgp(
                df, dc_raw, col_map, temp_cols, cfg, ocv_fn, soc_fn, ocv_soc_bounds,
                False, cap_dch_ov, r_struct, cell_id, cyc,
            )
            all_warnings.extend(w_dc)

        if cfg.dcr_source == "pulse_cycle":
            dcr_chg = pulse_dcr_chg or {}
            dcr_dch = pulse_dcr_dch or {}
        else:
            dcr_chg = compute_dcr_from_step(df, cc_raw, col_map, cfg, True, r_struct) if not cc_raw.empty else {}
            dcr_dch = compute_dcr_from_step(df, dc_raw, col_map, cfg, False, r_struct) if not dc_raw.empty else {}

        e_chg = cc_m["energy_Wh"] if cc_m else np.nan
        e_dch = dc_m["energy_Wh"] if dc_m else np.nan
        ee = (e_dch / e_chg) if (np.isfinite(e_chg) and e_chg > 0 and np.isfinite(e_dch)) else np.nan
        eh_tot_kj = ((cc_m["EH_J"] if cc_m else 0.0) + (dc_m["EH_J"] if dc_m else 0.0)) / 1000.0
        e_loss_kj = (e_chg - e_dch) * 3.6 if (np.isfinite(e_chg) and np.isfinite(e_dch)) else np.nan
        warn_str = " | ".join(x for x in [cc_m["SOC_warning"] if cc_m else "", dc_m["SOC_warning"] if dc_m else ""] if x)

        row: Dict[str, Any] = {
            "电芯编号": cell_id,
            "分组": group_id,
            "循环号": cyc,
            "结构件电阻/mΩ": r_struct,
            "充电容量/Ah": cc_m["cap_step_Ah"] if cc_m else np.nan,
            "放电容量/Ah": dc_m["cap_step_Ah"] if dc_m else np.nan,
            "充电基准Cap/Ah": cc_m["cap_ref_Ah"] if cc_m else np.nan,
            "放电基准Cap/Ah": dc_m["cap_ref_Ah"] if dc_m else np.nan,
            "充电起始SOC": cc_m["SOC0"] if cc_m else np.nan,
            "放电起始SOC": dc_m["SOC0"] if dc_m else np.nan,
            "充电能量/Wh": e_chg,
            "放电能量/Wh": e_dch,
            "能量效率": ee,
            "计算总产热/kJ": eh_tot_kj,
            "能效差产热/kJ": e_loss_kj,
            "充电PH_整电芯/W": cc_m["PH_cell_W"] if cc_m else np.nan,
            "充电PH_纯JR/W": cc_m["PH_JR_W"] if cc_m else np.nan,
            "放电PH_整电芯/W": dc_m["PH_cell_W"] if dc_m else np.nan,
            "放电PH_纯JR/W": dc_m["PH_JR_W"] if dc_m else np.nan,
            "充电Req_整电芯/mΩ": cc_m["R_eq_cell_mOhm"] if cc_m else np.nan,
            "充电Req_纯JR/mΩ": cc_m["R_eq_JR_mOhm"] if cc_m else np.nan,
            "放电Req_整电芯/mΩ": dc_m["R_eq_cell_mOhm"] if dc_m else np.nan,
            "放电Req_纯JR/mΩ": dc_m["R_eq_JR_mOhm"] if dc_m else np.nan,
            "充电最高温/℃": cc_m["T_max_C"] if cc_m else np.nan,
            "放电最高温/℃": dc_m["T_max_C"] if dc_m else np.nan,
            "SOC越界告警": warn_str,
        }

        dcr_row: Dict[str, Any] = {
            "电芯编号": cell_id,
            "分组": group_id,
            "循环号": cyc,
            "结构件电阻/mΩ": r_struct,
        }
        for mode_lbl, d_dict in [("充电", dcr_chg), ("放电", dcr_dch)]:
            if not d_dict:
                continue
            dcr_row[f"{mode_lbl}_V0/V"] = d_dict["V0_V"]
            for pt in cfg.dcr_points:
                tag = "first" if (isinstance(pt, str) and pt.lower() == "first") else f"{float(pt):g}s"
                c_val = d_dict.get(f"DCR_cell_{tag}_mOhm", np.nan)
                j_val = d_dict.get(f"DCR_JR_{tag}_mOhm", np.nan)
                row[f"{mode_lbl}DCR_{tag}_整电芯/mΩ"] = c_val
                row[f"{mode_lbl}DCR_{tag}_纯JR/mΩ"] = j_val
                dcr_row[f"{mode_lbl}_t_{tag}/s"] = d_dict.get(f"t_{tag}_s", np.nan)
                dcr_row[f"{mode_lbl}_I_{tag}/A"] = d_dict.get(f"I_{tag}_A", np.nan)
                dcr_row[f"{mode_lbl}_DCR_{tag}_整电芯/mΩ"] = c_val
                dcr_row[f"{mode_lbl}_DCR_{tag}_纯JR/mΩ"] = j_val

        summary_rows.append(row)
        dcr_rows.append(dcr_row)
        detail_bundle[f"Cyc{cyc}"] = {"charge": cc_df, "discharge": dc_df, "cc_metrics": cc_m, "dc_metrics": dc_m}

    return summary_rows, dcr_rows, detail_bundle, all_warnings


def run_hgp_analysis(
    cfg: Union[HGPAnalysisConfig, Dict[str, Any]],
    in_memory_dfs: Optional[Dict[str, pd.DataFrame]] = None,
    ocv_arrays: Optional[Tuple[np.ndarray, np.ndarray]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
    cancel_cb: Optional[Callable[[], bool]] = None,
) -> HGPAnalysisResult:
    """统一分析入口（支持文件/目录批处理、内存 DataFrame、内置或自定义 OCV，以及进度与中止回调）。"""
    if isinstance(cfg, dict):
        cfg = HGPAnalysisConfig.from_dict(cfg)

    if ocv_arrays is not None:
        ocv_fn, soc_fn, ocv_bounds = build_ocv_interpolators_from_arrays(ocv_arrays[0], ocv_arrays[1])
    else:
        ocv_fn, soc_fn, ocv_bounds = load_ocv_interpolators(
            cfg.ocv_path, cfg.ocv_soc_col, cfg.ocv_val_col, cfg.ocv_sheet
        )

    all_summary: List[Dict[str, Any]] = []
    all_dcr: List[Dict[str, Any]] = []
    cell_details: Dict[str, Dict[str, Any]] = {}
    all_warnings: List[str] = []

    if in_memory_dfs is not None:
        items = [(name, df) for name, df in in_memory_dfs.items()]
    else:
        items = [(fp, None) for fp in _discover_files(cfg)]

    total_n = len(items)
    for idx_f, (name_or_path, mem_df) in enumerate(items, start=1):
        if cancel_cb is not None and cancel_cb():
            raise InterruptedError("用户已终止 HGP & DCR 批量提取任务。")
        cell_id, group_id = infer_cell_and_group(name_or_path, cfg.group_regex)
        if progress_cb is not None:
            progress_cb(f"[HGP & DCR] ({idx_f}/{total_n}) 正在解析 {cell_id} (分组={group_id})...")
        df = mem_df if mem_df is not None else load_dataframe_from_file(name_or_path, cfg)
        s_rows, d_rows, details, w_list = process_single_dataframe(
            df, cell_id, group_id, cfg, ocv_fn, soc_fn, ocv_bounds
        )
        all_summary.extend(s_rows)
        all_dcr.extend(d_rows)
        cell_details[cell_id] = details
        all_warnings.extend(w_list)

    summary_df = pd.DataFrame(all_summary)
    dcr_df = pd.DataFrame(all_dcr)
    if not summary_df.empty:
        num_cols = [c for c in summary_df.select_dtypes(include=[np.number]).columns if c != "循环号"]
        group_summary_df = summary_df.groupby(["分组", "循环号"], as_index=False)[num_cols].mean()
    else:
        group_summary_df = pd.DataFrame()

    return HGPAnalysisResult(
        summary_df=summary_df,
        group_summary_df=group_summary_df,
        dcr_df=dcr_df,
        cell_details=cell_details,
        warnings=all_warnings,
    )


# ==============================================================================
# 4. DataPlot 画布渲染器（直接绘制于 self.fig，支持统一字体与分项字号）
# ==============================================================================

def render_hgp_view_on_fig(
    fig,
    result: HGPAnalysisResult,
    cfg: HGPAnalysisConfig,
    view_key: str,
    cell_id: Optional[str] = None,
    cyc_key: Optional[str] = None,
    fontsizes: Tuple[float, float, float, float] = (11.0, 10.5, 9.5, 9.0),
) -> None:
    fs_t, fs_l, fs_k, fs_g = fontsizes
    fig.clear()
    df_s = result.summary_df
    if df_s is None or df_s.empty:
        ax = fig.add_subplot(111)
        ax.text(0.5, 0.5, "暂无计算结果，请先导入数据与 OCV 并点击「开始计算」", ha="center", va="center", fontsize=fs_t)
        ax.axis("off")
        return

    labels = [
        f"{r['电芯编号']}\n(C{r['循环号']})" if df_s["循环号"].nunique() > 1 else str(r["电芯编号"])
        for _, r in df_s.iterrows()
    ]
    x = np.arange(len(df_s))

    if view_key == "jr_struct_bar":
        axes = [fig.add_subplot(1, 2, 1), fig.add_subplot(1, 2, 2)]
        for ax, mode_cn in zip(axes, ["充电", "放电"]):
            r_jr = pd.to_numeric(df_s[f"{mode_cn}Req_纯JR/mΩ"], errors="coerce").to_numpy()
            r_st = pd.to_numeric(df_s["结构件电阻/mΩ"], errors="coerce").to_numpy()
            r_tot = pd.to_numeric(df_s[f"{mode_cn}Req_整电芯/mΩ"], errors="coerce").to_numpy()
            ax.bar(x, np.nan_to_num(r_jr, nan=0.0), width=0.55, color="#4472C4", label="纯 JR 等效产热内阻")
            ax.bar(x, np.nan_to_num(r_st, nan=0.0), bottom=np.nan_to_num(r_jr, nan=0.0),
                   width=0.55, color="#ED7D31", label="结构件电阻 R_struct")
            for i, tot in enumerate(r_tot):
                if np.isfinite(tot):
                    ax.text(i, tot * 1.015, f"{tot:.3f}", ha="center", va="bottom", fontsize=max(7.5, fs_k - 1.0))
            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=28, ha="right", fontsize=fs_k)
            ax.set_ylabel("等效产热内阻 / mΩ", fontsize=fs_l)
            ax.set_title(f"{mode_cn}等效产热内阻拆解 (整电芯 vs 纯 JR)", fontsize=fs_t, fontweight="bold")
            ymax = np.nanmax(r_tot) if np.any(np.isfinite(r_tot)) else 1.0
            ax.set_ylim(0, max(ymax * 1.22, 1e-3))
            ax.grid(True, axis="y", ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g, loc="upper right")
            ax.tick_params(labelsize=fs_k)

    elif view_key == "dcr_compare":
        pt_tags = ["first" if (isinstance(p, str) and p.lower() == "first") else f"{float(p):g}s" for p in cfg.dcr_points]
        show_tags = list(dict.fromkeys(pt_tags[:2])) or ["first"]
        axes = [fig.add_subplot(1, len(show_tags), i + 1) for i in range(len(show_tags))]
        w = 0.35
        for ax, tag in zip(axes, show_tags):
            col_c = f"充电DCR_{tag}_整电芯/mΩ"
            col_d = f"放电DCR_{tag}_整电芯/mΩ"
            col_dj = f"放电DCR_{tag}_纯JR/mΩ"
            vc = pd.to_numeric(df_s[col_c], errors="coerce").to_numpy() if col_c in df_s.columns else np.full(len(df_s), np.nan)
            vd = pd.to_numeric(df_s[col_d], errors="coerce").to_numpy() if col_d in df_s.columns else np.full(len(df_s), np.nan)
            vdj = pd.to_numeric(df_s[col_dj], errors="coerce").to_numpy() if col_dj in df_s.columns else np.full(len(df_s), np.nan)
            ax.bar(x - w / 2, np.nan_to_num(vc, nan=0.0), width=w, color="#C55A11", alpha=0.85, label=f"充电 DCR_{tag} (整电芯)")
            ax.bar(x + w / 2, np.nan_to_num(vd, nan=0.0), width=w, color="#2F5597", alpha=0.85, label=f"放电 DCR_{tag} (整电芯)")
            ax.plot(x + w / 2, vdj, "o--", color="#2E7D32", lw=1.6, ms=5, label=f"放电 DCR_{tag} (纯 JR)")
            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=28, ha="right", fontsize=fs_k)
            ax.set_ylabel("DCR / mΩ", fontsize=fs_l)
            ax.set_title(f"DCR_{tag} 整电芯与纯 JR 对比", fontsize=fs_t, fontweight="bold")
            cat_vals = np.concatenate([vc, vd])
            ymax = np.nanmax(cat_vals) if np.any(np.isfinite(cat_vals)) else 1.0
            ax.set_ylim(0, max(ymax * 1.25, 1e-3))
            ax.grid(True, axis="y", ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g, loc="upper right")
            ax.tick_params(labelsize=fs_k)

    elif view_key == "cell_curves":
        cid = cell_id if (cell_id in result.cell_details) else next(iter(result.cell_details))
        ck = cyc_key if (cyc_key in result.cell_details[cid]) else next(iter(result.cell_details[cid]))
        pack = result.cell_details[cid][ck]
        for col_idx, (m_key, m_cn) in enumerate([("charge", "充电"), ("discharge", "放电")]):
            sdf = pack.get(m_key)
            ax1 = fig.add_subplot(2, 2, col_idx + 1)
            ax2 = fig.add_subplot(2, 2, col_idx + 3)
            if sdf is None or sdf.empty:
                ax1.text(0.5, 0.5, f"无{m_cn}数据", ha="center", va="center", fontsize=fs_t)
                ax1.axis("off")
                ax2.axis("off")
                continue
            t_min = sdf["t_s"] / 60.0
            ax1.plot(t_min, sdf["U_V"], lw=1.7, label="实测电压 U")
            ax1.plot(t_min, sdf["OCV_V"], lw=1.5, ls="--", label="OCV(SOC)")
            ax1.set_title(f"{cid} {ck} {m_cn} 电压与 OCV", fontsize=fs_t, fontweight="bold")
            ax1.set_xlabel("时间 / min", fontsize=fs_l)
            ax1.set_ylabel("电压 / V", fontsize=fs_l)
            ax1.grid(True, ls="--", alpha=0.4)
            ax1.legend(fontsize=fs_g)
            ax1.tick_params(labelsize=fs_k)

            ln1, = ax2.plot(t_min, sdf["P_heat_W"], color="#C00000", lw=1.6, label="产热功率 P_heat (W)")
            ax2.set_title(f"{cid} {ck} {m_cn} 产热功率与内阻", fontsize=fs_t, fontweight="bold")
            ax2.set_xlabel("时间 / min", fontsize=fs_l)
            ax2.set_ylabel("产热功率 / W", fontsize=fs_l, color="#C00000")
            ax2.grid(True, ls="--", alpha=0.4)
            ax2.tick_params(labelsize=fs_k)
            ax2_r = ax2.twinx()
            ln2, = ax2_r.plot(t_min, sdf["R_heat_cell_mOhm"], color="#2F5597", lw=1.3, alpha=0.85, label="产热内阻 R_cell (mΩ)")
            ax2_r.set_ylabel("产热内阻 / mΩ", fontsize=fs_l, color="#2F5597")
            ax2_r.tick_params(labelsize=fs_k)
            ax2.legend([ln1, ln2], [ln1.get_label(), ln2.get_label()], fontsize=fs_g, loc="upper right")

    elif view_key == "cell_temps":
        cid = cell_id if (cell_id in result.cell_details) else next(iter(result.cell_details))
        ck = cyc_key if (cyc_key in result.cell_details[cid]) else next(iter(result.cell_details[cid]))
        pack = result.cell_details[cid][ck]
        axes = [fig.add_subplot(1, 2, 1), fig.add_subplot(1, 2, 2)]
        for ax, (m_key, m_cn, m_dict_k) in zip(axes, [("charge", "充电", "cc_metrics"), ("discharge", "放电", "dc_metrics")]):
            sdf = pack.get(m_key)
            md = pack.get(m_dict_k) or {}
            t_cols = md.get("temp_cols", [])
            if sdf is None or sdf.empty or not t_cols:
                ax.text(0.5, 0.5, f"{cid} {ck} {m_cn}无温度通道数据", ha="center", va="center", fontsize=fs_t)
                ax.axis("off")
                continue
            t_min = sdf["t_s"] / 60.0
            for tc in t_cols:
                if tc in sdf.columns:
                    ax.plot(t_min, sdf[tc], lw=1.7, label=str(tc))
            ax.set_title(f"{cid} {ck} {m_cn} 多路温度演化", fontsize=fs_t, fontweight="bold")
            ax.set_xlabel("时间 / min", fontsize=fs_l)
            ax.set_ylabel("温度 / ℃", fontsize=fs_l)
            ax.grid(True, ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g)
            ax.tick_params(labelsize=fs_k)

    elif view_key == "cycle_trend":
        ax = fig.add_subplot(111)
        if df_s["循环号"].nunique() <= 1:
            ax.text(0.5, 0.5, "当前仅提取了 1 个循环，需提取 >= 2 个循环方可查看多循环演化趋势", ha="center", va="center", fontsize=fs_t)
            ax.axis("off")
        else:
            for cid, g in df_s.groupby("电芯编号"):
                g = g.sort_values("循环号")
                ax.plot(g["循环号"], g["放电Req_整电芯/mΩ"], "o-", lw=1.8, label=f"{cid} 放电Req(整电芯)")
                ax.plot(g["循环号"], g["放电Req_纯JR/mΩ"], "s--", lw=1.4, alpha=0.8, label=f"{cid} 放电Req(纯JR)")
            ax.set_xlabel("循环号", fontsize=fs_l)
            ax.set_ylabel("等效产热内阻 / mΩ", fontsize=fs_l)
            ax.set_title("多循环放电等效产热内阻演化趋势", fontsize=fs_t, fontweight="bold")
            ax.grid(True, ls="--", alpha=0.4)
            ax.legend(fontsize=fs_g, ncol=2)
            ax.tick_params(labelsize=fs_k)

    fig.tight_layout()


# ==============================================================================
# 5. 标准化 Excel 导出模块（纯 Python 数值，零 Excel 公式，支持 3 种模式）
# ==============================================================================

DETAIL_COL_CN = {
    "t_s": "时间(s)",
    "dt_s": "步长dt(s)",
    "U_V": "电压U(V)",
    "I_A": "电流I(A)",
    "P_elec_W": "电功率U*I(W)",
    "Cap_Ah": "累计容量(Ah)",
    "Energy_Wh": "累计能量(Wh)",
    "SOC_raw": "原始积分SOC",
    "SOC": "查表SOC",
    "OCV_V": "OCV(V)",
    "P_heat_W": "产热功率(W)",
    "EH_J": "累计产热EH(J)",
    "R_heat_cell_mOhm": "产热内阻_整电芯(mΩ)",
    "R_heat_JR_mOhm": "产热内阻_纯JR(mΩ)",
    "Raw_Cap": "原始实测容量",
    "Raw_Energy": "原始实测能量",
}


def _sanitize_sheet_name(raw_name: str, existing: set) -> str:
    clean = re.sub(r"[\[\]\*\?:/\\]", "_", str(raw_name)).strip()
    base = clean[:31] if clean else "Sheet"
    cand = base
    idx = 1
    while cand in existing:
        suffix = f"_{idx}"
        cand = base[: 31 - len(suffix)] + suffix
        idx += 1
    existing.add(cand)
    return cand


def _write_styled_df_sheet(
    wb: openpyxl.Workbook,
    sheet_name: str,
    df: pd.DataFrame,
    header_fill: PatternFill,
    header_font: Font,
    body_font: Font,
    warn_fill: PatternFill,
    border: Border,
) -> None:
    ws = wb.create_sheet(sheet_name)
    for c_idx, col_name in enumerate(df.columns, start=1):
        cell = ws.cell(1, c_idx, str(col_name))
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    for r_idx, row in enumerate(df.itertuples(index=False), start=2):
        for c_idx, val in enumerate(row, start=1):
            if isinstance(val, (float, np.floating)) and np.isnan(val):
                val = None
            cell = ws.cell(r_idx, c_idx, val)
            cell.font = body_font
            cell.border = border
            if isinstance(val, (int, float, np.number)):
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "0.0000" if abs(float(val)) < 10 else "0.00"
            else:
                cell.alignment = Alignment(horizontal="center", vertical="center")
                if str(df.columns[c_idx - 1]) == "SOC越界告警" and val:
                    cell.fill = warn_fill
    ws.freeze_panes = "A2"
    for c_idx, col_name in enumerate(df.columns, start=1):
        max_len = max([len(str(col_name))] + [len(str(x)) for x in df.iloc[:, c_idx - 1].head(30)])
        ws.column_dimensions[get_column_letter(c_idx)].width = min(max(max_len * 1.35 + 4, 11), 36)


def _write_detail_cycle_sheet(
    wb: openpyxl.Workbook,
    sheet_name: str,
    cell_id: str,
    cyc_key: str,
    pack: Dict[str, Any],
    header_fill: PatternFill,
    sub_fill_chg: PatternFill,
    sub_fill_dch: PatternFill,
    header_font: Font,
    body_font: Font,
    border: Border,
) -> None:
    ws = wb.create_sheet(sheet_name)
    mini_headers = [
        f"{cell_id} {cyc_key}", "时间/s", "容量/Ah", "能量/Wh", "EH/J",
        "PH_整电芯/W", "PH_纯JR/W", "Req_整电芯/mΩ", "Req_纯JR/mΩ", "起始SOC", "最高温/℃",
    ]
    for ci, h in enumerate(mini_headers, start=1):
        c = ws.cell(1, ci, h)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border

    for r_i, (label, m_dict) in enumerate([("充电 (CC/CP)", pack.get("cc_metrics")), ("放电 (DC/DP)", pack.get("dc_metrics"))], start=2):
        if not m_dict:
            continue
        vals = [
            label, m_dict.get("time_s"), m_dict.get("cap_step_Ah"), m_dict.get("energy_Wh"),
            m_dict.get("EH_J"), m_dict.get("PH_cell_W"), m_dict.get("PH_JR_W"),
            m_dict.get("R_eq_cell_mOhm"), m_dict.get("R_eq_JR_mOhm"),
            m_dict.get("SOC0"), m_dict.get("T_max_C"),
        ]
        for ci, v in enumerate(vals, start=1):
            if isinstance(v, (float, np.floating)) and np.isnan(v):
                v = None
            cell = ws.cell(r_i, ci, v)
            cell.font = body_font
            cell.border = border
            if isinstance(v, (int, float, np.number)):
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "0.0000" if abs(float(v)) < 10 else "0.00"
            else:
                cell.alignment = Alignment(horizontal="center", vertical="center")

    start_row = 5
    start_col = 1
    for m_key, m_title, m_fill in [
        ("charge", "充电逐点时序明细", sub_fill_chg),
        ("discharge", "放电逐点时序明细", sub_fill_dch),
    ]:
        df_m = pack.get(m_key)
        if df_m is None or df_m.empty:
            continue
        col_names = [DETAIL_COL_CN.get(c, str(c)) for c in df_m.columns]
        tcell = ws.cell(start_row, start_col, m_title)
        tcell.fill = m_fill
        tcell.font = header_font
        tcell.alignment = Alignment(horizontal="center", vertical="center")
        for offset, cn in enumerate(col_names):
            hc = ws.cell(start_row + 1, start_col + offset, cn)
            hc.fill = m_fill
            hc.font = header_font
            hc.alignment = Alignment(horizontal="center", vertical="center")
            hc.border = border
        arr = df_m.to_numpy()
        for r_off in range(arr.shape[0]):
            row_vals = arr[r_off]
            excel_r = start_row + 2 + r_off
            for c_off in range(arr.shape[1]):
                v = row_vals[c_off]
                if isinstance(v, (float, np.floating)) and np.isnan(v):
                    v = None
                elif isinstance(v, np.generic):
                    v = v.item()
                ws.cell(excel_r, start_col + c_off, v)

        for offset, cn in enumerate(col_names):
            ws.column_dimensions[get_column_letter(start_col + offset)].width = max(len(cn) * 1.5 + 3, 12)
        start_col += len(col_names) + 1

    ws.freeze_panes = "A7"


def export_result_to_excel(result: HGPAnalysisResult, cfg: HGPAnalysisConfig) -> List[str]:
    """导出纯数值格式化 Excel，返回已生成的所有文件路径列表。"""
    out_path = cfg.output_xlsx
    if not out_path:
        return []
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    header_fill = PatternFill("solid", fgColor="1F4E78")
    sub_fill_chg = PatternFill("solid", fgColor="2F5597")
    sub_fill_dch = PatternFill("solid", fgColor="C55A11")
    header_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=9.5)
    warn_fill = PatternFill("solid", fgColor="FCE4D6")
    thin = Side(style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    _write_styled_df_sheet(wb, "Summary", result.summary_df, header_fill, header_font, body_font, warn_fill, border)
    if not result.group_summary_df.empty:
        _write_styled_df_sheet(wb, "Group_Summary", result.group_summary_df, header_fill, header_font, body_font, warn_fill, border)
    if not result.dcr_df.empty:
        _write_styled_df_sheet(wb, "DCR_Summary", result.dcr_df, header_fill, header_font, body_font, warn_fill, border)
    if result.warnings:
        _write_styled_df_sheet(wb, "Warnings", pd.DataFrame({"告警信息": result.warnings}), header_fill, header_font, body_font, warn_fill, border)

    mode = (cfg.detail_export_mode or "summary_only").lower()
    if mode == "sheets_in_one_xlsx":
        used_names = set(wb.sheetnames)
        for cid, cyc_map in result.cell_details.items():
            for cyc_key, pack in cyc_map.items():
                sname = _sanitize_sheet_name(f"{cid}_{cyc_key}", used_names)
                _write_detail_cycle_sheet(
                    wb, sname, cid, cyc_key, pack,
                    header_fill, sub_fill_chg, sub_fill_dch, header_font, body_font, border,
                )

    wb.save(out_path)
    saved_paths = [out_path]

    if mode == "per_file_xlsx":
        detail_dir = cfg.detail_output_dir or os.path.join(os.path.dirname(os.path.abspath(out_path)), "Details")
        os.makedirs(detail_dir, exist_ok=True)
        for cid, cyc_map in result.cell_details.items():
            wb_c = openpyxl.Workbook()
            wb_c.remove(wb_c.active)
            sub_sum = result.summary_df[result.summary_df["电芯编号"] == cid]
            if not sub_sum.empty:
                _write_styled_df_sheet(wb_c, "Cell_Summary", sub_sum, header_fill, header_font, body_font, warn_fill, border)
            used_c = set(wb_c.sheetnames)
            for cyc_key, pack in cyc_map.items():
                sname = _sanitize_sheet_name(cyc_key, used_c)
                _write_detail_cycle_sheet(
                    wb_c, sname, cid, cyc_key, pack,
                    header_fill, sub_fill_chg, sub_fill_dch, header_font, body_font, border,
                )
            safe_cid = re.sub(r'[\\/:*?"<>|]', "_", str(cid))
            cell_xlsx = os.path.join(detail_dir, f"{safe_cid}_HGP.xlsx")
            wb_c.save(cell_xlsx)
            saved_paths.append(cell_xlsx)

    return saved_paths
