# -*- coding: utf-8 -*-
"""
DataPlot_normmodel_engine.py
NASA NDARC 归一化电池电压模型（Normalized Model）纯 NumPy 计算与仿真核心引擎。

核心特性：
1. 零 SciPy 依赖：基于内置纯 NumPy 向量化 LDW-PSO + Nelder-Mead 实现全量参数辨识；
2. 双主曲线构造方法：支持 `gaussian`（Nadaraya-Watson 高斯核回归，默认）与 `linear`（无平滑线性插值均值）；
3. 双向充/放电支持：支持独立辨识放电模型、充电模型或双模型联合辨识，自由配置充电极性（正/负）；
4. 四模式前向仿真：恒倍率/恒流、恒功率、时变电流表、时变功率表，均支持多恒定温度批量仿真；
5. Bernardi 集总热模型：m*Cp*dT/dt = I*(V_sim - OCV) - h*A_s*(T - T_amb)，支持内置 0.05C 案例 OCV 与自定义 OCV，
   支持 kg / m^2 单位及长宽高自动计算换热面积；
6. 规范化模板/示例 Excel 导出、完整多 Sheet 报表及 Markdown 公式报告导出。
"""

import os
import re
import json
import math
import numpy as np
import pandas as pd

from DataPlot_optimization_core import nelder_mead


NORM_BOUNDS_LB = np.array([-50.0, -40.0, 1.0, -80.0], dtype=float)
NORM_BOUNDS_UB = np.array([100.0,  40.0, 250.0, 80.0], dtype=float)

DEFAULT_THERMAL_CFG = {
    "enabled": False,
    "mass_kg": 0.076,      # 电芯质量 [kg]
    "cp": 1100.0,          # 比热容 [J/(kg·K)]
    "h_conv": 15.0,        # 表面对流换热系数 [W/(m^2·K)]
    "area_m2": 0.00637,    # 换热面积 [m^2]（留空时由长宽高自动计算）
    "dim_l_mm": "",        # 电芯长 [mm]（可选）
    "dim_w_mm": "",        # 电芯宽 [mm]（可选）
    "dim_h_mm": "",        # 电芯高 [mm]（可选）
    "t_amb": 25.0,         # 环境温度 [℃]
    "t_init": 25.0,        # 初始电芯温度 [℃]
    "ocv_source": "LFP",   # 'LFP' | 'NMC' | 'NCA' | 'custom'
    "ocv_soc": None,       # np.ndarray in [0, 1]
    "ocv_v": None,         # np.ndarray in [V]
}


# ==============================================================================
# 1. 数据加载：轻量 NPZ 内置案例、内置 OCV、宽表 Excel 导入与模板/示例导出
# ==============================================================================

def _parse_temp_from_sheet(sheet_name: str, default_temp: float = 25.0) -> float:
    m = re.search(r"(-?\d+(?:\.\d+)?)", str(sheet_name))
    return float(m.group(1)) if m else float(default_temp)


def _apply_sign_for_display(i_eff: np.ndarray, direction: str, sign_convention: str) -> np.ndarray:
    """sign_convention: 'chg_pos' (充电为正) 或 'dis_pos' (充电为负/放电为正)。"""
    if sign_convention == "chg_pos":
        return i_eff.copy() if direction == "charge" else -i_eff.copy()
    return -i_eff.copy() if direction == "charge" else i_eff.copy()


def _pack_curve_dict(curve_id, temp_c, temp_label, rate_val, rate_label,
                     direction, q_ah, volt, i_eff, i_signed, temp, time_s=None, n_resample=200):
    q_ah = np.asarray(q_ah, dtype=float)
    volt = np.asarray(volt, dtype=float)
    i_eff = np.asarray(i_eff, dtype=float)
    i_signed = np.asarray(i_signed, dtype=float)
    temp = np.asarray(temp, dtype=float)
    if time_s is not None:
        t_arr = np.asarray(time_s, dtype=float)
    else:
        i_med_pos = max(float(np.median(i_eff)), 1e-6)
        t_arr = (q_ah / i_med_pos) * 3600.0

    order = np.argsort(q_ah, kind="mergesort")
    q_ah, volt, i_eff, i_signed, temp, t_arr = (
        q_ah[order], volt[order], i_eff[order], i_signed[order], temp[order], t_arr[order]
    )
    q_u = np.linspace(q_ah[0], q_ah[-1], n_resample)
    v_u = np.interp(q_u, q_ah, volt)
    ie_u = np.interp(q_u, q_ah, i_eff)
    t_u = np.interp(q_u, q_ah, temp)

    return {
        "id": curve_id,
        "selected": True,
        "temp_c": float(temp_c),
        "temp_label": str(temp_label),
        "rate_val": float(rate_val),
        "rate_label": str(rate_label),
        "direction": str(direction),
        "n_pts": int(len(q_ah)),
        "time": t_arr,
        "q": q_ah,
        "volt": volt,
        "i_eff": i_eff,
        "i_signed": i_signed,
        "temp": temp,
        "q_u": q_u,
        "volt_u": v_u,
        "i_eff_u": ie_u,
        "temp_u": t_u,
        "q_end": float(q_ah[-1]),
        "i_med_signed": float(np.median(i_signed)),
        "i_med_eff": float(np.median(i_eff)),
        "v_min": float(np.min(volt)),
        "v_max": float(np.max(volt)),
        "t_min": float(np.min(temp)),
        "t_max": float(np.max(temp)),
    }


def load_builtin_example(chem_name: str, npz_path: str, sign_convention: str = "chg_pos"):
    """从压缩 .npz 示例包加载 LFP / NMC / NCA 案例曲线与默认规格。"""
    if not os.path.isfile(npz_path):
        raise FileNotFoundError(f"未找到内置示例文件: {npz_path}")
    with np.load(npz_path, allow_pickle=False) as data:
        manifest = json.loads(str(data["manifest_json"].item()))
        if chem_name not in manifest:
            raise ValueError(f"示例包中不包含体系: {chem_name}")
        meta = manifest[chem_name]
        curves = []
        for idx, item in enumerate(meta["curves"]):
            mat = data[item["key"]].astype(float)
            q_ah = mat[:, 0]
            volt = mat[:, 1]
            i_eff = np.abs(mat[:, 2])
            temp = mat[:, 3]
            direction = item.get("direction", "discharge")
            i_signed = _apply_sign_for_display(i_eff, direction, sign_convention)
            curves.append(_pack_curve_dict(
                curve_id=f"{chem_name}_{item['temp_label']}_{item['rate_label']}_{idx}",
                temp_c=float(item["temp_c"]),
                temp_label=str(item["temp_label"]),
                rate_val=float(item["rate_val"]),
                rate_label=str(item["rate_label"]),
                direction=direction,
                q_ah=q_ah,
                volt=volt,
                i_eff=i_eff,
                i_signed=i_signed,
                temp=temp,
            ))
        return curves, meta


def load_builtin_ocv(chem_name: str, npz_path: str):
    """
    提取内置体系在 25℃ 下最低倍率（0.05C）放电曲线作为示例 OCV(SOC) 查找表。
    返回: (soc_arr_asc in [0, 1], ocv_arr_V)
    """
    curves, _ = load_builtin_example(chem_name, npz_path, sign_convention="chg_pos")
    c25 = [c for c in curves if abs(c["temp_c"] - 25.0) < 1e-6]
    pool = c25 if c25 else curves
    lowest = min(pool, key=lambda c: c["rate_val"])
    q = lowest["q"]
    v = lowest["volt"]
    q_end = max(float(q[-1]), 1e-6)
    soc = np.clip(1.0 - q / q_end, 0.0, 1.0)
    order = np.argsort(soc)
    return soc[order], v[order]


def load_custom_ocv_file(filepath: str, sheet_name=None, soc_col=None, ocv_col=None):
    """
    从 CSV 或 Excel 文件加载自定义 OCV(SOC) 曲线。
    自动识别 SOC 为 0~1 或 0~100 格式并统一归一化至 [0, 1]。
    """
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"OCV 文件不存在: {filepath}")
    if filepath.lower().endswith(".csv"):
        df = pd.read_csv(filepath)
    else:
        df = pd.read_excel(filepath, sheet_name=sheet_name if sheet_name else 0)
    if df.empty or df.shape[1] < 2:
        raise ValueError("OCV 文件至少需要 2 列（SOC 与 OCV）。")

    if soc_col is None or soc_col not in df.columns:
        soc_col = df.columns[0]
    if ocv_col is None or ocv_col not in df.columns:
        ocv_col = df.columns[1]

    s_vals = pd.to_numeric(df[soc_col], errors="coerce")
    v_vals = pd.to_numeric(df[ocv_col], errors="coerce")
    valid = s_vals.notna() & v_vals.notna()
    if int(valid.sum()) < 2:
        raise ValueError("所选 SOC / OCV 列有效数值点不足 2 个。")
    soc = s_vals[valid].to_numpy(dtype=float)
    ocv = v_vals[valid].to_numpy(dtype=float)
    if float(np.max(soc)) > 1.5:
        soc = soc / 100.0
    soc = np.clip(soc, 0.0, 1.0)
    order = np.argsort(soc)
    return soc[order], ocv[order]


def export_ocv_csv(filepath: str, soc_arr: np.ndarray, ocv_arr: np.ndarray):
    """将当前 OCV(SOC) 查找表保存为标准 2 列 CSV 文件。"""
    df = pd.DataFrame({"SOC": np.asarray(soc_arr, dtype=float), "OCV/V": np.asarray(ocv_arr, dtype=float)})
    df.to_csv(filepath, index=False, encoding="utf-8-sig")
    return filepath


