# -*- coding: utf-8 -*-
"""
DataPlot_peukert_engine.py
Pure-NumPy Improved Generalized Peukert & Arrhenius Cross-Temperature
Parameter Identification Engine (zero SciPy dependency).

Implements:
  - Eq. (1)  Classical Peukert Equation: C(i) = A / i^n
  - Eq. (3)  Generalized Peukert Equation: C(i) = C_m / (1 + (i / i0)^n)
  - Eq. (6)  Liebenow Equation: C(i) = C_m / (1 + D * i)
  - Eq. (7)  Generalized Shepherd Discharge Voltage Equation (for optional u_r fit)
  - Eq. (8)  Improved Generalized Peukert Equation (with ohmic cutoff i1)
  - Eq. (9)  Asymptotic terminal slope at i -> i1^-
  - Eq. (11) Temperature dependence of maximum released capacity C(T)
  - Eq. (13) Equivalent ohmic internal resistance inversion R = (E - u_k - u_r) / i1
  - Arrhenius-Coupled Eq. (8) + Leave-One-Temperature-Out (LOTO) Cross-Validation
  - Full Excel report export, Plot-Data + Model-Params Excel export, and Template generator
"""

import re
import math
import numpy as np
import pandas as pd

R_GAS = 8.314462618  # Universal gas constant [J/(mol*K)]

# Chemistry presets for critical zero-capacity freezing temperature T_L [K] and default voltages [V]
CHEMISTRY_PRESETS = {
    "磷酸铁锂 (LFP)": {"T_L_K": 235.5, "E_ocv_V": 3.40, "u_k_V": 2.00, "u_r_V": 0.22},
    "三元材料 (NCM/NCA)": {"T_L_K": 225.0, "E_ocv_V": 4.18, "u_k_V": 2.50, "u_r_V": 0.10},
    "钴酸锂 (LCO)": {"T_L_K": 230.0, "E_ocv_V": 4.17, "u_k_V": 3.00, "u_r_V": 0.10},
    "自定义": {"T_L_K": 235.5, "E_ocv_V": 3.40, "u_k_V": 2.00, "u_r_V": 0.22},
}

# Built-in realistic LFP multi-temperature multi-rate example dataset (~2.5 Ah cell)
DEFAULT_LFP_EXAMPLE_ROWS = [
    # T_degC, C_rate, I_A, Cap_Ah, E_ocv_V, u_k_V, u_r_V
    (5.0,  0.05,  0.125, 2.385, 3.368, 2.000, 0.215),
    (5.0,  1.0,   2.500, 2.322, 3.368, 2.000, 0.215),
    (5.0,  2.0,   5.000, 2.275, 3.368, 2.000, 0.215),
    (5.0,  3.0,   7.500, 2.225, 3.368, 2.000, 0.215),
    (5.0,  5.0,  12.500, 2.120, 3.368, 2.000, 0.215),
    (5.0, 10.0,  25.000, 1.760, 3.368, 2.000, 0.215),
    (5.0, 15.0,  37.500, 1.080, 3.368, 2.000, 0.215),
    (5.0, 20.0,  50.000, 0.165, 3.368, 2.000, 0.215),

    (25.0, 0.05,  0.125, 2.540, 3.382, 2.000, 0.205),
    (25.0, 1.0,   2.500, 2.518, 3.382, 2.000, 0.205),
    (25.0, 2.0,   5.000, 2.502, 3.382, 2.000, 0.205),
    (25.0, 3.0,   7.500, 2.485, 3.382, 2.000, 0.205),
    (25.0, 5.0,  12.500, 2.452, 3.382, 2.000, 0.205),
    (25.0, 10.0, 25.000, 2.345, 3.382, 2.000, 0.205),
    (25.0, 15.0, 37.500, 2.155, 3.382, 2.000, 0.205),
    (25.0, 20.0, 50.000, 1.840, 3.382, 2.000, 0.205),

    (35.0, 0.05,  0.125, 2.585, 3.388, 2.000, 0.198),
    (35.0, 1.0,   2.500, 2.572, 3.388, 2.000, 0.198),
    (35.0, 2.0,   5.000, 2.562, 3.388, 2.000, 0.198),
    (35.0, 3.0,   7.500, 2.550, 3.388, 2.000, 0.198),
    (35.0, 5.0,  12.500, 2.525, 3.388, 2.000, 0.198),
    (35.0, 10.0, 25.000, 2.455, 3.388, 2.000, 0.198),
    (35.0, 15.0, 37.500, 2.340, 3.388, 2.000, 0.198),
    (35.0, 20.0, 50.000, 2.160, 3.388, 2.000, 0.198),
]


# ==============================================================================
# 1. Pure-NumPy Bounded Levenberg-Marquardt Nonlinear Least Squares Solver
# ==============================================================================

def _numerical_jacobian(res_fn, u, r0, eps=1e-6):
    """Boundary-aware finite-difference Jacobian in normalized [0, 1] space."""
    p = len(u)
    m = len(r0)
    J = np.zeros((m, p), dtype=float)
    for j in range(p):
        h = eps
        if u[j] + h <= 1.0 and u[j] - h >= 0.0:
            u_p = u.copy()
            u_m = u.copy()
            u_p[j] += h
            u_m[j] -= h
            J[:, j] = (res_fn(u_p) - res_fn(u_m)) / (2.0 * h)
        elif u[j] + h <= 1.0:
            u_p = u.copy()
            u_p[j] += h
            J[:, j] = (res_fn(u_p) - r0) / h
        else:
            u_m = u.copy()
            u_m[j] -= h
            J[:, j] = (r0 - res_fn(u_m)) / h
    return J


def numpy_bounded_lm(res_func, p0, lb, ub, max_iter=400, tol_cost=1e-13, tol_step=1e-10):
    """
    Pure-NumPy box-constrained damped Levenberg-Marquardt solver.

    Operates in normalized [0, 1]^p coordinates to guarantee scale invariance
    across parameters spanning several orders of magnitude.

    Parameters
    ----------
    res_func : callable
        Residual vector function r(x) -> 1D numpy array.
    p0 : array-like
        Initial guess vector in physical coordinates.
    lb, ub : array-like
        Lower and upper bounds in physical coordinates.

    Returns
    -------
    popt : np.ndarray
        Optimal parameters in physical coordinates.
    perr : np.ndarray
        Estimated 1-sigma standard errors from Jacobian covariance approximation.
    sse : float
        Sum of squared residuals at popt.
    """
    lb_arr = np.asarray(lb, dtype=float)
    ub_arr = np.asarray(ub, dtype=float)
    span = np.maximum(ub_arr - lb_arr, 1e-12)
    x0 = np.clip(np.asarray(p0, dtype=float), lb_arr, ub_arr)
    u = np.clip((x0 - lb_arr) / span, 0.0, 1.0)
    p = len(u)

    def r_u(u_vec):
        x_vec = lb_arr + np.clip(u_vec, 0.0, 1.0) * span
        val = np.asarray(res_func(x_vec), dtype=float)
        if not np.all(np.isfinite(val)):
            return np.full_like(val, 1e12, dtype=float)
        return val

    r = r_u(u)
    cost = 0.5 * float(np.dot(r, r))
    lam = 1e-3

    for _ in range(max_iter):
        J = _numerical_jacobian(r_u, u, r)
        JTJ = J.T @ J
        g = J.T @ r

        # Active-set mask: lock variables at bounds whose negative gradient points outward
        free_mask = ~(((u <= 1e-12) & (g > 0.0)) | ((u >= 1.0 - 1e-12) & (g < 0.0)))
        if not np.any(free_mask):
            break

        free_idx = np.where(free_mask)[0]
        JTJ_f = JTJ[np.ix_(free_idx, free_idx)]
        g_f = g[free_idx]
        diag_scale = np.maximum(np.diag(JTJ_f), 1e-8)

        accepted = False
        converged = False
        for _inner in range(18):
            A = JTJ_f + lam * np.diag(diag_scale)
            try:
                du_f = np.linalg.solve(A, -g_f)
            except np.linalg.LinAlgError:
                du_f = np.linalg.lstsq(A, -g_f, rcond=None)[0]

            du = np.zeros(p, dtype=float)
            du[free_idx] = du_f
            u_try = np.clip(u + du, 0.0, 1.0)
            actual_du = u_try - u
            if float(np.max(np.abs(actual_du))) < tol_step:
                converged = True
                break

            r_try = r_u(u_try)
            cost_try = 0.5 * float(np.dot(r_try, r_try))
            if cost_try < cost:
                rel_improv = (cost - cost_try) / (cost + 1e-15)
                u = u_try
                r = r_try
                cost = cost_try
                lam = max(lam / 3.0, 1e-12)
                accepted = True
                if rel_improv < tol_cost:
                    converged = True
                break
            else:
                lam = min(lam * 5.0, 1e12)
                if lam >= 1e12:
                    break

        if converged or not accepted:
            break

    popt = lb_arr + u * span
    sse = float(np.dot(r, r))

    # Estimate 1-sigma parameter standard errors in physical coordinates
    try:
        J_u = _numerical_jacobian(r_u, u, r)
        J_x = J_u / span[None, :]
        dof = max(1, len(r) - p)
        s2 = sse / dof
        cov = np.linalg.pinv(J_x.T @ J_x) * s2
        perr = np.sqrt(np.maximum(0.0, np.diag(cov)))
    except Exception:
        perr = np.zeros(p, dtype=float)

    return popt, perr, sse


def numpy_multistart_lm(res_func, starts, lb, ub, max_iter=400):
    """Run multi-start pure-NumPy bounded LM and return the global best fit."""
    best_popt = None
    best_perr = None
    best_sse = np.inf
    for p0 in starts:
        try:
            popt, perr, sse = numpy_bounded_lm(res_func, p0, lb, ub, max_iter=max_iter)
            if np.all(np.isfinite(popt)) and sse < best_sse:
                best_popt, best_perr, best_sse = popt, perr, sse
        except Exception:
            continue
    if best_popt is None:
        raise RuntimeError("纯 NumPy 非线性最小二乘求解未收敛，请检查输入数据或边界设置。")
    return best_popt, best_perr, best_sse


# ==============================================================================
# 2. Core Peukert & Shepherd Equations (Vectorized NumPy)
# ==============================================================================

def peukert_eq1(i, A, n):
    """Eq. (1): Classical Peukert equation C(i) = A / i^n."""
    i_arr = np.asarray(i, dtype=float)
    return A / np.power(np.maximum(i_arr, 1e-12), n)


def peukert_eq3(i, C_m, i0, n):
    """Eq. (3): Generalized Peukert equation C(i) = C_m / (1 + (i / i0)^n)."""
    i_arr = np.asarray(i, dtype=float)
    return C_m / (1.0 + np.power(np.maximum(i_arr, 0.0) / max(i0, 1e-12), n))


