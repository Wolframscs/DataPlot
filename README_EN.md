# DataPlot — Battery Data Visualization & Simulation Modeling Platform

> **[简体中文](README.md) | [English](README_EN.md)**

**DataPlot** is a desktop engineering software built with **PySide6 (Qt6)**, **Matplotlib**, and **NumPy / Polars** for lithium-ion battery test data visualization, electrochemical-thermal simulation, and capacity modeling. It currently integrates four primary work modes:

| Primary Mode | Core Capabilities | Typical Engineering Applications |
| :---: | :--- | :--- |
| **FLOEFD** | Filters duplicate time columns and comment headers from raw FLOEFD `.xlsx` exports, cleans legend suffixes, up to 3 independent Y-axis plotting, cleaned Excel export | Thermal-fluid CFD post-processing, multi-probe temperature rise comparison |
| **GENERAL** | Generic CSV/Excel loading, multi-sheet merging, independent X-axis binding per Y-axis (X1/X2/X3), positive/negative keyword filtering (`!keyword`), simulation curve import & quick view switching, Polars-based `csv2xlsx` conversion | Test-bench tabular data processing, large CSV-to-Excel conversion, secondary custom plotting of simulation & test curves |
| **BATTERY** | Automatic channel mapping, unit scaling factors, step/cycle/duration filtering, multi-cycle comparison, **dQ/dV & dV/dQ** (3 differentiation modes + 5 digital filters) | Plotting, cycle comparison, and differential analysis of Landt / Neware / Arbin cycler data |
| **SIMULATION** | • **0D Statistical Models**: Peukert full-temperature discharge capacity estimation, physical resistance inversion & LOTO cross-validation<br>• **1D Thermal Runaway**: 1D multi-reaction TR forward simulation, 1D multi-core PSO kinetics identification, ARC adiabatic 1-equation identification<br>• **3D Thermal Simulation**: 3D FVM orthotropic transient conduction solver, 3D contour post-processing, animation & VTK export | Wide-temperature/wide-rate capacity modeling, thermal runaway kinetics calibration & experimental validation, 3D cell transient thermal analysis |

---

## 1. Tab — SIMULATION (Simulation & Parameter Identification)

The `SIMULATION` mode is organized by physical dimension into **`0D Statistical Models`**, **`1D Thermal Runaway`**, and **`3D Thermal Simulation`**. All solvers and optimizers are implemented in pure NumPy, supporting background multi-threaded / multi-process execution, safe cancellation, and direct curve handoff to the `GENERAL` plotting workbench.

---

### `0D Statistical Models` — Peukert Full-Temperature Discharge Capacity Estimation (Peukert & Arrhenius)

Designed for modeling and predicting usable discharge capacity of lithium-ion cells across wide temperature and C-rate ranges:

- **Three-Model Comparison & Physical Parameter Inversion**: Simultaneously fits Classical Peukert ($C = A/i^n$), Generalized Peukert ($C = C_m / [1 + (i/i_0)^n]$), and Modified Generalized Peukert (with limiting short-circuit current $i_1$) equations, and inverts equivalent DC internal resistance $R_{\text{inv}}$ and polarization constant $K_{\text{inv}}$ from voltage parameters;
- **Pure-NumPy Box-Constrained Damped LM Solver**: Zero SciPy dependency, using active-set bound projection and scale-invariant C-rate search bounds compatible with small cylindrical cells through 280+ Ah energy storage cells;
- **Arrhenius Full-Temperature Coupling & LOTO Cross-Validation**: Combines low-rate temperature dependence with Arrhenius characteristic current coupling to build a continuous full-temperature prediction model, automatically running Leave-One-Temperature-Out (LOTO) cross-validation to quantify extrapolation accuracy;
- **Minimal Summary Input & Batch Matrix Prediction**: Requires only a 3–7 column summary table (`T/℃`, `C_rate` or `I/A`, `Cap/Ah`, plus optional voltage columns), supporting Excel copy-paste, relaxation voltage fitting, JSON config save/load, multi-temperature × multi-rate batch prediction, and wide-table `.xlsx` export with a `Summary` glossary sheet;
- **Visualization & Secondary Plotting**: Includes 5 analysis views with unified font family and unified/individual font size controls, plus direct curve import into the `GENERAL` panel for custom layout.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753755.png" width="90%" alt="Peukert Main Interface" />
  <br />
  <em>Figure 1: 0D Statistical Model — Peukert Full-Temperature Capacity Estimation Interface (Vector Equation Card + Summary Table + 2×2 Comparison Matrix)</em>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207120155538.png" width="48%" alt="Arrhenius LOTO Matrix" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207120208960.png" width="48%" alt="Coupled Family Curves" />
  <br />
  <em>Figure 2 (Left): Arrhenius Full-Temperature LOTO Cross-Validation Matrix　|　Figure 3 (Right): Coupled Model Multi-Temperature Prediction Family</em>