def export_master_curve_excel(filepath: str, dis_model: dict = None, chg_model: dict = None):
    """
    将辨识得到的主曲线、核心参数及归一化主曲线图保存为规范化 Excel：
    - 若同时存在放电与充电模型，自动写入同一个 .xlsx 文件的「放电」与「充电」两个 Sheet；
    - 第 1 行为: kd | Fv | (空列) | k_dI | k_dT | k_VT | Rmohm；
    - 第 1~2 列为全部 kd、Fv 数值，第 4~7 列第 2 行为辨识参数值，下方 D4 起嵌入高分辨率主曲线图片。
    """
    # 兼容单参数调用 export_master_curve_excel(path, single_model)
    if dis_model is not None and chg_model is None and dis_model.get("direction") == "charge":
        chg_model = dis_model
        dis_model = None

    models_to_save = []
    if dis_model is not None:
        models_to_save.append(("放电", dis_model))
    if chg_model is not None:
        models_to_save.append(("充电", chg_model))
    if not models_to_save:
        raise ValueError("当前没有可保存的辨识主曲线。")

    from io import BytesIO
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    img_buffers = []
    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        for sh_name, mod in models_to_save:
            kd = np.asarray(mod["grid_kd"], dtype=float)
            fv = np.asarray(mod["grid_fv"], dtype=float)
            n = len(kd)

            def _single_col(val):
                arr = np.full(n, np.nan, dtype=float)
                if n > 0:
                    arr[0] = float(val)
                return arr

            df = pd.DataFrame({
                "kd": kd,
                "Fv": fv,
                "": np.full(n, np.nan, dtype=float),
                "k_dI": _single_col(mod["k_di"]),
                "k_dT": _single_col(mod["k_dt"]),
                "k_VT": _single_col(mod["k_vt"]),
                "Rmohm": _single_col(mod["r_cell"] * 1000.0),
            })
            df.to_excel(writer, sheet_name=sh_name, index=False)
            ws = writer.sheets[sh_name]
            for ci in range(1, df.shape[1] + 1):
                ws.column_dimensions[ws.cell(row=1, column=ci).column_letter].width = 16 if ci != 3 else 4

            # 生成对应归一化主曲线图片并嵌入至 D4（k_dI ~ Rmohm 数值下方）
            try:
                from openpyxl.drawing.image import Image as XLImage
                fig = Figure(figsize=(5.6, 3.8), dpi=130)
                FigureCanvasAgg(fig)
                ax = fig.add_subplot(111)
                for cr in mod.get("curve_results", []):
                    ax.plot(cr["kd"], cr["fv"], lw=1.4, alpha=0.82,
                            label=f"{sh_name} {cr['temp_label']} {cr['rate_label']}")
                ax.plot(kd, fv, "k--", lw=2.2, label=f"{sh_name}主曲线 Fv(kd)")
                r_mohm = mod["r_cell"] * 1000.0
                r_s = f"{r_mohm:.3f}" if r_mohm < 5.0 else f"{r_mohm:.2f}"
                ax.set_title(f"[{sh_name}] Normalized Master Curve (R={r_s} mOhm)", fontsize=10, fontweight="bold")
                ax.set_xlabel("Normalized Capacity kd", fontsize=9.5)
                ax.set_ylabel("Normalized Voltage Fv", fontsize=9.5)
                ax.grid(True, ls="--", alpha=0.4)
                ax.legend(fontsize=7.5, ncol=2)
                fig.tight_layout()
                buf = BytesIO()
                fig.savefig(buf, format="png", dpi=130)
                buf.seek(0)
                img_buffers.append(buf)
                xl_img = XLImage(buf)
                xl_img.width = 520
                xl_img.height = 350
                ws.add_image(xl_img, "D4")
            except Exception:
                pass
    return filepath


def load_normmodel_excel(filepath: str, direction: str = "discharge",
                         sign_convention: str = "chg_pos", q_max_hint: float = 2.5):
    """
    智能解析横向分倍率宽表 Excel，规范 6 列格式：
        倍率 | <倍率>_时间/s | <倍率>_电压/V | <倍率>_电流/A | <倍率>_温度/℃ | <倍率>_容量/Ah
    兼容缺失列自动推导：
        - 仅有倍率、时间、电压时，根据电芯容量 q_max_hint 自动算电流 I = rate * q_max_hint 并按安时积分得容量；
        - 包含容量列时，时间列可有可无；
        - 缺失温度列时，默认采用 Sheet 名中的温度作为恒定温度。
    """
    if not os.path.isfile(filepath):
        raise FileNotFoundError(f"文件不存在: {filepath}")

    with pd.ExcelFile(filepath) as xl:
        curves = []
        idx_counter = 0

        for sheet_name in xl.sheet_names:
            temp_c = _parse_temp_from_sheet(sheet_name, default_temp=25.0)
            temp_label = f"{temp_c:g}℃"
            df = xl.parse(sheet_name)
            if df.empty or df.shape[1] < 2:
                continue

            groups = {}
            order_keys = []
            for col in df.columns:
                col_s = str(col).strip()
                if "_" not in col_s:
                    continue
                prefix, rest = col_s.split("_", 1)
                rest_l = rest.lower()
                field = None
                if any(k in rest_l for k in ("时间", "time", "t_s", "step_time")):
                    field = "time"
                elif any(k in rest_l for k in ("容量", "cap", "q/", "q(")) or rest_l == "q":
                    field = "q"
                elif any(k in rest_l for k in ("电压", "volt", "v/", "v(")) or rest_l == "v":
                    field = "v"
                elif any(k in rest_l for k in ("电流", "curr", "i/", "i(")) or rest_l == "i":
                    field = "i"
                elif any(k in rest_l for k in ("温度", "temp", "t/", "t(")) or rest_l == "t":
                    field = "t"
                if field is None:
                    continue
                if prefix not in groups:
                    groups[prefix] = {}
                    order_keys.append(prefix)
                groups[prefix][field] = col

            for prefix in order_keys:
                g = groups[prefix]
                if "v" not in g or ("q" not in g and "time" not in g):
                    continue

                v_s = pd.to_numeric(df[g["v"]], errors="coerce")
                q_s_raw = pd.to_numeric(df[g["q"]], errors="coerce") if "q" in g else None
                t_s_raw = pd.to_numeric(df[g["time"]], errors="coerce") if "time" in g else None

                # 判断容量列是否真实填有有效数据（兼容空白模板中保留了“容量/Ah”表头但整列留空的情况）
                has_valid_q = (q_s_raw is not None) and (int((v_s.notna() & q_s_raw.notna()).sum()) >= 5)
                has_valid_time = (t_s_raw is not None) and (int((v_s.notna() & t_s_raw.notna()).sum()) >= 5)
                if not has_valid_q and not has_valid_time:
                    continue

                valid = (v_s.notna() & q_s_raw.notna()) if has_valid_q else (v_s.notna() & t_s_raw.notna())
                if int(valid.sum()) < 5:
                    continue

                v_arr = v_s[valid].to_numpy(dtype=float)
                m_rate = re.search(r"(\d+(?:\.\d+)?)", prefix.replace("_", "."))
                rate_val = float(m_rate.group(1)) if m_rate else 1.0
                rate_label = prefix if prefix.upper().endswith("C") else f"{rate_val:g}C"

                if "i" in g:
                    i_s = pd.to_numeric(df[g["i"]], errors="coerce")
                    if int(i_s[valid].notna().sum()) >= 1:
                        i_raw = i_s[valid].ffill().bfill().to_numpy(dtype=float)
                        i_eff = np.abs(i_raw)
                    else:
                        i_eff = np.full_like(v_arr, rate_val * max(float(q_max_hint), 0.1))
                else:
                    i_eff = np.full_like(v_arr, rate_val * max(float(q_max_hint), 0.1))

                if has_valid_time:
                    time_arr = t_s_raw[valid].ffill().bfill().to_numpy(dtype=float)
                else:
                    time_arr = None

                if has_valid_q:
                    q_arr = q_s_raw[valid].ffill().bfill().to_numpy(dtype=float)
                    ord_t = None
                else:
                    # 仅有时间与电压/电流（或容量列留空）时，按安时积分法自动计算容量 Q [Ah]
                    ord_t = np.argsort(time_arr, kind="mergesort")
                    time_arr = time_arr[ord_t]
                    v_arr = v_arr[ord_t]
                    i_eff = i_eff[ord_t]
                    dt = np.diff(time_arr, prepend=time_arr[0])
                    dt[0] = 0.0
                    q_arr = np.cumsum(i_eff * dt) / 3600.0

                if "t" in g:
                    t_s_col = pd.to_numeric(df[g["t"]], errors="coerce")
                    if int(t_s_col[valid].notna().sum()) >= 1:
                        t_arr = t_s_col[valid].ffill().bfill().to_numpy(dtype=float)
                        if ord_t is not None:
                            t_arr = t_arr[ord_t]
                    else:
                        t_arr = np.full_like(q_arr, temp_c)
                else:
                    t_arr = np.full_like(q_arr, temp_c)

                if np.max(q_arr) - np.min(q_arr) < 1e-4:
                    continue

                i_signed = _apply_sign_for_display(i_eff, direction, sign_convention)
                idx_counter += 1
                curves.append(_pack_curve_dict(
                    curve_id=f"{direction}_{temp_label}_{rate_label}_{idx_counter}",
                    temp_c=temp_c,
                    temp_label=temp_label,
                    rate_val=rate_val,
                    rate_label=rate_label,
                    direction=direction,
                    q_ah=q_arr,
                    volt=v_arr,
                    i_eff=i_eff,
                    i_signed=i_signed,
                    temp=t_arr,
                    time_s=time_arr,
                ))

    if not curves:
        raise ValueError(
            "未在 Excel 中解析到有效的横向分倍率数据列。\n"
            "请确认列名符合 '<倍率>_时间/s'、'<倍率>_电压/V'、'<倍率>_电流/A'、'<倍率>_温度/℃'、'<倍率>_容量/Ah' 格式。"
        )
    return curves


