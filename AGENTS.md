# DataPlot 项目工程指南与上下文备忘录 (AGENTS.md)

> **说明**：本文件为 Antigravity 智能助手的核心上下文规范。每次打开项目启动对话时，本文件都会被自动加载，记录了本项目的架构设计、编码规范、版本管理及历史修改记录。

---

## 1. 项目概览

- **项目名称**：DataPlot
- **定位**：面向海量测试数据（FLOEFD 热流仿真、通用表格、电池充放电曲线）的高性能多轴可视化、格式转换以及电池热失控/3D 瞬态导热仿真桌面软件。
- **技术栈**：Python 3.12 + PySide6 (Qt) + Matplotlib + NumPy + Pandas + OpenPyXL + Inno Setup

---

## 2. 模块架构 (Mixin 组合设计)

主窗口类 `PlotterGUI` 位于 [DataPlot_app_gui.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_app_gui.py)，通过多重继承组合了以下 Mixin 与计算引擎模块：

```mermaid
graph TD
    Main[DataPlot_main.py 入口] --> PlotterGUI[PlotterGUI @ DataPlot_app_gui.py]
    PlotterGUI --> DLoader[DataLoaderMixin @ DataPlot_data_loader.py]
    PlotterGUI --> BMath[BatteryMathMixin @ DataPlot_battery_math.py]
    PlotterGUI --> PEngine[PlotEngineMixin @ DataPlot_plot_engine.py]
    PlotterGUI --> EExport[ExcelExporterMixin @ DataPlot_excel_exporter.py]
    PlotterGUI --> SManager[SettingsMixin @ DataPlot_settings_manager.py]
    PlotterGUI --> Sim[SimulationMixin @ DataPlot_simulation.py]
    PlotterGUI --> FVM3D[FVM3DMixin @ DataPlot_fvm3d_gui.py]
    Sim --> IdEngine[DataPlot_identification_engine.py]
    IdEngine --> OptCore[DataPlot_optimization_core.py]
    FVM3D --> FVMEngine[DataPlot_fvm3d_engine.py]
    FVM3D --> FVMPost[DataPlot_fvm3d_post.py]
```

| 模块文件 | 职责说明 | 关键类 / 方法 |
| :--- | :--- | :--- |
| [DataPlot_main.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_main.py) | 程序启动入口，控制台编码配置，DPI 兼容性设置，OpenPyXL 日期补丁，多进程 freeze 支持 | `main()`, `resource_path()` |
| [DataPlot_app_gui.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_app_gui.py) | 界面主控制器、自定义列表拖动选择 `CustomListWidget`、置顶日志 `PrependFileHandler`、窗口关闭清理 | `PlotterGUI`, `Var`, `CustomListWidget`, `PrependFileHandler` |
| [DataPlot_plot_engine.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_plot_engine.py) | 绘图引擎核心：多 Y 轴图、电池循环对比、dQ/dV、dV/dQ、图例清洗与坐标刷新 | `update_plot()`, `plot_data()`, `clean_legend_label()`, `_clear_legends()` |
| [DataPlot_data_loader.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_data_loader.py) | 数据解析与加载，支持 Excel / CSV 快速载入与分块转换 | `load_file()`, `convert_csv_to_excel_fast()` |
| [DataPlot_battery_math.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_battery_math.py) | 电池数据特征计算：工步/循环时间重构、dQ/dV 与 dV/dQ 滤波平滑 | `calculate_time_diff_series()`, `compute_dqdv()` |
| [DataPlot_excel_exporter.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_excel_exporter.py) | 绘图曲线干净数据导出为 Excel | `save_plot_data_to_excel()` |
| [DataPlot_settings_manager.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_settings_manager.py) | 用户配置保存与恢复，对接 `settings.json` | `save_settings()`, `load_settings()` |
| [DataPlot_simulation.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_simulation.py) | 仿真主面板：1D 热失控仿真、1D 多步动力学参数辨识、ARC 绝热参数辨识、多色谱云图切换 | `SimulationMixin`, `SimulationWorker` |
| [DataPlot_identification_engine.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_identification_engine.py) | 1D TR 多核 PSO 参数辨识与 ARC 绝热参数辨识后台线程（含延长因子支持） | `TR1DIdentifyWorker`, `ARCIdentifyWorker` |
| [DataPlot_optimization_core.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_optimization_core.py) | 纯 NumPy 内置优化算法库（PSO、Nelder-Mead、自适应 RK45） | `PSOSolver`, `nelder_mead_minimize()` |
| [DataPlot_fvm3d_engine.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_fvm3d_engine.py) | 3D 单元中心 FVM 瞬态导热引擎：正交各向异性、六面独立边界、4 种热源模式、纯 NumPy 无矩阵 7 点 Jacobi-PCG | `FVM3DConfig`, `FVM3DOperator`, `run_fvm3d_simulation()` |
| [DataPlot_fvm3d_post.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_fvm3d_post.py) | 纯 NumPy 三线性插值、CAE 风格 3D 实体/剖切/六表面云图绘制与 ParaView `.vtk` 导出 | `render_3d_overview_on_fig()`, `render_cae_3d_cutaway_on_fig()`, `export_vtk_structured_grid()` |
| [DataPlot_fvm3d_gui.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_fvm3d_gui.py) | 3D FVM 瞬态导热仿真 GUI 面板与后台线程 | `FVM3DMixin`, `FVM3DWorker` |

