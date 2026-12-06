# DataPlot — 电池数据可视化、热失控仿真与容量建模平台

> **[简体中文](README.md) | [English](README_EN.md)**

**DataPlot** 是一款基于 **PySide6 (Qt6)**、**Matplotlib** 与 **纯 NumPy / Polars** 构建的高性能桌面工程软件，面向锂离子电池测试数据处理与电化学—热仿真研发，一站式集成四大主工作模式：

| 主工作模式          | 核心子功能                                                                                                                                                                                                                                                 | 典型工程应用                                       |
| :------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------- |
| **FLOEFD**     | 智能过滤重复时间列与注释头、图例清洗、最多 3 独立 Y 轴绘图、一键清洗导出                                                                                                                                                                                                               | 热流仿真结果后处理、多测点温升曲线对比                          |
| **GENERAL**    | 任意 CSV/Excel 载入、多 Sheet 合并、三 Y 轴独立 X 轴绑定、Polars 极速 `csv2xlsx`                                                                                                                                                                                         | 通用测试台架数据清洗、百万行级大文件转 Excel                    |
| **BATTERY**    | 自动通道映射、比例因子换算、工步/循环/时间筛选、多循环对比、**dQ/dV & dV/dQ**（3 种求导模式 + 5 种滤波算法）                                                                                                                                                                                   | 蓝电/新威/Arbin 充放电老化分析、氧化还原相变峰识别                |
| **SIMULATION** | 1. **1D 热失控仿真计算**（自适应子步多反应 FVM）<br>2. **1D TR 多步动力学并行 PSO 参数辨识**<br>3. **ARC 绝热热失控集总动力学参数辨识**（PSO + Nelder-Mead）<br>4. **3D FVM 瞬态导热仿真**（正交各向异性、六面独立边界、4 种热源、CAE 3D 云图与 VTK 导出）<br>5. **Peukert 全温域放电容量估计与参数辨识**（纯 NumPy 求解、物理内阻反演、全温域留一交叉验证、多工况矩阵预测） | 热失控机理建模与实验对标、3D 电芯瞬态温场仿真、宽温宽倍率可用容量建模与 BMS 标定 |

---

## 一、选项卡 — SIMULATION（仿真计算与参数辨识）

`SIMULATION` 模式集成了电池热安全与容量建模的五大核心引擎，全部内置纯 NumPy 数值求解与优化算法，支持后台多线程/多进程计算与安全中止。

### 1.1 1D 热失控仿真计算（1D TR Simulation）

面向大面加热膜恒功率加热触发锂离子电池热失控的一维有限体积法（1D FVM）仿真，基于多反应自催化阿伦尼乌斯动力学方程：

$$\frac{\mathrm{d}c_k}{\mathrm{d}t} = -A_k \exp\!\left(-\frac{E_{a,k}}{RT}\right) c_k^{n_k}(1 - c_k)^{m_k}$$

- **$k$**：副反应编号（如 SEI 分解、负极-电解液反应、粘结剂反应、正极-电解液反应等），支持自由添加/删除反应，并支持直接从 Excel 复制粘贴参数表；
- **$c_k \in [0, 1]$**：第 $k$ 个副反应的无量纲归一化剩余浓度（初始为 `1.0`，反应耗尽为 `0.0`）；
- **$A_k\ (\mathrm{s^{-1}})$、$E_{a,k}\ (\mathrm{J/mol})$、$H_k\ (\mathrm{J/g})$**：指前因子、表观活化能与反应焓；
- **$n_k, m_k$**：反应级数与自催化指数（当 $m_k = 0$ 时退化为经典 $n$ 级非催化热分解方程）；
- **自适应子步与后处理**：支持按浓度容差与温升容差自动加密时间子步，实时展示核心指标概览卡片（最高温度、热失控触发时刻、最大温升速率等），内置 11 种视图（综合演化图、各反应速率/产热曲线、关键时刻厚度剖面、18 种色谱时空云图）与完整矩阵 Excel 导出。

| ![1D 热失控仿真主界面](docs/images/ui_sim_1dtr.png) |
| :---: |
| *图 1：1D 热失控仿真计算主界面（物性与控制参数面板 + 6 子图综合演化曲线）* |

| ![1D 热失控温度时空云图](docs/images/ui_sim_1dtr_contour.png) |
| :---: |
| *图 2：1D 热失控厚度方向温度时空云图（支持 18 种色谱独立切换与记忆）* |

