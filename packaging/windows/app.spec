# -*- mode: python -*-
# PyInstaller: MCOS AI for Windows (built by build.ps1) and Mac (MCOS-store/mac-kit), one folder.
import os
import sys
from PyInstaller.utils.hooks import collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
src = os.path.join(root, "src")
sys.path.insert(0, src)
hidden = collect_submodules("mcos_local_ai") + ["psutil", "pycdlib", "PyQt6.QtPdf"]
hidden += ["AppKit", "Foundation"] if sys.platform == "darwin" else []
datas = [(os.path.join(root, "data", f), "data") for f in ("catalog.json", "countries.json", "version")]
datas.append((os.path.join(root, "data", "lib"), "data/lib"))        # (what artifacts are drawn with)
datas.append((os.path.join(src, "mcos_local_ai", "packer.py"), "data"))   # (goes to GitHub, see builds.py)
datas.append((os.path.join(src, "mcos_local_ai", "intact.py"), "data"))   # (goes to the safe computer, see finished.py)
# (the Mac asks the person with this)
mac_info = {"NSMicrophoneUsageDescription": "Only used while you talk to the AI. No sound is saved or sent anywhere."}

# the icon, from the drawing
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtGui import QGuiApplication, QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer
app = QGuiApplication([])
picture = QImage(512, 512, QImage.Format.Format_ARGB32)
picture.fill(0)
painter = QPainter(picture)
QSvgRenderer(os.path.join(root, "data", "mcos-local-ai.svg")).render(painter)
painter.end()
os.makedirs(workpath, exist_ok=True)
icon = os.path.join(workpath, "icon.png")
if not picture.save(icon):
    raise SystemExit("the icon couldn't be made")
datas.append((icon, "data"))

a = Analysis([os.path.join(root, "src/mcos-local-ai")], pathex=[src], hiddenimports=hidden,
             datas=datas, excludes=["tkinter"], runtime_hooks=[os.path.join(SPECPATH, "runtime.py")])
pyz = PYZ(a.pure)
utf8 = [("X utf8_mode=1", None, "OPTION")]  # files are UTF-8, like on Linux
gui = EXE(pyz, a.scripts, utf8, exclude_binaries=True, name="MCOS AI", console=False, icon=icon)

coll = COLLECT(gui, a.binaries, a.datas, name="MCOS AI")