---

## 3. 关键编程规范与陷阱守则

### 3.1 `Var` 状态包装类与 UI 交互
- `self.x_title` 是 `QLineEdit` 组件，读取文本时统一使用安全写法：
  ```python
  x_title_text = self.x_title.text() if hasattr(self.x_title, 'text') else self.x_title.get()
  ```
- 坐标轴显隐状态读取统一使用 `self._is_axis_title_visible(settings_list, axis_idx)`。

### 3.2 `CustomListWidget` 拖动多选与筛选隐藏项
- `CustomListWidget` 实现了自定义拖动选择状态机（`mousePressEvent` / `mouseMoveEvent` / `mouseReleaseEvent`），在按下左键时必须同步更新 `setCurrentRow(row, QItemSelectionModel.SelectionFlag.NoUpdate)`，并在拖动遍历区间时跳过 `item.isHidden()` 项，避免误选第 1 项或误选被筛选隐藏的列。

### 3.3 图例清洗策略 (`clean_legend_label`)
- `battery` 模式：移除末尾括号单位（如 `(℃)`、`(V)`）。
- `floefd` 模式：若包含“温度”，截断“温度”及后续字符。
- `general` 通用模式：完整保留原始列名（如 `负极温度-1.0mΩ`），不得截断后缀。

### 3.4 Matplotlib 图例清理与异步闭包安全
- 多 Y 轴图例清理必须统一调用 `self._clear_legends(self.fig.axes)`。
- 在 `except Exception as e:` 中配合 `QTimer.singleShot` 时，必须先将 `str(e)` 固化为默认参数（`lambda msg=error_msg: ...`）。

### 3.5 日志记录与进程退出安全
- `DataPlot.log` 使用 `PrependFileHandler`，每条新日志写入文件第一行（最新记录置顶，默认保留最近 2000 行，UTF-8 编码）。
- `closeEvent` 在调用 `os._exit(0)` 前必须对运行中的 `tr_id_worker`、`sim_worker`、`arc_id_worker`、`fvm3d_worker` 调用 `cancel()`，防止多进程池子进程泄漏。

### 3.6 代码与仓库卫生约定
- 界面文本、日志及 `CHANGELOG.md` 禁止随意引入 emoji 字符。
- `.gitignore` 严格排除 `Scheme_Adaptive_Substep_Identify/`、`Scheme_Adaptive_Substep_Para/` 与发布脚本 `Publish_GitHub_Release.*`，切勿纳入 Git 版本控制。

---

## 4. 版本管理与一键打包发布工作流