### 1.2 1D TR 动力学参数辨识（1D TR Multi-Reaction）
- **实验数据对标**：导入 `时间 - 实测温度 - 环境温度（可选）` 格式的 `.xlsx` / `.csv` 文件，支持选择厚度方向对齐测点（全域均温、加热面 $z=0$、$L/4$、中心 $L/2$、$3L/4$、背火面 $z=L$）及独立辨识截止时间；
- **内置多核并行 PSO 算法**：可在控制参数面板设置并行核数、种群规模与迭代次数，并在 17 列动力学参数表中为每个反应的 $A, E_a, H, n, m$ 独立配置搜索上下限（$m_k$ 默认置 `0` 不辨识）；
- **一键闭环仿真**：辨识完成后自动绘制仿真—实验对标曲线并输出最优参数，点击 **`导入仿真计算`** 即可直接回填至 1D 正向仿真面板开展其他工况预测。

![1D TR 动力学参数辨识界面](docs/images/ui_sim_tr_ident.png)
*图 3：1D 热失控多步动力学多核 PSO 参数辨识界面*

### 1.3 ARC 绝热热失控动力学参数辨识（ARC 1-Equation）
- 专用于基于绝热量热仪（ARC）实测 `时间 - 温升` 曲线辨识集总一方程热失控动力学参数（与主流 CFD 软件中的一方程热失控模型一致）：
$$\frac{\mathrm{d}c}{\mathrm{d}t} = -A \exp\!\left(-\frac{E_a}{RT}\right) c^n (1 - c)^m$$
- **参数配置**：支持手动设定自产热起始温度、热失控最高温度、电芯密度、比热容及数据末端时间**延长因子**（默认 `1.35`，强化对最高温平台的贴合度）；
- **三种优化策略**：纯 PSO 全局搜索（无初值依赖）、纯 Nelder-Mead 单纯形法（基于初值精细优化）、**PSO + Nelder-Mead 混合策略**；对指前因子与活化能采用对数空间 $\ln(A), \ln(E_a)$ 搜索消除数量级差异，辨识结果同样支持一键导入 1D 正向仿真。

![ARC 绝热热失控参数辨识界面](docs/images/ui_sim_arc.png)
*图 4：ARC 绝热热失控动力学参数辨识界面*

### 1.4 3D 瞬态导热仿真（3D FVM Thermal）
- **物理建模能力**：正交各向异性导热系数 $(k_x, k_y, k_z)$、六表面独立边界条件（对流 `convection` / 恒温 `temperature` / 恒热流 `heat_flux` / 绝热 `adiabatic`）、4 种产热热源模式（功率表插值 / 恒定总功率 / 时间函数 / 温度函数）；
- **高效无矩阵求解**：内置纯 NumPy 7 点模板 Jacobi-PCG 迭代求解器（兼容可选 SciPy 稀疏求解器）与时间隐式权重（Crank-Nicolson / Backward Euler）；
- **CAE 级 3D 后处理**：支持 3D 外表面云图、内部正交剖切面、厚度中面等温线、六表面展平云图、时间滑块回放，以及统计数据 Excel 与 ParaView `.vtk` 三维温度场导出。
![3D FVM 瞬态导热仿真界面](docs/images/ui_sim_fvm3d.png)
*图 5：3D FVM 瞬态导热仿真主界面与 CAE 3D 外表面/正交剖切/中面等温线云图*

### 1.5 Peukert 全温域放电容量估计（Peukert & Arrhenius）
- **纯 NumPy 盒约束阻尼 LM 求解器**：零 SciPy 依赖，内置活动集边界投影与尺度无关倍率搜索边界，兼容小容量圆柱电芯至 280+ Ah 大容量储能电芯；
- **极简输入与一键配置管理**：无需导入海量原始充放电曲线，仅需整理 3~7 列的轻量级汇总表（`T/℃`、`C_rate` 或 `I/A`、`Cap/Ah` 及可选电压列），支持 Excel `Ctrl+V` 直接粘贴、下载标准模板、单条低倍率曲线拟合弛豫电压，以及 `.json` 配置文件一键保存/恢复；
- **全温域建模与批量预测**：
  - 单温对比：经典 / 广义 / 改进广义 Peukert 三方程对比与物理内阻 $R_{\text{inv}}$ / 极化常数 $K_{\text{inv}}$ 反演；
  - 全温域耦合：温度相关性拟合 + Arrhenius 特征电流耦合 + 留一温度交叉验证（LOTO）；
  - 批量预测：支持以顿号 `、` 分隔输入多温度 × 多倍率/电流矩阵预测并导出独立 `.xlsx`；
  - 宽表导出：一键导出带 `Summary` 逐列释义目录、括号标准单位列名及**按温度空列分隔宽表绘图数据**的完整 `.xlsx` 工作簿。

