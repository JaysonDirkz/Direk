"""Editor-deel: de bediening van de patch naar het touchscreen sturen (menu Device), of als bestand bewaren. Zie touch.py."""
import os
import queue
import threading

import dearpygui.dearpygui as dpg

import patchfile
import touch
from compiler import Graph, GraphError
from link import list_port_labels
from ui_style import save_prefs

SIM_PORT = "socket://localhost:7433"
SIM_LABEL = "simulator (touch/sim.py)"


class EditorTouch:
    """Editor-deel: het touchscreen. Zie editor.py."""

    def build_touch(self):
        self.touch_busy, self.touch_done, self._touch_ports = False, queue.Queue(), {}
        with dpg.window(tag="touch_win", show=False, label="Touchscreen", pos=[220, 180], width=480, autosize=False):
            self.touch_text = dpg.add_text("", wrap=450)
            self.touch_combo = dpg.add_combo([], label="poort", width=320)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Stuur naar touchscreen", callback=self.touch_send)
                dpg.add_button(label="Bewaar als bestand", callback=self.touch_export)
            dpg.add_button(label="Koppeling uit de patch halen", callback=self.touch_clear)

    def open_touch(self, *_):
        self._touch_ports = {label: dev for dev, label in list_port_labels() if dev != (self.link_port if self.link else None)}
        self._touch_ports[SIM_LABEL] = SIM_PORT
        labels = list(self._touch_ports)
        old = self.prefs.get("touch_port")
        dpg.configure_item(self.touch_combo, items=labels)
        dpg.set_value(self.touch_combo, next((lab for lab, dev in self._touch_ports.items() if dev == old), labels[0]))
        names = [name for name, at, _ in touch.pages(self.cv.root) if at]
        dpg.set_value(self.touch_text, "Pagina's: " + (", ".join(names) if names else
                      "alle bediening van de patch op een pagina. Voor meer pagina's: subpatches met een naam als touch.mixer")
                      + ".\n\nElke box op een pagina krijgt een MIDI-adres (kanaal 16) en meldt zijn waarde terug aan het scherm.")
        dpg.configure_item("touch_win", show=True)

    def touch_ready(self):
        """Geeft de bediening haar adressen (een ongedaan-maakstap). Past dat niet op de Daisy, dan verandert er niets. True als het lukte."""
        try:
            test = Graph.from_dict(self.cv.root.to_dict())
            touch.assign(test)
            c = self.device.compile(test, dry=True)
            touch.layout(test)
        except (GraphError, touch.TouchError) as e:
            self.set_msg(f"touchscreen: {e}")
            return False
        self.cv.touch_links(touch.assign)
        self.touch_room = f"programma {len(c.program)} van {self.device.prog_bytes} bytes"
        return True

    def touch_name(self):
        return os.path.splitext(os.path.basename(self.cur_path))[0] if self.cur_path else ""

    def touch_send(self, *_):
        if self.touch_busy:
            return self.set_msg("touchscreen: er wordt al een layout gestuurd")
        label = dpg.get_value(self.touch_combo)
        port = self._touch_ports.get(label, label)
        if not port or not self.touch_ready():
            return
        self.prefs["touch_port"] = port
        save_prefs(self.prefs)
        root, name = Graph.from_dict(self.cv.root.to_dict()), self.touch_name()   # een kopie: het versturen loopt in een eigen thread
        self.touch_busy = True
        self.set_msg("touchscreen: layout sturen...")

        def work():
            try:
                self.touch_done.put(("ok",) + touch.upload(port, root, name))
            except Exception as e:                         # noqa: BLE001  (melden in de hoofdlus)
                self.touch_done.put(("fout", str(e), []))
        threading.Thread(target=work, daemon=True).start()

    def poll_touch(self):
        """Hoofdlus: de uitkomst van het versturen melden."""
        try:
            how, what, warn = self.touch_done.get_nowait()
        except queue.Empty:
            return
        self.touch_busy = False
        if how != "ok":
            return self.set_msg(f"touchscreen: {what}")
        self.set_msg(f"layout naar het touchscreen gestuurd ({what} bytes; {self.touch_room})" + "".join(f"; let op: {w}" for w in warn))

    def touch_export(self, *_):
        """Bewaart de layout naast de patch, als <naam>.touch.json."""
        if not self.cur_path:
            return self.set_msg("touchscreen: bewaar eerst de patch; de layout komt ernaast te staan")
        if not self.touch_ready():
            return
        lay, warn = touch.layout(self.cv.root, self.touch_name())
        path = os.path.splitext(self.cur_path)[0] + ".touch.json"
        try:
            patchfile.write_text(path, touch.dumps(lay).decode("utf-8"))
        except OSError as e:
            return self.set_msg(f"touchscreen: bewaren mislukt: {e}")
        self.set_msg(f"layout bewaard: {path}" + "".join(f"; let op: {w}" for w in warn))

    def touch_clear(self, *_):
        self.cv.touch_links(touch.clear)
        self.set_msg("touchscreen: adressen en terugmelding uit de patch gehaald (Ctrl+Z zet ze terug)")