</p>

---

### `1D Thermal Runaway` — 1D Simulation & Kinetics Identification

Under the **`1D Thermal Runaway`** category, select among three thermal runaway engines via the sub-model dropdown:

#### 1D TR Forward Simulation
1D Finite Volume Method (1D FVM) simulation for constant-power large-surface heater-triggered thermal runaway, governed by multi-reaction autocatalytic Arrhenius kinetics:

$$\frac{\mathrm{d}c_k}{\mathrm{d}t} = -A_k \exp\!\left(-\frac{E_{a,k}}{RT}\right) c_k^{n_k}(1 - c_k)^{m_k}$$

- **$k$**: Side reaction index (e.g., SEI decomposition, anode-electrolyte, binder, cathode-electrolyte), supporting free addition/deletion of reactions and Excel copy-paste of parameter tables;
- **$c_k \in [0, 1]$**: Dimensionless normalized remaining reactant concentration (`1.0` initially, `0.0` when depleted);
- **$A_k\ (\mathrm{s^{-1}})$, $E_{a,k}\ (\mathrm{J/mol})$, $H_k\ (\mathrm{J/g})$, $n_k, m_k$**: Pre-exponential factor, apparent activation energy, reaction enthalpy, reaction order, and autocatalytic exponent;
- **Adaptive Sub-stepping & Multi-View Post-processing**: Automatically refines time sub-steps by concentration and temperature-rise tolerances for stiff exothermic stages, reports key metrics (peak temperature, trigger time, max heating rate), and provides 11 views (6-panel overview, reaction rate/heat generation curves, thickness profiles, 18-colormap space-time contours) plus full matrix Excel export.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753756.png" width="90%" alt="1D TR Simulation Interface" />
  <br />
  <em>Figure 4: 1D Thermal Runaway Forward Simulation Interface (Properties & Controls + 6-Subplot Evolution Overview)</em>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753757.png" width="90%" alt="1D TR Space-Time Contour" />
  <br />
  <em>Figure 5: 1D Thermal Runaway Through-Thickness Temperature Space-Time Contour (18 Colormaps)</em>
</p>

#### 1D TR Multi-Reaction Kinetics Identification
- **Experimental Alignment**: Imports `.xlsx` / `.csv` files in `Time - Measured Temp - Ambient Temp (optional)` format, with selectable thickness alignment probes (domain mean, heated face $z=0$, $L/4$, center $L/2$, $3L/4$, back face $z=L$) and independent identification cutoff time;
- **Multi-Core Parallel PSO**: Configurable worker cores, swarm size, and iterations, with individual lower/upper search bounds for $A, E_a, H, n, m$ across each reaction ($m_k$ defaults to `0`);
- **Parameter Backfill & Forward Handoff**: Automatically writes optimal parameters back into the table and plots simulation-vs-experiment overlays; clicking **`导入仿真计算`** transfers parameters to 1D forward simulation for scenario prediction.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207150644292.png" width="90%" alt="1D TR Kinetics Identification Interface" />
  <br />
  <em>Figure 6: 1D Multi-Reaction Thermal Runaway Parallel PSO Identification Interface</em>
</p>

#### ARC Adiabatic Thermal Runaway Kinetics Identification (ARC 1-Equation)
- Identifies lumped single-equation thermal runaway kinetics from Accelerating Rate Calorimeter (ARC) `Time - Temperature` data (matching standard 1-equation CFD thermal runaway models):

$$\frac{\mathrm{d}c}{\mathrm{d}t} = -A \exp\!\left(-\frac{E_a}{RT}\right) c^n (1 - c)^m$$

