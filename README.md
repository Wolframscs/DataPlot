# DataPlot — 电池数据可视化与仿真建模平台

> **[简体中文](README.md) | [English](README_EN.md)**

**DataPlot** 是一款基于 **PySide6 (Qt6)**、**Matplotlib** 与 **NumPy / Polars** 构建的桌面工程数据处理与仿真软件，面向锂离子电池测试数据可视化、电化学—热仿真及容量建模，目前包含四大工作模式：

| 主工作模式 | 核心子功能 | 典型工程应用 |
| :---: | :--- | :--- |
| **FLOEFD** | 过滤 FLOEFD 原始导出 `.xlsx` 文件中的重复时间列与注释头、图例后缀清洗、最多 3 独立 Y 轴绘图、数据清洗导出 | 热流仿真结果后处理、多测点温升曲线对比 |
| **GENERAL** | 通用 CSV/Excel 载入、多 Sheet 合并、三 Y 轴独立 X 轴绑定、正向/反向筛选（`!关键词`）、仿真曲线导入与视图快捷切换、基于 Polars 的 `csv2xlsx` 转换 | 通用测试台架数据整理、大体积 CSV 转 Excel、仿真与实验曲线二次定制绘图 |
| **BATTERY** | 自动通道映射、单位比例换算、工步/循环/时间筛选、多循环对比、**dQ/dV & dV/dQ**（3 种求导模式 + 5 种滤波算法） | 蓝电/新威/Arbin 充放电测试数据绘图、循环对比与微分分析 |
| **SIMULATION** | • **0D 统计模型**：Peukert 全温域放电容量估计、物理内阻反演与全温域交叉验证<br>• **1D 热失控**：1D 多反应热失控仿真、1D 多核 PSO 动力学辨识、ARC 绝热一方程辨识<br>• **3D 热仿真**：3D FVM 正交各向异性瞬态导热仿真、三维云图后处理、动画与 VTK 导出 | 宽温宽倍率可用容量建模、热失控机理建模与实验对标、3D 电芯瞬态温场仿真 |

---

## 一、选项卡 — SIMULATION（仿真计算与参数辨识）

`SIMULATION` 模式按物理维度划分为 **`0D 统计模型`**、**`1D 热失控`** 与 **`3D 热仿真`** 三大模块，内置纯 NumPy 数值求解与优化算法，支持后台多线程/多进程计算、安全中止，以及与 `GENERAL` 绘图工作台的数据联动。

---

### `0D 统计模型` — Peukert 全温域放电容量估计（Peukert & Arrhenius）

面向宽温域、宽倍率条件下的锂离子电池可用放电容量建模与预测：

- **三模型同图对比与物理参数反演**：同步拟合经典 Peukert（$C = A/i^n$）、广义 Peukert（$C = C_m / [1 + (i/i_0)^n]$）与改进广义 Peukert（含极限短路电流 $i_1$）方程，并结合电压参数反演等效直流内阻 $R_{\text{inv}}$ 与极化常数 $K_{\text{inv}}$；
- **纯 NumPy 盒约束阻尼 LM 求解器**：零 SciPy 依赖，内置活动集边界投影与尺度无关倍率搜索边界，兼容小容量圆柱电芯至 280+ Ah 大容量储能电芯；
- **Arrhenius 全温域耦合与 LOTO 交叉验证**：通过低倍率温度相关性拟合与 Arrhenius 特征电流耦合建立全温域连续预测模型，自动执行留一温度交叉验证（Leave-One-Temperature-Out, LOTO）量化外推精度；
- **极简汇总输入与多工况矩阵预测**：仅需 3~7 列汇总表（`T/℃`、`C_rate` 或 `I/A`、`Cap/Ah` 及可选电压列），支持 Excel 粘贴、弛豫电压拟合、JSON 配置保存/复用、多温度 × 多倍率批量容量预测及带 `Summary` 释义目录的宽表 `.xlsx` 导出；
- **可视化定制与二次绘图**：内置 5 类分析视图，支持统一字体、统一/分项字号实时调节，并可将各视图曲线导入 `GENERAL` 面板开展自定义排版。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753755.png" width="90%" alt="Peukert 主界面" />
  <br />
  <em>图 1：0D 统计模型 — Peukert 全温域放电容量估计主界面（矢量核心方程 + 精简输入表 + 2×2 对比矩阵）</em>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207120155538.png" width="48%" alt="Arrhenius LOTO 交叉验证矩阵" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207120208960.png" width="48%" alt="全温域耦合曲线族" />
  <br />
  <em>图 2（左）：Arrhenius 全温域留一法交叉验证矩阵　|　图 3（右）：全温域耦合模型多温度预测曲线族</em>
</p>

---

### `1D 热失控` — 1D 仿真与动力学参数辨识

