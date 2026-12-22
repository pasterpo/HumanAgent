# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules, collect_data_files, collect_dynamic_libs
import struct

packages = ["comtypes", "uiautomation", "PIL", "mss", "keyboard", "pyautogui", "tkinter"]
imports = ["comtypes.gen", "comtypes.stream", "comtypes.client", "_tkinter"]
for package in packages:
    imports.extend(collect_submodules(package, filter=lambda n: ".test" not in n))

suffix = "_X64.dll" if struct.calcsize("P") == 8 else "_X86.dll"
helpers = [(src, folder) for src, folder in collect_dynamic_libs("uiautomation")
           if src.endswith(suffix)]
a = Analysis(
    ["main.py"], pathex=[SPECPATH],
    binaries=helpers, datas=collect_data_files("uiautomation"),
    hiddenimports=sorted(set(imports)), hookspath=[], runtime_hooks=[],
    excludes=[], noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="HumanAgent", debug=False, strip=False, upx=False, console=True,
    disable_windowed_traceback=False,
)
