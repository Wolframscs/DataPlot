# DataPlot — Battery Data Visualization, Thermal Runaway Simulation & Capacity Modeling Platform

> **[简体中文](README.md) | [English](README_EN.md)**

**DataPlot** is a high-performance desktop engineering application built with **PySide6 (Qt6)**, **Matplotlib**, and **pure NumPy / Polars**. Designed for lithium-ion battery testing and electro-thermal simulation workflows, it unifies four primary workspace modes:

| Workspace Mode | Core Capabilities | Typical Engineering Use Cases |
| :--- | :--- | :--- |
| **FLOEFD** | Smart duplicate-time & header filtering, legend sanitization, up to 3 independent Y-axes, one-click clean export | CFD/thermal simulation post-processing & multi-probe temperature comparison |
| **GENERAL** | Flexible CSV/Excel loading, multi-sheet merging, independent X-axis per Y-axis, Polars streaming `csv2xlsx` | General test-bench data cleaning & multi-million-row CSV-to-Excel conversion |
| **BATTERY** | Auto channel mapping, unit scaling factors, cycle/step/time filtering, multi-cycle overlay, **dQ/dV & dV/dQ** (3 differentiation modes + 5 smoothing filters) | Cycling degradation analysis & redox phase-transition peak tracking |
| **SIMULATION** | 1. **1D Thermal Runaway Simulation** (adaptive-substep multi-reaction FVM)<br>2. **1D TR Multi-Reaction Parallel PSO Identification**<br>3. **ARC Adiabatic Thermal Runaway Kinetic Identification** (PSO + Nelder-Mead)<br>4. **3D FVM Transient Thermal Simulation** (orthotropic conductivity, 6-face independent BCs, 4 heat-source modes, 3D CAE contours & ParaView `.vtk` export)<br>5. **Peukert Full-Temperature Capacity Modeling & Identification** (pure-NumPy bounded LM solver, internal resistance inversion, full-temperature LOTO cross-validation, batch matrix prediction) | Thermal runaway kinetics calibration, 3D cell thermal field simulation, wide-temperature/wide-rate capacity modeling & BMS calibration |

---

## 1. SIMULATION Mode (Physics Simulation & Parameter Identification)

All five engines in `SIMULATION` mode feature pure-NumPy numerical solvers and background worker threads with safe cancellation.

### 1.1 1D Thermal Runaway Simulation (`1D TR Simulation`)
1D Finite Volume Method (FVM) solver for constant-power flat-plate heating thermal runaway tests, governed by multi-step autocatalytic Arrhenius decomposition kinetics:

$$\frac{\mathrm{d}c_k}{\mathrm{d}t} = -A_k \exp\!\left(-\frac{E_{a,k}}{RT}\right) c_k^{n_k}(1 - c_k)^{m_k}$$

- Editable multi-reaction table with direct Excel copy/paste (`SEI`, `Anode+ELE`, `Binder`, `Cathode+ELE`, etc.);
- Adaptive time substepping controlled by concentration and temperature tolerances;
- Key metrics overview card (peak temperature, trigger time, max heating rate), 11 post-processing views (including 18 selectable colormaps for spatiotemporal contours), and full-matrix Excel export.

| ![1D Thermal Runaway Simulation](docs/images/ui_sim_1dtr.png) |
| :---: |
| *Fig. 1: 1D thermal runaway simulation workspace and 6-panel transient evolution plot* |

| ![1D TR Spatiotemporal Temperature Contour](docs/images/ui_sim_1dtr_contour.png) |
| :---: |
| *Fig. 2: 1D thermal runaway through-thickness spatiotemporal temperature contour* |

### 1.2 1D TR Multi-Reaction Kinetic Identification (`1D TR Multi-Reaction`)
- Imports experimental `Time–Temperature` datasets (with optional ambient temperature column) and aligns to selectable through-thickness probes (`Tmean`, heated surface $z=0$, $L/4$, center $L/2$, $3L/4$, back surface $z=L$);
- Built-in multi-core parallel PSO optimizer with per-reaction search bounds for $(A, E_a, H, n, m)$ and one-click transfer of identified kinetics to forward 1D simulation.