- **Parameters & Optimization Strategies**: Supports onset temperature, peak TR temperature, cell properties, and tail **extension factor** (default `1.35`); provides pure PSO, pure Nelder-Mead, and **hybrid PSO + Nelder-Mead**, searching in $\ln(A), \ln(E_a)$ log-space to handle order-of-magnitude differences, with direct export to 1D forward simulation.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753758.png" width="90%" alt="ARC Identification Interface" />
  <br />
  <em>Figure 7: ARC Adiabatic Thermal Runaway Kinetics Identification Interface</em>
</p>

---

### `3D Thermal Simulation` — 3D Transient Heat Conduction (3D FVM Thermal)

Cell-centered 3D Finite Volume Method (3D FVM) solver for prismatic/pouch cell transient heat transfer, discretizing the orthotropic transient heat conduction PDE:

$$\rho c_p \frac{\partial T}{\partial t} = \frac{\partial}{\partial x}\!\left(k_x \frac{\partial T}{\partial x}\right) + \frac{\partial}{\partial y}\!\left(k_y \frac{\partial T}{\partial y}\right) + \frac{\partial}{\partial z}\!\left(k_z \frac{\partial T}{\partial z}\right) + q_v(t, T)$$

- **Physics & Boundary Conditions**: Supports orthotropic thermal conductivity $(k_x, k_y, k_z)$, 6-face independent boundary conditions (`Convection` / `Temperature` / `Heat_Flux` / `Adiabatic`), and 4 heat-source modes (constant power, time-power table, time function $Q_h(t)$, and temperature function $Q_h(T)$ with predictor-corrector);
- **Matrix-Free Linear Solver**: Built-in pure-NumPy 7-point stencil Jacobi-PCG iterative solver (plus optional SciPy sparse direct solver), $\theta$-scheme time integration (Crank-Nicolson / Backward Euler), and optional adaptive time stepping;
- **3D Post-Processing & Dynamic Analysis**:
  - **4 Views**: `1D Solid Temperature Curves` (dual temperature/power and $\Delta T$ curves with a **draggable vertical time cursor** updating legend values in real time), `2D Surface Temperature Contours` (6 exterior faces in 2×3 layout), `3D Solid Temperature Contour` (smooth exterior contour with optional mesh-line & 3D-tick toggles), and `3D Solid / Orthogonal Cutaway Contour` (exterior + 3 internal orthogonal slices + mid-plane isotherms);
  - **Extrema Colorbar & Typography Controls**: Displays $T_{\max}$, $T_{\min}$, and $\Delta T$ directly above/below the colorbar, with 9 font families and unified/individual font size controls;
  - **Playback & Multi-Format Export**: Supports snapshot loop playback, **MP4 / GIF** animation export, Excel statistics, ParaView `.vtk` 3D fields, Markdown reports, and direct curve import to the `GENERAL` panel.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753759.png" width="90%" alt="3D FVM Thermal Simulation Interface" />
  <br />
  <em>Figure 8: 3D Thermal Simulation Interface & CAE 3D Solid / Orthogonal Cutaway / Mid-Plane Isotherm Contours</em>
</p>

---

## 2. Tab — FLOEFD (Thermal-Fluid CFD Data Processing)

Used for cleaning, processing, analyzing, and multi-axis plotting of raw `.xlsx` files exported directly from **FLOEFD**.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207135433699.png" width="90%" alt="FLOEFD Main Interface" />
  <br />
  <em>Figure 9: FLOEFD Mode Main Interface</em>
</p>