| ![Peukert 主界面](docs/images/peukert_main_overview.png) |
| :---: |
| *图 6：Peukert 全温域放电容量估计主界面（矢量核心方程卡片 + 精简输入表 + 2×2 对比矩阵）* |

| ![Peukert 全温域交叉验证矩阵](docs/images/peukert_view_loto.png) | ![Peukert 全温域耦合曲线族](docs/images/peukert_view_coupled.png) |
| :---: | :---: |
| *图 7：Arrhenius 全温域留一法交叉验证矩阵* | *图 8：全温域耦合模型多温度预测曲线族（双列对齐图例）* |

---

## 二、选项卡 — FLOEFD（热流仿真数据处理）
专用于处理流体/热仿真软件（如 FLOEFD）直接导出的原始 `.xlsx` / `.csv` 数据：
- **智能列清洗**：自动识别并去除文件前部非数据注释行（`SKIP`）、全空行（`NULL`）以及多余的重复时间列（仅保留首列时间），支持点击 **`清洗`** 导出干净的新 Excel 文件；
- **三 Y 轴多变量绘图**：同屏支持左 Y1 轴、右 Y2 轴与右 Y3 轴独立绘制 3 类不同量纲物理量，自动清洗图例中的“温度”后缀；
- **高效列选择与重命名**：通道列表支持按住鼠标左键拖动多选（自动跳过筛选隐藏项），右键支持单列/批量递增重命名（如 `P#1, P#2, ...`）。

![FLOEFD 模式主界面](docs/images/ui_floefd.png)
*图 9：FLOEFD 热仿真数据载入与多通道温升曲线绘制界面*

---

## 三、选项卡 — GENERAL（通用数据可视化与极速格式转换）

面向任意格式的通用实验台架 `.xlsx` / `.csv` 测试数据：
- **多 Sheet 合并载入**：当单个工作簿的数据因超过 Excel 104 万行上限而被拆分到多个 Sheet 时，点击 **`多选...`** 可勾选多个结构一致的 Sheet 一键拼接合并；
- **三 Y 轴独立 X 轴绑定**：支持为 Y1、Y2、Y3 分别指定不同的 X 轴列，轻松应对采样频率或起始时刻不一致的多源数据；
- **极速 `csv2xlsx` 转换器**：基于 Polars 流式批读取与 `xlsxwriter` 常驻内存模式，数百万行 GB 级 CSV 文件可在数秒内低内存转换为 Excel 并自动分表；
- **完整列名保留**：GENERAL 模式保留原始列名后缀（如 `负极温度-1.0mΩ`）不做截断。

![GENERAL 模式主界面](docs/images/ui_general.png)
*图 10：GENERAL 通用表格数据可视化界面*

---

## 四、选项卡 — BATTERY（电池测试数据与微分分析）

专用于蓝电、新威、Arbin 等电池充放电测试设备导出数据的深度分析：

### 4.1 电池数据配置与筛选
- **自动通道映射**：载入后智能识别循环列、工步列、时间列、电压列、电流列；
- **单位比例因子**：默认电压为 `V`、电流为 `A`；若原始数据为 `mV` / `mA`，填入 `0.001` 即可自动换算；
- **多维精准筛选**：支持按循环号、工步号以及时间区间（如 `0-3600` 秒）切片筛选，并自动重算相对工步时间（从 `0` 开始）。

### 4.2 多循环对比与 dQ/dV、dV/dQ 微分分析
- **循环对比配置**：支持输入灵活的循环区间（如 `1, max, 10` 或 `2, 5, 10`）、设置时间步长与 CC 充电极性（正/负），支持以容量、循环时间、Index 或电压为横轴横向对比；
- **3 种求导防奇异模式**：针对平台期电压重复导致的 $\Delta Q / \Delta V \to \pm\infty$ 毛刺问题，提供：
  - **去重模式**：`np.unique` 去重排序 $\rightarrow$ 均匀电压网格重采样 $\rightarrow$ 线性插值重构 $Q(V_{\text{grid}})$ $\rightarrow$ 中心差分梯度；
  - **原始模式**：在原始采样点上直接做梯度差分，保留真实跳变；
  - **对比模式**：同图叠加虚线（去重重采样）与实线（原始微商）便于评估噪声影响；
