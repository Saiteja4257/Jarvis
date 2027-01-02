# -*- mode: python ; coding: utf-8 -*-
import os
import pathlib
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

block_cipher = None

datas = [
    ("assets/Curled Ultramarine Ribbon Mascot.png", "assets"),
    ("assets/jarvis_icon.ico", "assets"),
    ("core/jarvis_prompts.py", "core"),
    ("core/jarvis_vision.py", "core"),
    ("core/jarvis_apps.py", "core"),
    ("core/jarvis_media.py", "core"),
    ("core/jarvis_monitors.py", "core"),
    ("core/jarvis_tools.py", "core"),
]
binaries = []
hiddenimports = [
    "core",
    "core.jarvis_config",
    "features",
    "features.audio_mixer",
    "features.disk_assistant",
    "features.doc_maker",
    "features.file_transform",
    "features.folder_qa",
    "features.hand_gestures",
    "features.llm_router",
    "features.memory_graph",
    "features.offline_commands",
    "features.reminders",
    "features.screen_recall",
    "features.screen_xray",
    "features.smart_snip",
    "features.smart_writer",
    "features.system_controls",
    "ui",
    "ui.hologram_view",
    "ui.layered_window",
    "ui.overlay",
    "desktop_jarvis",
    "PIL._tkinter_finder",
    "PIL.ImageChops",
    "PIL.ImageDraw",
    "PIL.ImageFilter",
    "PIL.ImageFont",
    "PIL.ImageOps",
    "PIL.ImageTk",
    "PIL.PdfImagePlugin",
    "pypdf",
    "pptx",
    "docx",
    "fpdf",
    "openpyxl",
    "lxml",
    "lxml.etree",
    "lxml._elementpath",
    "xlsxwriter",
    "et_xmlfile",
    "fonttools",
    "comtypes",
    "comtypes.client",
    "concurrent.futures",
    "difflib",
    "queue",
    "shutil",
    "socket",
    "struct",
    "unicodedata",
    "wave",
    "urllib.error",
    "urllib.parse",
    "urllib.request",
    "winreg",
    "zipfile",
    "tkinter",
    "tkinter.font",
    "tkinter.messagebox",
    "ctypes.wintypes",
    "pyautogui",
    "pygetwindow",
    "pyscreeze",
    "pytweening",
    "pyperclip",
    "pymsgbox",
    "mouseinfo",
    "pyrect",
    "cffi",
    "_cffi_backend",
    "sounddevice",
    "websockets",
    "numpy",
]

# Collect uiautomation (includes uiautomation/bin/UIAutomationClient_VC140_X64.dll)
uia_datas, uia_bins, uia_hidden = collect_all("uiautomation")
datas += uia_datas
binaries += uia_bins
hiddenimports += uia_hidden

# Collect python-pptx and python-docx default XML/template assets
for _doc_pkg in ("pptx", "docx"):
    try:
        datas += collect_data_files(_doc_pkg)
    except Exception:
        pass

# Collect sherpa-onnx ONNX runtime binaries (excluding C/C++ dev headers and static .lib files)
try:
    sh_datas, sh_bins, sh_hidden = collect_all("sherpa_onnx")
    datas += [
        entry for entry in sh_datas
        if "\\include\\" not in entry[0].replace("/", "\\").lower()
        and not entry[0].lower().endswith((".lib", ".h", ".hpp"))
    ]
    binaries += [
        entry for entry in sh_bins
        if not entry[0].lower().endswith(".lib")
    ]
    hiddenimports += sh_hidden
except Exception:
    pass

# Collect mediapipe & OpenCV opt-in gesture dependencies when installed
try:
    mp_datas, mp_bins, mp_hidden = collect_all("mediapipe")
    cv_datas, cv_bins, cv_hidden = collect_all("cv2")
    datas += mp_datas + cv_datas
    binaries += mp_bins + cv_bins
    hiddenimports += mp_hidden + cv_hidden
except Exception:
    pass

# Collect comtypes & generated Windows COM bindings (excluding test suite)
hiddenimports += [m for m in collect_submodules("comtypes") if not m.startswith("comtypes.test")]

# Keep only 64-bit Windows PortAudio binaries if sounddevice hook pulled extra platforms
a = Analysis(
    ["Jarvis.pyw"],
    pathex=[os.path.abspath(".")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["scipy", "pandas", "pytest", "IPython", "jupyter", "comtypes.test"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Filter out non-Windows / non-x64 binaries to keep the exe lean
a.binaries = [
    entry
    for entry in a.binaries
    if not (
        (
            "portaudio-binaries" in entry[0].replace("/", "\\").lower()
            and ("32bit" in entry[0].lower() or "arm64" in entry[0].lower() or "dylib" in entry[0].lower())
        )
        or "uiautomationclient_vc140_x86.dll" in entry[0].lower()
    )
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="Jarvis-Beta",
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
    icon="assets/jarvis_icon.ico",
)