def liebenow_eq6(i, C_m, D):
    """Eq. (6): Liebenow equation C(i) = C_m / (1 + D * i)."""
    i_arr = np.asarray(i, dtype=float)
    return C_m / (1.0 + D * np.maximum(i_arr, 0.0))


def peukert_eq8(i, C_m, i0, i1, n):
    """Eq. (8): Improved Generalized Peukert equation with ohmic cutoff i1."""
    i_arr = np.asarray(i, dtype=float)
    i_pos = np.maximum(i_arr, 0.0)
    i0_safe = max(float(i0), 1e-12)
    i1_safe = max(float(i1), 1e-12)
    one_minus = np.maximum(0.0, 1.0 - i_pos / i1_safe)
    term_n = np.power(i_pos / i0_safe, n)
    denom = one_minus + term_n
    res = np.where(i_pos >= i1_safe, 0.0, np.where(denom > 0.0, C_m * one_minus / denom, 0.0))
    return float(res) if np.ndim(i) == 0 else res


def peukert_eq9_terminal_slope(C_m, i0, i1, n):
    """Eq. (9): Asymptotic terminal slope dC/di as i -> i1^- [Ah/A]."""
    return -float(C_m) * ((float(i0) / max(float(i1), 1e-12)) ** float(n)) / max(float(i1), 1e-12)


def peukert_eq11_temp(T_K, C_mref, K_T, beta, T_L, T_ref_K=298.15):
    """Eq. (11): Temperature dependence of maximum released capacity (T in K)."""
    T_arr = np.asarray(T_K, dtype=float)
    theta = np.maximum(0.0, (T_arr - T_L) / max(1e-9, T_ref_K - T_L))
    tb = np.power(theta, beta)
    res = np.where(T_arr <= T_L, 0.0, C_mref * K_T * tb / np.maximum(1e-12, (K_T - 1.0) + tb))
    return float(res) if np.ndim(T_K) == 0 else res


def peukert_eq13_internal_resistance(i1, E, u_k, u_r):
    """Eq. (13): Equivalent ohmic internal resistance inversion R = (E - u_k - u_r) / i1 [Ohm]."""
    return (float(E) - float(u_k) - float(u_r)) / max(float(i1), 1e-12)


def peukert_polarization_constant_K(i0, n, E, u_k, u_r):
    """Polarization resistance constant inversion K = (E - u_k - u_r) / i0^n."""
    return (float(E) - float(u_k) - float(u_r)) / max(float(i0) ** float(n), 1e-30)


def fit_shepherd_ur_from_curve(cap_dis_ah, volt_v, E_meas, C_m_est=None, max_points=5000):
    """
    Optional Level-2 helper: fit Eq. (7) low-rate discharge curve U(C) to extract u_r [V] and B [-].
        U(C) = E_meas - K_eff * (C / (C_m - C)) + u_r * (exp(-B * C / C_m) - 1)
    """
    c_arr = np.asarray(cap_dis_ah, dtype=float)
    v_arr = np.asarray(volt_v, dtype=float)
    valid = np.isfinite(c_arr) & np.isfinite(v_arr)
    c_arr = c_arr[valid]
    v_arr = v_arr[valid]
    if len(c_arr) < 10:
        raise ValueError("低倍率放电曲线有效数据点少于 10 个，无法拟合 u_r。")

    order = np.argsort(c_arr)
    c_arr = c_arr[order]
    v_arr = v_arr[order]
    c_cap = float(c_arr[-1])
    if c_cap <= 0:
        raise ValueError("容量列最大值必须大于 0。")

    c_m_use = max(float(C_m_est) if C_m_est is not None else c_cap * 1.01, c_cap * 1.005)
    mask = c_arr <= 0.96 * c_cap
    c_fit = c_arr[mask]
    v_fit = v_arr[mask]
    if len(c_fit) < 5:
        c_fit, v_fit = c_arr, v_arr
    if len(c_fit) > max_points:
        idx = np.linspace(0, len(c_fit) - 1, max_points, dtype=int)
        c_fit, v_fit = c_fit[idx], v_fit[idx]

    def res_fn(x):
        u_r, B, K_eff = x
        rem = np.maximum(1e-6, c_m_use - c_fit)
        pred = E_meas - K_eff * (c_fit / rem) + u_r * (np.exp(-B * c_fit / c_m_use) - 1.0)
        return pred - v_fit

    starts = [
        [0.20, 50.0, 0.015],
        [0.10, 20.0, 0.030],
        [0.35, 120.0, 0.010],
    ]
    lb = [0.005, 1.0, 1e-5]
    ub = [1.00, 1000.0, 2.0]
    popt, _, sse = numpy_multistart_lm(res_fn, starts, lb, ub, max_iter=300)
    v_rmse = float(np.sqrt(sse / max(1, len(c_fit))))
    return {
        "u_r_V": float(popt[0]),
        "B_relax": float(popt[1]),
        "K_eff_V": float(popt[2]),
        "V_RMSE_mV": v_rmse * 1000.0,
    }


# ==============================================================================
# 3. Single-Temperature & Arrhenius-Coupled Model Classes (Pure NumPy)
# ==============================================================================

def eval_metrics(C_exp, C_pred):
    """Compute comprehensive accuracy metrics for a (C_exp, C_pred) pair."""
    c_e = np.asarray(C_exp, dtype=float)
    c_p = np.asarray(C_pred, dtype=float)
    err = c_p - c_e
    abs_err = np.abs(err)
    c_max = float(np.max(c_e)) if len(c_e) else 1.0
    rmse = float(np.sqrt(np.mean(err ** 2)))
    mae = float(np.mean(abs_err))
    max_abs = float(np.max(abs_err))
    mean_err_cmax = float(np.mean(abs_err) / max(1e-9, c_max) * 100.0)
    ss_res = float(np.sum(err ** 2))
    ss_tot = float(np.sum((c_e - np.mean(c_e)) ** 2))
    r2 = 1.0 - ss_res / max(1e-12, ss_tot) if ss_tot > 1e-12 else 1.0
    return {
        "RMSE_Ah": rmse,
        "MAE_Ah": mae,
        "MaxAbsErr_Ah": max_abs,
        "MeanErr_pct_Cmax": mean_err_cmax,
        "R2": r2,
    }


class ImprovedPeukertModel:
    """Standalone Improved Generalized Peukert Model (Eq. 8 + Eq. 11)."""

    def __init__(self, C_m, i0, i1, n, T_ref_K=298.15, T_L_K=235.5, K_T=1.10, beta_T=1.0):
        self.C_m = float(C_m)
        self.i0 = float(i0)
        self.i1 = float(i1)
        self.n = float(n)
        self.T_ref_K = float(T_ref_K)
        self.T_L_K = float(T_L_K)
        self.K_T = float(K_T)
        self.beta_T = float(beta_T)

    @classmethod
    def fit_eq8(cls, currents, capacities, i0_crate_lower=0.05,
                i0_crate_upper=100.0, i1_crate_upper=200.0, n_min=0.2, n_max=20.0):
        I_arr = np.asarray(currents, dtype=float)
        C_arr = np.asarray(capacities, dtype=float)
        i_max = float(np.max(I_arr))
        c_max = float(np.max(C_arr))

        i0_lo = max(c_max * float(i0_crate_lower), 1e-3)
        i0_hi = max(c_max * float(i0_crate_upper), i_max * 10.0)
        i1_lo = max(i_max * 1.005, 1e-3)
        i1_hi = max(c_max * float(i1_crate_upper), i_max * 20.0)

        lb = [c_max * 0.85, i0_lo, i1_lo, float(n_min)]
        ub = [c_max * 1.30, i0_hi, i1_hi, float(n_max)]

        starts = [
            [c_max * 1.005, i_max * 0.7, i_max * 1.05, 4.0],
            [c_max * 1.005, i_max * 1.2, i_max * 1.5,  3.0],
            [c_max * 1.005, i_max * 1.8, i_max * 3.0,  2.5],
            [c_max * 1.005, i_max * 3.0, i_max * 8.0,  1.5],
            [c_max * 1.005, i_max * 0.9, i_max * 1.2,  7.0],
        ]

        def res_fn(x):
            return peukert_eq8(I_arr, x[0], x[1], x[2], x[3]) - C_arr

        popt, perr, _ = numpy_multistart_lm(res_fn, starts, lb, ub, max_iter=500)
        C_pred = peukert_eq8(I_arr, *popt)
        met = eval_metrics(C_arr, C_pred)
        model = cls(C_m=popt[0], i0=popt[1], i1=popt[2], n=popt[3])
        stats = {
            "C_m": float(popt[0]), "C_m_err": float(perr[0]),
            "i0": float(popt[1]), "i0_err": float(perr[1]),
            "i1": float(popt[2]), "i1_err": float(perr[2]),
            "n": float(popt[3]), "n_err": float(perr[3]),
            "RMSE_Ah": met["RMSE_Ah"],
            "MAE_Ah": met["MAE_Ah"],
            "MaxAbsErr_Ah": met["MaxAbsErr_Ah"],
            "RelErr_pct": met["MeanErr_pct_Cmax"],
            "R2": met["R2"],
            "Optimizer": "NumPy-LM",
        }
        return model, stats

    def capacity_current(self, i):
        return peukert_eq8(i, self.C_m, self.i0, self.i1, self.n)

    def terminal_slope_eq9(self):
        return peukert_eq9_terminal_slope(self.C_m, self.i0, self.i1, self.n)

    def invert_resistance_eq13(self, E, u_k, u_r):
        return peukert_eq13_internal_resistance(self.i1, E=E, u_k=u_k, u_r=u_r)

    def invert_polarization_K(self, E, u_k, u_r):
        return peukert_polarization_constant_K(self.i0, self.n, E=E, u_k=u_k, u_r=u_r)


def fit_eq1_pure_numpy(currents, capacities):
    I_arr = np.asarray(currents, dtype=float)
    C_arr = np.asarray(capacities, dtype=float)
    c_max = float(np.max(C_arr))
    lb = [max(c_max * 0.05, 1e-3), 0.0]
    ub = [c_max * 20.0, 5.0]
    starts = [[c_max, 0.05], [c_max * 1.1, 0.15], [c_max * 0.9, 0.01]]
    popt, perr, _ = numpy_multistart_lm(lambda x: peukert_eq1(I_arr, x[0], x[1]) - C_arr, starts, lb, ub)
    return popt, perr


def fit_eq3_pure_numpy(currents, capacities, i0_crate_lower=0.05, i0_crate_upper=100.0, n_min=0.2, n_max=20.0):
    I_arr = np.asarray(currents, dtype=float)
    C_arr = np.asarray(capacities, dtype=float)
    c_max = float(np.max(C_arr))
    i_max = float(np.max(I_arr))
    i0_lo = max(c_max * float(i0_crate_lower), 1e-3)
    i0_hi = max(c_max * float(i0_crate_upper), i_max * 10.0)
    lb = [c_max * 0.85, i0_lo, float(n_min)]
    ub = [c_max * 1.50, i0_hi, float(n_max)]
    starts = [
        [c_max * 1.01, i_max * 0.8, 3.0],
        [c_max * 1.01, i_max * 1.5, 2.0],
        [c_max * 1.01, i_max * 3.0, 1.2],
    ]
    popt, perr, _ = numpy_multistart_lm(lambda x: peukert_eq3(I_arr, x[0], x[1], x[2]) - C_arr, starts, lb, ub)
    return popt, perr