- **5 种内置滤波算法**：
  1. **Savitzky-Golay (S-G) 滤波**（推荐首选，最大限度保留相变峰位、峰高与峰面积）；
  2. **高斯滤波**（平滑宽泛固溶体相变区）；
  3. **移动平均滤波**（低开销快速平滑）；
  4. **中值滤波**（强力剔除孤立脉冲飞点）；
  5. **指数平滑**（保留最新趋势响应）。

![BATTERY 模式主界面](docs/images/ui_battery.png)
*图 11：BATTERY 电池测试数据载入、通道映射与波形绘制界面*

---

## 五、通用绘图与高级配置

- **坐标轴范围与显隐控制**：可为 X 轴及 Y1/Y2/Y3 独立设定 `Min` / `Max` 与标题，并单独控制轴标题显隐；
- **实时图例滑块微调**：拖动图例水平位置滑块即可实时调整三轴图例排布，彻底避免多轴图例重叠；
- **配置持久化与高 DPI 适配**：画布背景、字体字号、面板宽度、边距参数均自动持久化至 `settings.json`，原生支持 4K/高分屏清晰渲染。

---

## 六、项目目录结构

```text
DataPlot_QT/
├── DataPlot_main.py                   # 程序入口（高 DPI 适配、编码与补丁初始化）
├── DataPlot_app_gui.py                # 主窗口控制器与 Mixin 组合装配
├── DataPlot_data_loader.py            # Polars/Pandas 多引擎载入与极速 csv2xlsx
├── DataPlot_battery_math.py           # 电池循环切片、容量积分与 dQ/dV 计算
├── DataPlot_plot_engine.py            # Matplotlib 多轴绘图与 5 种滤波引擎
├── DataPlot_excel_exporter.py         # 常规与循环对比清洗数据导出
├── DataPlot_settings_manager.py       # settings.json 配置持久化管理
├── DataPlot_simulation.py             # 1D 热失控仿真与参数辨识 GUI 面板
├── DataPlot_identification_engine.py  # 1D TR 多核 PSO 与 ARC 辨识后台引擎
├── DataPlot_optimization_core.py      # 纯 NumPy 优化库（PSO / Nelder-Mead / RK45）
├── DataPlot_fvm3d_engine.py           # 3D FVM 瞬态导热求解器引擎
├── DataPlot_fvm3d_post.py             # 3D CAE 云图后处理与 VTK 导出
├── DataPlot_fvm3d_gui.py              # 3D FVM 仿真 GUI 面板
├── DataPlot_peukert_engine.py         # 纯 NumPy Peukert & Arrhenius 全温域辨识引擎
├── DataPlot_peukert_gui.py            # Peukert 全温域容量估计 GUI 面板
├── Peukert_Eq.svg                     # Peukert 核心方程矢量图
├── Peukert_Input_Example_LFP.csv      # Peukert 精简输入格式测试案例
├── docs/
│   ├── DataPlot_Peukert_Guide.md      # Peukert 模块专题使用指南与理论解析
│   └── images/                        # 全模块最新版高清软件界面截图
├── Build_DataPlot_Setup.py            # PyInstaller + Inno Setup 一键打包脚本
├── DataPlot_gui_exe.py                # PyInstaller 编译配置
└── setup.iss                          # Inno Setup 安装包配置
```

---

## 七、源码运行与一键打包

### 源码运行
```bash
# 1. 安装依赖（Python 3.10+，推荐 3.12）
pip install PySide6 numpy pandas matplotlib openpyxl xlsxwriter polars python-calamine scipy

# 2. 启动软件
python DataPlot_main.py
```

### Windows 一键打包安装包
```powershell
python Build_DataPlot_Setup.py
```
自动同步版本号、调用 PyInstaller 生成绿色版 `dist/DataPlot/`，并调用 Inno Setup 编译生成安装程序 `installer_output/DataPlot_Setup.exe`。

### 预编译版本下载
- 前往 GitHub [Releases](https://github.com/Wolframscs/DataPlot/releases) 下载最新 Windows 安装版或免安装压缩包。