### Input Configuration & Data Cleaning
- **`File Path`**: After selecting a FLOEFD `.xlsx` file via **`浏览`**, the application prioritizes the first Sheet whose name contains `数据` or `data` (case-insensitive, e.g., `图 数据`, `Plot Data`); otherwise it selects the first Sheet.
- **`IniRow` / `SKIP` / `NULL` / `上限` (Default Parsing Parameters)**: Switching to `FLOEFD` presets `IniRow = 1`, `SKIP = 3` (skip 3 comment rows before header), and `NULL = 8` (skip leading redundant rows), all manually editable; `上限` limits maximum downsampled points per plot.
- **`清洗` (Column Cleaning & Export)**:
  - Automatically removes leading comment rows, blank rows, and repeated intermediate time columns (keeping only the first `Time` column);
  - For columns containing `温度` (e.g., `卷芯最小值 温度（固体） 1`), truncates `温度` and trailing characters (`卷芯最小值`), appending `_2`, `_3` automatically if duplicates occur; for other targets, strips parenthesized annotations while preserving space-separated trailing indices, converting all data to numeric columns;
  - Saves the cleaned workbook in the same directory as `<OriginalName>_Post_YYYYMMDD_HHMMSS.xlsx` and loads it into memory for immediate plotting.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207141415841.png" width="90%" alt="Raw FLOEFD Format" />
  <br />
  <em>Figure 10: Raw FLOEFD Export Format (Before Cleaning)</em>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753762.png" width="90%" alt="Cleaned FLOEFD Format" />
  <br />
  <em>Figure 11: Cleaned FLOEFD Format (After Cleaning)</em>
</p>

### Triple Y-Axis Multi-Variable Plotting
- Plots up to 3 distinct physical quantities simultaneously on Left `Y1`, Right `Y2`, and Right `Y3` axes, each with independent range, title, line style, marker, and color palette.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207141622117.png" width="90%" alt="FLOEFD Triple Y-Axis Plot" />
  <br />
  <em>Figure 12: FLOEFD Multi-Channel & Triple Y-Axis Plotting</em>
</p>

### Channel Selection, Filtering & Batch Renaming
- **Drag Multi-Selection & Filtering**: Hold left mouse button to drag-select/deselect channels across Y1/Y2/Y3 lists (automatically skipping filter-hidden items); filter boxes support keyword matching and `!keyword` exclusion;
- **Right-Click Single & Sequential Renaming**: Right-click selected channels to rename a single column or batch-rename sequentially with a prefix (e.g., `P#1, P#2, P#3, ...`), updating listboxes and plot legends live.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753764.png" width="48%" alt="Sequential Renaming" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753765.png" width="48%" alt="Plot After Renaming" />
  <br />
  <em>Figure 13 (Left): Right-Click Sequential Renaming　|　Figure 14 (Right): Updated Plot After Renaming</em>
</p>

---

## 3. Tab — GENERAL (Generic Visualization, Simulation Import & Format Conversion)

Used for loading, plotting, and converting arbitrary structured `.xlsx` / `.csv` datasets, and as a secondary plotting workbench for curves exported from `SIMULATION`:

- **Input Configuration**:
  - `File Path` / `Sheet Name`: Select `.xlsx`, `.xls`, or `.csv` files; when data spans multiple identically structured Sheets, click **`多选...`** to vertically concatenate selected Sheets;
  - `IniRow` / `SKIP` / `NULL` / `上限`: Control header row index, skipped header rows, skipped leading data rows, and max downsampling points (default `100e4`);
  - **`csv2xlsx` Conversion**: Uses Polars streaming chunks and `xlsxwriter` to convert large CSV files into `.xlsx` with controlled memory usage, automatically splitting across Sheets when exceeding Excel's row limit.
- **Simulation Curve Import & Quick View Switcher**: Clicking **`导入绘图`** in `Peukert` or `3D Thermal Simulation` switches to `GENERAL` and displays **`模式选择`** and **`绘图选择`** dropdowns at the top of `绘图选项`. Users can switch directly between simulation views (e.g., Peukert single-temp matrix, single-temp curves, LOTO matrix, coupled curves, or 3D FVM temperature/$\Delta T$/all 1D curves) without returning to `SIMULATION`, automatically syncing X/Y1/Y2 selections, axis titles, and bounds.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753766.png" width="48%" alt="Import to Plot from Peukert" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753767.png" width="48%" alt="Imported in GENERAL" />
  <br />
  <em>Figure 15 (Left): Clicking "导入绘图" After Peukert Calculation　|　Figure 16 (Right): Imported into GENERAL with Quick View Switcher</em>
</p>

- **Positive & Negative Multi-Term Filtering**: Y1/Y2/Y3 filter boxes support space-separated multi-term filtering and `!keyword` exclusion (both half-width `!` and full-width `！`). For example, `25 !Test` retains only channels containing `25` and excluding `Test`.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753768.png" width="85%" alt="GENERAL Reverse Filter" />
  <br />
  <em>Figure 17: Positive & `!exclude` Reverse Filtering in GENERAL Mode</em>