def export_curves_to_wide_excel(filepath: str, curves: list):
    """按规范 6 列宽表格式导出 Excel（倍率、时间、电压、电流、温度、容量）。"""
    if not curves:
        raise ValueError("当前没有可导出的曲线数据。")
    by_temp = {}
    for c in curves:
        by_temp.setdefault(c["temp_c"], []).append(c)

    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        for t_c in sorted(by_temp.keys()):
            sheet_name = f"{t_c:g}℃"
            c_list = sorted(by_temp[t_c], key=lambda x: x["rate_val"])
            blocks = []
            for c in c_list:
                rl = c["rate_label"]
                n_pts = len(c["q"])
                blocks.append(pd.DataFrame({
                    f"{rl}": np.full(n_pts, np.nan, dtype=float),
                    f"{rl}_时间/s": c["time"],
                    f"{rl}_电压/V": c["volt"],
                    f"{rl}_电流/A": c["i_signed"],
                    f"{rl}_温度/℃": c["temp"],
                    f"{rl}_容量/Ah": c["q"],
                }))
            sheet_df = pd.concat(blocks, axis=1)
            sheet_df.to_excel(writer, sheet_name=sheet_name, index=False)
            ws = writer.sheets[sheet_name]
            for ci, cn in enumerate(sheet_df.columns, start=1):
                ws.column_dimensions[ws.cell(row=1, column=ci).column_letter].width = 10 if "_" not in cn else 16
    return filepath


def export_blank_template_excel(filepath: str):
    """导出规范 6 列空白多温度宽表模板（倍率、时间、电压、电流、温度、容量）。"""
    sample_rates = ["0.05C", "1C", "2C", "5C"]
    cols = []
    for rl in sample_rates:
        cols.extend([rl, f"{rl}_时间/s", f"{rl}_电压/V", f"{rl}_电流/A", f"{rl}_温度/℃", f"{rl}_容量/Ah"])
    empty_df = pd.DataFrame(columns=cols)
    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        for sh in ("5℃", "25℃", "35℃"):
            empty_df.to_excel(writer, sheet_name=sh, index=False)
            ws = writer.sheets[sh]
            for ci, cn in enumerate(cols, start=1):
                ws.column_dimensions[ws.cell(row=1, column=ci).column_letter].width = 10 if "_" not in cn else 16
    return filepath


# ==============================================================================
# 2. 归一化方程、双主曲线构造（高斯核回归 / 线性插值）与纯 NumPy 辨识
# ==============================================================================

def build_master_fv_gaussian(all_kd, all_fv, n_grid=250):
    """向量化 Nadaraya-Watson 高斯核回归，在均匀 kd 网格上构建光滑单值主曲线。"""
    kd_min = max(0.0, float(np.min(all_kd)))
    kd_max = max(kd_min + 1e-4, float(np.max(all_kd)))
    grid_kd = np.linspace(kd_min, kd_max, n_grid)

    bw = max(0.012 * (kd_max - kd_min), 1e-4)
    diff = (grid_kd[:, None] - all_kd[None, :]) / bw
    w = np.exp(-0.5 * (diff ** 2))
    w_sum = np.sum(w, axis=1)
    valid = w_sum > 1e-12
    grid_fv = np.zeros(n_grid, dtype=float)
    grid_fv[valid] = (w[valid] @ all_fv) / w_sum[valid]
    if not np.all(valid):
        order = np.argsort(all_kd)
        grid_fv[~valid] = np.interp(grid_kd[~valid], all_kd[order], all_fv[order])
    return grid_kd, grid_fv


def build_master_fv_linear(kd_mat, fv_mat, n_grid=250):
    """原论文无平滑线性插值均值主曲线构造（跨倍率线性插值后直接算术平均）。"""
    kd_min = max(0.0, float(np.min(kd_mat)))
    kd_max = max(kd_min + 1e-4, float(np.max(kd_mat)))
    grid_kd = np.linspace(kd_min, kd_max, n_grid)

    n_curves = kd_mat.shape[0]
    interp_mat = np.full((n_curves, n_grid), np.nan, dtype=float)
    for m in range(n_curves):
        kd_m = kd_mat[m]
        fv_m = fv_mat[m]
        order = np.argsort(kd_m)
        kd_s, fv_s = kd_m[order], fv_m[order]
        in_r = (grid_kd >= kd_s[0]) & (grid_kd <= kd_s[-1])
        if np.any(in_r):
            interp_mat[m, in_r] = np.interp(grid_kd[in_r], kd_s, fv_s)

    valid_cnt = np.sum(~np.isnan(interp_mat), axis=0)
    grid_fv = np.zeros(n_grid, dtype=float)
    valid = valid_cnt > 0
    grid_fv[valid] = np.nansum(interp_mat[:, valid], axis=0) / valid_cnt[valid]
    if not np.all(valid):
        all_kd = kd_mat.ravel()
        all_fv = fv_mat.ravel()
        order_all = np.argsort(all_kd)
        grid_fv[~valid] = np.interp(grid_kd[~valid], all_kd[order_all], all_fv[order_all])
    return grid_kd, grid_fv


def calc_voltage_metrics(v_exp, v_sim):
    err = v_sim - v_exp
    rmse_mv = float(np.sqrt(np.mean(err ** 2))) * 1000.0
    mae_mv = float(np.mean(np.abs(err))) * 1000.0
    mpe_pct = float(np.mean(np.abs(err) / np.maximum(np.abs(v_exp), 1e-6))) * 100.0
    ss_res = float(np.sum(err ** 2))
    ss_tot = float(np.sum((v_exp - np.mean(v_exp)) ** 2))
    r2 = 1.0 - ss_res / max(ss_tot, 1e-12)
    return rmse_mv, mae_mv, mpe_pct, r2


def predict_curve_voltage(curve, model):
    q = curve["q"]
    i_eff = curve["i_eff"]
    temp = curve["temp"]
    dT = temp - model["temp_ref"]
    kd = (q / model["q_max"]) * (1.0 + model["k_di"] * i_eff - model["k_dt"] * dT)
    fv = np.interp(kd, model["grid_kd"], model["grid_fv"])
    if model["direction"] == "charge":
        v_sim = model["v_max"] * fv + model["k_vt"] * (dT ** 3) + i_eff * model["r_cell"]
    else:
        v_sim = model["v_max"] * fv + model["k_vt"] * (dT ** 3) - i_eff * model["r_cell"]
    return v_sim, kd, fv


def compute_default_phys_bounds(curves) -> dict:
    """按当前实测曲线的最大电流 I_max 自动计算 4 个物理参数的默认寻优上下限。"""
    if curves:
        i_max = max(float(np.max(c["i_eff"])) for c in curves)
    else:
        i_max = 25.0
    i_max = max(i_max, 0.5)
    return {
        "kdi_lb": -0.5 / i_max,
        "kdi_ub":  1.5 / i_max,
        "kdt_lb": -0.04,
        "kdt_ub":  0.04,
        "r_lb":    (0.005 / i_max) * 1000.0,   # mΩ
        "r_ub":    (2.500 / i_max) * 1000.0,   # mΩ
        "kvt_lb": -8.0e-5,
        "kvt_ub":  8.0e-5,
    }


def truncate_charge_cc_curves(curves: list, cc_thresh: float = 0.95) -> list:
    """对充电曲线按恒流阈值（默认 I >= 0.95 * I_cc）自动截取纯恒流 (CC) 段，滤除末端恒压 (CV) 衰减拖尾。"""
    if not curves or cc_thresh is None or float(cc_thresh) <= 0.0:
        return curves
    th = min(float(cc_thresh), 0.999)
    out = []
    for c in curves:
        if c.get("direction") != "charge":
            out.append(c)
            continue
        i_eff = np.asarray(c["i_eff"], dtype=float)
        i_cc = float(np.percentile(i_eff, 90))
        mask = i_eff >= th * i_cc
        if int(np.sum(mask)) >= 10 and not bool(np.all(mask)):
            c_new = _pack_curve_dict(
                curve_id=c["id"], temp_c=c["temp_c"], temp_label=c["temp_label"],
                rate_val=c["rate_val"], rate_label=c["rate_label"],
                direction=c["direction"],
                q_ah=c["q"][mask], volt=c["volt"][mask],
                i_eff=c["i_eff"][mask], i_signed=c["i_signed"][mask],
                temp=c["temp"][mask], time_s=c["time"][mask] if "time" in c else None,
            )
            c_new["selected"] = c.get("selected", True)
            out.append(c_new)
        else:
            out.append(c)
    return out


