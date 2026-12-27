"""Editor-deel: melden dat er een nieuwe versie is, en hem na een klik downloaden en starten (het werk doet update.py)."""
import queue
import threading
import dearpygui.dearpygui as dpg

import update
from version import UPDATE_URL, VERSION


class EditorUpdate:
    """Editor-deel: nieuwe versies. Zie editor.py."""

    def init_update(self):
        self.upd_events, self.upd_info, self.upd_busy, self.upd_done = queue.Queue(), None, False, None

    def start_update_check(self, url=UPDATE_URL):
        """In een eigen thread: een trage website houdt de editor niet op. Zonder adres gebeurt er niets."""
        app = update.app_path()
        if app:
            update.clean_up(app)
        if url:
            self._update_thread(lambda: ("found", update.check(url)), quiet=True)

    def _update_thread(self, work, quiet=False):
        def run():
            try:
                self.upd_events.put(work())
            except Exception as e:                      # noqa: BLE001  geen internet, website stuk, schijf vol, ...
                self.upd_events.put(("quiet" if quiet else "failed", e))
        threading.Thread(target=run, daemon=True).start()

    def poll_update(self):
        while not self.upd_events.empty():
            kind, x = self.upd_events.get()
            if kind == "found" and x:
                self.upd_info = x
                dpg.configure_item(self.upd_btn, show=True, label=f"Version {x['version']} available")
            elif kind == "progress":
                dpg.set_value(self.upd_text, f"downloaden: {x[0] / 1048576:.1f} van {x[1] / 1048576:.1f} MB")
            elif kind == "failed":
                self.upd_busy = False
                dpg.set_value(self.upd_text, f"Niet gelukt: {x}. Er is niets veranderd.")
            elif kind == "ready":
                self.finish_update(*x)

    def show_update(self):
        x = self.upd_info
        if not x:
            return
        if not self.upd_busy:
            app = update.app_path()
            text = f"Versie {x['version']} is er; dit is {VERSION}." + (f"\n\n{x['notes']}" if x["notes"] else "")
            if not app:
                text += f"\n\nDownload hem zelf: {x['url']}"
            elif update.target_for(app) != app:
                text += f"\n\nOp de plaats van deze app kan niets bewaard worden: de nieuwe komt in\n{update.target_for(app)}"
            dpg.set_value(self.upd_text, text)
            dpg.configure_item(self.upd_go, show=bool(app))
        dpg.configure_item("update_modal", show=True)

    def run_update(self):
        app = update.app_path()
        if self.upd_busy or not app or not self.upd_info:
            return
        if self.unsaved():
            return dpg.set_value(self.upd_text, "Je patch is nog niet opgeslagen. Sla hem eerst op (File > Save); de editor start zo opnieuw.")
        self.upd_busy, info, target = True, self.upd_info, update.target_for(app)
        dpg.set_value(self.upd_text, "downloaden...")
        self._update_thread(lambda: ("ready", (update.download(info, target, lambda *n: self.upd_events.put(("progress", (n[0], info["size"])))), target)))

    def finish_update(self, path, target):
        self.upd_busy = False
        if self.unsaved():                              # tijdens het downloaden nog iets veranderd
            update._remove(path)
            return dpg.set_value(self.upd_text, "Je patch is intussen veranderd. Sla hem op en probeer het opnieuw.")
        try:
            update.install(path, target)
        except OSError as e:
            update._remove(path)
            return dpg.set_value(self.upd_text, f"Niet gelukt: {e}. Er is niets veranderd.")
        self.upd_done = target                          # run() sluit af en start daarna de nieuwe
        dpg.stop_dearpygui()
