"""Test editor/update.py en ed_update.py: een nieuwe versie zien, downloaden, controleren en vervangen, tegen een webserver op localhost."""
import hashlib
import http.server
import json
import os
import sys
import tempfile
import threading
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "editor"))
import update
from version import UPDATE_URL

FAILS = 0
APP = b"MZ" + os.urandom(3_000_000)
FILES = {}


def ok(name, cond, info=""):
    global FAILS
    FAILS += not cond
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/weg":
            self.send_response(302); self.send_header("Location", "/direk.json"); self.end_headers()
            return
        body = FILES.get(self.path.split("?")[0])
        self.send_response(200 if body is not None else 404)
        cut = self.path.startswith("/kort")
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write((body or b"")[:1000] if cut else body or b"")

    def log_message(self, *a):
        pass


def error(fn):
    try:
        fn()
    except update.UpdateError as e:
        return str(e)
    except Exception as e:                    # noqa: BLE001
        return repr(e)
    return None


def info(**kw):
    d = {"version": "1.2", "url": "app/Direk.exe", "sha256": hashlib.sha256(APP).hexdigest(), "size": len(APP), "notes": "beter"}
    d.update(kw)
    FILES["/direk.json"] = json.dumps(d).encode()


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    url = base + "/direk.json"
    FILES["/app/Direk.exe"] = APP
    FILES["/kort.exe"] = APP
    info()
    ok("standaard: geen adres, dus nergens naar kijken", UPDATE_URL == "" and update.check() is None)
    x = update.check(url, "1.0")
    ok("nieuwere versie gezien, relatief adres aangevuld", x and x["version"] == "1.2" and x["url"] == base + "/app/Direk.exe" and x["notes"] == "beter", str(x))
    ok("dezelfde of oudere versie: niets", update.check(url, "1.2") is None and update.check(url, "1.2.0") is None and update.check(url, "2.0") is None)
    ok("1.10 is nieuwer dan 1.9", update.number("1.10") > update.number("1.9"))
    ok("omleiding", (update.check(base + "/weg", "1.0") or {}).get("version") == "1.2")
    ok("alleen https (behalve localhost)", error(lambda: update.check("http://example.com/direk.json", "1.0")) == "alleen https")
    info(url="http://example.com/Direk.exe")
    ok("... ook voor de app zelf", error(lambda: update.check(url, "1.0")) == "alleen https")
    ok("404: een fout", "404" in (error(lambda: update.check(base + "/niets", "1.0")) or ""))
    FILES["/direk.json"] = b"<html>"
    ok("geen json: een fout", "klopt niet" in (error(lambda: update.check(url, "1.0")) or ""))
    FILES["/direk.json"] = b"x" * 100_000
    ok("veel te grote json: een fout", "te groot" in (error(lambda: update.check(url, "1.0")) or ""))

    with tempfile.TemporaryDirectory() as d:
        app = os.path.join(d, "Direk.exe")
        with open(app, "wb") as f:
            f.write(b"oud")
        steps = []
        path = update.download(x, app, lambda n, t: steps.append(n))
        ok("download compleet, met voortgang", open(path, "rb").read() == APP and steps[-1] == len(APP) and len(steps) > 3)
        update.install(path, app)
        ok("vervangen, de oude ernaast", open(app, "rb").read() == APP and open(app + update.OLD, "rb").read() == b"oud" and not os.path.exists(path))
        update.clean_up(app)
        ok("na het starten: de oude weg", os.listdir(d) == ["Direk.exe"], str(os.listdir(d)))
        for name, bad in (("som klopt niet", {"sha256": "0" * 64}), ("te kort", {"size": len(APP) + 5}), ("te lang", {"size": len(APP) - 5}),
                          ("afgebroken", {"url": base + "/kort.exe"})):
            e = error(lambda: update.download(dict(x, **bad), app))
            ok(f"{name}: fout, en er blijft niets liggen", e and os.listdir(d) == ["Direk.exe"], str((e, os.listdir(d))))
        ok("doel: de plaats van de app", update.target_for(app) == app)
        if sys.platform == "win32":
            ok("doel bij een alleen-lezen plaats: Documenten", os.path.basename(update.target_for(r"C:\Windows\Direk.exe")) == "Direk.exe"
               and "Windows" not in update.target_for(r"C:\Windows\Direk.exe"))

        # het editordeel, met een nep-venster
        shown = {}
        dpg = types.ModuleType("dearpygui.dearpygui")
        dpg.configure_item = lambda i, **kw: shown.setdefault(i, {}).update(kw)
        dpg.set_value = lambda i, v: shown.setdefault(i, {}).update(value=v)
        dpg.stop_dearpygui = lambda: shown.update(stop=True)
        pkg = types.ModuleType("dearpygui"); pkg.dearpygui = dpg
        sys.modules["dearpygui"], sys.modules["dearpygui.dearpygui"] = pkg, dpg
        import ed_update

        class Ed(ed_update.EditorUpdate):
            upd_btn, upd_text, upd_go = "btn", "text", "go"
            dirty = True
            def unsaved(self): return self.dirty

        def until(cond):
            t = time.time() + 10
            while time.time() < t and not cond():
                ed.poll_update(); time.sleep(0.01)
            return cond()
        ed = Ed(); ed.init_update()
        ed.start_update_check("")
        ok("editor zonder adres: geen thread, geen knop", ed.upd_events.empty() and not shown)
        ed.start_update_check(base + "/niets"); time.sleep(0.5); ed.poll_update()
        ok("website stuk bij het starten: stil", not shown, str(shown))
        info()
        ed.start_update_check(url)
        ok("nieuwe versie: de knop verschijnt", until(lambda: shown.get("btn", {}).get("show")) and "1.2" in shown["btn"]["label"], str(shown))
        ed.show_update()
        ok("geen app (vanuit de broncode): alleen het adres", shown["go"]["show"] is False and "Direk.exe" in shown["text"]["value"])
        update.app_path = lambda: app
        ed.show_update()
        ok("app: knop om te downloaden, met de tekst", shown["go"]["show"] and "beter" in shown["text"]["value"])
        ed.run_update()
        ok("patch niet opgeslagen: eerst opslaan", "opgeslagen" in shown["text"]["value"] and not ed.upd_busy)
        ed.dirty = False
        with open(app, "wb") as f:
            f.write(b"oud")
        ed.run_update()
        ok("downloaden, vervangen en afsluiten", until(lambda: shown.get("stop")) and ed.upd_done == app and open(app, "rb").read() == APP, str(shown))
        shown.pop("stop"); ed.upd_done = None; ed.upd_info = dict(x, sha256="0" * 64)
        ed.run_update()
        ok("beschadigde download: melding, de app blijft", until(lambda: "Niet gelukt" in shown["text"]["value"]) and not shown.get("stop") and open(app, "rb").read() == APP)
    print("ALLES OK" if not FAILS else f"{FAILS} FOUT")
    return FAILS


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
