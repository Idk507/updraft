# PyInstaller recipe: one folder with Updraft.exe (the app) and UpdraftWorker.exe (guard, engine, key check).
# Built by packaging/build.ps1.
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

root = Path(SPECPATH).parent
icon = os.environ["UPDRAFT_ICON"]

# Declared by the workspace for later phases, or only for development. The app does not import them.
unused = [
    "cv2", "onnxruntime", "windows_capture", "mcp", "PIL", "faster_whisper", "torch", "scipy", "pandas",
    "matplotlib", "tkinter", "pytest", "mypy", "ruff", "fixture",
    "updraft_host.capture", "updraft_host.ui.qa", "updraft_host.overlay.selftest", "updraft_host.uia.spike",
]

app = Analysis(
    [str(root / "packaging" / "app_entry.py")],
    datas=collect_data_files("uiautomation"),
    binaries=collect_dynamic_libs("uiautomation"),
    hiddenimports=["keyring.backends.Windows", *collect_submodules("win32ctypes")],
    excludes=[*unused, "riva", "grpc", "updraft"],
)
worker = Analysis(
    [str(root / "packaging" / "worker_entry.py")],
    datas=[(str(root / "engine" / "config.toml"), ".")],
    hiddenimports=collect_submodules("riva.client"),
    excludes=[*unused, "PySide6", "shiboken6", "sounddevice"],
)

app_exe = EXE(
    PYZ(app.pure), app.scripts, [], exclude_binaries=True,
    name="Updraft", console=False, icon=icon, upx=False,
)
worker_exe = EXE(
    PYZ(worker.pure), worker.scripts, [], exclude_binaries=True,
    name="UpdraftWorker", console=True, icon=icon, upx=False,
)
COLLECT(app_exe, app.binaries, app.datas, worker_exe, worker.binaries, worker.datas, name="Updraft", upx=False)
