# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec -> dist/agent.exe (Windows) / dist/agent (Linux/macOS)
# Build:  pyinstaller packaging/agent.spec --noconfirm --clean
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = SPECPATH + "/.."

hiddenimports = (
    collect_submodules("agent")
    + collect_submodules("langgraph")
    + collect_submodules("langchain_openai", filter=lambda m: "middleware" not in m)
    + ["tiktoken_ext", "tiktoken_ext.openai_public", "bidi"]
)
datas = [(ROOT + "/samples", "samples")]
for pkg in ("langgraph", "langchain_core", "langchain_openai", "langsmith", "openai", "tiktoken"):
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass

a = Analysis(
    [ROOT + "/packaging/agent_entry.py"],
    pathex=[ROOT],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "scipy", "pandas", "sounddevice", "IPython", "PIL", "pytest", "langchain_openai.middleware"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="agent",
    console=True,          # אפליקציית CLI
    upx=False,
    onefile=True,
)