在 **`1D 热失控`** 分类下通过 `子模型选择` 下拉框切换三大热失控引擎：

#### 1D 热失控仿真计算（1D TR Simulation）
面向大面加热膜恒功率加热触发锂离子电池热失控的一维有限体积法（1D FVM）仿真，基于多反应自催化阿伦尼乌斯动力学方程：

$$\frac{\mathrm{d}c_k}{\mathrm{d}t} = -A_k \exp\!\left(-\frac{E_{a,k}}{RT}\right) c_k^{n_k}(1 - c_k)^{m_k}$$

- **$k$**：副反应编号（如 SEI 分解、负极-电解液反应、粘结剂反应、正极-电解液反应等），支持自由增删反应及 Excel 复制粘贴参数表；
- **$c_k \in [0, 1]$**：第 $k$ 个副反应的无量纲归一化剩余浓度（初始 `1.0`，耗尽 `0.0`）；
- **$A_k\ (\mathrm{s^{-1}})$、$E_{a,k}\ (\mathrm{J/mol})$、$H_k\ (\mathrm{J/g})$、$n_k, m_k$**：指前因子、表观活化能、反应焓、反应级数与自催化指数；
- **自适应子步求解与多维可视化**：按浓度与温升容差自动加密时间子步以兼顾刚性剧烈放热期的数值稳定性，实时输出核心指标概览（最高温度、触发时刻、最大温升速率等），内置 11 种视图（综合演化图、各反应速率/产热曲线、关键时刻厚度剖面、18 种色谱时空云图）与完整矩阵 Excel 导出。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753756.png" width="90%" alt="1D 热失控仿真主界面" />
  <br />
  <em>图 4：1D 热失控仿真计算主界面（物性与控制参数面板 + 6 子图综合演化曲线）</em>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753757.png" width="90%" alt="1D 热失控温度时空云图" />
  <br />
  <em>图 5：1D 热失控厚度方向温度时空云图（支持 18 种色谱独立切换与记忆）</em>
</p>

#### 1D TR 动力学参数辨识（1D TR Multi-Reaction）
- **实验数据对标**：导入 `时间 - 实测温度 - 环境温度（可选）` 格式的 `.xlsx` / `.csv` 文件，支持选择厚度方向对齐测点（全域均温、加热面 $z=0$、$L/4$、中心 $L/2$、$3L/4$、背火面 $z=L$）及独立辨识截止时间；
- **内置多核并行 PSO 算法**：可配置并行核数、种群规模与迭代次数，并在 17 列动力学参数表中为每个反应的 $A, E_a, H, n, m$ 独立配置搜索上下限（$m_k$ 默认置 `0`）；
- **辨识结果回填与正向仿真**：辨识完成后自动回填最优参数并绘制仿真—实验对标曲线，点击 **`导入仿真计算`** 可切换至 1D 正向仿真面板开展多工况预测。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207150644292.png" width="90%" alt="1D TR 动力学参数辨识界面" />
  <br />
  <em>图 6：1D 热失控多步动力学多核 PSO 参数辨识界面</em>
</p>

#### ARC 绝热热失控动力学参数辨识（ARC 1-Equation）
- 用于基于绝热量热仪（ARC）实测 `时间 - 温升` 曲线辨识集总一方程热失控动力学参数（与主流 CFD 软件一方程模型一致）：

$$\frac{\mathrm{d}c}{\mathrm{d}t} = -A \exp\!\left(-\frac{E_a}{RT}\right) c^n (1 - c)^m$$

- **参数配置与优化策略**：支持自产热起始温度、热失控最高温度、电芯物性及数据末端**延长因子**（默认 `1.35`）；提供纯 PSO、纯 Nelder-Mead 与 **PSO + Nelder-Mead 混合策略**，在对数空间 $\ln(A), \ln(E_a)$ 搜索消除数量级差异，结果支持导入 1D 正向仿真。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753758.png" width="90%" alt="ARC 绝热热失控参数辨识界面" />
  <br />
  <em>图 7：ARC 绝热热失控动力学参数辨识界面</em>
</p>

---

### `3D 热仿真` — 3D 瞬态导热仿真（3D FVM Thermal）

面向方形/软包电芯三维瞬态传热分析的单元中心有限体积法（3D FVM）求解器，离散求解正交各向异性瞬态导热偏微分方程：

$$\rho c_p \frac{\partial T}{\partial t} = \frac{\partial}{\partial x}\!\left(k_x \frac{\partial T}{\partial x}\right) + \frac{\partial}{\partial y}\!\left(k_y \frac{\partial T}{\partial y}\right) + \frac{\partial}{\partial z}\!\left(k_z \frac{\partial T}{\partial z}\right) + q_v(t, T)$$