def fit_eq11_pure_numpy(T_K_exp, C_T_exp, T_L_K=235.5, T_ref_K=298.15):
    T_arr = np.asarray(T_K_exp, dtype=float)
    C_arr = np.asarray(C_T_exp, dtype=float)
    t_l_eff = float(T_L_K)
    t_l_adjusted = False
    if float(np.min(T_arr)) <= t_l_eff:
        t_l_eff = float(np.min(T_arr)) - 5.0
        t_l_adjusted = True
    if T_ref_K <= t_l_eff:
        t_l_eff = min(t_l_eff, float(T_ref_K) - 5.0)
        t_l_adjusted = True

    idx_ref = int(np.argmin(np.abs(T_arr - T_ref_K)))
    c_t_ref = float(C_arr[idx_ref])
    lb = [c_t_ref * 0.70, 1.001, 0.15]
    ub = [c_t_ref * 1.30, 2.50, 10.0]
    starts = [
        [c_t_ref, 1.05, 1.5],
        [c_t_ref, 1.15, 0.8],
        [c_t_ref, 1.30, 2.5],
    ]
    popt, perr, _ = numpy_multistart_lm(
        lambda x: peukert_eq11_temp(T_arr, x[0], x[1], x[2], t_l_eff, T_ref_K) - C_arr,
        starts, lb, ub, max_iter=400
    )
    C_pred = peukert_eq11_temp(T_arr, popt[0], popt[1], popt[2], t_l_eff, T_ref_K)
    mpe = float(np.mean(np.abs(C_pred - C_arr) / np.maximum(C_arr, 1e-9)) * 100.0)
    return {
        "C_mref_Ah": float(popt[0]),
        "K_T": float(popt[1]),
        "beta": float(popt[2]),
        "T_L_K": float(t_l_eff),
        "T_L_adjusted": t_l_adjusted,
        "T_ref_K": float(T_ref_K),
        "MPE_pct": mpe,
        "T_K_exp": T_arr,
        "C_T_exp": C_arr,
        "C_T_pred": C_pred,
    }


class ArrheniusPeukertModel:
    """
    Arrhenius-Coupled Improved Generalized Peukert Model (Pure NumPy):
        C_m(T) = C_mref * f_T(T)
        i0(T)  = i0_ref * exp[-(Ea0 / R_g) * (1/T - 1/T_ref)]
        i1(T)  = i1_ref * exp[-(Ea1 / R_g) * (1/T - 1/T_ref)]
        C(i,T) = peukert_eq8(i, C_m(T), i0(T), i1(T), n)
    """

    def __init__(self, C_mref, i0_ref, i1_ref, n, Ea0_kJ, Ea1_kJ,
                 K_T, beta_T, T_L_K=235.5, T_ref_K=298.15):
        self.C_mref = float(C_mref)
        self.i0_ref = float(i0_ref)
        self.i1_ref = float(i1_ref)
        self.n = float(n)
        self.Ea0_kJ = float(Ea0_kJ)
        self.Ea1_kJ = float(Ea1_kJ)
        self.K_T = float(K_T)
        self.beta_T = float(beta_T)
        self.T_L_K = float(T_L_K)
        self.T_ref_K = float(T_ref_K)

    def f_T(self, T_K):
        return peukert_eq11_temp(T_K, 1.0, self.K_T, self.beta_T, self.T_L_K, self.T_ref_K)

    def i0_at(self, T_K):
        T_arr = np.asarray(T_K, dtype=float)
        expo = np.clip(-(self.Ea0_kJ * 1000.0 / R_GAS) * (1.0 / T_arr - 1.0 / self.T_ref_K), -50.0, 50.0)
        res = self.i0_ref * np.exp(expo)
        return float(res) if np.ndim(T_K) == 0 else res

    def i1_at(self, T_K):
        T_arr = np.asarray(T_K, dtype=float)
        expo = np.clip(-(self.Ea1_kJ * 1000.0 / R_GAS) * (1.0 / T_arr - 1.0 / self.T_ref_K), -50.0, 50.0)
        res = self.i1_ref * np.exp(expo)
        return float(res) if np.ndim(T_K) == 0 else res

    def predict(self, i, T_K):
        i_arr = np.asarray(i, dtype=float)
        T_arr = np.asarray(T_K, dtype=float)
        c_m_T = self.C_mref * self.f_T(T_arr)
        i0_T = self.i0_at(T_arr)
        i1_T = self.i1_at(T_arr)
        i_pos = np.maximum(i_arr, 0.0)
        one_minus = np.maximum(0.0, 1.0 - i_pos / np.maximum(i1_T, 1e-12))
        term_n = np.power(i_pos / np.maximum(i0_T, 1e-12), self.n)
        denom = one_minus + term_n
        res = np.where(i_pos >= i1_T, 0.0, np.where(denom > 0.0, c_m_T * one_minus / denom, 0.0))
        return float(res) if (np.ndim(i) == 0 and np.ndim(T_K) == 0) else res

    @classmethod
    def fit(cls, currents, temps_K, capacities, eq11_params,
            i0_crate_lower=0.05, i0_crate_upper=100.0, i1_crate_upper=200.0,
            n_min=0.5, n_max=15.0, ea_min=0.0, ea_max=150.0):
        """
        Scale-invariant multi-start Pure-NumPy LM fit for:
            [C_mref, log10(i0_ref), log10(i1_ref), n, Ea0_kJ, Ea1_kJ]
        """
        I_arr = np.asarray(currents, dtype=float)
        T_arr = np.asarray(temps_K, dtype=float)
        C_arr = np.asarray(capacities, dtype=float)
        c_max = float(np.max(C_arr))
        i_max = float(np.max(I_arr))

        K_T = float(eq11_params["K_T"])
        beta_T = float(eq11_params["beta"])
        T_L_K = float(eq11_params["T_L_K"])
        T_ref_K = float(eq11_params["T_ref_K"])
        f_T_vec = peukert_eq11_temp(T_arr, 1.0, K_T, beta_T, T_L_K, T_ref_K)
        inv_dT = (1.0 / T_arr - 1.0 / T_ref_K)

        # Scale-invariant log10 bounds for i0_ref and i1_ref
        log_i0_lo = math.log10(max(c_max * float(i0_crate_lower), 1e-3))
        log_i0_hi = math.log10(max(c_max * float(i0_crate_upper), i_max * 10.0))
        log_i1_lo = math.log10(max(c_max * 0.2, 1e-3))
        log_i1_hi = math.log10(max(c_max * float(i1_crate_upper), i_max * 25.0))

        lb = [c_max * 0.85, log_i0_lo, log_i1_lo, float(n_min), float(ea_min), float(ea_min)]
        ub = [c_max * 1.15, log_i0_hi, log_i1_hi, float(n_max), float(ea_max), float(ea_max)]

        base_log_i = math.log10(max(i_max, c_max * 5.0, 1e-2))
        starts = [
            [c_max, base_log_i + 0.1, base_log_i + 0.3, 5.0, 40.0, 40.0],
            [c_max, base_log_i + 0.3, base_log_i + 0.6, 8.0, 55.0, 35.0],
            [c_max, base_log_i + 0.0, base_log_i + 0.8, 3.0, 30.0, 20.0],
            [c_max, base_log_i + 0.5, base_log_i + 0.2, 4.0, 25.0, 50.0],
            [c_max, base_log_i + 0.2, base_log_i + 1.0, 9.0, 60.0, 15.0],
            [c_max, base_log_i + 0.4, base_log_i + 0.5, 2.0, 20.0, 60.0],
            [c_max, base_log_i + 0.6, base_log_i + 1.2, 1.5, 25.0, 25.0],
        ]

        def residuals(x):
            C_mref, log_i0, log_i1, n, Ea0_kJ, Ea1_kJ = x
            i0_ref = 10.0 ** log_i0
            i1_ref = 10.0 ** log_i1
            i0_T = i0_ref * np.exp(np.clip(-(Ea0_kJ * 1000.0 / R_GAS) * inv_dT, -50.0, 50.0))
            i1_T = i1_ref * np.exp(np.clip(-(Ea1_kJ * 1000.0 / R_GAS) * inv_dT, -50.0, 50.0))
            c_m_T = C_mref * f_T_vec
            i_pos = np.maximum(I_arr, 0.0)
            one_minus = np.maximum(0.0, 1.0 - i_pos / np.maximum(i1_T, 1e-12))
            term_n = np.power(i_pos / np.maximum(i0_T, 1e-12), n)
            denom = one_minus + term_n
            pred = np.where(i_pos >= i1_T, 0.0, np.where(denom > 0.0, c_m_T * one_minus / denom, 0.0))
            return pred - C_arr

        popt, _, _ = numpy_multistart_lm(residuals, starts, lb, ub, max_iter=500)
        C_mref, log_i0, log_i1, n, Ea0_kJ, Ea1_kJ = popt
        return cls(
            C_mref=C_mref, i0_ref=10.0 ** log_i0, i1_ref=10.0 ** log_i1,
            n=n, Ea0_kJ=Ea0_kJ, Ea1_kJ=Ea1_kJ,
            K_T=K_T, beta_T=beta_T, T_L_K=T_L_K, T_ref_K=T_ref_K,
        )


# ==============================================================================
# 4. Input Normalization & Full Pipeline Orchestration
# ==============================================================================

COLUMN_ALIASES = {
    "T_degC": ["t/℃", "t/°c", "t_degc", "temp", "t", "t_amb_degc", "temperature", "温度", "温度(°c)", "温度(℃)", "t(°c)", "t(℃)"],
    "C_rate": ["c_rate", "crate", "rate", "倍率", "放电倍率", "c-rate", "c_rate(c)"],
    "I_A": ["i/a", "i_a", "i_mean_a", "current", "current_a", "i", "电流", "电流(a)", "放电电流", "i(a)"],
    "Cap_Ah": ["cap/ah", "cap_ah", "capacity", "cap", "c_ah", "容量", "放电容量", "容量(ah)", "cap(ah)"],
    "E_ocv_V": ["e_ocv/v", "e_ocv_v", "e_ocv", "ocv", "e_v", "emf", "开路电压", "e_ocv(v)"],
    "u_k_V": ["u_k/v", "u_k_v", "u_k", "v_end_v", "v_cutoff", "截止电压", "u_k(v)"],
    "u_r_V": ["u_r/v", "u_r_v", "u_r", "ur", "弛豫压降", "弛豫电压", "u_r(v)"],
}