![1D TR PSO Parameter Identification](docs/images/ui_sim_tr_ident.png)
*Fig. 3: Multi-core PSO kinetic parameter identification interface*

### 1.3 ARC Adiabatic Kinetic Identification (`ARC 1-Equation`)
- Identifies lumped 1-equation thermal runaway kinetics from Accelerating Rate Calorimetry (ARC) `Time–Temperature` curves;
- Supports PSO, Nelder-Mead, and hybrid PSO + Nelder-Mead optimization in logarithmic space $(\ln A, \ln E_a)$ with tail-extension weighting (default `1.35`) for accurate peak-temperature fitting.

![ARC Adiabatic Identification](docs/images/ui_sim_arc.png)
*Fig. 4: ARC adiabatic thermal runaway kinetic identification workspace*

### 1.4 3D FVM Transient Thermal Simulation (`3D FVM Thermal`)
- Orthotropic conductivity $(k_x, k_y, k_z)$, 6-face independent boundary conditions (`convection`, `temperature`, `heat_flux`, `adiabatic`), and 4 heat-source modes (power table, constant power, time formula, temperature formula);
- Pure-NumPy matrix-free 7-point Jacobi-PCG solver with 3D exterior contours, internal orthogonal cutaways, mid-plane isotherms, 6-surface unfolded maps, and ParaView `.vtk` export.

![3D FVM Transient Thermal Simulation](docs/images/ui_sim_fvm3d.png)
*Fig. 5: 3D FVM transient thermal simulation interface with 3D CAE surface, cutaway, and mid-plane contours*

### 1.5 Peukert Full-Temperature Capacity Estimation (`Peukert & Arrhenius`)

> Detailed derivations, validation metrics, and walkthrough: **[DataPlot Peukert Module Guide (Chinese)](docs/DataPlot_Peukert_Guide.md)**

- **Pure-NumPy Bounded LM Solver**: Zero SciPy dependency with active-set projection and scale-invariant C-rate bounds, scaling seamlessly from small cylindrical cells to 280+ Ah storage cells;
- **Compact Summary Input**: Requires only a lightweight table of `(T/℃, C_rate or I/A, Cap/Ah)` plus optional voltage columns, supporting direct Excel `Ctrl+V` paste, downloadable `.xlsx` template, single-curve relaxation voltage ($u_r$) fitting, and one-click `.json` configuration save/restore;
- **Full-Temperature Modeling & Batch Prediction**:
  - Single-temperature comparison of Classical, Generalized, and Improved Generalized Peukert models + ohmic resistance ($R_{\text{inv}}$) & polarization constant ($K_{\text{inv}}$) inversion;
  - Temperature-dependence fitting + Arrhenius coupling + Leave-One-Temperature-Out (LOTO) cross-validation;
  - Multi-temperature × multi-rate batch prediction matrix with standalone Excel export, plus unified Excel export featuring a `Summary` column-glossary sheet and wide-format plot-ready tables separated by blank columns.

| ![Peukert Main Workspace](docs/images/peukert_main_overview.png) |
| :---: |
| *Fig. 6: Peukert full-temperature capacity estimation workspace and 2×2 single-temperature comparison matrix* |

| ![Full-Temperature LOTO Validation](docs/images/peukert_view_loto.png) | ![Full-Temperature Coupled Family](docs/images/peukert_view_coupled.png) |
| :---: | :---: |
| *Fig. 7: Arrhenius full-temperature LOTO cross-validation matrix* | *Fig. 8: Full-temperature coupled capacity curves vs. test data* |

---

## 2. FLOEFD Mode (Thermal CFD Data Processing)
- Automatically skips header metadata (`SKIP`) and blank rows (`NULL`), removes redundant duplicate time columns, and exports cleaned Excel sheets in one click;
- Supports up to 3 independent Y-axes, drag-to-multiselect channel lists (skipping filtered-out rows), and batch incremental column renaming.

