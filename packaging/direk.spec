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

# Wat de editor niet gebruikt maar PyInstaller wel meeneemt: zonder is de app 6,4 in plaats van 10 MB, en past hij op de Daisy
# (platform/daisy/DaisyUsb.h). Komt er een import bij die hierin staat, dan faalt de app bij het starten: haal hem dan weg.
UNUSED = """tkinter numpy matplotlib PIL ssl _ssl _hashlib unicodedata _decimal _pydecimal decimal fractions statistics email http ftplib
    urllib.request urllib.error urllib.response tarfile zipfile bz2 _bz2 lzma _lzma gzip pickle argparse optparse getopt gettext logging
    socket _socket select selectors subprocess mimetypes netrc nturl2path getpass stringprep csv _csv pprint calendar _strptime quopri uu
    base64 tracemalloc doctest pdb unittest xml dearpygui.demo importlib.metadata importlib.resources importlib.readers tempfile shlex
    concurrent asyncio multiprocessing _multiprocessing hmac secrets runpy webbrowser serial.rfc2217 serial.rs485
    serial.serialcli serial.serialjava serial.urlhandler serial.threaded serial.tools.miniterm serial.tools.hexlify_codec""".split()
if sys.platform != "win32":                         # alleen op Windows nagegaan; pyserial gebruikt daar select e.d. niet
    UNUSED = ["tkinter", "numpy", "matplotlib", "PIL"]

a = Analysis(
    [os.path.join(EDITOR, "editor.py")],
    pathex=[EDITOR],                                # canvas.py, compiler.py, ... importeren elkaar zonder pakketnaam
    datas=[(os.path.join(ROOT, "shared", f), "shared")      # protocol.py en ui_style.py zoeken in sys._MEIPASS/shared
           for f in ("nodes.json", "DejaVuSansMono.ttf", "DirekPixel.ttf", "DejaVuSansMono-LICENSE.txt")],
    hiddenimports=["canvas", "canvas_base", "canvas_mouse", "canvas_edit", "canvas_panel", "compiler", "nodespec", "graph", "device", "devcompile", "adopt",
                   "devcommon", "patchpack", "patchfile", "boxtext", "ui_style", "ed_draw", "ed_look",
                   "ed_files", "ed_device", "ed_touch", "touch", "ed_help", "ed_update", "update", "version", "router", "subfiles", "dropfiles", "link", "protocol", "dumpread"],
    excludes=UNUSED,
)
if sys.platform == "win32":                         # OpenSSL is er niet nodig, en de C-runtime zit in Windows 10 en later
    a.binaries = [b for b in a.binaries if not any(x in b[0].lower() for x in ("libcrypto", "libssl", "api-ms", "ucrtbase"))]
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, console=False, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
    app = BUNDLE(coll, name=NAME + ".app", bundle_identifier="nl.dirkxonic.direk",
                 info_plist={"NSHighResolutionCapable": True})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=NAME, console=False, upx=False)