def normalize_input_dataframe(df_raw, c_nom_override=None):
    """
    Standardize user-imported DataFrame into canonical columns:
        T_degC, T_K, Temp_Label, C_rate, I_A, Cap_Ah, E_ocv_V, u_k_V, u_r_V
    Supports flexible column names and auto-calculates I_A <-> C_rate.
    """
    if df_raw is None or df_raw.empty:
        raise ValueError("输入数据表为空，请先导入数据或加载示例。")

    col_map = {}
    lower_cols = {str(c).strip().lower(): c for c in df_raw.columns}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in lower_cols:
                col_map[canonical] = lower_cols[alias]
                break

    if "T_degC" not in col_map or "Cap_Ah" not in col_map:
        raise ValueError("输入数据必须包含温度列 (T_degC) 与容量列 (Cap_Ah)。")
    if "I_A" not in col_map and "C_rate" not in col_map:
        raise ValueError("输入数据必须至少包含电流列 (I_A) 或倍率列 (C_rate) 之一。")

    out = pd.DataFrame()
    out["T_degC"] = pd.to_numeric(df_raw[col_map["T_degC"]], errors="coerce")
    out["Cap_Ah"] = pd.to_numeric(df_raw[col_map["Cap_Ah"]], errors="coerce")
    out["I_A"] = pd.to_numeric(df_raw[col_map["I_A"]], errors="coerce") if "I_A" in col_map else np.nan
    out["C_rate"] = pd.to_numeric(df_raw[col_map["C_rate"]], errors="coerce") if "C_rate" in col_map else np.nan
    for opt_col in ("E_ocv_V", "u_k_V", "u_r_V"):
        out[opt_col] = pd.to_numeric(df_raw[col_map[opt_col]], errors="coerce") if opt_col in col_map else np.nan

    out = out.dropna(subset=["T_degC", "Cap_Ah"]).copy()
    out["I_A"] = out["I_A"].abs()
    out["C_rate"] = out["C_rate"].abs()

    # Determine nominal capacity C_nom [Ah]
    both_valid = out["I_A"].notna() & out["C_rate"].notna() & (out["C_rate"] > 1e-9)
    if c_nom_override is not None and float(c_nom_override) > 0:
        c_nom = float(c_nom_override)
    elif both_valid.any():
        c_nom = float(np.median(out.loc[both_valid, "I_A"].values / out.loc[both_valid, "C_rate"].values))
    else:
        c_nom = float(out["Cap_Ah"].max())

    # Fill missing I_A or C_rate
    miss_i = out["I_A"].isna() & out["C_rate"].notna()
    out.loc[miss_i, "I_A"] = out.loc[miss_i, "C_rate"] * c_nom
    miss_c = out["C_rate"].isna() & out["I_A"].notna()
    out.loc[miss_c, "C_rate"] = out.loc[miss_c, "I_A"] / max(c_nom, 1e-9)

    out = out.dropna(subset=["I_A", "C_rate"]).copy()
    out = out[(out["I_A"] > 0) & (out["Cap_Ah"] >= 0)].copy()
    if len(out) < 3:
        raise ValueError("有效数据行数少于 3 行，无法执行参数辨识。")

    out["T_K"] = out["T_degC"] + 273.15
    out["Temp_Label"] = out["T_degC"].apply(lambda t: f"{int(round(t))}°C" if abs(t - round(t)) < 1e-6 else f"{t:.1f}°C")
    out["Rate_Label"] = out["C_rate"].apply(lambda c: f"{c:g}C")
    out = out.sort_values(["T_degC", "I_A"]).reset_index(drop=True)
    return out, c_nom


