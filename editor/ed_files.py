"""Editor-deel: de patch als bestand opslaan en openen (ook erin slepen) en de projectmap."""
import json
import os
import time
import dearpygui.dearpygui as dpg

import subfiles
from pdfile import dict_to_pd, is_pd_text, pd_to_dict
from compiler import Graph, GraphError


class EditorFiles:
    """Editor-deel: bestanden. Zie editor.py."""

    # ---- opslaan / laden ------------------------------------------------------------------
    def _snapshot(self):
        return json.dumps(self.cv.root.to_dict(), sort_keys=True)

    def unsaved(self):
        """Is er in de editor iets dat niet in een bestand staat? (Een lege, nooit opgeslagen patch telt niet.)"""
        if self._saved_snapshot is None:
            return bool(self.cv.root.nodes)
        return self._snapshot() != self._saved_snapshot

    def write_patch(self, path):
        """Schrijft de patch. In een project (een map met subpatchers/) ook de subpatches die nieuw of hier veranderd zijn."""
        left = {}
        try:
            if subfiles.is_project(path):
                left = subfiles.save_all(self.cv.root, subfiles.sub_dir(path))   # eerst: zet "synced" in de patch
            text = dict_to_pd(dict(self.cv.root.to_dict(), update_hz=self.update_hz, rates=1))   # rates: block-rate-regels
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            self.set_msg(f"opslaan mislukt: {e}")
            return False
        self.cur_path, self._saved_snapshot = path, self._snapshot()
        self.set_project(path)
        self.set_msg(f"opgeslagen: {path}" + self.sync_note(left))
        return True

    def set_project(self, path):
        """De subpatchers-map van het project van `path` (of geen, voor een los bestand)."""
        self.cv.sub_folder = subfiles.sub_dir(path) if subfiles.is_project(path) else None
        self.refresh_sub_status()

    def refresh_sub_status(self):
        self._sub_check = time.time()
        self.sub_status = subfiles.statuses(self.cv.root, self.cv.sub_folder) if self.cv.sub_folder else {}

    @staticmethod
    def sync_note(left):
        """Melding voor subpatches die niet synchroon zijn met hun bestand."""
        if not left:
            return ""
        return "; niet synchroon: " + ", ".join(f"{k} ({subfiles.TEXT[v]})" for k, v in sorted(left.items())) + \
            " - rechtsklik op de box: opnieuw laden of opslaan naar bestand"

    def save(self, *_):
        path = dpg.get_value(self.file_name)
        if not subfiles.is_project(path):                       # een los bestand: eerst een project van maken
            self.set_msg("deze patch staat nog niet in een projectmap: kies een plek en een naam (Opslaan als)")
            return self.save_as()
        self.write_patch(path)

    def save_as(self, *_):
        """Opent de bestandskiezer in de map van het huidige bestand, met de huidige naam voorgevuld."""
        cur = os.path.abspath(dpg.get_value(self.file_name) or "patch.pd")
        name = os.path.splitext(os.path.basename(cur))[0] or "patch"
        dpg.configure_item("saveas_dlg", default_path=os.path.dirname(cur), default_filename=name, show=True)

    def on_save_as(self, sender, app_data, *_):
        path = (app_data or {}).get("file_path_name", "")
        if not path:
            return
        while path.lower().endswith(".pd.pd"):                # de kiezer plakt het filter er soms nog eens achter
            path = path[:-3]
        path = subfiles.project_path(path)                   # <map>/<naam>/<naam>.pd, of in een bestaand project
        try:
            os.makedirs(subfiles.sub_dir(path), exist_ok=True)
        except OSError as e:
            return self.set_msg(f"opslaan mislukt: {e}")
        if self.write_patch(path):
            dpg.set_value(self.file_name, path)

    def open_file(self, *_):
        """Openen...: de bestandskiezer in de map van het huidige bestand."""
        cur = os.path.abspath(dpg.get_value(self.file_name) or "patch.pd")
        dpg.configure_item("open_dlg", default_path=os.path.dirname(cur), show=True)

    def on_open(self, sender, app_data, *_):
        path = (app_data or {}).get("file_path_name", "")
        while path.lower().endswith((".pd.pd", ".json.json")):   # de kiezer plakt het filter er soms nog eens achter
            path = os.path.splitext(path)[0]
        if path:
            self.open_dropped([path])

    def open_dropped(self, paths):
        """Bestanden uit de Verkenner op het venster gesleept: open het eerste .pd-bestand (of een oud .json-bestand) (met de vraag om eerst op te slaan)."""
        js = [p for p in paths if p.lower().endswith((".pd", ".json"))]
        if not js:
            return self.set_msg("losgelaten bestand is geen .pd")
        if self._load_pending:
            return self.set_msg("beantwoord eerst de vraag over opslaan")
        dpg.set_value(self.file_name, js[0])
        self.request_load()

    def request_load(self, *_):
        """Laden: eerst vragen wat er met de huidige, niet opgeslagen patch moet gebeuren."""
        if self.unsaved():
            dpg.set_value(self.load_text, f"De huidige patch ({self.cur_path or 'nog zonder naam'}) is niet opgeslagen. "
                                          f"Wil je hem opslaan voordat je '{dpg.get_value(self.file_name)}' opent?")
            self._load_pending = True                        # show_load_modal() toont de vraag in de hoofdlus
        else:
            self.load()

    def show_load_modal(self):
        """Elk frame: staat de vraag over opslaan open maar is het venster dicht, dan opnieuw tonen. Een modaal venster dat
        opengaat terwijl een ander modaal venster sluit (de Open-dialoog roept on_open aan terwijl hij sluit) gaat in
        Dear PyGui meteen weer dicht; dan bleef de editor wachten op een vraag die niet te zien was."""
        if not self._load_pending or self.sync_state == "ask":
            return
        shown = lambda tag: dpg.get_item_configuration(tag)["show"]
        if not shown("load_modal") and not shown("open_dlg") and not shown("saveas_dlg"):
            dpg.configure_item("load_modal", show=True)

    def load_answer(self, what):
        dpg.configure_item("load_modal", show=False)
        self._load_pending = False
        if what == "cancel":
            return self.set_msg("laden geannuleerd")
        if what == "save":
            path = self.cur_path
            if not path:                                       # nog geen bestand: kies een naam die niets overschrijft
                path = "patch.pd"
                if os.path.exists(path):
                    path = time.strftime("patch-%Y%m%d-%H%M%S.pd")
            if not self.write_patch(path):
                return
        self.load()

    def load(self, *_):
        path = dpg.get_value(self.file_name)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            data = pd_to_dict(text) if is_pd_text(text) else json.loads(text)   # .json: het oude formaat
            g = Graph.from_dict(data)
        except (OSError, ValueError, KeyError, IndexError, GraphError) as e:
            return self.set_msg(f"laden mislukt: {e}")
        try:
            self.update_hz = max(1, min(100, int(data.get("update_hz", self.update_hz))))
        except (TypeError, ValueError, AttributeError):
            pass
        dpg.set_value(self.update_input, self.update_hz)
        self.cv.set_graph(g)
        self.rate_check = data.get("rates") is None     # bewaard met de regels van voor block-rate: na het compileren melden wat verandert
        old = path.lower().endswith(".json")
        if old:                                 # oud formaat: Opslaan schrijft <naam>.pd ernaast
            path = os.path.splitext(path)[0] + ".pd"
            dpg.set_value(self.file_name, path)
        self.cur_path, self._saved_snapshot = path, (None if old else self._snapshot())
        self.set_project(path)
        self.cv.fix_overlaps()                  # na de momentopname: verschoven boxes tellen als niet opgeslagen (Ctrl+Z zet terug)
        self.cellvals.clear()
        self.set_msg(f"geladen: {path}" + (" (oud .json-formaat: Opslaan schrijft dit .pd-bestand)" if old else "") + self.sync_note({k: v for k, v in self.sub_status.items() if v in subfiles.OUT_OF_SYNC}))
        self.mark_dirty()