- **物理建模与边界条件**：支持正交各向异性导热 $(k_x, k_y, k_z)$、六表面独立边界条件（对流 `Convection` / 恒温 `Temperature` / 恒热流 `Heat_Flux` / 绝热 `Adiabatic`），以及 4 种产热热源模式（恒定总功率、功率时间表、时间函数式 $Q_h(t)$、温度函数式 $Q_h(T)$ 预测-校正）；
- **无矩阵求解引擎**：内置纯 NumPy 无矩阵 7 点模板 Jacobi-PCG 迭代求解器（同时兼容可选 SciPy 稀疏直接求解），支持 $\theta$ 法时间积分（Crank-Nicolson / Backward Euler）与可选自适应时间步长；
- **三维后处理与动态分析**：
  - **4 类视图**：`1D 实体温度曲线`（温度/产热功率与温差双联曲线，支持沿时间轴**拖动竖直游标**实时读取任意时刻数值）、`2D 表面温度云图`（六表面 2×3 展开）、`3D 实体温度云图`（连续平滑外表面云图，支持网格线与 3D 刻度显隐切换）、`3D 实体/正交剖切云图`（外表面 + 内部三正交剖切面 + 厚度中面等温线三联图）；
  - **极值色标与字号定制**：色标上下端集成 $T_{\max}$、$T_{\min}$ 与 $\Delta T$ 极值标注，支持 9 种中英文字体及统一/分项字号实时刷新；
  - **瞬态动画与多格式导出**：支持快照循环回放、**MP4 / GIF** 瞬态演化动画导出、统计数据 Excel、ParaView `.vtk` 三维温度场、Markdown 分析报告，以及导入 `GENERAL` 面板进行曲线精修。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753759.png" width="90%" alt="3D FVM 瞬态导热仿真界面" />
  <br />
  <em>图 8：3D 热仿真主界面与 CAE 3D 外表面 / 内部正交剖切 / 中面等温线三联云图</em>
</p>

---

## 二、选项卡 — FLOEFD（热流体仿真数据处理）

可用于热流体仿真软件 **FLOEFD** 直接导出的原始 `.xlsx` 数据的清洗、处理、分析与多轴曲线绘制。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207135433699.png" width="90%" alt="FLOEFD 主界面" />
  <br />
  <em>图 9：FLOEFD 模式主界面</em>
</p>

### 输入配置与数据清洗
- **`文件路径`**：点击 **`浏览`** 选择 FLOEFD 导出的 `.xlsx` 文件后，程序会优先自动选中名称包含 `数据` 或 `data`（不区分大小写，如 `图 数据`、`Plot Data`）的 Sheet；若均不匹配，则默认选中第一个 Sheet。
- **`IniRow` / `SKIP` / `NULL` / `上限`（默认解析参数）**：切换至 `FLOEFD` 模式时，自动预设 `IniRow = 1`（从第 `IniRow` 行开始计数）、`SKIP = 3`（跳过表头前 1~3 行非数据注释）、`NULL = 8`（跳过数据起始冗余 5~12 行），也可按实际导出模板手动微调；`上限` 控制单次绘图最大降采样点数。
- **`清洗`（列清洗与导出）**：
  - 读取或点击 **`清洗`** 时，自动剔除文件前部注释行、全空行以及 FLOEFD 导出表格中各测点之间重复插入的时间列（仅保留首列 `Time`）；
  - 对于含“温度”字样的目标列（如 `卷芯最小值 温度（固体） 1`、`卷芯平均值 温度（固体） 2`），自动截断“温度”及后续字符（清洗为 `卷芯最小值`、`卷芯平均值`），若出现重名则自动追加 `_2`、`_3` 防覆盖；对于其他非温度目标列，则自动去除括号内的介质/单位注释并保留空格分隔的末尾序号；全部数据转换为纯数值表；
  - 清洗结果自动保存至原文件同目录，命名为 `<原文件名>_Post_YYYYMMDD_HHMMSS.xlsx`（保留原文件名并附加时间戳，避免覆盖），同时载入内存可直接绘图。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207141415841.png" width="90%" alt="FLOEFD 清洗前格式" />
  <br />
  <em>图 10：FLOEFD 清洗前格式（原始文件）</em>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753762.png" width="90%" alt="FLOEFD 清洗后格式" />
  <br />
  <em>图 11：FLOEFD 清洗后格式（清洗后文件）</em>
</p>

### 三 Y 轴多变量绘图
- 同屏支持左 `Y1` 轴、右 `Y2` 轴与右 `Y3` 轴独立绘制 3 类不同量纲的物理量（例如温度、热流密度、产热功率或压降），各轴可独立设定纵轴范围、标题、线型、标记与配色。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207141622117.png" width="90%" alt="FLOEFD 三 Y 轴绘图" />
  <br />
  <em>图 12：FLOEFD 多通道与三 Y 轴绘图效果</em>
