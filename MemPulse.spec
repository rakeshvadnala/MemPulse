# PyInstaller build: python -m PyInstaller --noconfirm MemPulse.spec
# A folder build starts faster and uses less memory than a single self-extracting file.
UNUSED = ("opengl32sw", "qt6network", "qt6pdf", "qt6svg", "qt6qml", "qt6quick", "qt6virtualkeyboard",
          "translations", "qoffscreen", "qminimal", "qdirect2d", "tls", "networkinformation",
          "qpdf", "qsvg", "qwebp", "qtiff", "qjpeg", "qgif", "qicns", "qtga", "qwbmp")

a = Analysis(
    ["mempulse/__main__.py"],
    pathex=["."],
    datas=[("mempulse/ui/assets/*.png", "mempulse/ui/assets")],
    excludes=["tkinter", "numpy", "PIL", "lxml", "unittest", "pydoc", "PySide6.QtNetwork"],
)


def used(entry):
    name = entry[0].replace("\\", "/").lower()
    return not any(part in name for part in UNUSED)


a.binaries = [b for b in a.binaries if used(b)]
a.datas = [d for d in a.datas if used(d)]
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="MemPulse", console=False,
          icon="mempulse/ui/assets/mempulse.ico", upx=False)
COLLECT(exe, a.binaries, a.datas, name="MemPulse", upx=False)

# The licences must travel with the app.
import shutil
from pathlib import Path

target = Path(DISTPATH) / "MemPulse"
shutil.copy("LICENSE", target / "LICENSE.txt")
shutil.copy("THIRD-PARTY-NOTICES.md", target)
shutil.copytree("licenses", target / "licenses", dirs_exist_ok=True)