def identify_normmodel_branch(curves, temp_ref, q_max, v_max, direction="discharge",
                              master_method="gaussian", n_particles=35, max_iter=80,
                              n_grid=250, seed=42, progress_cb=None, cancel_cb=None,
                              cc_thresh=0.95, custom_bounds=None):
    """纯 NumPy 两阶段全量辨识（LDW-PSO + Nelder-Mead），支持充电 CC 截取、自定义参数范围与双主曲线。"""
    if not curves:
        raise ValueError("没有可用于辨识的勾选曲线，请至少勾选 1 条数据。")

    if direction == "charge" and cc_thresh is not None and float(cc_thresh) > 0.0:
        curves = truncate_charge_cc_curves(curves, float(cc_thresh))

    n_curves = len(curves)
    n_res = len(curves[0]["q_u"])
    Q_mat = np.vstack([c["q_u"] for c in curves])
    I_mat = np.vstack([c["i_eff_u"] for c in curves])
    V_mat = np.vstack([c["volt_u"] for c in curves])
    dT_mat = np.vstack([c["temp_u"] - temp_ref for c in curves])
    dT3_mat = dT_mat ** 3
    Q_norm = Q_mat / q_max
    ohm_sign = -1.0 if direction == "charge" else 1.0
    use_linear = (str(master_method).lower() == "linear")

    def _make_fv(kd_m, fv_m):
        if use_linear:
            return build_master_fv_linear(kd_m, fv_m, n_grid=n_grid)
        return build_master_fv_gaussian(kd_m.ravel(), fv_m.ravel(), n_grid=n_grid)

    # 统一在 [0, 1]^4 归一化超立方体中寻优，精确支持自适应默认范围与用户自定义物理范围
    if custom_bounds is not None:
        lb_phys = np.asarray(custom_bounds[0], dtype=float)
        ub_phys = np.asarray(custom_bounds[1], dtype=float)
    else:
        db = compute_default_phys_bounds(curves)
        lb_phys = np.array([db["kdi_lb"], db["kdt_lb"], db["r_lb"], db["kvt_lb"]], dtype=float)
        ub_phys = np.array([db["kdi_ub"], db["kdt_ub"], db["r_ub"], db["kvt_ub"]], dtype=float)

    if np.any(ub_phys <= lb_phys):
        raise ValueError("参数辨识范围上限必须大于下限，请检查 4 个参数的范围输入。")

    span_phys = ub_phys - lb_phys
    lb = np.zeros(4, dtype=float)
    ub = np.ones(4, dtype=float)

    def _unpack_u(u):
        p = lb_phys + np.clip(u, 0.0, 1.0) * span_phys
        return float(p[0]), float(p[1]), float(p[2]) * 1e-3, float(p[3])

    def _pack_phys(kdi, kdt, r_mohm, kvt):
        raw = np.array([kdi, kdt, r_mohm, kvt], dtype=float)
        return np.clip((raw - lb_phys) / span_phys, 0.0, 1.0)

    def objective(u):
        k_di, k_dt, r_cell, k_vt = _unpack_u(u)

        kd_mat = Q_norm * (1.0 + k_di * I_mat - k_dt * dT_mat)
        if np.min(kd_mat) < -1e-6:
            return 1e6

        fv_mat = (V_mat + ohm_sign * I_mat * r_cell - k_vt * dT3_mat) / v_max
        grid_kd, grid_fv = _make_fv(kd_mat, fv_mat)
        fv_pred = np.interp(kd_mat.ravel(), grid_kd, grid_fv).reshape(n_curves, n_res)
        v_pred = v_max * fv_pred + k_vt * dT3_mat - ohm_sign * I_mat * r_cell
        rmses = np.sqrt(np.mean((v_pred - V_mat) ** 2, axis=1))
        loss = float(np.mean(rmses))
        return loss if np.isfinite(loss) else 1e6

    rng = np.random.default_rng(int(seed))
    dim = 4
    span = ub - lb

    pos = rng.uniform(lb, ub, size=(n_particles, dim))
    i_max_ref = max(float(np.max(I_mat)), 0.5)
    anchors = np.array([
        _pack_phys(0.0, 0.0, (0.25 / i_max_ref) * 1000.0, 0.0),
        _pack_phys(0.05 / i_max_ref, 0.002, (0.50 / i_max_ref) * 1000.0, 0.0),
        _pack_phys(0.15 / i_max_ref, 0.005, (0.90 / i_max_ref) * 1000.0, 0.0),
        _pack_phys(0.0, 0.0, (1.40 / i_max_ref) * 1000.0, 0.0),
    ], dtype=float)
    pos[:min(len(anchors), n_particles)] = anchors[:min(len(anchors), n_particles)]

    vel = rng.uniform(-0.15 * span, 0.15 * span, size=(n_particles, dim))
    v_max_step = 0.25 * span

    pbest_pos = pos.copy()
    pbest_val = np.array([objective(p) for p in pos], dtype=float)
    g_idx = int(np.argmin(pbest_val))
    gbest_pos = pbest_pos[g_idx].copy()
    gbest_val = float(pbest_val[g_idx])
    conv_mv = [gbest_val * 1000.0]

    for it in range(1, int(max_iter) + 1):
        if cancel_cb is not None and cancel_cb():
            raise InterruptedError("终止辨识任务。")
        w = 0.9 - 0.5 * (it / max(1, int(max_iter)))
        r1 = rng.random((n_particles, dim))
        r2 = rng.random((n_particles, dim))
        vel = np.clip(w * vel + 1.6 * r1 * (pbest_pos - pos) + 1.6 * r2 * (gbest_pos - pos), -v_max_step, v_max_step)
        pos = np.clip(pos + vel, lb, ub)

        for p_i in range(n_particles):
            val = objective(pos[p_i])
            if val < pbest_val[p_i]:
                pbest_val[p_i] = val
                pbest_pos[p_i] = pos[p_i].copy()
                if val < gbest_val:
                    gbest_val = val
                    gbest_pos = pos[p_i].copy()

        conv_mv.append(gbest_val * 1000.0)
        if progress_cb is not None and (it == 1 or it % 10 == 0 or it == int(max_iter)):
            r_cur_mohm = _unpack_u(gbest_pos)[2] * 1000.0
            progress_cb(
                f"[{direction.upper()} PSO] Iter {it:3d}/{int(max_iter)} | "
                f"RMSE = {gbest_val*1000.0:.2f} mV | R = {r_cur_mohm:.3f} mΩ"
            )

    if cancel_cb is not None and cancel_cb():
        raise InterruptedError("终止辨识任务。")
    nm_res = nelder_mead(objective, gbest_pos, bounds=(lb, ub), tol=1e-7, max_iter=350, max_fev=900)
    if np.isfinite(nm_res["fun"]) and float(nm_res["fun"]) < gbest_val:
        gbest_pos = np.clip(nm_res["x"], lb, ub)
        gbest_val = float(nm_res["fun"])
        conv_mv.append(gbest_val * 1000.0)

    k_di, k_dt, r_cell, k_vt = _unpack_u(gbest_pos)

    kd_mat = Q_norm * (1.0 + k_di * I_mat - k_dt * dT_mat)
    fv_mat = (V_mat + ohm_sign * I_mat * r_cell - k_vt * dT3_mat) / v_max
    grid_kd, grid_fv = _make_fv(kd_mat, fv_mat)

    model = {
        "direction": direction,
        "master_method": "linear" if use_linear else "gaussian",
        "q_max": float(q_max),
        "v_max": float(v_max),
        "temp_ref": float(temp_ref),
        "k_di": k_di,
        "k_dt": k_dt,
        "r_cell": r_cell,
        "k_vt": k_vt,
        "grid_kd": grid_kd,
        "grid_fv": grid_fv,
        "opt_rmse_mv": gbest_val * 1000.0,
        "pso_convergence_mv": conv_mv,
        "temps_used": sorted(list({c["temp_c"] for c in curves})),
        "n_curves": n_curves,
    }

    curve_results = []
    rmses, maes, mpes, r2s = [], [], [], []
    for c in curves:
        v_sim, kd_c, fv_pred_c = predict_curve_voltage(c, model)
        dT_c = c["temp"] - model["temp_ref"]
        # 计算该条实测曲线真实的归一化电压 F_V,exp（而非插值回主曲线的 F_V,pred），用于检验真实塌缩离散度
        fv_exp_c = (c["volt"] + ohm_sign * c["i_eff"] * model["r_cell"] - model["k_vt"] * (dT_c ** 3)) / model["v_max"]
        rm, ma, mp, r2 = calc_voltage_metrics(c["volt"], v_sim)
        rmses.append(rm); maes.append(ma); mpes.append(mp); r2s.append(r2)
        curve_results.append({
            "id": c["id"], "temp_c": c["temp_c"], "temp_label": c["temp_label"],
            "rate_label": c["rate_label"], "rate_val": c["rate_val"],
            "time": c["time"], "q": c["q"], "volt_exp": c["volt"], "volt_sim": v_sim,
            "kd": kd_c, "fv": fv_exp_c, "fv_pred": fv_pred_c,
            "rmse_mv": rm, "mae_mv": ma, "mpe_pct": mp, "r2": r2,
        })

    model["curve_results"] = curve_results
    model["mean_rmse_mv"] = float(np.mean(rmses))
    model["mean_mae_mv"] = float(np.mean(maes))
    model["mean_mpe_pct"] = float(np.mean(mpes))
    model["mean_r2"] = float(np.mean(r2s))
    return model


# ==============================================================================
# 3. Bernardi 集总热模型 & 四模式前向仿真（恒倍率 / 恒功率 / 电流表 / 功率表）
# ==============================================================================

def resolve_thermal_area_m2(thermal_cfg: dict) -> float:
    """解析换热面积 [m^2]：优先使用显式换热面积；为空则按长宽高 (mm) 计算；全为空则报错。"""
    raw_area = thermal_cfg.get("area_m2", "")
    if raw_area is not None and str(raw_area).strip() != "":
        val = float(raw_area)
        if val <= 0.0:
            raise ValueError("换热面积必须大于 0 m²。")
        return val

    l_s = str(thermal_cfg.get("dim_l_mm", "")).strip()
    w_s = str(thermal_cfg.get("dim_w_mm", "")).strip()
    h_s = str(thermal_cfg.get("dim_h_mm", "")).strip()
    if l_s and w_s and h_s:
        l_m = float(l_s) * 1e-3
        w_m = float(w_s) * 1e-3
        h_m = float(h_s) * 1e-3
        if l_m <= 0 or w_m <= 0 or h_m <= 0:
            raise ValueError("电芯长、宽、高尺寸必须均大于 0 mm。")
        return 2.0 * (l_m * w_m + l_m * h_m + w_m * h_m)

    raise ValueError("启用集总热模型时，请填写「换热面积/m²」，或完整填写电芯尺寸「长、宽、高/mm」以自动计算表面积。")