</p>

### 列选择、筛选与批量重命名
- **拖动多选与筛选**：Y1/Y2/Y3 通道列表支持按住鼠标左键连续拖动多选、拖动反选与回拉撤销（自动跳过被筛选隐藏的列）；上方筛选框支持关键词过滤与 `!关键词` 反向排除；
- **右键单列与递增批量重命名**：在列表中选中单个或多个通道后右键可弹出重命名窗口，支持单列改名以及按前缀自动连续递增命名（如 `P#1, P#2, P#3, ...`），修改后列表与画布图例实时同步更新。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753764.png" width="48%" alt="重命名（连续递增）" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753765.png" width="48%" alt="重命名后绘图" />
  <br />
  <em>图 13（左）：右键连续递增重命名　|　图 14（右）：重命名后绘图效果</em>
</p>

---

## 三、选项卡 — GENERAL（通用数据可视化、仿真曲线导入与格式转换）

可用于任意结构化表格（`.xlsx` / `.csv`）数据的载入、绘图与格式转换，同时支持接收 `SIMULATION` 模块导出的曲线数据进行二次绘图与排版：

- **输入配置**：
  - `文件路径` / `表格名称`：选择 `.xlsx`、`.xls` 或 `.csv` 文件并指定读取的 Sheet；当单个工作簿的数据因行数拆分到多个结构一致的 Sheet 时，点击 **`多选...`** 可勾选多个 Sheet 纵向合并读取；
  - `IniRow` / `SKIP` / `NULL` / `上限`：分别控制表头起始行号、跳过表头前行数、跳过数据起始行数以及单次绘图最大降采样点数上限（默认 `100e4`），防止超大数据量导致绘图卡顿；
  - **`csv2xlsx` 转换**：基于 Polars 流式分块读取与 `xlsxwriter` 写入，将大体积 CSV 文件按内存受控方式转换为 `.xlsx` 工作簿，超过 Excel 单表行数限制时自动分 Sheet 保存。
- **仿真曲线导入与视图快捷切换**：从 `Peukert` 或 `3D 热仿真` 模块点击 **`导入绘图`** 后，软件自动切换至 `GENERAL` 并在 `绘图选项` 顶部显示 **`模式选择`** 与 **`绘图选择`** 下拉框；无需返回仿真模块即可直接切换不同仿真视图对应的曲线集合（如 Peukert 的单温矩阵、单温曲线、LOTO 矩阵、全温耦合曲线，或 3D 热仿真的温度/温差/全部 1D 演化曲线），并自动同步 X/Y1/Y2 默认选中列、坐标轴标题与范围。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753766.png" width="48%" alt="Peukert 导入绘图" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753767.png" width="48%" alt="导入至 GENERAL 面板" />
  <br />
  <em>图 15（左）：Peukert 计算完成后点击“导入绘图”　|　图 16（右）：自动导入 GENERAL 面板并显示视图快捷切换栏</em>
</p>

- **正向与反向多条件筛选**：Y1/Y2/Y3 列表上方的筛选框支持空格分隔的多条件过滤与 `!关键词`（兼容全角 `！`）反向排除。例如输入 `25 !Test` 仅保留列名中同时包含 `25` 且不包含 `Test` 的通道，便于在多组仿真或测试数据中快速定位目标曲线。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207112753768.png" width="85%" alt="GENERAL 反向筛选测试" />
  <br />
  <em>图 17：GENERAL 面板正向与 `!排除` 反向筛选示例</em>
</p>

- **三 Y 轴独立 X 轴与完整列名保留**：支持为 Y1、Y2、Y3 分别指定不同的横轴列（`X1`、`X2`、`X3`），适应采样频率或横轴变量不一致的多源数据；绘图时自动过滤各列中的 `NaN` 断点以保持曲线连续，且完整保留原始列名（不做后缀裁剪）。

---

## 四、选项卡 — BATTERY（电池测试数据绘图、对比与微分分析）

可用于蓝电、新威、Arbin 等电池充放电测试设备导出数据的绘图、对比与分析。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207105850194.png" width="90%" alt="BATTERY 主界面" />
  <br />
  <em>图 18：BATTERY 电池测试数据载入、通道映射与波形绘制界面</em>
</p>

### 输入配置
<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207142427640.png" width="60%" alt="BATTERY 输入配置" />
</p>