def run_peukert_pipeline(df_input, config, progress_cb=None, cancel_check=None):
    """
    Execute the complete Peukert Level-1/Level-2, Eq.(11), and Arrhenius LOTO workflow.
    """
    def _emit(msg):
        if progress_cb:
            progress_cb(msg)

    def _cancelled():
        return bool(cancel_check and cancel_check())

    sample_name = str(config.get("sample_name", "LFP_Cell")).strip() or "Cell"
    c_nom_override = config.get("c_nom_ah", None)
    T_ref_degC = float(config.get("T_ref_degC", 25.0))
    T_ref_K = T_ref_degC + 273.15
    T_L_K = float(config.get("T_L_K", 235.5))
    def_E = float(config.get("default_E_ocv_V", 3.40))
    def_uk = float(config.get("default_u_k_V", 2.00))
    def_ur = float(config.get("default_u_r_V", 0.22))
    low_rate_ref = config.get("low_rate_ref", None)

    run_single = bool(config.get("run_single_temp", True))
    run_level2 = bool(config.get("run_level2", True))
    run_eq11 = bool(config.get("run_eq11", True))
    run_arrhenius = bool(config.get("run_arrhenius", True))

    i0_lo_c = float(config.get("i0_crate_lower", 0.05))
    i0_hi_c = float(config.get("i0_crate_upper", 100.0))
    i1_hi_c = float(config.get("i1_crate_upper", 200.0))
    n_min = float(config.get("n_min", 0.2))
    n_max = float(config.get("n_max", 20.0))
    ea_min = float(config.get("ea_min", 0.0))
    ea_max = float(config.get("ea_max", 150.0))

    df_all, c_nom_ah = normalize_input_dataframe(df_input, c_nom_override=c_nom_override)
    temps_unique = sorted(df_all["T_degC"].unique().tolist())
    temp_info = []
    for t_val in temps_unique:
        sub_t = df_all[df_all["T_degC"] == t_val]
        temp_info.append((float(t_val), str(sub_t["Temp_Label"].iloc[0])))

    _emit(f"[Peukert] 已载入 {len(df_all)} 个测试点，覆盖 {len(temp_info)} 个温度，标称容量 C_nom = {c_nom_ah:.3f} Ah")

    # ------------------------------------------------------------------
    # Stage 1: Single-Temperature Level-1 & Level-2 Identification
    # ------------------------------------------------------------------
    summary_rows = []
    level2_rows = []
    pointwise_rows = []
    fit_results = {}
    single_curve_frames = []

    if run_single:
        for t_degC, t_label in temp_info:
            if _cancelled():
                return None
            sub = df_all[df_all["T_degC"] == t_degC].sort_values("I_A").reset_index(drop=True)
            if len(sub) < 4:
                _emit(f"[警告] 温度 {t_label} 仅有 {len(sub)} 个倍率点（建议 >=4），仍尝试拟合。")

            I_exp = sub["I_A"].values
            C_rate_exp = sub["C_rate"].values
            Rate_labels = sub["Rate_Label"].values
            C_exp = sub["Cap_Ah"].values
            c_max = float(np.max(C_exp))
            c_ref_low = float(C_exp[0])
            c_drop_span = c_ref_low - float(np.min(C_exp))
            has_drop = c_drop_span > 1e-6

            # Eq. (1)
            p1, _ = fit_eq1_pure_numpy(I_exp, C_exp)
            C_pred1 = peukert_eq1(I_exp, *p1)
            m1 = eval_metrics(C_exp, C_pred1)
            nrmse_drop1 = (m1["RMSE_Ah"] / c_drop_span * 100.0) if has_drop else np.nan

            # Eq. (3)
            p3, _ = fit_eq3_pure_numpy(I_exp, C_exp, i0_lo_c, i0_hi_c, n_min, n_max)
            C_pred3 = peukert_eq3(I_exp, *p3)
            m3 = eval_metrics(C_exp, C_pred3)
            nrmse_drop3 = (m3["RMSE_Ah"] / c_drop_span * 100.0) if has_drop else np.nan

            # Eq. (8)
            eq8_model, eq8_stats = ImprovedPeukertModel.fit_eq8(
                I_exp, C_exp, i0_lo_c, i0_hi_c, i1_hi_c, n_min, n_max
            )
            C_pred8 = eq8_model.capacity_current(I_exp)
            nrmse_drop8 = (eq8_stats["RMSE_Ah"] / c_drop_span * 100.0) if has_drop else np.nan

            # Level 2 Physical Inversion
            E_vals = sub["E_ocv_V"].dropna().values
            uk_vals = sub["u_k_V"].dropna().values
            ur_vals = sub["u_r_V"].dropna().values
            E_use = float(np.mean(E_vals)) if len(E_vals) else def_E
            uk_use = float(np.mean(uk_vals)) if len(uk_vals) else def_uk
            ur_use = float(np.mean(ur_vals)) if len(ur_vals) else def_ur
            delta_u0 = E_use - uk_use - ur_use

            if run_level2 and delta_u0 > 0:
                r_inv_mOhm = eq8_model.invert_resistance_eq13(E_use, uk_use, ur_use) * 1000.0
                k_inv = eq8_model.invert_polarization_K(E_use, uk_use, ur_use)
            else:
                r_inv_mOhm = np.nan
                k_inv = np.nan
            slope_eq9 = eq8_model.terminal_slope_eq9()

            # Smooth curves for plotting & export
            i_hi = min(eq8_stats["i1"] * 1.05, float(np.max(I_exp)) * 1.15)
            i_lo = max(1e-3, float(np.min(I_exp)))
            i_grid = np.linspace(i_lo, max(i_hi, i_lo * 1.1), 240)
            cr_grid = i_grid / max(c_nom_ah, 1e-9)
            c1_grid = peukert_eq1(i_grid, *p1)
            c3_grid = peukert_eq3(i_grid, *p3)
            c8_grid = eq8_model.capacity_current(i_grid)

            single_curve_frames.append(pd.DataFrame({
                "Temp_Label": t_label,
                "T_degC": t_degC,
                "C_rate": cr_grid,
                "I_A": i_grid,
                "Eq1_Pred_Ah": c1_grid,
                "Eq3_Pred_Ah": c3_grid,
                "Eq8_Pred_Ah": c8_grid,
            }))

            fit_results[t_label] = {
                "T_degC": t_degC,
                "I_exp": I_exp, "C_rate_exp": C_rate_exp, "C_exp": C_exp,
                "Rate_labels": Rate_labels,
                "p1": p1, "err1": m1["MeanErr_pct_Cmax"],
                "p3": p3, "err3": m3["MeanErr_pct_Cmax"],
                "Eq8": eq8_model, "Eq8_stats": eq8_stats,
                "R_inv_mOhm": r_inv_mOhm, "K_inv": k_inv,
                "E_use": E_use, "uk_use": uk_use, "ur_use": ur_use,
                "i_grid": i_grid, "cr_grid": cr_grid,
                "c1_grid": c1_grid, "c3_grid": c3_grid, "c8_grid": c8_grid,
            }

            summary_rows.append({
                "Temp": t_label, "T_degC": t_degC, "T_K": t_degC + 273.15,
                "Optimizer": eq8_stats["Optimizer"],
                "C_ref_LowRate_Ah": c_ref_low, "Drop_Span_Ah": c_drop_span,
                "Eq8_Cm_Ah": eq8_stats["C_m"], "Eq8_Cm_Err": eq8_stats["C_m_err"],
                "Eq8_i0_A": eq8_stats["i0"], "Eq8_i1_A": eq8_stats["i1"],
                "Eq8_n": eq8_stats["n"],
                "Eq8_RMSE_Ah": eq8_stats["RMSE_Ah"], "Eq8_MAE_Ah": eq8_stats["MAE_Ah"],
                "Eq8_MaxAbsErr_Ah": eq8_stats["MaxAbsErr_Ah"], "Eq8_R2": eq8_stats["R2"],
                "Eq8_RelErr_pct": eq8_stats["RelErr_pct"], "Eq8_NRMSE_Drop_pct": nrmse_drop8,
                "Eq13_R_inv_mOhm": r_inv_mOhm, "K_inv": k_inv, "Eq9_Slope_Ah_per_A": slope_eq9,
                "Eq3_Cm_Ah": float(p3[0]), "Eq3_i0_A": float(p3[1]), "Eq3_n": float(p3[2]),
                "Eq3_RelErr_pct": m3["MeanErr_pct_Cmax"], "Eq3_NRMSE_Drop_pct": nrmse_drop3,
                "Eq1_A": float(p1[0]), "Eq1_n": float(p1[1]),
                "Eq1_RelErr_pct": m1["MeanErr_pct_Cmax"], "Eq1_NRMSE_Drop_pct": nrmse_drop1,
            })

            level2_rows.append({
                "Temp": t_label, "T_degC": t_degC, "T_K": t_degC + 273.15,
                "E_ocv_V": E_use, "u_k_V": uk_use, "u_r_V": ur_use,
                "Delta_U0_V": delta_u0,
                "Eq8_i0_A": eq8_stats["i0"], "Eq8_i1_A": eq8_stats["i1"], "Eq8_n": eq8_stats["n"],
                "Eq13_R_inv_mOhm": r_inv_mOhm, "K_inv_Ohm_A1mn": k_inv,
                "Eq9_dCdi_i1_Ah_per_A": slope_eq9,
            })

            for k in range(len(I_exp)):
                err8_k = float(C_pred8[k] - C_exp[k])
                drop_exp_ah = c_ref_low - float(C_exp[k])
                drop_exp_pct = drop_exp_ah / max(1e-9, c_ref_low) * 100.0
                drop_pred8_pct = (c_ref_low - float(C_pred8[k])) / max(1e-9, c_ref_low) * 100.0
                drop_rel_err_pct = float(abs(err8_k) / drop_exp_ah * 100.0) if drop_exp_pct >= 1.0 else np.nan
                pointwise_rows.append({
                    "Temp": t_label, "T_degC": t_degC, "Rate_Label": Rate_labels[k],
                    "C_rate": float(C_rate_exp[k]), "I_A": float(I_exp[k]),
                    "Cap_Exp_Ah": float(C_exp[k]), "Drop_Exp_pct": drop_exp_pct,
                    "Eq1_Pred_Ah": float(C_pred1[k]),
                    "Eq1_Err_pct_Cmax": float(abs(C_pred1[k] - C_exp[k]) / max(c_max, 1e-9) * 100.0),
                    "Eq3_Pred_Ah": float(C_pred3[k]),
                    "Eq3_Err_pct_Cmax": float(abs(C_pred3[k] - C_exp[k]) / max(c_max, 1e-9) * 100.0),
                    "Eq8_Pred_Ah": float(C_pred8[k]),
                    "Eq8_Drop_Pred_pct": drop_pred8_pct,
                    "Eq8_Drop_RelErr_pct": drop_rel_err_pct,
                    "Eq8_Err_Ah": err8_k, "Eq8_AbsErr_Ah": abs(err8_k),
                    "Eq8_Err_pct_Cmax": float(abs(err8_k) / max(c_max, 1e-9) * 100.0),
                })

            _emit(
                f"[单温 Eq.8 @ {t_label}] C_m={eq8_stats['C_m']:.3f} Ah, i0={eq8_stats['i0']:.2f} A, "
                f"i1={eq8_stats['i1']:.2f} A, n={eq8_stats['n']:.3f} | "
                f"RMSE={eq8_stats['RMSE_Ah']:.4f} Ah, R2={eq8_stats['R2']:.5f}, R_inv={r_inv_mOhm:.2f} mOhm"
            )

    # ------------------------------------------------------------------
    # Stage 2: Eq. (11) Temperature Dependence Fit
    # ------------------------------------------------------------------
    eq11_params = None
    eq11_curve_df = pd.DataFrame()
    if (run_eq11 or run_arrhenius) and len(temp_info) >= 2:
        if _cancelled():
            return None
        # Pick low-rate point at each temperature
        low_rows = []
        for t_degC, _ in temp_info:
            sub_t = df_all[df_all["T_degC"] == t_degC].sort_values("C_rate")
            if low_rate_ref is not None and float(low_rate_ref) > 0:
                idx_near = int(np.argmin(np.abs(sub_t["C_rate"].values - float(low_rate_ref))))
                low_rows.append(sub_t.iloc[idx_near])
            else:
                low_rows.append(sub_t.iloc[0])
        sub_low = pd.DataFrame(low_rows).sort_values("T_K")
        eq11_params = fit_eq11_pure_numpy(
            sub_low["T_K"].values, sub_low["Cap_Ah"].values,
            T_L_K=T_L_K, T_ref_K=T_ref_K
        )
        T_L_K_eff = eq11_params["T_L_K"]
        if eq11_params.get("T_L_adjusted"):
            _emit(f"[警告] 输入最低温度低于设定 T_L ({T_L_K:.1f} K)，已自动将有效 T_L 调整为 {T_L_K_eff:.1f} K。")
        if len(temp_info) == 2:
            _emit("[提示] 当前仅有 2 个温度点，Eq.(11) 3 参数拟合存在欠定风险，建议提供 >=3 个温度点。")
        t_min_plot = min(-30.0, float(min(temps_unique)) - 15.0)
        t_max_plot = max(60.0, float(max(temps_unique)) + 15.0)
        t_grid_degC = np.linspace(t_min_plot, t_max_plot, 240)
        c_t_grid = peukert_eq11_temp(
            t_grid_degC + 273.15,
            eq11_params["C_mref_Ah"], eq11_params["K_T"], eq11_params["beta"],
            T_L_K_eff, T_ref_K
        )
        eq11_curve_df = pd.DataFrame({
            "T_degC": t_grid_degC,
            "T_K": t_grid_degC + 273.15,
            "Eq11_Cap_Pred_Ah": c_t_grid,
            "f_T": c_t_grid / max(eq11_params["C_mref_Ah"], 1e-9),
        })
        _emit(
            f"[Eq.11 温度拟合] C_mref={eq11_params['C_mref_Ah']:.4f} Ah, "
            f"K_T={eq11_params['K_T']:.4f}, beta={eq11_params['beta']:.4f}, MPE={eq11_params['MPE_pct']:.3f}%"
        )

    # ------------------------------------------------------------------
    # Stage 3: Arrhenius-Coupled Model & Dynamic LOTO Cross-Validation
    # ------------------------------------------------------------------
    loto_summary_rows = []
    loto_param_rows = []
    loto_pointwise_rows = []
    loto_models = {}
    loto_folds = []
    loto_curve_frames = []
    coupled_family_frames = []
    full_coupled_model = None

    if run_arrhenius and eq11_params is not None and len(temp_info) >= 2:
        all_labels = [lbl for _, lbl in temp_info]
        if len(temp_info) >= 3:
            for idx_val, (t_val, lbl_val) in enumerate(temp_info):
                tr_labels = [lbl for _, lbl in temp_info if lbl != lbl_val]
                if idx_val == 0:
                    tag = "LowT_Extrap"
                elif idx_val == len(temp_info) - 1:
                    tag = "HighT_Extrap"
                else:
                    tag = "Interp"
                loto_folds.append({
                    "Fold_ID": f"Fold{idx_val + 1}_{tag}",
                    "Fold_Name": f"Train {'+'.join(tr_labels)} -> Val {lbl_val}",
                    "Train_Temps": tr_labels,
                    "Val_Temps": [lbl_val],
                    "Is_LOTO": True,
                })
        loto_folds.append({
            "Fold_ID": "Full_AllTemps",
            "Fold_Name": f"Joint Fit {'+'.join(all_labels)}",
            "Train_Temps": all_labels,
            "Val_Temps": [],
            "Is_LOTO": False,
        })

        max_cr_all = float(df_all["C_rate"].max())
        min_cr_all = max(1e-3, float(df_all["C_rate"].min()))
        cr_grid_loto = np.linspace(min_cr_all, max_cr_all * 1.12, 240)
        i_grid_loto = cr_grid_loto * c_nom_ah

        for fold in loto_folds:
            if _cancelled():
                return None
            fid = fold["Fold_ID"]
            fname = fold["Fold_Name"]
            sub_tr = df_all[df_all["Temp_Label"].isin(fold["Train_Temps"])].sort_values(["T_K", "I_A"])
            model = ArrheniusPeukertModel.fit(
                sub_tr["I_A"].values, sub_tr["T_K"].values, sub_tr["Cap_Ah"].values,
                eq11_params,
                i0_crate_lower=i0_lo_c, i0_crate_upper=i0_hi_c, i1_crate_upper=i1_hi_c,
                n_min=max(0.3, n_min), n_max=min(18.0, n_max),
                ea_min=ea_min, ea_max=ea_max,
            )
            loto_models[fid] = model
            if not fold["Is_LOTO"]:
                full_coupled_model = model

            p_row = {
                "Fold_ID": fid, "Fold_Name": fname,
                "C_mref_Ah": model.C_mref,
                "i0_ref_A": model.i0_ref, "i1_ref_A": model.i1_ref,
                "n": model.n,
                "Ea0_kJ_mol": model.Ea0_kJ, "Ea1_kJ_mol": model.Ea1_kJ,
                "T_ref_degC": T_ref_degC, "T_L_K": T_L_K,
                "K_T": model.K_T, "beta_T": model.beta_T,
            }
            for t_degC, lbl in temp_info:
                p_row[f"i0_{lbl}_A"] = model.i0_at(t_degC + 273.15)
                p_row[f"i1_{lbl}_A"] = model.i1_at(t_degC + 273.15)
            loto_param_rows.append(p_row)

            for t_degC, lbl in temp_info:
                sub_ev = df_all[df_all["T_degC"] == t_degC].sort_values("I_A")
                I_ev = sub_ev["I_A"].values
                T_ev = sub_ev["T_K"].values
                C_ev = sub_ev["Cap_Ah"].values
                C_pred = model.predict(I_ev, T_ev)
                met = eval_metrics(C_ev, C_pred)
                role = "Train" if lbl in fold["Train_Temps"] else "Validate"

                loto_summary_rows.append({
                    "Fold_ID": fid, "Fold_Name": fname,
                    "Eval_Temp": lbl, "Eval_T_degC": t_degC, "Role": role,
                    **met,
                })

                c_max_ev = float(np.max(C_ev))
                for k in range(len(I_ev)):
                    err_k = float(C_pred[k] - C_ev[k])
                    loto_pointwise_rows.append({
                        "Fold_ID": fid, "Fold_Name": fname,
                        "Eval_Temp": lbl, "Role": role,
                        "Rate_Label": sub_ev["Rate_Label"].iloc[k],
                        "C_rate": float(sub_ev["C_rate"].iloc[k]),
                        "I_A": float(I_ev[k]),
                        "Cap_Exp_Ah": float(C_ev[k]),
                        "Cap_Pred_Ah": float(C_pred[k]),
                        "Err_Ah": err_k, "AbsErr_Ah": abs(err_k),
                        "Err_pct_Cmax": float(abs(err_k) / max(1e-9, c_max_ev) * 100.0),
                    })

                c_curve_ev = model.predict(i_grid_loto, np.full_like(i_grid_loto, t_degC + 273.15))
                if fold["Is_LOTO"]:
                    loto_curve_frames.append(pd.DataFrame({
                        "Fold_ID": fid, "Fold_Name": fname,
                        "Eval_Temp": lbl, "Role": role,
                        "C_rate": cr_grid_loto, "I_A": i_grid_loto,
                        "Cap_Pred_Ah": c_curve_ev,
                    }))
                else:
                    coupled_family_frames.append(pd.DataFrame({
                        "Temp_Label": lbl, "T_degC": t_degC,
                        "C_rate": cr_grid_loto, "I_A": i_grid_loto,
                        "Coupled_Cap_Pred_Ah": c_curve_ev,
                    }))

            _emit(
                f"[Arrhenius {fid}] C_mref={model.C_mref:.3f} Ah, i0_ref={model.i0_ref:.1f} A, "
                f"i1_ref={model.i1_ref:.1f} A, n={model.n:.3f}, Ea0={model.Ea0_kJ:.2f} kJ/mol, Ea1={model.Ea1_kJ:.2f} kJ/mol"
            )

    result = {
        "sample_name": sample_name,
        "c_nom_ah": c_nom_ah,
        "config": dict(config),
        "temp_info": temp_info,
        "df_input": df_all,
        "df_summary": pd.DataFrame(summary_rows),
        "df_level2": pd.DataFrame(level2_rows),
        "df_pointwise": pd.DataFrame(pointwise_rows),
        "fit_results": fit_results,
        "eq11_params": eq11_params,
        "eq11_curve_df": eq11_curve_df,
        "loto_folds": loto_folds,
        "loto_models": loto_models,
        "full_coupled_model": full_coupled_model,
        "df_loto_summary": pd.DataFrame(loto_summary_rows),
        "df_loto_params": pd.DataFrame(loto_param_rows),
        "df_loto_pointwise": pd.DataFrame(loto_pointwise_rows),
        "df_single_curves": pd.concat(single_curve_frames, ignore_index=True) if single_curve_frames else pd.DataFrame(),
        "df_loto_curves": pd.concat(loto_curve_frames, ignore_index=True) if loto_curve_frames else pd.DataFrame(),
        "df_coupled_family": pd.concat(coupled_family_frames, ignore_index=True) if coupled_family_frames else pd.DataFrame(),
    }
    _emit("[Peukert] 全部参数辨识与验证完成。")
    return result


