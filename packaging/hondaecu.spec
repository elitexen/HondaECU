# PyInstaller spec: pyinstaller packaging/hondaecu.spec
from PyInstaller.utils.hooks import collect_data_files

# libusb-package ships its own PyInstaller hook for the bundled libusb library
datas = collect_data_files("hondaecu")

a = Analysis(
    ["launcher.py"],
    pathex=["../src"],
    binaries=[],
    datas=datas,
    hiddenimports=["usb.backend.libusb1"],
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="HondaECU",
    console=False,
    icon="../src/hondaecu/images/honda.ico",
    upx=False,
)
