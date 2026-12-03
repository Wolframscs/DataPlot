# DataPlot 版本更新、EXE 打包与 GitHub 发布操作指南

本文档提供 **一键自动发布** 和 **手动分步发布** 两种完整流程，均在项目根目录 `e:\Antigravity\DataPlot\DataPlot_QT` 下执行。

---

## 环境前提

1. 已安装 Python 3.12 及项目依赖（`PySide6`、`matplotlib`、`numpy`、`pandas`、`openpyxl`、`scipy`、`pyinstaller` 等）。
2. 已安装 **Inno Setup 6**（默认路径 `C:\Program Files (x86)\Inno Setup 6\ISCC.exe`），用于将绿色版打包为 `DataPlot_Setup.exe` 安装向导。
3. 已安装 Git 并配置好 GitHub 远程仓库 `origin`。

---

## 方式一：一键自动打包并发布（推荐）

如果只想一条命令完成“同步版本号 -> PyInstaller 打包 -> Inno Setup 编译安装包 -> 压缩便携版 ZIP -> Git Commit/Tag/Push -> 创建 GitHub Release 并上传附件”：

1. 先手动在 `CHANGELOG.md` 顶部补写本次新版本的更新日志。
2. 打开 PowerShell，进入项目目录并执行：

```powershell
cd "e:\Antigravity\DataPlot\DataPlot_QT"
python Publish_GitHub_Release.py --build -v v2.1.1 -m "本次版本更新说明"
```

- `-v` / `--version`：目标版本号（如 `v2.1.1`），脚本会自动同步修改 `DataPlot_app_gui.py` 与 `setup.iss`。
- `-m` / `--message`：Git Commit 信息与 Release 摘要。
- `--build` / `-b`：强制重新执行 PyInstaller 和 Inno Setup 打包（省略该参数则直接复用已有安装包）。

---

## 方式二：完全手动分步操作

如果想自己一步步控制打包、测试和上传，按以下 4 步执行即可。

### 第一步：更新版本号与更新日志

1. 修改 `DataPlot_app_gui.py` 中的窗口标题版本号（约第 590 行）：
   ```python
   self.setWindowTitle("DataPlot v2.1.1")
   ```
2. 修改 `setup.iss` 中的安装程序版本号（第 5 行，不含前缀 `v`）：
   ```iss
   #define MyAppVersion "2.1.1"
   ```
   > 提示：运行 `Build_DataPlot_Setup.py` 时也会自动从 `DataPlot_app_gui.py` 读取版本号同步写入 `setup.iss`。
3. 在 `CHANGELOG.md` 顶部补充对应版本的更新说明。
4. 如果本次新增了新的 `.py` 模块文件，请检查 `DataPlot_gui_exe.py` 中的 `--hidden-import=...` 列表，确保新模块已加入。

---

### 第二步：本地生成 EXE 与安装包

打开 PowerShell 进入项目目录：

```powershell
cd "e:\Antigravity\DataPlot\DataPlot_QT"
```

#### 选项 A：一键同时生成绿色版 EXE + 安装包（推荐）

```powershell
python Build_DataPlot_Setup.py
```

执行完成后会生成：
- 绿色版目录：`dist\DataPlot\DataPlot.exe`（及 `_internal\` 依赖目录）
- Windows 安装包：`installer_output\DataPlot_Setup.exe`

#### 选项 B：仅生成绿色版 EXE（不制作安装向导）

```powershell
python DataPlot_gui_exe.py
```

#### 选项 C：将绿色版打包为便携版 ZIP（可选）

```powershell
Compress-Archive -Path "dist\DataPlot\*" -DestinationPath "installer_output\DataPlot_v2.1.1_Portable.zip" -Force
```

> **强烈建议**：发布前先双击运行 `dist\DataPlot\DataPlot.exe` 做一次基础功能与界面冒烟测试，确认无缺库或报错后再上传。

---

### 第三步：提交代码并推送 Tag 到 GitHub

1. 检查待提交文件清单（确保没有误加入 `Publish_GitHub_Release.py`、测试数据或 `dist/`）：
   ```powershell
   git status
   ```
2. 暂存、提交并推送到 `main` 分支：
   ```powershell
   git add .
   git commit -m "v2.1.1: 修复绘图图例、列表拖动多选与 3D FVM 布局问题"
   git push origin main
   ```
3. 打版本标签（Tag）并推送到 GitHub：
   ```powershell
   git tag -a v2.1.1 -m "Release v2.1.1"
   git push origin v2.1.1
   ```

---

### 第四步：在 GitHub 网页端发布 Release 并上传 EXE

1. 打开仓库页面：`https://github.com/Wolframscs/DataPlot/releases`
2. 点击右上角 **Draft a new release**。
3. **Choose a tag**：选择刚才推送的 `v2.1.1`。
4. **Release title**：填写 `DataPlot v2.1.1`。
5. **Describe this release**：从 `CHANGELOG.md` 复制本次更新日志粘贴进去。
6. 在底部的 **Attach binaries by dropping them here or selecting them** 区域，拖入上传以下文件（建议给安装包加上版本号后缀方便用户区分）：
   - `installer_output\DataPlot_Setup.exe`（可先重命名为 `DataPlot_Setup_v2.1.1.exe`）
   - `installer_output\DataPlot_v2.1.1_Portable.zip`（可选）
7. 点击 **Publish release** 完成发布。

---

## 常见问题与注意事项

1. **为什么禁用 UPX 压缩？**  
   `DataPlot_gui_exe.py` 默认开启 `--noupx`，因为 UPX 压缩后的 PyInstaller 程序容易触发 Windows Defender 误报隔离，建议保持禁用。
2. **安装包文件被占用导致 Inno Setup 编译失败**  
   关闭正在运行的 `DataPlot_Setup.exe` 或旧版 `DataPlot.exe`，删除 `installer_output\DataPlot_Setup.exe` 后重新执行 `python Build_DataPlot_Setup.py`。
3. **安全与仓库规范提醒**  
   - `Publish_GitHub_Release.py` 包含本地发布配置，已在 `.gitignore` 中排除，请勿强制 `git add -f` 上传到公开仓库。
   - `Scheme_Adaptive_Substep_Identify/` 与 `Scheme_Adaptive_Substep_Para/` 已在 `.gitignore` 中排除，不会随源码上传。
4. **版本号递增规范（语义化版本 `v主版本.次版本.修订号`）**  
   - 仅修复 Bug / 细节优化：递增修订号（如 `v2.1.0` -> `v2.1.1`）
   - 新增独立功能模块：递增次版本号（如 `v2.0.4` -> `v2.1.0`）
   - 架构级重大改版：递增主版本号（如 `v1.x.x` -> `v2.0.0`）