def _step_bernardi_thermal(t_cell: float, i_eff: float, direction: str,
                           v_sim: float, soc: float, dt_s: float, thermal_cfg: dict) -> float:
    """
    Bernardi 集总热模型精确指数积分：
        m_cell * Cp * dT/dt = I_chg_pos * (V_sim - OCV(SOC)) - h * A_s * (T - T_amb)
    其中充电时 I_chg_pos = +I_eff，放电时 I_chg_pos = -I_eff，极化产热恒 >= 0。
    """
    if not thermal_cfg or not thermal_cfg.get("enabled", False) or dt_s <= 0.0:
        return t_cell
    m_kg = max(float(thermal_cfg["mass_kg"]), 1e-6)
    cp = max(float(thermal_cfg["cp"]), 1.0)
    h_conv = max(float(thermal_cfg["h_conv"]), 0.0)
    area_m2 = float(thermal_cfg["_resolved_area_m2"])
    t_amb = float(thermal_cfg["t_amb"])

    ocv_soc = thermal_cfg.get("ocv_soc")
    ocv_v = thermal_cfg.get("ocv_v")
    if ocv_soc is None or ocv_v is None or len(ocv_soc) < 2:
        raise ValueError("启用集总热模型需要提供 OCV(SOC) 曲线，请选择案例 OCV 或导入自定义 OCV。")

    ocv_cur = float(np.interp(np.clip(soc, 0.0, 1.0), ocv_soc, ocv_v))
    i_chg_pos = i_eff if direction == "charge" else -i_eff
    # Bernardi 不可逆极化产热功率 Q_gen = I * (V_sim - OCV)（取非负保护防止 OCV 轻微偏差产生非物理吸热）
    q_gen = max(0.0, i_chg_pos * (v_sim - ocv_cur))

    c_th = m_kg * cp
    ua = h_conv * area_m2
    if ua < 1e-12:
        return t_cell + (q_gen / c_th) * dt_s
    t_eq = t_amb + q_gen / ua
    tau = c_th / ua
    return t_eq + (t_cell - t_eq) * math.exp(-dt_s / tau)


def _eval_point_voltage(q_branch, i_eff, t_cell, model):
    dT = t_cell - model["temp_ref"]
    kd = (max(0.0, q_branch) / model["q_max"]) * (1.0 + model["k_di"] * i_eff - model["k_dt"] * dT)
    fv = float(np.interp(kd, model["grid_kd"], model["grid_fv"]))
    v_oc_eff = model["v_max"] * fv + model["k_vt"] * (dT ** 3)
    v_term = (v_oc_eff + i_eff * model["r_cell"]) if model["direction"] == "charge" else (v_oc_eff - i_eff * model["r_cell"])
    return v_term, v_oc_eff, kd


def _solve_power_current(q_branch, p_req, t_cell, model):
    """功率模式不动点迭代求解一元二次方程 P = V(I) * I -> (i_eff, v_cur, kd_cur, limited_flag)。"""
    i_eff = 0.0
    v_cur, v_oc_eff, kd_cur = _eval_point_voltage(q_branch, 0.0, t_cell, model)
    limited = False
    if p_req <= 1e-9:
        return 0.0, v_cur, kd_cur, False
    r_c = max(model["r_cell"], 1e-6)
    direction = model["direction"]
    for _ in range(4):
        _, v_oc_eff, _ = _eval_point_voltage(q_branch, i_eff, t_cell, model)
        if direction == "discharge":
            disc = v_oc_eff * v_oc_eff - 4.0 * r_c * p_req
            if disc < 0.0:
                i_eff = v_oc_eff / (2.0 * r_c)
                limited = True
                break
            i_eff = (v_oc_eff - math.sqrt(disc)) / (2.0 * r_c)
        else:
            disc = v_oc_eff * v_oc_eff + 4.0 * r_c * p_req
            i_eff = (-v_oc_eff + math.sqrt(disc)) / (2.0 * r_c)
    v_cur, _, kd_cur = _eval_point_voltage(q_branch, i_eff, t_cell, model)
    return i_eff, v_cur, kd_cur, limited


def _prepare_thermal_cfg(thermal_cfg: dict):
    if not thermal_cfg or not thermal_cfg.get("enabled", False):
        return {"enabled": False}
    cfg = dict(thermal_cfg)
    cfg["_resolved_area_m2"] = resolve_thermal_area_m2(cfg)
    if cfg.get("ocv_soc") is None or cfg.get("ocv_v") is None or len(cfg["ocv_soc"]) < 2:
        raise ValueError("启用集总热模型时必须加载有效的 OCV(SOC) 曲线。")
    return cfg


def _compute_curve_summary(time_s, cap_ah, soc_pct, volt_v, curr_a, power_w, temp_c):
    """计算前向仿真单条曲线的汇总指标：容量(Ah)、能量(Wh)、平均电压(V)、最高温升(℃)、末态SOC(%)。"""
    t = np.asarray(time_s, dtype=float)
    v = np.asarray(volt_v, dtype=float)
    p = np.asarray(power_w, dtype=float)
    tp = np.asarray(temp_c, dtype=float)
    if len(t) >= 2:
        dt = np.diff(t)
        p_mid = 0.5 * (np.abs(p[:-1]) + np.abs(p[1:]))
        energy_wh = float(np.sum(p_mid * np.maximum(dt, 0.0)) / 3600.0)
    else:
        energy_wh = 0.0
    return {
        "cap_ah": float(cap_ah[-1]) if len(cap_ah) else 0.0,
        "energy_wh": energy_wh,
        "v_mean": float(np.mean(v)) if len(v) else 0.0,
        "t_max": float(np.max(tp)) if len(tp) else 0.0,
        "dt_max": float(np.max(tp) - tp[0]) if len(tp) else 0.0,
        "soc_end": float(soc_pct[-1]) if len(soc_pct) else 0.0,
    }


def scale_model_for_sim(model, sim_q_max=None, r_factor=None):
    """
    同化学体系跨容量/形态电芯迁移缩放：
      - 容量缩放比 cap_ratio = Q_ref / Q_sim
      - 扩散极化电流系数按同倍率等效缩放: k_dI,sim = k_dI,ref * (Q_ref / Q_sim)
      - 欧姆内阻按内阻因子缩放: R_sim = r_factor * R_ref（默认 r_factor = Q_ref / Q_sim）
      - k_dT, k_VT, V_max, F_V(kd) 为本征材料特性，保持不变。
    """
    if model is None:
        return None
    q_ref = float(model["q_max"])
    q_sim = float(sim_q_max) if (sim_q_max is not None and float(sim_q_max) > 0.0) else q_ref
    cap_ratio = q_ref / q_sim
    rf = float(r_factor) if (r_factor is not None and float(r_factor) > 0.0) else cap_ratio
    if abs(q_sim - q_ref) < 1e-12 and abs(rf - 1.0) < 1e-12:
        return model
    m_scaled = dict(model)
    m_scaled["q_max"] = q_sim
    m_scaled["k_di"] = float(model["k_di"]) * cap_ratio
    m_scaled["r_cell"] = float(model["r_cell"]) * rf
    m_scaled["r_factor"] = rf
    m_scaled["q_ref"] = q_ref
    return m_scaled


def simulate_const_rates(model, rate_values, unit="C", sim_temps=None, soc_init_pct=None,
                         v_min=2.0, v_max_cut=4.2, soc_min_pct=0.0, soc_max_pct=100.0,
                         sign_convention="chg_pos", thermal_cfg=None, n_steps=250, dt_s=None,
                         sim_q_max=None, r_factor=None):
    """模式 1：恒倍率 / 恒流前向仿真（支持跨容量缩放/内阻因子、手动时间步长 dt_s、多恒定温度、四重截止与 Bernardi 集总热模型）。"""
    model = scale_model_for_sim(model, sim_q_max=sim_q_max, r_factor=r_factor)
    direction = model["direction"]
    q_max = model["q_max"]
    if soc_init_pct is None:
        soc_init_pct = 100.0 if direction == "discharge" else 0.0
    soc0 = np.clip(float(soc_init_pct) / 100.0, 0.0, 1.0)
    soc_lo = np.clip(float(soc_min_pct) / 100.0, 0.0, 1.0)
    soc_hi = np.clip(float(soc_max_pct) / 100.0, 0.0, 1.0)
    th_cfg = _prepare_thermal_cfg(thermal_cfg)
    use_th = bool(th_cfg.get("enabled", False))
    temps_list = [float(th_cfg["t_init"])] if use_th else ([float(t) for t in sim_temps] if sim_temps else [25.0])
    manual_dt = float(dt_s) if (dt_s is not None and float(dt_s) > 0.0) else None

    results = []
    for sim_t in temps_list:
        t_lbl = f"{sim_t:g}℃"
        for rv in rate_values:
            rv_f = abs(float(rv))
            if rv_f <= 1e-9:
                continue
            i_eff = rv_f * q_max if unit.upper() == "C" else rv_f
            c_val = i_eff / q_max
            base_lbl = f"{rv_f:g}C ({i_eff:.2f}A)" if unit.upper() == "C" else f"{i_eff:g}A ({c_val:.2f}C)"
            lbl = f"{base_lbl} @ {t_lbl}" if len(temps_list) > 1 else base_lbl

            q_span = (soc0 if direction == "discharge" else (1.0 - soc0)) * q_max * 1.15
            if q_span <= 1e-6:
                continue
            if manual_dt is not None:
                dt_step = manual_dt
                dq = i_eff * dt_step / 3600.0
                max_n = min(50000, max(10, int(math.ceil(q_span / max(dq, 1e-9))) + 2))
            else:
                dq = q_span / max(n_steps - 1, 10)
                dt_step = (dq / i_eff) * 3600.0
                max_n = n_steps

            t_list, q_list, soc_list, v_list, i_list, p_list, temp_list = [], [], [], [], [], [], []
            t_cur = float(sim_t)
            q_acc = 0.0
            for step_i in range(max_n):
                if direction == "discharge":
                    soc_cur = max(0.0, soc0 - q_acc / q_max)
                    q_branch = (1.0 - soc_cur) * q_max
                else:
                    soc_cur = min(1.0, soc0 + q_acc / q_max)
                    q_branch = soc_cur * q_max

                v_cur, _, kd_cur = _eval_point_voltage(q_branch, i_eff, t_cur, model)
                i_sgn = float(_apply_sign_for_display(np.array([i_eff]), direction, sign_convention)[0])
                p_sgn = v_cur * i_sgn

                t_list.append(step_i * dt_step)
                q_list.append(q_acc)
                soc_list.append(soc_cur * 100.0)
                v_list.append(v_cur)
                i_list.append(i_sgn)
                p_list.append(p_sgn)
                temp_list.append(t_cur)

                if step_i > 1:
                    if direction == "discharge" and (v_cur <= v_min or soc_cur <= soc_lo + 1e-6 or kd_cur >= float(model["grid_kd"][-1])):
                        break
                    if direction == "charge" and (v_cur >= v_max_cut or soc_cur >= soc_hi - 1e-6 or kd_cur >= float(model["grid_kd"][-1])):
                        break

                if direction == "discharge":
                    dq_use = min(dq, max(0.0, soc_cur * q_max))
                else:
                    dq_use = min(dq, max(0.0, (1.0 - soc_cur) * q_max))
                q_acc += dq_use
                t_cur = _step_bernardi_thermal(t_cur, i_eff, direction, v_cur, soc_cur, dt_step, th_cfg)

            t_arr = np.array(t_list, dtype=float)
            q_arr = np.array(q_list, dtype=float)
            s_arr = np.array(soc_list, dtype=float)
            v_arr = np.array(v_list, dtype=float)
            i_arr = np.array(i_list, dtype=float)
            p_arr = np.array(p_list, dtype=float)
            tp_arr = np.array(temp_list, dtype=float)
            results.append({
                "label": lbl, "base_label": base_lbl, "temp_label": t_lbl, "sim_temp": float(sim_t),
                "direction": direction,
                "time_s": t_arr, "cap_ah": q_arr, "soc_pct": s_arr,
                "volt_v": v_arr, "curr_a": i_arr, "crate": i_arr / max(q_max, 1e-6),
                "power_w": p_arr, "temp_c": tp_arr,
                "summary": _compute_curve_summary(t_arr, q_arr, s_arr, v_arr, i_arr, p_arr, tp_arr),
            })

    return {
        "mode": "const_rate",
        "q_max_sim": float(q_max),
        "thermal_enabled": use_th,
        "sim_temps": [f"{t:g}℃" for t in temps_list],
        "curves": results,
    }