</p>

- **Independent X1/X2/X3 Binding & Full Column Names**: Assign independent X columns (`X1`, `X2`, `X3`) for Y1, Y2, and Y3; automatically filters `NaN` gaps so sparse/multi-grid curves remain continuous solid lines, and preserves original column suffixes intact.

---

## 4. Tab — BATTERY (Battery Test Data Plotting, Comparison & Differential Analysis)

Used for plotting, comparing, and analyzing charge/discharge cycler exports from Landt, Neware, Arbin, and similar equipment.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207105850194.png" width="90%" alt="BATTERY Main Interface" />
  <br />
  <em>Figure 18: BATTERY Data Loading, Channel Mapping & Waveform Plotting Interface</em>
</p>

### Input Configuration
<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207142427640.png" width="60%" alt="BATTERY Input Configuration" />
</p>

- **`File Path` / `Sheet Name`**: Select `.xlsx`, `.xls`, or `.csv` files; click **`多选...`** to vertically merge multiple Sheets with matching schemas;
- **`IniRow` / `SKIP` / `NULL` / `上限`**: Control header row, skipped rows, and downsampling cap (default `100e4`);
- **`csv2xlsx`**: Polars streaming CSV-to-Excel converter with automatic multi-sheet splitting.

### Battery Data Configuration
- **`Voltage Col` / `Current Col`**: Auto-matched via `电压/Voltage` and `电流/Current` keywords (manually adjustable); used for waveform plotting, capacity integration, and $\mathrm{d}Q/\mathrm{d}V$ / $\mathrm{d}V/\mathrm{d}Q$ calculation;
- **`Scale Factor` (Voltage / Current)**: Left box scales voltage, right box scales current (default `1 / 1` for `V` / `A`; enter `0.001` for `mV` / `mA` raw exports);
- **`Cycle Col` / `Step Col` / `Time Col`**: Map cycle index, step identifier, and timestamp columns;
- **Supported `Time Col` Formats & Parsing Rules**:
  - **Numeric seconds**: e.g., `0`, `1.5`, `3600`;
  - **Datetime values/strings**: `datetime64` or formatted timestamps (e.g., `2026/04/03 22:43:11`, `2026-04-03 22:43:11.500`);
  - **Excel `datetime.time` cells**: Converted to seconds with automatic midnight-rollover detection (adds 86400 s whenever adjacent times drop by > 12 h / 43200 s);
  - **Cumulative duration strings**: `HH:MM:SS.ss` (supporting > 24 h durations such as `93:33:34.69`) and `MM:SS.s` (e.g., `05:30.2`);
  - Automatically generates zero-referenced `<TimeCol>_时间差(s)`, plus per-cycle `循环时间（计算）` and per-step `工步时间（计算）` series;
- **`Cycle Filter` / `Step Filter`**: Slice data by specific cycle or step (`全部` disables filtering);
- **`Time Filter` (`tmin ~ tmax` & mode, unit: s)**: Filters cycles by duration (evaluates step duration when a specific step is selected, or total cycle duration when step is `全部`) with 4 modes:
  - `区间内`: Keep cycles with $t_{\min} \le \Delta t \le t_{\max}$ (useful for excluding incomplete short or abnormally long cycles);
  - `< tmin`: Keep cycles shorter than $t_{\min}$;
  - `> tmax`: Keep cycles longer than $t_{\max}$;
  - `区间外`: Reverse filter keeping cycles outside $[t_{\min}, t_{\max}]$.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207143838175.png" width="48%" alt="Time Filter Off" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207143838176.png" width="48%" alt="Time Filter On" />
  <br />
  <em>Figure 19 (Left): Time Filter Off (Includes Abnormal Duration Data)　|　Figure 20 (Right): Time Filter On (Abnormal Cycles Removed)</em>
</p>

### Cycle Comparison Workflow & Parameters