- **`文件路径` / `表格名称`**：选择 `.xlsx`、`.xls` 或 `.csv` 文件并指定读取的 Sheet；当单个工作簿的数据因行数拆分到多个结构一致的 Sheet 时，点击 **`多选...`** 可勾选多个 Sheet 纵向合并读取；
- **`IniRow` / `SKIP` / `NULL` / `上限`**：分别控制表头起始行号、跳过表头前行数、跳过数据起始行数以及单次绘图最大降采样点数上限（默认 `100e4`）；
- **`csv2xlsx` 转换**：基于 Polars 流式分块读取与 `xlsxwriter` 写入，将大体积 CSV 文件按内存受控方式转换为 `.xlsx` 工作簿，超过 Excel 单表行数限制时自动分 Sheet 保存。

### 电池数据配置
- **`电压列` / `电流列`**：读取数据后自动匹配（通过特征字符 `电压/Voltage`、`电流/Current`）对应通道，支持手动切换；用于常规波形绘制、累计容量积分以及 $\mathrm{d}Q/\mathrm{d}V$、$\mathrm{d}V/\mathrm{d}Q$ 计算；
- **`比例因子`（电压 / 电流）**：左框为电压系数，右框为电流系数（默认 `1 / 1`），用于将原始数据换算为 `V` 与 `A`。若原始单位为 `mV` 或 `mA`，填入 `0.001` 即可自动换算；
- **`循环列` / `工步列` / `时间列`**：分别指定表格中循环号、工步标识与时间列所在列标题；
- **`时间列` 支持格式与解析规则**：
  - **纯数值秒数**：如 `0`、`1.5`、`3600`；
  - **日期时间格式**：`datetime64` 或日期时间文本（如 `2026/04/03 22:43:11`、`2026-04-03 22:43:11.500`）；
  - **Excel 时间对象（`datetime.time`）**：自动换算为秒，当相邻时间突降超过 12 小时（43200 s）时自动识别跨午夜翻转并累加 86400 s；
  - **工程累计时长文本**：支持 `HH:MM:SS.ss`（兼容超过 24 小时的累计时长，如 `93:33:34.69`）与 `MM:SS.s`（如 `05:30.2`）；
  - 读取后自动生成以首个有效采样点为 0 s 的 `<时间列>_时间差(s)` 序列；按循环或工步筛选时自动生成各段归零的 `循环时间（计算）` 与 `工步时间（计算）`；
- **`循环筛选` / `工步筛选`**：按指定循环号或工步类型过滤显示数据；选 `全部` 时不执行该维度筛选；
- **`时间筛选`（`tmin ~ tmax` 与模式，单位：s）**：按循环或工步的持续时长过滤异常/目标循环（`工步筛选` 选定具体工步时，按各循环中该工步的持续时长判定；`工步筛选` 为 `全部` 时，按各循环总时长判定），含 4 种筛选模式：
  - `区间内`：保留 $t_{\min} \le \Delta t \le t_{\max}$ 的循环（常用于剔除未充放完整的短圈或异常长圈）；
  - `< tmin`：保留时长 $< t_{\min}$ 的循环；
  - `> tmax`：保留时长 $> t_{\max}$ 的循环；
  - `区间外`：反向筛选，保留时长落在 $[t_{\min}, t_{\max}]$ 之外的循环。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207143838175.png" width="48%" alt="时间筛选未开启" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207143838176.png" width="48%" alt="时间筛选开启" />
  <br />
  <em>图 19（左）：时间筛选未开启（含时长异常数据）　|　图 20（右）：时间筛选开启（已剔除时长异常数据）</em>
</p>

### 启用循环对比与绘制步骤

#### 绘制循环对比图步骤
1. 在 `BATTERY` 模式载入测试文件，在 `电池数据配置` 中核对电压、电流、循环、工步、时间列映射及比例因子；
2. 若仅对比特定充放电阶段（如恒流充电或恒流放电），在 `工步筛选` 中选定目标工步；
3. 勾选 **`启用循环对比`** 展开面板，配置 **`对比范围`**、**`循环X轴`** 及模式（`常规对比` / `dQ/dV` / `dV/dQ`）；
4. `常规对比` 模式下在 `Y1/Y2/Y3` 列表勾选目标物理量（`dQ/dV` 与 `dV/dQ` 自动计算微商曲线），点击 **`应用`** 或 **`绘制`** 即可同图叠加多圈对比曲线。

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207144716959.png" width="48%" alt="启用循环对比示意图" />
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207144716960.png" width="48%" alt="启用循环对比局部放大图" />
  <br />
  <em>图 21（左）：启用循环对比示意图　|　图 22（右）：启用循环对比局部放大图</em>
</p>

#### `启用循环对比` 面板参数说明
- **`对比范围`**：指定参与对比的循环号，支持两种语法：
  - 等步长区间：`起始, 结束, 步长`（如 `1, max, 10` 表示第 1 圈至最大圈每隔 10 圈取 1 圈，`max` 自动取数据最大循环号）；
  - 离散列表：逗号分隔指定圈号（如 `2, 5, 10, 50`）。