![FLOEFD Mode Interface](docs/images/ui_floefd.png)
*Fig. 9: FLOEFD thermal simulation data loading and multi-channel plotting*

---

## 3. GENERAL Mode (Universal Visualization & Fast `csv2xlsx`)
- Supports arbitrary `.xlsx` / `.csv` files, multi-sheet merging for datasets exceeding Excel's 1.04M-row sheet limit, and independent X-axis assignment per Y-axis;
- Built-in Polars streaming + constant-memory `xlsxwriter` converter transforms gigabyte-scale CSV files into multi-sheet Excel workbooks within seconds while preserving original column suffixes.

![GENERAL Mode Interface](docs/images/ui_general.png)
*Fig. 10: GENERAL tabular data visualization interface*

---

## 4. BATTERY Mode (Cycling & Differential Analysis)
- **Channel Mapping & Scaling**: Auto-detects Cycle, Step, Time, Voltage, and Current columns; supports unit scaling factors (e.g., `0.001` for mV/mA) and cycle/step/time slicing with relative step-time recalculation;
- **Multi-Cycle Overlay & `dQ/dV` / `dV/dQ`**: Flexible cycle range selection (e.g., `1, max, 10`), 3 differentiation modes (`Deduplicated Uniform Grid`, `Raw`, `Compare`) to eliminate voltage-plateau singularities, and 5 built-in smoothing filters (**Savitzky-Golay**, **Gaussian**, **Moving Average**, **Median**, **Exponential**).

![BATTERY Mode Interface](docs/images/ui_battery.png)
*Fig. 11: BATTERY test data loading, channel mapping, and waveform visualization*

---

## 5. Project Structure

```text
DataPlot_QT/
├── DataPlot_main.py                   # Entry point (DPI awareness, encoding & patches)
├── DataPlot_app_gui.py                # Main window controller & Mixin assembly
├── DataPlot_data_loader.py            # Polars/Pandas loader & streaming csv2xlsx
├── DataPlot_battery_math.py           # Cycle slicing, capacity integration & dQ/dV math
├── DataPlot_plot_engine.py            # Multi-axis Matplotlib engine & 5 signal filters
├── DataPlot_excel_exporter.py         # Clean plot-data Excel exporter
├── DataPlot_settings_manager.py       # settings.json persistence manager
├── DataPlot_simulation.py             # 1D TR simulation & identification GUI
├── DataPlot_identification_engine.py  # Parallel PSO & ARC identification workers
├── DataPlot_optimization_core.py      # Pure-NumPy optimizers (PSO / Nelder-Mead / RK45)
├── DataPlot_fvm3d_engine.py           # 3D FVM transient thermal solver
├── DataPlot_fvm3d_post.py             # 3D CAE contour visualization & VTK export
├── DataPlot_fvm3d_gui.py              # 3D FVM GUI panel
├── DataPlot_peukert_engine.py         # Pure-NumPy Peukert & Arrhenius full-temp engine
├── DataPlot_peukert_gui.py            # Peukert capacity modeling GUI panel
├── Peukert_Eq.svg                     # Vector equation diagram for Peukert panel
├── Peukert_Input_Example_LFP.csv      # Sample minimal summary dataset (LFP)
├── docs/
│   ├── DataPlot_Peukert_Guide.md      # Dedicated Peukert module guide
│   └── images/                        # Latest high-DPI GUI & plot screenshots
├── Build_DataPlot_Setup.py            # One-click PyInstaller + Inno Setup build script
├── DataPlot_gui_exe.py                # PyInstaller build specification
└── setup.iss                          # Inno Setup installer configuration
```

---

## 6. Quick Start & Packaging

```bash
# Install dependencies (Python 3.10+, 3.12 recommended)
pip install PySide6 numpy pandas matplotlib openpyxl xlsxwriter polars python-calamine scipy

# Run from source
python DataPlot_main.py

# Build Windows installer (PyInstaller + Inno Setup)
python Build_DataPlot_Setup.py
```

Prebuilt Windows installers and portable archives are available on [GitHub Releases](https://github.com/Wolframscs/DataPlot/releases).