def simulate_const_power(model, power_values, sim_temps=None, soc_init_pct=None,
                         v_min=2.0, v_max_cut=4.2, soc_min_pct=0.0, soc_max_pct=100.0,
                         sign_convention="chg_pos", thermal_cfg=None, n_steps=250, dt_s=None,
                         sim_q_max=None, r_factor=None):
    """模式 2：恒功率前向充/放电仿真（支持跨容量缩放/内阻因子、手动时间步长 dt_s、多功率值、多恒定温度、四重截止与 Bernardi 集总热模型）。"""
    model = scale_model_for_sim(model, sim_q_max=sim_q_max, r_factor=r_factor)
    direction = model["direction"]
    q_max = model["q_max"]
    if soc_init_pct is None:
        soc_init_pct = 100.0 if direction == "discharge" else 0.0
    soc0 = np.clip(float(soc_init_pct) / 100.0, 0.0, 1.0)
    soc_lo = np.clip(float(soc_min_pct) / 100.0, 0.0, 1.0)
    soc_hi = np.clip(float(soc_max_pct) / 100.0, 0.0, 1.0)
    th_cfg = _prepare_thermal_cfg(thermal_cfg)
    use_th = bool(th_cfg.get("enabled", False))
    temps_list = [float(th_cfg["t_init"])] if use_th else ([float(t) for t in sim_temps] if sim_temps else [25.0])
    manual_dt = float(dt_s) if (dt_s is not None and float(dt_s) > 0.0) else None

    results = []
    for sim_t in temps_list:
        t_lbl = f"{sim_t:g}℃"
        for pv in power_values:
            p_req = abs(float(pv))
            if p_req <= 1e-9:
                continue
            base_lbl = f"{p_req:g}W"
            lbl = f"{base_lbl} @ {t_lbl}" if len(temps_list) > 1 else base_lbl

            q_span = (soc0 if direction == "discharge" else (1.0 - soc0)) * q_max * 1.15
            if q_span <= 1e-6:
                continue
            dq_default = q_span / max(n_steps - 1, 10)
            max_n = 50000 if manual_dt is not None else n_steps

            t_list, q_list, soc_list, v_list, i_list, p_list, temp_list = [], [], [], [], [], [], []
            t_cur = float(sim_t)
            t_elapsed = 0.0
            q_acc = 0.0
            for step_i in range(max_n):
                if direction == "discharge":
                    soc_cur = max(0.0, soc0 - q_acc / q_max)
                    q_branch = (1.0 - soc_cur) * q_max
                else:
                    soc_cur = min(1.0, soc0 + q_acc / q_max)
                    q_branch = soc_cur * q_max

                i_eff, v_cur, kd_cur, _ = _solve_power_current(q_branch, p_req, t_cur, model)
                i_sgn = float(_apply_sign_for_display(np.array([i_eff]), direction, sign_convention)[0])
                p_sgn = v_cur * i_sgn

                t_list.append(t_elapsed)
                q_list.append(q_acc)
                soc_list.append(soc_cur * 100.0)
                v_list.append(v_cur)
                i_list.append(i_sgn)
                p_list.append(p_sgn)
                temp_list.append(t_cur)

                if step_i > 1:
                    if direction == "discharge" and (v_cur <= v_min or soc_cur <= soc_lo + 1e-6 or kd_cur >= float(model["grid_kd"][-1]) or q_acc >= q_span):
                        break
                    if direction == "charge" and (v_cur >= v_max_cut or soc_cur >= soc_hi - 1e-6 or kd_cur >= float(model["grid_kd"][-1]) or q_acc >= q_span):
                        break

                if manual_dt is not None:
                    dt_step = manual_dt
                    dq = i_eff * dt_step / 3600.0
                else:
                    dq = dq_default
                    dt_step = (dq / max(i_eff, 1e-4)) * 3600.0
                q_acc += dq
                t_elapsed += dt_step
                t_cur = _step_bernardi_thermal(t_cur, i_eff, direction, v_cur, soc_cur, dt_step, th_cfg)

            t_arr = np.array(t_list, dtype=float)
            q_arr = np.array(q_list, dtype=float)
            s_arr = np.array(soc_list, dtype=float)
            v_arr = np.array(v_list, dtype=float)
            i_arr = np.array(i_list, dtype=float)
            p_arr = np.array(p_list, dtype=float)
            tp_arr = np.array(temp_list, dtype=float)
            results.append({
                "label": lbl, "base_label": base_lbl, "temp_label": t_lbl, "sim_temp": float(sim_t),
                "direction": direction,
                "time_s": t_arr, "cap_ah": q_arr, "soc_pct": s_arr,
                "volt_v": v_arr, "curr_a": i_arr, "crate": i_arr / max(q_max, 1e-6),
                "power_w": p_arr, "temp_c": tp_arr,
                "summary": _compute_curve_summary(t_arr, q_arr, s_arr, v_arr, i_arr, p_arr, tp_arr),
            })

    return {
        "mode": "const_power",
        "q_max_sim": float(q_max),
        "thermal_enabled": use_th,
        "sim_temps": [f"{t:g}℃" for t in temps_list],
        "curves": results,
    }