- **`步长(Time)`**：数据缺少时间列或按固定间隔积分容量时使用的默认时间步长（单位：s）。
- **`CC极性`（`正` / `负`）**：指定恒流充电电流的符号方向，用于区分充放电阶段及容量积分符号。
- **`滤波方式` / `窗口大小` / `SG阶数`**：设置曲线平滑算法及参数。`窗口大小` 为滑动窗口点数（Savitzky-Golay 与中值滤波自动调整为奇数），`SG阶数`（`2 / 3 / 4`）为 Savitzky-Golay 局部多项式阶次。
- **`循环X轴`**：指定循环对比横轴变量（可选 `容量（计算）`、`循环时间（计算）`、`工步时间（计算）`、`电压`、`Index` 等）；切换至 `dQ/dV` 时自动切至电压列，切换至 `dV/dQ` 时自动切至容量列。
- **`常规对比` / `dQ/dV` / `dV/dQ`**：切换多圈常规曲线对比、增量容量分析（ICA）或差分电压分析（DVA）。
- **`循环Y轴`（`Ymin` / `Ymax` / `标题` / `应用`）**：独立设定循环对比或微分图的纵轴上下限与标题（范围留空自动缩放），点击 `应用` 立即刷新。
- **`dQ/dV配置`**：
  - `Vmin` / `Vmax`：限定重采样与求导的电压范围（留空按数据实际电压范围确定）；
  - `采样点`（模式下拉框）：选择 `去重`、`原始` 或 `对比` 求导模式；
  - 采样点数（数值框）：`去重` 模式下均匀电压网格的插值点数；
  - 统计量（`None` / `均值` / `方差`）：选择 `均值` 或 `方差` 时，在微分对比图上叠加顶部 X 轴（循环号）与右侧副 Y 轴折线，展示各圈 `dQ/dV`（或 `dV/dQ`）曲线均值或方差随循环次数的演化趋势。

### dQ/dV、dV/dQ 求导与数字滤波原理
- **累计容量积分**：对各循环段按时间步长对电流积分计算累计容量 $\displaystyle{Q(t) = \int I\,\mathrm{d}t / 3600}$。
- **$\mathrm{d}Q/\mathrm{d}V$ 与 $\mathrm{d}V/\mathrm{d}Q$ 防奇异求导原理（3 种模式）**：
  - 锂电池（尤其是磷酸铁锂 LFP）在充放电电压平台期电压变化极小，原始采样中相邻点常出现 $\Delta V = 0$，直接差分易产生 $\Delta Q / \Delta V \to \pm\infty$ 的数值毛刺。软件提供三种求导方式：
    - **去重模式（推荐）**：对横轴（电压 $V$ 或容量 $Q$）执行 `np.unique` 去重排序并对重复点纵轴取均值，再在均匀网格上线性插值重构 $Q(V_{\text{grid}})$（或 $V(Q_{\text{grid}})$），最后采用二阶中心差分 `np.gradient` 计算微商，避免平台期分母趋零导致的奇异尖峰；
    - **原始模式**：在原始非均匀采样点上直接计算数值梯度，保留原始采样点间的阶跃特征；
    - **对比模式**：同图叠加虚线（去重重采样结果）与实线（原始求导结果），便于评估重采样与滤波对真实相变峰位及峰高的影响。
- **5 种内置数字滤波算法原理与适用场景**：
  - **Savitzky-Golay（S-G）滤波**：在滑动窗口内对数据执行局部多项式最小二乘拟合（可调窗口长度与多项式阶数），在平滑高频噪声的同时较好保留氧化还原相变峰的峰位、峰高与峰面积；
  - **高斯滤波（Gaussian）**：以正态分布核函数对邻域加权卷积平滑（可调标准差 $\sigma$），过渡平滑且无振铃效应，适用于宽泛固溶体相变区曲线；
  - **移动平均滤波（Moving Average）**：对固定窗口内的采样点取等权算术平均，计算开销低，适用于抑制平稳白噪声；
  - **中值滤波（Median）**：以窗口内中位数替代中心点，对采集设备偶发的孤立脉冲飞点与尖峰异常值具有较高鲁棒性，且对阶跃边缘模糊较小；
  - **指数平滑（EWMA）**：按指数衰减权重递归加权历史样本，兼顾平滑效果与对最新变化趋势的响应速度。

---

## 五、通用绘图与高级配置

`FLOEFD`、`GENERAL` 与 `BATTERY` 模式共用下方的 **`坐标轴范围`**、**`绘图配置`** 与 **`高级配置`** 三个折叠面板，所有修改均支持实时刷新画布。

