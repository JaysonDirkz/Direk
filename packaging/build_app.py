"""Bouwt de Direk-editor als app voor het systeem waarop dit draait, en pakt hem in als zip in dist/.

    pip install pyinstaller dearpygui pyserial
    python packaging/build_app.py            (Windows: py -3 packaging/build_app.py)

Uitkomst: dist/Direk-windows.zip, dist/Direk-macos-arm64.zip, dist/Direk-linux.zip, ...
PyInstaller kan niet cross-compileren: de Mac- en Linux-versies bouwt de workflow .github/workflows/editor-apps.yml.
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
WORK = os.path.join(ROOT, "build", "pyinstaller")


def target_name():
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos-" + ("arm64" if platform.machine() == "arm64" else "x86_64")
    return "linux-" + platform.machine()


def zip_tree(src, zip_path):
    """Zipt een bestand of map; bewaart de uitvoerbaar-bits (een .app of Linux-bestand werkt anders niet na uitpakken)."""
    base = os.path.dirname(src)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        paths = [src] if os.path.isfile(src) else [os.path.join(d, f) for d, _, fs in os.walk(src) for f in fs]
        for p in paths:
            info = zipfile.ZipInfo.from_file(p, os.path.relpath(p, base))
            info.compress_type = zipfile.ZIP_DEFLATED
            if os.path.islink(p):                   # symlinks in een .app-framework als link bewaren
                info.external_attr = 0o120777 << 16
                z.writestr(info, os.readlink(p))
            else:
                with open(p, "rb") as f:
                    z.writestr(info, f.read())


def write_info(app):
    """dist/direk.json: wat de editor op je website leest om te zien of er een nieuwe versie is (editor/update.py)."""
    sys.path.insert(0, os.path.join(ROOT, "editor"))
    from version import VERSION
    with open(app, "rb") as f:
        body = f.read()
    path = os.path.join(DIST, "direk.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": VERSION, "url": os.path.basename(app), "sha256": hashlib.sha256(body).hexdigest(), "size": len(body), "notes": ""},
                  f, indent=1, ensure_ascii=False)
    return path


def main():
    spec = os.path.join(ROOT, "packaging", "direk.spec")
    subprocess.run([sys.executable, "-OO", "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", DIST, "--workpath", WORK, spec], check=True)
    if sys.platform == "win32":
        app = os.path.join(DIST, "Direk.exe")
    elif sys.platform == "darwin":
        app = os.path.join(DIST, "Direk.app")
        shutil.rmtree(os.path.join(DIST, "Direk"), ignore_errors=True)   # tussenstap van BUNDLE
    else:
        app = os.path.join(DIST, "Direk")
    zip_path = os.path.join(DIST, "Direk-%s.zip" % target_name())
    zip_tree(app, zip_path)
    print("klaar:", app)
    print("zip:  ", zip_path)
    if sys.platform == "win32":
        print("json: ", write_info(app))


if __name__ == "__main__":
    main()
