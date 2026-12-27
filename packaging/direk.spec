# PyInstaller-spec voor de Direk-editor: een app die start zonder Python te installeren.
# Bouwen: py -3 packaging/build_app.py (of: pyinstaller packaging/direk.spec vanuit de Direk-map).
# PyInstaller bouwt alleen voor het systeem waarop het draait; Mac en Linux bouwt .github/workflows/editor-apps.yml.
#   Windows / Linux: een enkel bestand (dist/Direk.exe, dist/Direk)
#   macOS:           dist/Direk.app (een map-app; een enkel bestand in een .app raadt PyInstaller af)
import os
import sys

ROOT = os.path.dirname(SPECPATH)                    # de Direk-map
EDITOR = os.path.join(ROOT, "editor")
NAME = "Direk"

a = Analysis(
    [os.path.join(EDITOR, "editor.py")],
    pathex=[EDITOR],                                # canvas.py, compiler.py, ... importeren elkaar zonder pakketnaam
    datas=[(os.path.join(ROOT, "shared", f), "shared")      # protocol.py en ui_style.py zoeken in sys._MEIPASS/shared
           for f in ("nodes.json", "DejaVuSansMono.ttf", "DirekPixel.ttf", "DejaVuSansMono-LICENSE.txt")],
    hiddenimports=["canvas", "canvas_base", "canvas_mouse", "canvas_edit", "canvas_panel", "compiler", "nodespec", "graph", "device", "devcompile", "adopt",
                   "devcommon", "patchpack", "patchfile", "boxtext", "ui_style", "ed_draw", "ed_look",
                   "ed_files", "ed_device", "ed_help", "ed_update", "update", "version", "router", "subfiles", "dropfiles", "link", "protocol", "dumpread"],
    excludes=["tkinter", "numpy", "matplotlib", "PIL"],
)
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, console=False, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
    app = BUNDLE(coll, name=NAME + ".app", bundle_identifier="nl.dirkxonic.direk",
                 info_plist={"NSHighResolutionCapable": True})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=NAME, console=False, upx=False)