### 坐标轴范围
用于独立控制各坐标轴的显示区间、轴标题文字及标题显隐状态：
- **X 轴范围（`X1` / `X2` / `X3`）**：`FLOEFD` 与 `BATTERY` 模式使用单 X 轴设置，`GENERAL` 模式提供 `X1`、`X2`、`X3` 三组独立设置；
  - `Min` / `Max`：设定横轴显示上下限；留空时由 Matplotlib 按数据范围自动缩放；
  - `标题`：自定义横轴标签文字（默认为 `Time/s`）；
  - `显示 / 隐藏` 按钮：单独控制对应 X 轴标题是否显示在画布上。
- **Y 轴范围（`Y1` / `Y2` / `Y3`）**：分别对应左侧主轴（Y1）、右侧第一副轴（Y2）与右侧第二副轴（Y3）；
  - `Min` / `Max`：设定纵轴显示上下限，支持留空自动缩放；
  - `标题`：自定义各纵轴名称与单位；切换至 `FLOEFD`、`GENERAL` 或 `BATTERY` 模式时，X/Y 轴范围与标题会自动切换为对应模式的默认值（通过仿真 `导入绘图` 进入 `GENERAL` 时则自动适配仿真数据范围与物理量标题）；
  - `显示 / 隐藏` 按钮：单独控制对应 Y 轴标题显隐。

### 绘图配置
用于控制图例布局、曲线样式、字体字号与三轴独立配色方案：

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207150644293.png" width="80%" alt="绘图配置面板" />
  <br />
  <em>图 23：绘图配置面板（含展开的三轴图例水平位置滑块）</em>
</p>

- **垂直位置**：通过滑块（范围 `-0.50 ~ 1.50`）或右侧数值框（支持手动输入后回车）调节图例相对于画布坐标系的纵向锚点位置（对应 Matplotlib `bbox_to_anchor` 的纵坐标）；数值大于 `1.0` 时图例位于绘图区上方外部，`0.0 ~ 1.0` 之间位于绘图区内部。
- **水平位置**：点击按钮可展开嵌入式折叠面板，分别通过三条独立滑块调节 **`Y1图例 (X1)`**、**`Y2图例 (X2)`** 与 **`Y3图例 (X3)`** 的水平偏移量（范围 `-0.50 ~ 1.50`），实时更新图例位置以避免多轴图例重叠；点击 **`重置 (0, 0.3, 0.7)`** 可恢复默认水平分布。
- **显示图例**：切换开关按钮，控制画布中所有坐标轴图例的显示或隐藏。
- **标记尺寸**：设置曲线数据点标记（Marker）的显示大小（单位：pt），在对应 Y 轴启用非“无”标记时生效。
- **标记间隔**：设置数据点标记的抽稀步长（对应 Matplotlib `markevery` 参数，例如设为 `10` 表示每隔 10 个采样点绘制 1 个标记），用于高采样率数据下避免标记密集堆叠。
- **重置配置**：将当前 `绘图配置` 中的图例位置、字体字号、线宽、线型、标记与配色全部恢复为默认设置。
- **图例字体**：选择画布中图例、坐标轴标题与刻度的基础字体（支持 `Microsoft YaHei`、`SimHei`、`SimSun`、`KaiTi`、`FangSong`、`Arial`、`Calibri`、`Times New Roman`、`Segoe UI`、`Tahoma` 共 10 种，并自动配置中文字体回退链以防止缺字）。
- **图例列数**：设置单个图例框内图例项的排布列数（`1 ~ 5` 列），通道数量较多时增加列数可减少图例纵向占用高度。
- **图例字号**：设置图例文字的字体大小（单位：pt）。
- **轴线宽度**：设置坐标轴边框（Spines）及刻度线的线宽（`0.5 ~ 5.0` pt）。
- **曲线宽度**：设置所有绘图曲线的线宽（`0.5 ~ 5.0` pt）。
- **轴线字号**：设置 X/Y 坐标轴标题与刻度数字的字体大小（单位：pt）。
- **Y1 / Y2 / Y3 线型**：分别为三个 Y 轴的曲线选择线型（`实线`、`虚线`、`点划线`、`点线` 等），默认 Y1 为实线、Y2 为虚线、Y3 为点划线，便于在多轴同图时区分数据归属。
- **Y1 / Y2 / Y3 标记**：分别为三个 Y 轴的曲线选择数据点标记样式（默认 `无`，可选圆点、方形、三角形、菱形等多种标记）。
- **Y1 / Y2 / Y3 配色**：分别为三个 Y 轴选择独立色板（内置 25 色 `Default` 色板以及 `Tab10`、`Tab20`、`Set1`、`Set2`、`Set3`、`Paired`、`Dark2`、`Accent`、`Pastel1`、`Pastel2` 共 11 套配色方案）。

### 高级配置
默认折叠，用于精细调整多轴画布留白、窗口尺寸比例、界面字体与画布主题，并通过 **`保存设置`** 持久化至 `settings.json`：