def simulate_profile(col0_vals, profile_vals, mode="current", time_mode="time",
                     temp_profile=None, rest_profile=None, dis_model=None, chg_model=None,
                     sim_temps=None, soc_init_pct=100.0,
                     v_min=2.0, v_max_cut=4.2, soc_min_pct=0.0, soc_max_pct=100.0,
                     n_cycles=1, dt_s=None, sign_convention="chg_pos", thermal_cfg=None,
                     sim_q_max=None, r_factor=None):
    """
    模式 3/4/5：动态表格工况仿真（支持时间-倍率表/时间-电流表/时间-功率表、时间/s 与 SOC/% 双格式、
    独立静置时长列 rest_profile、跨容量缩放/内阻因子、多圈连续循环 n_cycles、时间步长 dt_s 自动加密插值、
    四重提前截止自动跳入下一工步，以及 Bernardi 集总热模型）。
    """
    dis_model = scale_model_for_sim(dis_model, sim_q_max=sim_q_max, r_factor=r_factor)
    chg_model = scale_model_for_sim(chg_model, sim_q_max=sim_q_max, r_factor=r_factor)
    col0 = np.asarray(col0_vals, dtype=float)
    vals = np.asarray(profile_vals, dtype=float)
    n_rows = len(col0)
    if n_rows < 1 or (time_mode == "time" and n_rows < 2):
        raise ValueError("时间模式下工况表至少需要 2 行数据（SOC 模式下至少 1 行）。")
    if temp_profile is not None:
        temp_profile = np.asarray(temp_profile, dtype=float)
    rest_arr = np.asarray(rest_profile, dtype=float) if rest_profile is not None else np.zeros(n_rows, dtype=float)
    if len(rest_arr) < n_rows:
        rest_arr = np.pad(rest_arr, (0, n_rows - len(rest_arr)), constant_values=0.0)

    active_mask = rest_arr <= 1e-9
    active_vals = vals[active_mask] if np.any(active_mask) else np.array([], dtype=float)
    if sign_convention == "chg_pos":
        has_chg = bool(np.any(active_vals > 1e-9))
        has_dis = bool(np.any(active_vals < -1e-9))
    else:
        has_dis = bool(np.any(active_vals > 1e-9))
        has_chg = bool(np.any(active_vals < -1e-9))

    if has_dis and dis_model is None:
        raise ValueError("工况表中包含放电段，但尚未辨识【放电模型】，请先导入并辨识放电数据。")
    if has_chg and chg_model is None:
        raise ValueError("工况表中包含充电段，但尚未辨识【充电模型】，请先补充导入并辨识充电数据。")

    ref_mod = dis_model if dis_model is not None else chg_model
    q_max = ref_mod["q_max"]
    soc_lo = np.clip(float(soc_min_pct) / 100.0, 0.0, 1.0)
    soc_hi = np.clip(float(soc_max_pct) / 100.0, 0.0, 1.0)
    n_cyc = max(1, int(n_cycles))
    manual_dt = float(dt_s) if (dt_s is not None and float(dt_s) > 0.0) else None

    th_cfg = _prepare_thermal_cfg(thermal_cfg)
    use_th = bool(th_cfg.get("enabled", False))
    if use_th:
        temps_list = [float(th_cfg["t_init"])]
    elif temp_profile is not None:
        temps_list = [float(temp_profile[0])]
    else:
        temps_list = [float(t) for t in sim_temps] if sim_temps else [25.0]

    def _dir_of(val):
        if abs(val) <= 1e-9:
            return "rest"
        if sign_convention == "chg_pos":
            return "charge" if val > 0 else "discharge"
        return "discharge" if val > 0 else "charge"

    def _eval_step(val, soc_cur, t_cur):
        cur_dir = _dir_of(val)
        mag = abs(float(val))
        if cur_dir == "charge":
            mod = chg_model
            q_branch = soc_cur * mod["q_max"]
        elif cur_dir == "discharge":
            mod = dis_model
            q_branch = (1.0 - soc_cur) * mod["q_max"]
        else:
            mod = ref_mod
            q_branch = (1.0 - soc_cur) * mod["q_max"] if mod["direction"] == "discharge" else soc_cur * mod["q_max"]

        lim = False
        if cur_dir == "rest":
            i_eff = 0.0
            v_cur, _, _ = _eval_point_voltage(q_branch, 0.0, t_cur, mod)
            p_eff = 0.0
        elif mode == "rate":
            i_eff = mag * mod["q_max"]
            v_cur, _, _ = _eval_point_voltage(q_branch, i_eff, t_cur, mod)
            p_eff = v_cur * i_eff
        elif mode == "current":
            i_eff = mag
            v_cur, _, _ = _eval_point_voltage(q_branch, i_eff, t_cur, mod)
            p_eff = v_cur * i_eff
        else:
            i_eff, v_cur, _, lim = _solve_power_current(q_branch, mag, t_cur, mod)
            p_eff = v_cur * i_eff
        return cur_dir, mod, i_eff, v_cur, p_eff, lim

    curves_out = []
    warnings_list = []

    for sim_t in temps_list:
        t_lbl = f"{sim_t:g}℃"
        soc = np.clip(float(soc_init_pct) / 100.0, 0.0, 1.0)
        t_cell = float(sim_t)
        t_elapsed = 0.0
        q_cum = 0.0

        t_out, v_out, i_out, p_out, soc_out, q_out, tp_out = [], [], [], [], [], [], []

        for cyc in range(n_cyc):
            if time_mode == "time":
                # 时间/s 表格：按行段推进，若填写 dt_s 则段内自动线性加密插值；触发提前截止立刻跳入下一行
                for seg_i in range(n_rows - 1):
                    t0_seg, t1_seg = float(col0[seg_i]), float(col0[seg_i + 1])
                    dur = max(0.0, t1_seg - t0_seg)
                    rest_seg = float(rest_arr[seg_i])
                    if rest_seg > 1e-9:
                        n_r = min(4000, max(2, int(math.ceil(rest_seg / max(manual_dt or 5.0, 1.0)))))
                        dt_r = rest_seg / n_r
                        for r_k in range(n_r + 1):
                            _, _, _, v_cur, _, _ = _eval_step(0.0, soc, t_cell)
                            t_out.append(t_elapsed); v_out.append(v_cur); i_out.append(0.0)
                            p_out.append(0.0); soc_out.append(soc * 100.0); q_out.append(q_cum); tp_out.append(t_cell)
                            if r_k < n_r:
                                t_elapsed += dt_r
                                if use_th:
                                    t_cell = _step_bernardi_thermal(t_cell, 0.0, "discharge", v_cur, soc, dt_r, th_cfg)
                        continue
                    v0_seg, v1_seg = float(vals[seg_i]), float(vals[seg_i + 1])
                    if dur <= 1e-12:
                        continue
                    if manual_dt is not None and dur > manual_dt:
                        n_sub = min(10000, max(1, int(math.ceil(dur / manual_dt))))
                    else:
                        n_sub = 1
                    dt_sub = dur / n_sub
                    for s_i in range(n_sub):
                        frac = s_i / max(1, n_sub)
                        val_cur = v0_seg + (v1_seg - v0_seg) * frac
                        if not use_th and temp_profile is not None:
                            t_cell = float(temp_profile[seg_i] + (temp_profile[seg_i + 1] - temp_profile[seg_i]) * frac)

                        cur_dir, mod, i_eff, v_cur, p_eff, lim = _eval_step(val_cur, soc, t_cell)
                        if lim and len(warnings_list) < 5:
                            warnings_list.append(f"[{t_lbl} Cyc{cyc+1}] t={t_elapsed:.1f}s 功率超出极限已限幅。")

                        if cur_dir == "rest":
                            i_sgn, p_sgn = 0.0, 0.0
                        else:
                            i_sgn = float(_apply_sign_for_display(np.array([i_eff]), cur_dir, sign_convention)[0])
                            p_sgn = float(_apply_sign_for_display(np.array([p_eff]), cur_dir, sign_convention)[0])

                        t_out.append(t_elapsed); v_out.append(v_cur); i_out.append(i_sgn)
                        p_out.append(p_sgn); soc_out.append(soc * 100.0); q_out.append(q_cum); tp_out.append(t_cell)

                        # 提前截止判定：充电达上限电压/SOC 或 放电达下限电压/SOC，立即结束当前行跳入下一行
                        if cur_dir == "charge" and (v_cur >= v_max_cut or soc >= soc_hi - 1e-6):
                            if len(warnings_list) < 5:
                                warnings_list.append(f"[{t_lbl} Cyc{cyc+1}] 第{seg_i+1}行充电触及截止(V={v_cur:.3f}V, SOC={soc*100:.1f}%)，跳入下一工步。")
                            break
                        if cur_dir == "discharge" and (v_cur <= v_min or soc <= soc_lo + 1e-6):
                            if len(warnings_list) < 5:
                                warnings_list.append(f"[{t_lbl} Cyc{cyc+1}] 第{seg_i+1}行放电触及截止(V={v_cur:.3f}V, SOC={soc*100:.1f}%)，跳入下一工步。")
                            break

                        dq_ah = i_eff * dt_sub / 3600.0
                        if cur_dir == "charge":
                            soc = min(1.0, soc + dq_ah / q_max)
                        elif cur_dir == "discharge":
                            soc = max(0.0, soc - dq_ah / q_max)
                        q_cum += dq_ah
                        t_elapsed += dt_sub
                        if use_th:
                            t_cell = _step_bernardi_thermal(t_cell, i_eff, cur_dir if cur_dir != "rest" else "discharge", v_cur, soc, dt_sub, th_cfg)
            else:
                # SOC/% 表格：每行为一个目标 SOC 工步；若第 4 列「静置/s」> 0，则该行执行指定时长的静置（SOC 不变，电压/温度随热交换演化）
                dt_step = manual_dt if manual_dt is not None else 5.0
                for row_i in range(n_rows):
                    target_raw = float(col0[row_i])
                    val_cur = float(vals[row_i])
                    rest_s = float(rest_arr[row_i])
                    cur_dir = _dir_of(val_cur)
                    if not use_th and temp_profile is not None:
                        t_cell = float(temp_profile[row_i])

                    if rest_s > 1e-9 or cur_dir == "rest":
                        rest_dur = rest_s if rest_s > 1e-9 else (max(dt_step, target_raw) if target_raw > 0 else 60.0)
                        n_r = min(4000, max(2, int(math.ceil(rest_dur / max(dt_step, 1.0)))))
                        dt_r = rest_dur / n_r
                        for r_k in range(n_r + 1):
                            _, _, _, v_cur, _, _ = _eval_step(0.0, soc, t_cell)
                            t_out.append(t_elapsed); v_out.append(v_cur); i_out.append(0.0)
                            p_out.append(0.0); soc_out.append(soc * 100.0); q_out.append(q_cum); tp_out.append(t_cell)
                            if r_k < n_r:
                                t_elapsed += dt_r
                                if use_th:
                                    t_cell = _step_bernardi_thermal(t_cell, 0.0, "discharge", v_cur, soc, dt_r, th_cfg)
                        continue

                    target_soc = np.clip(target_raw / 100.0 if target_raw > 1.5 else target_raw, 0.0, 1.0)
                    for step_k in range(20000):
                        _, mod, i_eff, v_cur, p_eff, _ = _eval_step(val_cur, soc, t_cell)
                        i_sgn = float(_apply_sign_for_display(np.array([i_eff]), cur_dir, sign_convention)[0])
                        p_sgn = float(_apply_sign_for_display(np.array([p_eff]), cur_dir, sign_convention)[0])

                        t_out.append(t_elapsed); v_out.append(v_cur); i_out.append(i_sgn)
                        p_out.append(p_sgn); soc_out.append(soc * 100.0); q_out.append(q_cum); tp_out.append(t_cell)

                        if cur_dir == "charge" and (soc >= target_soc - 1e-5 or v_cur >= v_max_cut or soc >= soc_hi - 1e-6):
                            break
                        if cur_dir == "discharge" and (soc <= target_soc + 1e-5 or v_cur <= v_min or soc <= soc_lo + 1e-6):
                            break

                        dq_ah = i_eff * dt_step / 3600.0
                        if cur_dir == "charge":
                            soc = min(1.0, soc + dq_ah / q_max)
                        else:
                            soc = max(0.0, soc - dq_ah / q_max)
                        q_cum += dq_ah
                        t_elapsed += dt_step
                        if use_th:
                            t_cell = _step_bernardi_thermal(t_cell, i_eff, cur_dir, v_cur, soc, dt_step, th_cfg)

        t_arr = np.array(t_out, dtype=float)
        q_arr = np.array(q_out, dtype=float)
        s_arr = np.array(soc_out, dtype=float)
        v_arr = np.array(v_out, dtype=float)
        i_arr = np.array(i_out, dtype=float)
        p_arr = np.array(p_out, dtype=float)
        tp_arr = np.array(tp_out, dtype=float)
        mode_cn = {"rate": "倍率", "current": "电流", "power": "功率"}.get(mode, "功率")
        t_cn = "时间" if time_mode == "time" else "SOC"
        base_lbl = f"{t_cn}-{mode_cn}工况"
        if n_cyc > 1:
            base_lbl += f" ({n_cyc}Cyc)"
        curves_out.append({
            "label": f"{base_lbl} @ {t_lbl}" if len(temps_list) > 1 else base_lbl,
            "base_label": base_lbl, "temp_label": t_lbl, "sim_temp": float(sim_t),
            "time_s": t_arr, "cap_ah": q_arr, "soc_pct": s_arr,
            "volt_v": v_arr, "curr_a": i_arr, "crate": i_arr / max(q_max, 1e-6),
            "power_w": p_arr, "temp_c": tp_arr,
            "summary": _compute_curve_summary(t_arr, q_arr, s_arr, v_arr, i_arr, p_arr, tp_arr),
        })

    return {
        "mode": f"{mode}_profile",
        "q_max_sim": float(q_max),
        "thermal_enabled": use_th,
        "sim_temps": [f"{t:g}℃" for t in temps_list],
        "warnings": warnings_list,
        "curves": curves_out,
        "curve": curves_out[0],
    }