#### Steps to Plot Multi-Cycle Comparison Curves
1. Load the cycler file in `BATTERY` mode and verify channel mappings and scale factors in `电池数据配置`;
2. To compare a specific stage (e.g., CC charge or CC discharge), select the target step in `工步筛选`;
3. Check **`启用循环对比`** to expand the panel and configure **`对比范围`**, **`循环X轴`**, and mode (`常规对比` / `dQ/dV` / `dV/dQ`);
4. In `常规对比` mode, select target channels in `Y1/Y2/Y3` (`dQ/dV` and `dV/dQ` compute differential curves automatically), then click **`应用`** or **`绘制`** to overlay multiple cycles.

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207144716959.png" width="48%" alt="Cycle Comparison Plot" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207144716960.png" width="48%" alt="Cycle Comparison Zoomed" />
  <br />
  <em>Figure 21 (Left): Multi-Cycle Comparison Plot　|　Figure 22 (Right): Zoomed Detail View</em>
</p>

#### Cycle Comparison Panel Parameters
- **`对比范围` (Cycle Range)**: Supports stride ranges (`start, end, step`, e.g., `1, max, 10` where `max` resolves to the maximum cycle) or discrete comma-separated lists (`2, 5, 10, 50`);
- **`步长(Time)`**: Fallback fixed time step (s) for capacity integration when time intervals are absent;
- **`CC极性` (`正` / `负`)**: Defines CC charging current polarity for charge/discharge identification and capacity integration sign;
- **`滤波方式` / `窗口大小` / `SG阶数`**: Selects the smoothing filter, window length (automatically forced odd for Savitzky-Golay and median filters), and Savitzky-Golay polynomial order (`2 / 3 / 4`);
- **`循环X轴`**: Selects the horizontal axis (`容量（计算）`, `循环时间（计算）`, `工步时间（计算）`, `电压`, `Index`, etc.); auto-switches to voltage for `dQ/dV` and capacity for `dV/dQ`;
- **`常规对比` / `dQ/dV` / `dV/dQ`**: Switches between standard multi-cycle comparison, Incremental Capacity Analysis (ICA), and Differential Voltage Analysis (DVA);
- **`循环Y轴` (`Ymin` / `Ymax` / `标题` / `应用`)**: Configures vertical axis bounds (blank for auto-scale) and title, clicking `应用` to refresh immediately;
- **`dQ/dV配置`**:
  - `Vmin` / `Vmax`: Voltage window for resampling and differentiation (blank for auto-range);
  - `采样点` (Mode dropdown): Selects `去重`, `原始`, or `对比` differentiation mode;
  - `采样点数` (`Npts`): Number of uniform voltage grid points in `去重` mode;
  - `统计量` (`None` / `均值` / `方差`): Overlays a top X-axis (cycle number) and right secondary Y-axis trend showing the mean or variance of `dQ/dV` (`dV/dQ`) across selected cycles.

### dQ/dV, dV/dQ Differentiation & Digital Filtering Principles
- **Cumulative Capacity Integration**: Integrates current over time per cycle segment as $\displaystyle{Q(t) = \int I\,\mathrm{d}t / 3600}$.
- **Singularity-Free $\mathrm{d}Q/\mathrm{d}V$ & $\mathrm{d}V/\mathrm{d}Q$ Differentiation (3 Modes)**:
  - During flat voltage plateaus (especially in LFP cells), adjacent samples often satisfy $\Delta V = 0$, causing $\Delta Q / \Delta V \to \pm\infty$ spikes under direct differencing. Three modes are provided:
    - **Deduplicated Mode (Recommended)**: Applies `np.unique` to sort and average duplicate horizontal-axis points, linearly interpolates onto a uniform grid $Q(V_{\text{grid}})$ (or $V(Q_{\text{grid}})$), and evaluates second-order central differences via `np.gradient`;
    - **Raw Mode**: Computes numerical gradients directly on raw non-uniform samples, preserving original step transitions;
    - **Comparison Mode**: Overlays dashed (deduplicated/resampled) and solid (raw) curves to assess resampling and smoothing fidelity.
- **5 Built-In Digital Filters**:
  - **Savitzky-Golay (S-G)**: Local polynomial least-squares fitting within a sliding window; suppresses high-frequency noise while preserving redox peak position, height, and area;
  - **Gaussian**: Normal-kernel weighted convolution (configurable $\sigma$); smooth decay without ringing, suited for broad solid-solution regions;
  - **Moving Average**: Equal-weight sliding mean with minimal computational cost for stationary white noise;
  - **Median**: Replaces center samples with the window median; robust against isolated impulse spikes without blurring step edges;
  - **Exponential Smoothing (EWMA)**: Exponentially decaying recursive weighting balancing smoothness and responsiveness to recent trends.