### 4.1 版本号同步定义
1. [DataPlot_app_gui.py](file:///e:/Antigravity/DataPlot/DataPlot_QT/DataPlot_app_gui.py)：`self.setWindowTitle("DataPlot vX.Y.Z")`；
2. [setup.iss](file:///e:/Antigravity/DataPlot/DataPlot_QT/setup.iss)：`#define MyAppVersion "X.Y.Z"`。

### 4.2 本地打包测试
```powershell
python Build_DataPlot_Setup.py
```

### 4.3 一键发布至 GitHub Release
```powershell
python Publish_GitHub_Release.py --build -v vX.Y.Z -m "版本说明信息"
```

---

## 5. 近期版本修改历史备忘

详细更新日志见 [CHANGELOG.md](file:///e:/Antigravity/DataPlot/DataPlot_QT/CHANGELOG.md)。

- **v3.0.0 (2026-12-07)**：
  - SIMULATION 架构重构为 `0D 统计模型` / `1D 热失控` / `3D 热仿真` 三分类切换按钮（默认进入 0D Peukert，输入表默认为空）；
  - 新增 Peukert / 3D FVM 一键 `导入绘图` 至 GENERAL 与顶部 `模式选择`/`绘图选择` 快捷切换栏，修复多网格 `NaN` 断线问题；Y1/Y2/Y3 筛选框新增 `!关键词` 反向排除；
  - 3D FVM 与 Peukert 均配备 `统一字体`、`统一字号` 及分项字号控制；FLOEFD 读取/图例/清洗导出统一截断“温度”后缀并按 `<原文件名>_Post_时间戳.xlsx` 命名；优化 BATTERY 面板拉伸对齐与模式切换 X/Y 默认值复位；同步更新中英文 README。
- **v2.2.0 (2026-12-06)**：
  - 新增纯 NumPy 全温域 Peukert-Arrhenius 电池放电容量建模与预测模块（`DataPlot_peukert_engine.py`、`DataPlot_peukert_gui.py`、`Peukert_Eq.svg`）；
  - 重构 3D FVM 后处理 4 大视图，新增色标 $T_{\max}/T_{\min}/\Delta T$ 集成、1D 拖动时间游标（固定图例位置）、快照播放与 MP4/GIF 导出、统一字体选择与 5 项独立字号控制，默认首选恒定功率模式；
  - 统一所有仿真模块参数标签为“名称/单位”格式，更新中英文 README 与 Peukert 指南及最新截图。
- **v2.1.1 (2026-12-03)**：
  - 修复 GENERAL 模式图例截断（`-1.0mΩ` 后缀保留）；
  - 修复 3D FVM 几何输入栏两列宽度对齐与六表面边界条件表格行高重叠；
  - 修复 `CustomListWidget` 拖动多选误选第 1 项及筛选状态下误选隐藏项；
  - 修复 1D TR 参数辨识“对齐测点”键名不匹配（`pos_mode` / `target_pos_mode`）；
  - `closeEvent` 增加后台仿真/辨识进程安全中止；`DataPlot.log` 改为第一行置顶追加。
- **v2.1.0 (2026-11-26)**：
  - 新增 3D FVM 瞬态导热仿真模块（`FVM_Thermal_OP_TPower`），内置纯 NumPy 无矩阵 7 点 Jacobi-PCG 求解器、4 种热源模式、六面独立边界与 CAE 3D 云图/VTK/Markdown 报告导出。
- **v2.0.4 (2026-11-09)**：
  - 1D TR 辨识最优参数自动回填设置面板；修复辨识对标图 x 轴被正向仿真 `t_max` 截断缺陷并新增独立辨识截止时间输入项。
- **v2.0.3 (2026-11-09)**：
  - 仿真时空云图新增 18 种 ColorMap 独立记忆与切换，温度时空图默认改为 `jet`。
- **v2.0.0 ~ v2.0.2 (2026-11-08 ~ 11-09)**：
  - 引入 1D 热失控仿真、1D 多步动力学 PSO 辨识与 ARC 绝热参数辨识（含延长因子 1.35）；修复多核 PSO 中止死锁与概览卡片被清空问题。
