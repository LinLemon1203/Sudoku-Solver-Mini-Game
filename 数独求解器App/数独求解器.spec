# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件打包配置：数独求解器
（黑绿暗系小游戏界面 + 图片识别 + 自定义 N×N 广义数独 + 对比实验）"""

block_cipher = None

a = Analysis(
    ['src/app.py'],
    pathex=['src'],
    binaries=[],
    datas=[
        ('src/web', 'web'),
        ('src/digit_templates.npz', '.'),
        ('src/实验报告.md', '.'),
        ('src/sample_input.txt', '.'),
    ],
    hiddenimports=[
        'server', 'vision', 'sudoku_solver', 'general_sudoku',
        'numpy', 'PIL', 'PIL.Image', 'PIL.ImageDraw',
        'PIL.ImageFont', 'PIL.ImageFilter',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'matplotlib', 'scipy', 'pandas', 'pytest',
        'IPython', 'jupyter', 'notebook', 'PyQt5', 'PySide6',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='数独求解器',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='icon.ico',
)