---

## 5. General Plot & Advanced Configuration

`FLOEFD`, `GENERAL`, and `BATTERY` modes share three collapsible configuration panels below the channel lists, all updating the canvas in real time.

### Axis Range
Controls display bounds, title text, and title visibility for each axis:
- **X-Axis Range (`X1` / `X2` / `X3`)**: Single X-axis in `FLOEFD` and `BATTERY`; three independent X-axes in `GENERAL`:
  - `Min` / `Max`: Horizontal axis limits (blank for Matplotlib auto-scaling);
  - `标题`: Custom X-axis label (default `Time/s`);
  - `显示 / 隐藏` button: Toggles X-axis title visibility.
- **Y-Axis Range (`Y1` / `Y2` / `Y3`)**: Corresponds to left primary axis (Y1), right secondary axis (Y2), and right tertiary axis (Y3):
  - `Min` / `Max`: Vertical axis limits (blank for auto-scaling);
  - `标题`: Custom Y-axis label and unit; switching manually to `FLOEFD`, `GENERAL`, or `BATTERY` resets X/Y bounds and titles to mode defaults (simulation `导入绘图` automatically adapts bounds and physical titles);
  - `显示 / 隐藏` button: Toggles individual Y-axis title visibility.

### Plot Configuration
Controls legend layout, curve styling, typography, and per-axis color palettes:

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207150644293.png" width="80%" alt="Plot Configuration Panel" />
  <br />
  <em>Figure 23: Plot Configuration Panel (with Expanded 3-Axis Legend Horizontal Sliders)</em>
</p>

- **垂直位置 (Vertical Position)**: Slider (`-0.50 ~ 1.50`) and numeric entry adjusting the legend vertical anchor in axes coordinates (`bbox_to_anchor`); values `> 1.0` place legends above the plot area, `0.0 ~ 1.0` inside.
- **水平位置 (Horizontal Position)**: Expands an embedded card with three independent sliders for **`Y1图例 (X1)`**, **`Y2图例 (X2)`**, and **`Y3图例 (X3)`** (`-0.50 ~ 1.50`) to prevent multi-axis legend overlap; click **`重置 (0, 0.3, 0.7)`** to restore defaults.
- **显示图例 (Show Legend)**: Toggle button for showing/hiding all legends.
- **标记尺寸 (Marker Size)**: Marker size in points (pt) when a non-empty marker is selected.
- **标记间隔 (Marker Interval)**: Subsampling stride (`markevery`, e.g., `10` draws one marker every 10 points) to avoid cluttered markers on high-rate data.
- **重置配置 (Reset Config)**: Restores all `绘图配置` fields to defaults.
- **图例字体 (Legend/Plot Font)**: Base font family for legends, axis labels, and ticks (10 families including `Microsoft YaHei`, `SimHei`, `SimSun`, `Arial`, `Times New Roman`, etc., with automatic CJK fallback).
- **图例列数 (Legend Columns)**: Number of columns (`1 ~ 5`) inside each legend box.
- **图例字号 (Legend Font Size)**: Legend font size in points (pt).
- **轴线宽度 (Spine/Tick Width)**: Axis border and tick line width (`0.5 ~ 5.0` pt).
- **曲线宽度 (Line Width)**: Curve stroke width (`0.5 ~ 5.0` pt).
- **轴线字号 (Axis Font Size)**: Axis title and tick label font size in points (pt).
- **Y1 / Y2 / Y3 线型 (Line Style)**: Independent line styles (`实线`, `虚线`, `点划线`, `点线`, etc.; defaults: solid / dashed / dash-dot).
- **Y1 / Y2 / Y3 标记 (Marker Style)**: Independent marker symbols (default `无`).
- **Y1 / Y2 / Y3 配色 (Color Palette)**: Independent colormaps per axis (25-color `Default` plus `Tab10`, `Tab20`, `Set1`–`Set3`, `Paired`, `Dark2`, `Accent`, `Pastel1`–`Pastel2` — 11 palettes total).