<p align="center">
  <img src="https://raw.githubusercontent.com/Wolframscs/PIC-Vault/main/pic/20261207150644294.png" width="80%" alt="高级配置面板" />
  <br />
  <em>图 24：高级配置面板</em>
</p>

- **左侧边距（`倍数` / `最小像素` / `最小比例`）**：动态计算画布左侧留白以容纳 Y1 轴刻度与标题。程序按当前轴线字号乘以 `倍数` 计算所需像素，并与 `最小像素` 取较大值，同时保证不小于画布宽度的 `最小比例`。当轴线字号增大导致左侧标题被截断时，可适当调大 `倍数` 或 `最小像素`。
- **Y3 右边距（`倍数` / `最小像素` / `最大比例`）**：当同时启用 Y1、Y2、Y3 三轴时，控制画布右侧留白以容纳外置的 Y2 与 Y3 双右轴标题和刻度；`最大比例` 限制绘图区右边界上限（例如 `0.8` 表示绘图区最右不超过画布宽度的 80%）。
- **Y2 右边距（`倍数` / `最小像素` / `最大比例`）**：当仅启用 Y1、Y2 双轴时，控制画布右侧留白计算规则。
- **Y1 右边距（`倍数` / `最小像素` / `最大比例`）**：当仅启用单左轴 Y1 时，控制画布右侧的基础留白。
- **面板字体 / 面板字号**：设置软件左侧控制面板的界面字体与字号（`10 ~ 18` px），实时更新整个控制区文本显示效果。
- **面板宽度**：设置左侧控制面板的初始宽度（单位：像素），支持与鼠标拖拽中间分割条实时同步。
- **画布宽度**：设置右侧 Matplotlib 绘图画布的初始宽度（单位：像素）。
- **画布背景**：切换绘图区背景主题（`默认(白色)`、`灰色`、`黑色`）；选择深色背景时，坐标轴边框、刻度数字与标题文字颜色会自动反转为高对比度浅色。
- **标题间距**：设置坐标轴标题与刻度数字之间的间距（对应 Matplotlib `labelpad`，单位：pt），防止长刻度数字与轴标题重叠。
- **窗口高度比例**：设置主窗口高度占当前显示器可用屏幕高度的比例（如 `0.88`），适配不同分辨率屏幕。
- **默认设置**：将全部高级配置参数恢复为程序内置默认值。
- **保存设置**：将当前高级配置（含边距参数、面板/画布尺寸、字体与背景设置）写入本地 `settings.json`，下次启动软件时自动恢复。

---

## 六、项目目录结构

```text
DataPlot_QT/
├── DataPlot_main.py                   # 程序入口（高 DPI 适配、编码与补丁初始化）
├── DataPlot_app_gui.py                # 主窗口控制器、通用导入绘图与 Mixin 装配
├── DataPlot_data_loader.py            # Polars/Pandas 多引擎载入与 csv2xlsx 转换
├── DataPlot_battery_math.py           # 电池循环切片、容量积分与 dQ/dV 计算
├── DataPlot_plot_engine.py            # Matplotlib 多轴绘图与 5 种滤波引擎
├── DataPlot_excel_exporter.py         # 常规与循环对比清洗数据导出
├── DataPlot_settings_manager.py       # settings.json 配置持久化管理
├── DataPlot_simulation.py             # 仿真 3 分类导航框架与 1D 热失控 GUI 面板
├── DataPlot_identification_engine.py  # 1D TR 多核 PSO 与 ARC 辨识后台引擎
├── DataPlot_optimization_core.py      # 纯 NumPy 优化库（PSO / Nelder-Mead / RK45）
├── DataPlot_fvm3d_engine.py           # 3D FVM 瞬态导热求解器引擎
├── DataPlot_fvm3d_post.py             # 3D CAE 云图后处理、统一字体与 VTK 导出
├── DataPlot_fvm3d_gui.py              # 3D FVM 仿真 GUI 面板与动画导出
├── DataPlot_peukert_engine.py         # 纯 NumPy Peukert & Arrhenius 全温域辨识引擎
├── DataPlot_peukert_gui.py            # Peukert 全温域容量估计 GUI 面板
├── Peukert_Eq.svg                     # Peukert 核心方程矢量图
├── DataPlot_Build_DataPlot_Setup.py   # PyInstaller + Inno Setup 一键打包脚本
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
python DataPlot_Build_DataPlot_Setup.py
```
自动同步版本号、调用 PyInstaller 生成绿色版 `dist/DataPlot/`，并调用 Inno Setup 编译生成安装程序 `installer_output/DataPlot_Setup.exe`。

### 预编译版本下载
- 前往 GitHub [Releases](https://github.com/Wolframscs/DataPlot/releases) 下载最新 Windows 安装版或免安装压缩包。
