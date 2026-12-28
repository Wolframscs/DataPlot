import PyInstaller.__main__
import os
import sys

# 解决 Windows 控制台打印中文乱码或 UnicodeEncodeError 的编码问题
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
if hasattr(sys.stderr, 'reconfigure'):
    try:
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

# 检查settings.json是否存在，如果不存在则创建一个空的
if not os.path.exists('settings.json'):
    with open('settings.json', 'w') as f:
        f.write('{}')

upx_dir = os.environ.get('UPX_DIR', '')
cmd = [
    'DataPlot_main.py',
    '--name=DataPlot',
    '--onedir',
    '--clean',
    '--noconfirm',
    '--hidden-import=pandas',
    '--hidden-import=numpy',
    '--hidden-import=matplotlib',
    '--hidden-import=openpyxl',
    '--hidden-import=PIL',
    '--hidden-import=PIL.Image',
    '--hidden-import=et_xmlfile',
    '--hidden-import=python_calamine',
    '--hidden-import=polars',
    '--hidden-import=fastexcel',
    '--hidden-import=xlsxwriter',
    '--hidden-import=PySide6',
    '--hidden-import=PySide6.QtSvg',
    '--hidden-import=scipy',
    '--hidden-import=scipy.signal',
    '--hidden-import=scipy.interpolate',
    '--hidden-import=scipy.ndimage',
    '--hidden-import=scipy.sparse',
    '--hidden-import=scipy.sparse.linalg',
    '--hidden-import=DataPlot_simulation',
    '--hidden-import=DataPlot_optimization_core',
    '--hidden-import=DataPlot_identification_engine',
    '--hidden-import=DataPlot_fvm3d_engine',
    '--hidden-import=DataPlot_fvm3d_post',
    '--hidden-import=DataPlot_fvm3d_gui',
    '--hidden-import=DataPlot_peukert_engine',
    '--hidden-import=DataPlot_peukert_gui',
    '--hidden-import=DataPlot_normmodel_engine',
    '--hidden-import=DataPlot_normmodel_gui',
    '--hidden-import=DataPlot_hgp_engine',
    '--hidden-import=DataPlot_hgp_gui',
    '--collect-all=openpyxl',
    '--optimize=2',
    '--noconsole',
    '--exclude-module=PyQt5',
    '--exclude-module=PyQt6',
    '--exclude-module=PySide2',
    '--exclude-module=tkinter',
    '--exclude-module=IPython',
    '--exclude-module=notebook',
    '--exclude-module=sqlite3',
    '--exclude-module=jinja2',
    '--exclude-module=tornado',
    '--exclude-module=pyarrow',
    '--exclude-module=lxml',
    '--exclude-module=torch',
    '--exclude-module=tensorflow',
    '--exclude-module=sklearn',
    '--exclude-module=h5py',
    '--exclude-module=keras',
    '--exclude-module=tensorboard',
    '--exclude-module=matplotlib.tests',
    '--exclude-module=numpy.tests',
    '--exclude-module=pandas.tests',
    '--exclude-module=unittest',
    '--exclude-module=matplotlib.backends.backend_tkagg',
    '--exclude-module=matplotlib.backends.backend_qt5agg',
    '--exclude-module=matplotlib.backends.backend_qt5',
    '--exclude-module=matplotlib.backends.backend_wx',
    '--exclude-module=matplotlib.backends.backend_gtk3',
    '--exclude-module=matplotlib.backends.backend_gtk4'
]

# 禁用 UPX。由于 UPX 压缩后的 PyInstaller 可执行文件极易被 Windows Defender 等杀毒软件误杀/隔离，这里默认禁用
cmd.append('--noupx')

if os.path.exists(os.path.join('SVG', 'BatteryData.ico')):
    cmd.append('--icon=SVG/BatteryData.ico')
elif os.path.exists(os.path.join('SVG', 'icon.ico')):
    cmd.append('--icon=SVG/icon.ico')
elif os.path.exists('icon.ico'):
    cmd.append('--icon=icon.ico')
    cmd.append('--add-data=icon.ico;.')

if os.path.isdir('SVG'):
    cmd.append('--add-data=SVG;SVG')

if os.path.exists('Peukert_Eq.svg'):
    cmd.append('--add-data=Peukert_Eq.svg;.')

PyInstaller.__main__.run(cmd) 