### Advanced Configuration
Collapsed by default; fine-tunes multi-axis canvas margins, window proportions, UI font, and canvas theme, persisted to `settings.json` via **`保存设置`**:

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207150644294.png" width="80%" alt="Advanced Configuration Panel" />
  <br />
  <em>Figure 24: Advanced Configuration Panel</em>
</p>

- **左侧边距 (`倍数` / `最小像素` / `最小比例`)**: Dynamically computes left margin as `max(axis_font_size * mult, min_px)` while honoring `min_pct` of canvas width to prevent Y1 label clipping.
- **Y3 右边距 (`倍数` / `最小像素` / `最大比例`)**: Controls right margin when Y1+Y2+Y3 are all active; `最大比例` caps the right plot boundary (e.g., `0.8` = 80% of canvas width).
- **Y2 右边距 (`倍数` / `最小像素` / `最大比例`)**: Right margin rule when Y1+Y2 are active.
- **Y1 右边距 (`倍数` / `最小像素` / `最大比例`)**: Right margin rule when only Y1 is active.
- **面板字体 / 面板字号**: Left control-panel UI font family and size (`10 ~ 18` px).
- **面板宽度**: Initial left control-panel width (px), synced with splitter dragging.
- **画布宽度**: Initial right Matplotlib canvas width (px).
- **画布背景**: Canvas background theme (`默认(白色)`, `灰色`, `黑色`); dark backgrounds automatically invert axis spines, ticks, and labels to high-contrast light text.
- **标题间距**: Distance (`labelpad`, pt) between axis titles and tick labels.
- **窗口高度比例**: Main window height as a fraction of available screen height (e.g., `0.88`).
- **默认设置**: Resets all advanced parameters to built-in defaults.
- **保存设置**: Persists current advanced settings to `settings.json` for automatic restoration on next launch.

---

## 6. Project Directory Structure

```text
DataPlot_QT/
├── DataPlot_main.py                   # Application entry point (high-DPI, encoding & patches)
├── DataPlot_app_gui.py                # Main window controller, General import & Mixin assembly
├── DataPlot_data_loader.py            # Polars/Pandas loaders & csv2xlsx converter
├── DataPlot_battery_math.py           # Cycle slicing, capacity integration & dQ/dV math
├── DataPlot_plot_engine.py            # Matplotlib multi-axis renderer & 5 digital filters
├── DataPlot_excel_exporter.py         # Regular & cycle-comparison cleaned Excel export
├── DataPlot_settings_manager.py       # settings.json persistence manager
├── DataPlot_simulation.py             # 3-category Simulation nav & 1D TR GUI panel
├── DataPlot_identification_engine.py  # 1D TR multi-core PSO & ARC identification workers
├── DataPlot_optimization_core.py      # Pure-NumPy optimization library (PSO / Nelder-Mead / RK45)
├── DataPlot_fvm3d_engine.py           # 3D FVM transient heat conduction solver
├── DataPlot_fvm3d_post.py             # 3D CAE contour post-processing, fonts & VTK export
├── DataPlot_fvm3d_gui.py              # 3D FVM GUI panel & animation exporter
├── DataPlot_peukert_engine.py         # Pure-NumPy Peukert & Arrhenius full-temp engine
├── DataPlot_peukert_gui.py            # Peukert capacity modeling GUI panel
├── Peukert_Eq.svg                     # Vector equation diagram for Peukert panel
├── DataPlot_Build_DataPlot_Setup.py   # One-click PyInstaller + Inno Setup build script
├── DataPlot_gui_exe.py                # PyInstaller build specification
└── setup.iss                          # Inno Setup installer configuration
```

---

## 7. Running from Source & Packaging

### Run from Source
```bash
# 1. Install dependencies (Python 3.10+, 3.12 recommended)
pip install PySide6 numpy pandas matplotlib openpyxl xlsxwriter polars python-calamine scipy

# 2. Launch DataPlot
python DataPlot_main.py
```

### One-Click Windows Installer Build
```powershell
python DataPlot_Build_DataPlot_Setup.py
```
Automatically synchronizes the version number, builds the portable folder `dist/DataPlot/` via PyInstaller, and compiles `installer_output/DataPlot_Setup.exe` via Inno Setup.

### Pre-Built Releases
- Download the latest Windows installer or portable archive from GitHub [Releases](https://github.com/Wolframscs/DataPlot/releases).