# ==============================================================================
# 5. Excel Exporters (Full Report, Plot Data + Params, and Input Template)
# ==============================================================================

def _build_unified_params_df(result):
    """Build a clean, flat parameter summary table combining Eq.8, Level-2, Eq.11, and Arrhenius."""
    rows = []
    if not result["df_summary"].empty:
        for _, r in result["df_summary"].iterrows():
            rows.append({
                "Model_Category": f"SingleTemp_Eq8 ({r['Temp']})",
                "C_m_or_Cmref_Ah": r["Eq8_Cm_Ah"],
                "i0_or_i0ref_A": r["Eq8_i0_A"],
                "i1_or_i1ref_A": r["Eq8_i1_A"],
                "n": r["Eq8_n"],
                "Ea0_kJ_mol": np.nan,
                "Ea1_kJ_mol": np.nan,
                "K_T": np.nan,
                "beta_T": np.nan,
                "R_inv_mOhm": r["Eq13_R_inv_mOhm"],
                "RMSE_Ah": r["Eq8_RMSE_Ah"],
                "R2": r["Eq8_R2"],
                "RelErr_pct_Cmax": r["Eq8_RelErr_pct"],
            })
    eq11 = result.get("eq11_params")
    if eq11 is not None:
        rows.append({
            "Model_Category": f"TempFactor_Eq11 (T_L={eq11['T_L_K']:.1f}K, T_ref={eq11['T_ref_K']:.2f}K)",
            "C_m_or_Cmref_Ah": eq11["C_mref_Ah"],
            "i0_or_i0ref_A": np.nan,
            "i1_or_i1ref_A": np.nan,
            "n": np.nan,
            "Ea0_kJ_mol": np.nan,
            "Ea1_kJ_mol": np.nan,
            "K_T": eq11["K_T"],
            "beta_T": eq11["beta"],
            "R_inv_mOhm": np.nan,
            "RMSE_Ah": np.nan,
            "R2": np.nan,
            "RelErr_pct_Cmax": eq11["MPE_pct"],
        })
    if not result["df_loto_params"].empty:
        for _, r in result["df_loto_params"].iterrows():
            fid = r["Fold_ID"]
            sub_s = result["df_loto_summary"]
            val_sub = sub_s[(sub_s["Fold_ID"] == fid) & (sub_s["Role"] == "Validate")]
            if val_sub.empty:
                val_sub = sub_s[sub_s["Fold_ID"] == fid]
            rows.append({
                "Model_Category": f"Arrhenius_{fid} ({r['Fold_Name']})",
                "C_m_or_Cmref_Ah": r["C_mref_Ah"],
                "i0_or_i0ref_A": r["i0_ref_A"],
                "i1_or_i1ref_A": r["i1_ref_A"],
                "n": r["n"],
                "Ea0_kJ_mol": r["Ea0_kJ_mol"],
                "Ea1_kJ_mol": r["Ea1_kJ_mol"],
                "K_T": r["K_T"],
                "beta_T": r["beta_T"],
                "R_inv_mOhm": np.nan,
                "RMSE_Ah": float(val_sub["RMSE_Ah"].mean()) if not val_sub.empty else np.nan,
                "R2": float(val_sub["R2"].mean()) if not val_sub.empty else np.nan,
                "RelErr_pct_Cmax": float(val_sub["MeanErr_pct_Cmax"].mean()) if not val_sub.empty else np.nan,
            })
    return pd.DataFrame(rows)


def export_peukert_report_excel(result, filepath):
    """Export comprehensive identification & validation report to multi-sheet Excel."""
    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        _build_unified_params_df(result).to_excel(writer, sheet_name="Model_Params_Overview", index=False)
        result["df_input"].to_excel(writer, sheet_name="Input_Summary", index=False)
        if not result["df_summary"].empty:
            result["df_summary"].to_excel(writer, sheet_name="Eq8_SingleTemp_Summary", index=False)
        if not result["df_level2"].empty:
            result["df_level2"].to_excel(writer, sheet_name="Level2_Physical_Params", index=False)
        if not result["df_pointwise"].empty:
            result["df_pointwise"].to_excel(writer, sheet_name="SingleTemp_Pointwise", index=False)
        if result.get("eq11_params") is not None:
            eq11_clean = {k: v for k, v in result["eq11_params"].items() if not isinstance(v, np.ndarray)}
            pd.DataFrame([eq11_clean]).to_excel(writer, sheet_name="Eq11_Temp_Params", index=False)
        if not result["df_loto_summary"].empty:
            result["df_loto_summary"].to_excel(writer, sheet_name="Arrhenius_LOTO_Summary", index=False)
        if not result["df_loto_params"].empty:
            result["df_loto_params"].to_excel(writer, sheet_name="Arrhenius_Params", index=False)
        if not result["df_loto_pointwise"].empty:
            result["df_loto_pointwise"].to_excel(writer, sheet_name="Arrhenius_Pointwise", index=False)


def export_peukert_plot_data_excel(result, filepath):
    """
    Export ready-to-plot curve grids, experimental scatter points, AND all identified
    model parameters into a single structured Excel workbook (for Origin/Excel/DataPlot).
    """
    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        # 1. Model parameters summary (all fitted equations)
        _build_unified_params_df(result).to_excel(writer, sheet_name="Model_Parameters", index=False)
        if not result["df_summary"].empty:
            result["df_summary"].to_excel(writer, sheet_name="SingleTemp_Params", index=False)
        if not result["df_loto_params"].empty:
            result["df_loto_params"].to_excel(writer, sheet_name="Arrhenius_Params", index=False)

        # 2. Experimental scatter data
        result["df_input"].to_excel(writer, sheet_name="Exp_Scatter_Data", index=False)

        # 3. Single-temperature smooth fitted curves (Eq.1 / Eq.3 / Eq.8)
        if not result["df_single_curves"].empty:
            result["df_single_curves"].to_excel(writer, sheet_name="Plot_SingleTemp_Curves", index=False)

        # 4. Eq. (11) temperature curve
        if not result["eq11_curve_df"].empty:
            result["eq11_curve_df"].to_excel(writer, sheet_name="Plot_Eq11_Temp_Curve", index=False)

        # 5. Full-temperature Arrhenius coupled family curves C(i, T)
        if not result["df_coupled_family"].empty:
            result["df_coupled_family"].to_excel(writer, sheet_name="Plot_Coupled_Curves", index=False)

        # 6. LOTO fold curves
        if not result["df_loto_curves"].empty:
            result["df_loto_curves"].to_excel(writer, sheet_name="Plot_LOTO_Curves", index=False)


def _format_export_col_name(col: str) -> str:
    """Normalize column names: '_or_' -> '/', trailing unit suffixes '_Unit' -> '(Unit)'."""
    s = str(col).strip()
    if s.startswith("_BLANK_"):
        return s
    s = s.replace("_or_", "/")
    # Ordered from longest/most specific suffix to shortest
    suffix_rules = [
        ("_Ohm_A1mn", "(Ohm·A^(1-n))"),
        ("_Ah_per_A", "(Ah/A)"),
        ("_pct_Cmax", "(%Cmax)"),
        ("_kJ_mol", "(kJ/mol)"),
        ("_mOhm", "(mOhm)"),
        ("_degC", "(℃)"),
        ("_pct", "(%)"),
        ("_Ah", "(Ah)"),
        ("_A", "(A)"),
        ("_V", "(V)"),
        ("_K", "(K)"),
    ]
    for suf, rep in suffix_rules:
        if s.endswith(suf):
            s = s[:-len(suf)] + rep
            break
    return s


def _format_export_df(df: pd.DataFrame) -> pd.DataFrame:
    """Return a shallow copy of DataFrame with formatted export column names."""
    out = df.copy()
    out.columns = [_format_export_col_name(c) for c in out.columns]
    return out