# ==============================================================================
# 4. Markdown 公式生成 & Excel / 公式报告导出
# ==============================================================================

def get_normmodel_markdown_formulas(dis_model=None, chg_model=None, thermal_cfg=None) -> str:
    lines = [
        "# NASA NDARC 归一化电池电压模型与 Bernardi 集总热模型公式汇总",
        "",
        "## 1. 归一化充/放电电压方程（AIAA 2024-3620 Eqs. 3–5）",
        "",
        "设相对参考温差 $\\Delta T = T_{\\mathrm{cell}} - T_{\\mathrm{ref}}$，有效电流幅值 $I_{\\mathrm{eff}} = |I|$：",
        "",
        "$$kd(Q, I, T_{\\mathrm{cell}}) = \\frac{Q}{Q_{\\max}}\\Bigl(1 + k_{dI}\\,I_{\\mathrm{eff}} - k_{dT}\\,\\Delta T\\Bigr)$$",
        "$$F_V(Q, I, T_{\\mathrm{cell}}, V) = \\frac{V \\pm I_{\\mathrm{eff}}\\,R - k_{VT}\\,(\\Delta T)^3}{V_{\\max}} \\quad (\\text{放电取 }+,\\;\\text{充电取 }-)$$",
        "$$V_{\\mathrm{sim}}(Q, I, T_{\\mathrm{cell}}) = V_{\\max}\\,F_V\\!\\Bigl(kd(Q, I, T_{\\mathrm{cell}})\\Bigr) + k_{VT}\\,(\\Delta T)^3 \\mp I_{\\mathrm{eff}}\\,R$$",
        "",
        "## 2. 集总温度模型（Bernardi 不可逆极化产热）",
        "",
        "$$m_{\\mathrm{cell}}\\,C_p\\,\\frac{\\mathrm{d}T_{\\mathrm{cell}}}{\\mathrm{d}t} = I\\,(V_{\\mathrm{sim}} - \\mathrm{OCV}) - h\\,A_s\\,(T_{\\mathrm{cell}} - T_{\\mathrm{amb}})$$",
        "",
        "## 3. 恒功率 / 时变功率工况电流反解（$P = V \\cdot I$）",
        "",
        "记 $V_{\\mathrm{oc,eff}} = V_{\\max}\\,F_V(kd) + k_{VT}(\\Delta T)^3$：",
        "$$I_{\\mathrm{dis}} = \\frac{V_{\\mathrm{oc,eff}} - \\sqrt{V_{\\mathrm{oc,eff}}^2 - 4 R_{\\mathrm{dis}} |P|}}{2 R_{\\mathrm{dis}}}, \\qquad "
        "I_{\\mathrm{chg}} = \\frac{-V_{\\mathrm{oc,eff}} + \\sqrt{V_{\\mathrm{oc,eff}}^2 + 4 R_{\\mathrm{chg}} |P|}}{2 R_{\\mathrm{chg}}}$$",
        "",
    ]

    for title, mod in (("放电支路", dis_model), ("充电支路", chg_model)):
        if mod is None:
            continue
        m_cn = "高斯核回归" if mod.get("master_method", "gaussian") == "gaussian" else "线性插值"
        lines.extend([
            f"## 辨识参数（{title} — {m_cn}）",
            "",
            f"- 规格：$Q_{{\\max}} = {mod['q_max']:.3f}\\ \\mathrm{{Ah}}$，$V_{{\\max}} = {mod['v_max']:.3f}\\ \\mathrm{{V}}$，$T_{{\\mathrm{{ref}}}} = {mod['temp_ref']:.1f}\\ ^\\circ\\mathrm{{C}}$",
            f"- 参数：$k_{{dI}} = {mod['k_di']:+.4e}\\ \\mathrm{{A}}^{{-1}}$，$k_{{dT}} = {mod['k_dt']:+.4e}\\ \\mathrm{{K}}^{{-1}}$，$R = {mod['r_cell']*1000:.2f}\\ \\mathrm{{m\\Omega}}$，$k_{{VT}} = {mod['k_vt']:+.4e}\\ \\mathrm{{V/K}}^3$",
            f"- 精度：$\\mathrm{{RMSE}} = {mod['mean_rmse_mv']:.2f}\\ \\mathrm{{mV}}$，$\\mathrm{{MAE}} = {mod['mean_mae_mv']:.2f}\\ \\mathrm{{mV}}$，$\\mathrm{{MPE}} = {mod['mean_mpe_pct']:.2f}\\%$，$R^2 = {mod['mean_r2']:.4f}$",
            "",
        ])

    if thermal_cfg and thermal_cfg.get("enabled", False):
        try:
            a_m2 = resolve_thermal_area_m2(thermal_cfg)
        except Exception:
            a_m2 = 0.0
        lines.extend([
            "## 集总热模型配置参数",
            "",
            f"- $m_{{\\mathrm{{cell}}}} = {float(thermal_cfg['mass_kg']):.4f}\\ \\mathrm{{kg}}$，$C_p = {float(thermal_cfg['cp']):.1f}\\ \\mathrm{{J/(kg\\cdot K)}}$，$h = {float(thermal_cfg['h_conv']):.2f}\\ \\mathrm{{W/(m^2\\cdot K)}}$，$A_s = {a_m2:.5f}\\ \\mathrm{{m^2}}$，$T_{{\\mathrm{{amb}}}} = {float(thermal_cfg['t_amb']):.1f}\\ ^\\circ\\mathrm{{C}}$，$T_0 = {float(thermal_cfg['t_init']):.1f}\\ ^\\circ\\mathrm{{C}}$",
            "",
        ])
    return "\n".join(lines)


def export_normmodel_results(excel_path: str, dis_model=None, chg_model=None,
                             sim_result=None, thermal_cfg=None):
    """导出多 Sheet Excel 报表及同目录 Markdown 公式报告 (.md)。"""
    md_text = get_normmodel_markdown_formulas(dis_model, chg_model, thermal_cfg)
    md_path = os.path.splitext(excel_path)[0] + "_Formulas.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_text)

    with pd.ExcelWriter(excel_path, engine="openpyxl", mode="w") as writer:
        p_rows = []
        for tag, mod in (("Discharge", dis_model), ("Charge", chg_model)):
            if mod is None:
                continue
            p_rows.append({
                "Branch": tag,
                "Master_Method": mod.get("master_method", "gaussian"),
                "Q_max_Ah": mod["q_max"], "V_max_V": mod["v_max"], "T_ref_degC": mod["temp_ref"],
                "k_dI_A_inv": mod["k_di"], "k_dT_K_inv": mod["k_dt"],
                "R_mOhm": mod["r_cell"] * 1000.0, "k_VT_V_K3": mod["k_vt"],
                "RMSE_mV": mod["mean_rmse_mv"], "MAE_mV": mod["mean_mae_mv"],
                "MPE_pct": mod["mean_mpe_pct"], "R2": mod["mean_r2"],
            })
        if p_rows:
            pd.DataFrame(p_rows).to_excel(writer, sheet_name="Parameters_Summary", index=False)

        for tag, mod in (("Discharge", dis_model), ("Charge", chg_model)):
            if mod is None:
                continue
            pd.DataFrame({"kd": mod["grid_kd"], "F_V": mod["grid_fv"]}).to_excel(
                writer, sheet_name=f"Master_FV_{tag}", index=False
            )
            fit_rows = [{
                "Temp": cr["temp_label"], "Rate": cr["rate_label"],
                "RMSE_mV": cr["rmse_mv"], "MAE_mV": cr["mae_mv"],
                "MPE_pct": cr["mpe_pct"], "R2": cr["r2"],
            } for cr in mod.get("curve_results", [])]
            if fit_rows:
                pd.DataFrame(fit_rows).to_excel(writer, sheet_name=f"Fit_Metrics_{tag}", index=False)

        if sim_result is not None and sim_result.get("curves"):
            blocks = []
            for c in sim_result["curves"]:
                pfx = re.sub(r"[^0-9A-Za-z._-]+", "_", c["label"]).strip("_")
                blocks.append(pd.DataFrame({
                    f"{pfx}_Time/s": c["time_s"],
                    f"{pfx}_Cap/Ah": c["cap_ah"],
                    f"{pfx}_SOC/%": c["soc_pct"],
                    f"{pfx}_Volt/V": c["volt_v"],
                    f"{pfx}_Curr/A": c["curr_a"],
                    f"{pfx}_Power/W": c["power_w"],
                    f"{pfx}_Temp/℃": c["temp_c"],
                }))
            pd.concat(blocks, axis=1).to_excel(writer, sheet_name="Sim_Output", index=False)

        pd.DataFrame([{"Markdown_Formula_Report": ln} for ln in md_text.splitlines()]).to_excel(
            writer, sheet_name="Formulas_Markdown", index=False
        )

    return excel_path, md_path