# Static column glossary for Summary sheet descriptions
EXPORT_COL_GLOSSARY = {
    "Model_Category": "模型类别及对应温度或交叉验证折",
    "C_m/Cmref(Ah)": "最大容量/参考温度基准最大容量",
    "i0/i0ref(A)": "极化特征电流/参考温度基准特征电流",
    "i1/i1ref(A)": "欧姆极限电流/参考温度基准极限电流",
    "n": "广义 Peukert 指数",
    "Ea0(kJ/mol)": "极化特征电流 Arrhenius 活化能",
    "Ea1(kJ/mol)": "欧姆极限电流 Arrhenius 活化能",
    "K_T": "高温容量增益系数",
    "beta_T": "低温容量衰减指数",
    "beta": "低温容量衰减指数",
    "R_inv(mOhm)": "反演等效欧姆内阻",
    "RMSE(Ah)": "均方根误差",
    "MAE(Ah)": "平均绝对误差",
    "MaxAbsErr(Ah)": "最大绝对误差",
    "R2": "决定系数 (拟合优度)",
    "RelErr(%Cmax)": "相对最大容量的平均绝对误差百分比",
    "MeanErr(%Cmax)": "相对最大容量的平均绝对误差百分比",
    "T(℃)": "测试环境/电芯温度",
    "T(K)": "绝对温度",
    "Temp_Label": "温度标签",
    "Temp": "温度标签",
    "Rate_Label": "放电倍率标签",
    "C_rate": "放电倍率",
    "I(A)": "恒流放电平均电流",
    "Cap(Ah)": "实测放电容量",
    "Cap_Exp(Ah)": "实测放电容量",
    "Cap_Pred(Ah)": "模型预测容量",
    "E_ocv(V)": "满电开路电压",
    "u_k(V)": "放电截止电压",
    "u_r(V)": "初始弛豫电压",
    "Delta_U0(V)": "有效可用过电势窗口 (E_ocv - u_k - u_r)",
    "Optimizer": "优化求解器类型",
    "C_ref_LowRate(Ah)": "最低倍率参考基准容量",
    "Drop_Span(Ah)": "实测最大容量衰减跨度",
    "Eq8_Cm(Ah)": "改进广义方程最大容量",
    "Eq8_Cm_Err": "改进广义方程最大容量标准误",
    "Eq8_i0(A)": "改进广义方程极化特征电流",
    "Eq8_i1(A)": "改进广义方程欧姆极限电流",
    "Eq8_n": "改进广义方程指数",
    "Eq8_RMSE(Ah)": "改进广义方程均方根误差",
    "Eq8_MAE(Ah)": "改进广义方程平均绝对误差",
    "Eq8_MaxAbsErr(Ah)": "改进广义方程最大绝对误差",
    "Eq8_R2": "改进广义方程决定系数",
    "Eq8_RelErr(%)": "改进广义方程相对最大容量误差",
    "Eq8_NRMSE_Drop(%)": "改进广义方程衰减跨度归一化均方根误差",
    "Eq13_R_inv(mOhm)": "反演等效欧姆内阻",
    "K_inv": "反演广义极化常数",
    "K_inv(Ohm·A^(1-n))": "反演广义极化常数",
    "Eq9_Slope(Ah/A)": "极限电流处终端容量衰减斜率",
    "Eq9_dCdi_i1(Ah/A)": "极限电流处终端容量衰减斜率",
    "Eq3_Cm(Ah)": "广义方程最大容量",
    "Eq3_i0(A)": "广义方程特征电流",
    "Eq3_n": "广义方程指数",
    "Eq3_RelErr(%)": "广义方程相对最大容量误差",
    "Eq3_NRMSE_Drop(%)": "广义方程衰减跨度归一化误差",
    "Eq1_A": "经典方程 Peukert 常数",
    "Eq1_n": "经典方程 Peukert 指数",
    "Eq1_RelErr(%)": "经典方程相对最大容量误差",
    "Eq1_NRMSE_Drop(%)": "经典方程衰减跨度归一化误差",
    "Drop_Exp(%)": "实测相对低倍率基准的容量衰减率",
    "Eq1_Pred(Ah)": "经典方程预测容量",
    "Eq1_Err(%Cmax)": "经典方程相对最大容量误差",
    "Eq3_Pred(Ah)": "广义方程预测容量",
    "Eq3_Err(%Cmax)": "广义方程相对最大容量误差",
    "Eq8_Pred(Ah)": "改进广义方程预测容量",
    "Eq8_Drop_Pred(%)": "改进广义方程预测容量衰减率",
    "Eq8_Drop_RelErr(%)": "容量衰减幅度的相对预测误差",
    "Eq8_Err(Ah)": "改进广义方程预测残差 (预测-实测)",
    "Eq8_AbsErr(Ah)": "改进广义方程绝对误差",
    "Eq8_Err(%Cmax)": "改进广义方程相对最大容量误差",
    "C_mref(Ah)": "参考温度基准最大容量",
    "T_L(K)": "零容量临界温度",
    "T_L_adjusted": "是否触发低温临界温度自动修正",
    "T_ref(K)": "参考绝对温度",
    "T_ref(℃)": "参考摄氏温度",
    "MPE(%)": "平均百分比误差",
    "Fold_ID": "交叉验证折编号",
    "Fold_Name": "交叉验证折训练/验证温度划分说明",
    "Eval_Temp": "评估温度标签",
    "Eval_T(℃)": "评估温度",
    "Role": "该温度在当前折中的角色 (Train/Validate)",
    "i0_ref(A)": "参考温度基准极化特征电流",
    "i1_ref(A)": "参考温度基准欧姆极限电流",
    "Err(Ah)": "预测残差 (预测-实测)",
    "AbsErr(Ah)": "预测绝对误差",
    "Err(%Cmax)": "相对最大容量误差百分比",
    "Eq11_Cap_Pred(Ah)": "温度模型预测容量",
    "f_T": "无量纲温度容量缩放因子 C(T)/C_mref",
}


def _describe_export_col(col_name: str) -> str:
    """Return concise Chinese description for any static or dynamic exported column."""
    if col_name in EXPORT_COL_GLOSSARY:
        return EXPORT_COL_GLOSSARY[col_name]
    m_i0 = re.match(r"^i0_(.+)\(A\)$", col_name)
    if m_i0:
        return f"{m_i0.group(1)} 下的极化特征电流"
    m_i1 = re.match(r"^i1_(.+)\(A\)$", col_name)
    if m_i1:
        return f"{m_i1.group(1)} 下的欧姆极限电流"
    if "_C_rate" in col_name:
        prefix = col_name.split("_C_rate")[0]
        return f"{prefix} 横轴放电倍率"
    if "_I(A)" in col_name:
        prefix = col_name.split("_I(A)")[0]
        return f"{prefix} 横轴放电电流"
    if "_Cap(Ah)" in col_name:
        prefix = col_name.split("_Cap(Ah)")[0]
        return f"{prefix} 实测放电容量"
    if "_经典(Ah)" in col_name:
        prefix = col_name.split("_经典(Ah)")[0]
        return f"{prefix} 经典方程预测容量曲线"
    if "_广义(Ah)" in col_name:
        prefix = col_name.split("_广义(Ah)")[0]
        return f"{prefix} 广义方程预测容量曲线"
    if "_改进广义(Ah)" in col_name:
        prefix = col_name.split("_改进广义(Ah)")[0]
        return f"{prefix} 改进广义方程预测容量曲线"
    if "_Coupled(Ah)" in col_name:
        prefix = col_name.split("_Coupled(Ah)")[0]
        return f"{prefix} 全温域耦合模型预测容量曲线"
    if "_Pred(Ah)" in col_name:
        prefix = col_name.split("_Pred(Ah)")[0]
        return f"{prefix} 交叉验证预测容量曲线"
    return col_name


def _pivot_by_temp_with_blank_cols(blocks):
    """
    Combine list of (group_df) horizontally with a blank separator column ('_BLANK_k')
    between adjacent temperature/group blocks, aligning lengths by padding NaN.
    """
    if not blocks:
        return pd.DataFrame()
    max_len = max(len(b) for b in blocks)
    out_cols = {}
    for idx, b in enumerate(blocks):
        if idx > 0:
            out_cols[f"_BLANK_{idx}"] = [np.nan] * max_len
        b_reset = b.reset_index(drop=True)
        for c in b_reset.columns:
            vals = b_reset[c].tolist()
            if len(vals) < max_len:
                vals = vals + [np.nan] * (max_len - len(vals))
            out_cols[c] = vals
    return pd.DataFrame(out_cols)


def _build_wide_plot_tables(result):
    """Build Excel-plot-ready wide DataFrames where each temperature occupies separate columns with a blank separator."""
    temp_labels = [lbl for _, lbl in result.get("temp_info", [])]

    # 1. Wide experimental scatter data by temperature
    exp_blocks = []
    df_in = result["df_input"]
    for lbl in temp_labels:
        sub = df_in[df_in["Temp_Label"] == lbl].sort_values("I_A")
        if sub.empty:
            continue
        exp_blocks.append(pd.DataFrame({
            f"{lbl}_C_rate": sub["C_rate"].values,
            f"{lbl}_I(A)": sub["I_A"].values,
            f"{lbl}_Cap(Ah)": sub["Cap_Ah"].values,
        }))
    df_exp_wide = _pivot_by_temp_with_blank_cols(exp_blocks)

    # 2. Wide single-temp fitted curves by temperature
    single_blocks = []
    df_sc = result["df_single_curves"]
    if not df_sc.empty:
        for lbl in temp_labels:
            sub = df_sc[df_sc["Temp_Label"] == lbl]
            if sub.empty:
                continue
            single_blocks.append(pd.DataFrame({
                f"{lbl}_C_rate": sub["C_rate"].values,
                f"{lbl}_I(A)": sub["I_A"].values,
                f"{lbl}_经典(Ah)": sub["Eq1_Pred_Ah"].values,
                f"{lbl}_广义(Ah)": sub["Eq3_Pred_Ah"].values,
                f"{lbl}_改进广义(Ah)": sub["Eq8_Pred_Ah"].values,
            }))
    df_single_wide = _pivot_by_temp_with_blank_cols(single_blocks)

    # 3. Wide coupled family curves by temperature
    coupled_blocks = []
    df_cf = result["df_coupled_family"]
    if not df_cf.empty:
        for lbl in temp_labels:
            sub = df_cf[df_cf["Temp_Label"] == lbl]
            if sub.empty:
                continue
            coupled_blocks.append(pd.DataFrame({
                f"{lbl}_C_rate": sub["C_rate"].values,
                f"{lbl}_I(A)": sub["I_A"].values,
                f"{lbl}_Coupled(Ah)": sub["Coupled_Cap_Pred_Ah"].values,
            }))
    df_coupled_wide = _pivot_by_temp_with_blank_cols(coupled_blocks)

    # 4. Wide LOTO curves by (Fold x Eval_Temp)
    loto_blocks = []
    df_lc = result["df_loto_curves"]
    if not df_lc.empty:
        for fold in result.get("loto_folds", []):
            if not fold.get("Is_LOTO"):
                continue
            fid = fold["Fold_ID"]
            short_fid = fid.split("_")[0]
            for lbl in temp_labels:
                sub = df_lc[(df_lc["Fold_ID"] == fid) & (df_lc["Eval_Temp"] == lbl)]
                if sub.empty:
                    continue
                role_tag = "Train" if sub["Role"].iloc[0] == "Train" else "Val"
                pfx = f"{short_fid}_{lbl}[{role_tag}]"
                loto_blocks.append(pd.DataFrame({
                    f"{pfx}_C_rate": sub["C_rate"].values,
                    f"{pfx}_I(A)": sub["I_A"].values,
                    f"{pfx}_Pred(Ah)": sub["Cap_Pred_Ah"].values,
                }))
    df_loto_wide = _pivot_by_temp_with_blank_cols(loto_blocks)

    return df_exp_wide, df_single_wide, df_coupled_wide, df_loto_wide


def _write_df_clearing_blank_headers(writer, df: pd.DataFrame, sheet_name: str):
    """Write DataFrame to Excel sheet and clear any '_BLANK_*' separator header cells."""
    df.to_excel(writer, sheet_name=sheet_name, index=False)
    ws = writer.sheets[sheet_name]
    for col_idx, col_name in enumerate(df.columns, start=1):
        if str(col_name).startswith("_BLANK_"):
            ws.cell(row=1, column=col_idx).value = None


def export_peukert_combined_excel(result, filepath):
    """
    Export ALL identification report tables, model parameters, wide plot-ready curves
    (with blank column separators between temperatures), and a rich 'Summary' sheet
    containing per-sheet descriptions plus per-column definitions below each sheet entry.
    """
    df_exp_wide, df_single_wide, df_coupled_wide, df_loto_wide = _build_wide_plot_tables(result)

    sheets_to_write = [
        (
            "Model_Params_Overview",
            _format_export_df(_build_unified_params_df(result)),
            "模型参数总表",
            "汇总所有已启用模型（单温改进广义 Peukert、温度相关性模型、全温域 Arrhenius 耦合及各留一折）的核心辨识参数与精度指标。",
        ),
        (
            "Input_Summary",
            _format_export_df(result["df_input"]),
            "输入数据溯源",
            "本次参与参数辨识的标准化实测输入数据表（长表格式，含温度、倍率、电流、容量及电压参数）。",
        ),
    ]

    if not result["df_summary"].empty:
        sheets_to_write.append((
            "Eq8_SingleTemp_Summary",
            _format_export_df(result["df_summary"]),
            "单温辨识报告",
            "各温度下经典、广义与改进广义 Peukert 方程的完整辨识参数对比及误差指标。",
        ))
    if not result["df_level2"].empty:
        sheets_to_write.append((
            "Level2_Physical_Params",
            _format_export_df(result["df_level2"]),
            "物理参数反演",
            "基于开路电压、截止电压、弛豫电压及极限电流反演得到的各温度等效欧姆内阻与极化常数。",
        ))
    if not result["df_pointwise"].empty:
        sheets_to_write.append((
            "SingleTemp_Pointwise",
            _format_export_df(result["df_pointwise"]),
            "逐点误差明细",
            "单温模型在每个实测倍率点上的实测容量、预测容量、绝对/相对误差及容量衰减比例对比。",
        ))
    if result.get("eq11_params") is not None:
        eq11_clean = {k: v for k, v in result["eq11_params"].items() if not isinstance(v, np.ndarray)}
        sheets_to_write.append((
            "Eq11_Temp_Params",
            _format_export_df(pd.DataFrame([eq11_clean])),
            "温度模型参数",
            "低倍率容量随温度变化的拟合参数及平均百分比误差。",
        ))
    if not result["df_loto_summary"].empty:
        sheets_to_write.append((
            "Arrhenius_LOTO_Summary",
            _format_export_df(result["df_loto_summary"]),
            "全温域交叉验证",
            "全温域留一法交叉验证（LOTO）各折及全温域联合拟合在每个温度上的训练集/验证集精度汇总。",
        ))
    if not result["df_loto_params"].empty:
        sheets_to_write.append((
            "Arrhenius_Params",
            _format_export_df(result["df_loto_params"]),
            "全温域耦合参数",
            "全温域 Arrhenius 耦合模型各折辨识得到的参考电流、指数、活化能及各温度下的特征/极限电流。",
        ))
    if not result["df_loto_pointwise"].empty:
        sheets_to_write.append((
            "Arrhenius_Pointwise",
            _format_export_df(result["df_loto_pointwise"]),
            "全温域逐点明细",
            "全温域耦合模型在各交叉验证折及全温域联合折中，每个温度与倍率实测点的预测容量及误差明细。",
        ))
    if not df_exp_wide.empty:
        sheets_to_write.append((
            "Plot_Exp_Scatter",
            df_exp_wide,
            "绘图散点数据",
            "按温度分列排布的实测散点数据（不同温度之间以空列隔开），可直接与拟合曲线叠画。",
        ))
    if not df_single_wide.empty:
        sheets_to_write.append((
            "Plot_SingleTemp_Curves",
            df_single_wide,
            "绘图曲线数据",
            "按温度分列排布的单温 240 点平滑拟合曲线（含经典/广义/改进广义，不同温度以空列隔开），可直接在 Excel 框选作图。",
        ))
    if not result["eq11_curve_df"].empty:
        sheets_to_write.append((
            "Plot_Eq11_Temp_Curve",
            _format_export_df(result["eq11_curve_df"]),
            "绘图曲线数据",
            "低倍率容量随温度变化的 240 点平滑拟合曲线，用于绘制温度相关性曲线。",
        ))
    if not df_coupled_wide.empty:
        sheets_to_write.append((
            "Plot_Coupled_Curves",
            df_coupled_wide,
            "绘图曲线数据",
            "按温度分列排布的全温域耦合模型 240 点平滑预测曲线族（不同温度以空列隔开），可直接作图。",
        ))
    if not df_loto_wide.empty:
        sheets_to_write.append((
            "Plot_LOTO_Curves",
            df_loto_wide,
            "绘图曲线数据",
            "按验证折与温度分列排布的全温域留一验证 240 点预测曲线（不同组以空列隔开），可直接重绘交叉验证图。",
        ))

    from openpyxl.styles import Font, PatternFill

    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        # Create Summary sheet first
        ws_sum = writer.book.create_sheet(title="Summary", index=0)
        header_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        row_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
        row_font = Font(bold=True, color="0F172A")
        sub_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
        sub_font = Font(bold=False, color="334155")

        headers = ["序号", "Sheet名称", "类别", "数据行数", "内容说明"]
        for c_idx, h in enumerate(headers, start=1):
            cell = ws_sum.cell(row=1, column=c_idx, value=h)
            cell.fill = header_fill
            cell.font = header_font

        # Row 2: Summary itself
        cur_row = 2
        sum_meta = [
            1,
            "Summary",
            "目录说明",
            len(sheets_to_write) + 1,
            f"本工作簿导出的全部工作表目录及各表列标题含义解释（样品: {result.get('sample_name', '')}，标称容量: {result.get('c_nom_ah', 0.0):.3f} Ah）。",
        ]
        for c_idx, val in enumerate(sum_meta, start=1):
            cell = ws_sum.cell(row=cur_row, column=c_idx, value=val)
            cell.fill = row_fill
            cell.font = row_font
        cur_row += 1

        # Each data sheet: 1 main info row + 1 consolidated column-glossary cell in column B
        for idx, (sname, sdf, cat, desc) in enumerate(sheets_to_write, start=2):
            main_vals = [idx, sname, cat, len(sdf), desc]
            for c_idx, val in enumerate(main_vals, start=1):
                cell = ws_sum.cell(row=cur_row, column=c_idx, value=val)
                cell.fill = row_fill
                cell.font = row_font
            cur_row += 1

            # Consolidate all column descriptions into a single cell at column B (e.g., B4)
            visible_cols = [str(c) for c in sdf.columns if not str(c).startswith("_BLANK_")]
            glossary_text = "； ".join(f"{col_name}: {_describe_export_col(col_name)}" for col_name in visible_cols)
            cell_b = ws_sum.cell(row=cur_row, column=2, value=glossary_text)
            cell_b.fill = sub_fill
            cell_b.font = sub_font
            for c_idx in (3, 4, 5):
                ws_sum.cell(row=cur_row, column=c_idx).fill = sub_fill
            cur_row += 1

        ws_sum.column_dimensions["A"].width = 8
        ws_sum.column_dimensions["B"].width = 28
        ws_sum.column_dimensions["C"].width = 26
        ws_sum.column_dimensions["D"].width = 26
        ws_sum.column_dimensions["E"].width = 48

        # Write all data sheets
        for sname, sdf, _, _ in sheets_to_write:
            _write_df_clearing_blank_headers(writer, sdf, sname)


def export_peukert_input_template(filepath, include_example=True):
    """Generate a standard Excel input template (with optional LFP example data and instructions)."""
    cols = ["T/℃", "C_rate", "I/A", "Cap/Ah", "E_ocv/V", "u_k/V", "u_r/V"]
    if include_example:
        df_data = pd.DataFrame(DEFAULT_LFP_EXAMPLE_ROWS, columns=cols)
    else:
        df_data = pd.DataFrame(columns=cols)

    df_guide = pd.DataFrame([
        {"列名": "T/℃", "是否必填": "必填", "单位": "℃", "说明": "环境或电芯测试温度，如 5, 25, 35（>=3个温度可自动做全温域留一验证）"},
        {"列名": "C_rate", "是否必填": "与 I/A 二选一必填", "单位": "C", "说明": "放电倍率，如 0.05, 1, 2, 5, 10, 20；空值由电流与标称容量自动换算"},
        {"列名": "I/A", "是否必填": "与 C_rate 二选一必填", "单位": "A", "说明": "恒流放电平均电流（正值）；空值时由倍率与标称容量自动换算"},
        {"列名": "Cap/Ah", "是否必填": "必填", "单位": "Ah", "说明": "该温度和倍率下的实测放出容量"},
        {"列名": "E_ocv/V", "是否必填": "可选", "单位": "V", "说明": "满电静置开路电压，用于物理内阻与极化反演"},
        {"列名": "u_k/V", "是否必填": "可选", "单位": "V", "说明": "放电截止电压，空值使用面板默认截止电压"},
        {"列名": "u_r/V", "是否必填": "可选", "单位": "V", "说明": "初始弛豫电压（磷酸铁锂约0.20~0.25V，三元约0.10V），空值使用面板默认值"},
    ])

    with pd.ExcelWriter(filepath, engine="openpyxl", mode="w") as writer:
        df_data.to_excel(writer, sheet_name="Peukert_Input", index=False)
        df_guide.to_excel(writer, sheet_name="填写说明", index=False)
