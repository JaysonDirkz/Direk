"""Editor-deel: de MCU (verbinden, het programma sturen, de graph ophalen of terugzetten, bewaren in de MCU,
overbelasting, de profiler en MIDI-learn)."""
import os
import queue
import time
import dearpygui.dearpygui as dpg

import canvas_base
import protocol as proto
import touch
from dumpread import DumpReader
from nodespec import AUDIO_DEFAULT, NOTE_WIDGETS, set_audio, state_index, states_of
from compiler import (GraphError, LEARN_WIDGETS, TYPES, VALUE_WIDGETS, build_mc_table, flatten, macro_sub, pack_patch,
    patch_offset, to_raw, unpack_patch, walk_fids)
from link import SerialLink, find_port, list_port_labels, port_id
from protocol import SPEC
from ui_style import (AUDIO_BLOCKS, AUDIO_RATES, ERR_RED, ERR_SHOW_S, OK_GREEN, OVL_LABELS, PING_TRIES, RECONNECT_S, RESET_WAIT, SAVE_DELAY,
                      USB_LAYOUTS, WARN_AMBER, block_label, rate_label, usb_label)


class EditorDevice:
    """Editor-deel: de MCU en MIDI-learn. Zie editor.py."""

    # ---- verbinding -------------------------------------------------------------------------
    def auto_select_port(self):
        """Is er precies een poort, dan kiezen we die (en verbinden kort daarna); bij meerdere kiezen we niets."""
        self.refresh_ports()
        if not self.link and len(self._port_map) == 1:
            label = next(iter(self._port_map))
            dpg.set_value(self.port_combo, label)
            self.auto_connect_at = time.time() + 0.1             # even wachten tot de poort echt vrij is

    def on_port_combo(self, sender, label):
        """Een poort kiezen in het uitklapmenu verbindt meteen."""
        if not self.link:
            self.connect_to(self._port_map.get(label, label).split(" - ")[0].strip())

    def refresh_ports(self, *_):
        ports = list_port_labels()
        self._port_map = {label: dev for dev, label in ports}
        dpg.configure_item(self.port_combo, items=[label for _, label in ports])

    def toggle_connect(self, *_):
        if self.reconnect_port and not self.link:              # aan het opnieuw verbinden: Disconnect stopt dat
            self.stop_reconnect()
            return self.set_msg("opnieuw verbinden gestopt")
        if self.link:
            self.flush_save()
            return self.disconnect("verbinding gesloten; de graph blijft op de MCU draaien")
        label = dpg.get_value(self.port_combo)
        self.connect_to(self._port_map.get(label, label))

    def connect_to(self, port, quiet=False):
        """Opent de poort. quiet: opnieuw verbinden na het wegvallen (geen melding als het (nog) niet lukt, en het
        opnieuw verbinden loopt door). Anders kiest de gebruiker deze verbinding: een lopend opnieuw verbinden stopt.
        True als de poort open is."""
        port = (str(port) if port else "").split(" - ")[0].strip()          # lijsttekst -> apparaatnaam (COM4)
        if not quiet:
            self.stop_reconnect()
        if not port or port == "None":
            self.set_msg("kies eerst een COM-poort")
            return False
        try:
            self.link = SerialLink(port, SPEC["baud"])
        except Exception as e:
            self.link = None
            if not quiet:
                self.set_msg(f"openen van {port} mislukt: {e}")
            return False
        self.link_port, self.link_id = port, port_id(port)
        dpg.set_item_label(self.connect_btn, "Disconnect")
        self.set_status(f"o verbinden met {port}...", WARN_AMBER)
        self.pong, self.ping_tries = None, 0
        self._settings_sent = None
        self._meta_sent = None                                  # onbekend wat er in de meta van deze MCU staat: de eerste opslag stuurt alles
        self.device.reset()                                     # nieuwe sessie: eerst RESET, dan alles opnieuw
        self.mark_dirty(RESET_WAIT)
        return True

    def disconnect(self, text, lost=False):
        """Sluit de verbinding. lost: de poort viel weg (niet de gebruiker): dan elke seconde opnieuw verbinden met
        dezelfde poort, tot het lukt of de gebruiker zelf verbindt, op Disconnect klikt of een andere poort kiest."""
        port, pong = self.link_port, self.pong
        if self.link:
            self.link.close()
            self.link = None
        dpg.set_item_label(self.connect_btn, "Connect")
        self.set_status("o niet verbonden", ERR_RED)
        self.cellvals.clear()
        self.act, self.cpu, self.blocksize = None, None, 0
        self.prof_on, self.prof, self._prof_buf = False, {}, None
        dpg.set_value(self.prof_chk, False)
        dpg.configure_item(self.ovl_combo, show=False)
        self.last_midi, self._last_seq, self.learn, self._meta_sent = None, None, None, None
        self.last_midi_out, self._last_out_seq = None, None
        self.pong = None
        self.offer_audio()
        self.sync_state, self.dump, self.save_at, self.save_inflight = None, None, None, False
        dpg.configure_item("sync_modal", show=False)
        if lost and port:
            if self.reconnect_port != port:                     # het vorige apparaat onthouden (een mislukte poging
                self.reconnect_pong = pong                      # na het wegvallen heeft er geen PONG van)
                self.reconnect_id = self.link_id
            self.reconnect_port, self.reconnect_tries = port, 0
            self.reconnect_at = time.time() + RECONNECT_S
            dpg.set_item_label(self.connect_btn, "Disconnect")  # Disconnect stopt het opnieuw verbinden
            self.set_status(f"o verbinding weg, opnieuw verbinden met {port}...", WARN_AMBER)
            text += f"; Direk verbindt opnieuw met {port} zodra hij terug is"
        else:
            self.stop_reconnect()
        self.set_msg(text)

    def stop_reconnect(self):
        self.reconnect_port, self.reconnect_pong, self.reconnect_at, self.reconnect_tries = None, None, None, 0
        self.reconnect_id = None
        if not self.link:
            dpg.set_item_label(self.connect_btn, "Connect")

    def maybe_reconnect(self):
        """Elke seconde: de weggevallen poort opnieuw proberen (hoofdlus)."""
        if not self.reconnect_port or self.link or self.reconnect_at is None or time.time() < self.reconnect_at:
            return
        self.reconnect_tries += 1
        self.reconnect_at = time.time() + RECONNECT_S
        port = self.reconnect_port = find_port(self.reconnect_id) or self.reconnect_port     # hetzelfde apparaat kan op een andere poort terugkomen
        if self.connect_to(port, quiet=True):
            self.set_msg(f"{port} is terug: opnieuw verbinden...")
        else:
            dpg.set_item_label(self.connect_btn, "Disconnect")
            self.set_status(f"o verbinding weg, opnieuw verbinden met {port} (poging {self.reconnect_tries})...", WARN_AMBER)

    def same_device(self, old, new):
        """Is het apparaat na opnieuw verbinden hetzelfde als ervoor (zelfde firmware en limieten)?"""
        keys = ("cells", "out_cells", "prog_bytes", "meta_bytes", "supported", "rates", "blocks", "dsp_size", "pool_fast", "pool_big")
        return old is not None and all(old.get(k) == new.get(k) for k in keys)

    # ---- programma sturen en terugkoppeling ----------------------------------------------------
    def mark_dirty(self, delay=0.05):
        self.dirty = True
        self.push_at = time.time() + delay

    def cells_div(self):
        """Milliseconden tussen twee CELLS-berichten, zo dat elke getalbox ongeveer update_hz keer per seconde ververst wordt."""
        chunks = max(1, -(-(self.compiled.watch_n if self.compiled else 0) // proto.CELLS_CHUNK))
        return max(1, min(65535, round(self.pong["report_hz"] / (self.update_hz * chunks))))

    def adopt_settings(self, watch):
        """Graph uit de MCU geladen: dan hoort ook zijn vernieuwsnelheid in de werkbalk."""
        if not self.pong:
            return
        chunks = max(1, -(-watch // proto.CELLS_CHUNK))
        div = max(1, int(self.pong.get("cells_div", 1)))
        self.update_hz = max(1, min(100, round(self.pong["report_hz"] / (div * chunks))))
        dpg.set_value(self.update_input, self.update_hz)
        self._settings_sent = div

    def on_settings(self, *_):
        try:
            self.update_hz = max(1, min(100, int(dpg.get_value(self.update_input))))
        except (TypeError, ValueError):
            return
        self.send_settings()
        self.schedule_save()

    def send_settings(self, force=False):
        if not self.link or self.pong is None:
            return
        cur = self.cells_div()
        if force or cur != self._settings_sent:
            try:
                self.link.send_frames([proto.msg_settings(cur)])
            except Exception as e:
                return self.disconnect(f"versturen mislukt: {e}", lost=True)
            self._settings_sent = cur

    def push_program(self):
        if self.sync_state or self.cv.hanging and self.cv.drag.get("rewire"):
            return self.mark_dirty(0.3)                        # eerst afmaken welke graph we houden, of waar de losgehaalde draad heen gaat
        self.dirty = False
        if self.link and self.pong is None:                     # eerst weten wat de firmware kan
            if self.ping_tries >= PING_TRIES:
                if self.reconnect_port:                         # opnieuw verbinden: de MCU start misschien nog op
                    return self.disconnect("geen antwoord van de MCU na opnieuw verbinden", lost=True)
                return self.set_msg("geen antwoord van de MCU: staat de firmware erop en klopt de baudrate?")
            self.ping_tries += 1
            self.link.ping()
            return self.mark_dirty(0.5)
        self.touch_refresh()                                    # nieuwe bediening op een touchscreen-pagina krijgt ook een adres
        try:
            c = self.device.compile(self.cv.root, dry=self.link is None)
        except GraphError as e:
            if e.uid in self.cv.root.nodes:
                self.err_until[e.uid] = float("inf")                # rood tot de fout weg is
            inner = getattr(e, "inner_uid", None)
            if inner is not None:
                self.err_until[inner] = float("inf")                # (de box in het subpatch zelf, als je daar kijkt)
            return self.set_msg(f"graph niet gestuurd: {e}")    # de MCU draait gewoon het vorige programma door
        if self.compiled is None or c.offsets != self.compiled.offsets:
            self.prof = {}                                      # andere instructies: de oude meting klopt niet meer
        self.compiled = c
        self.update_room(c)
        self.err_until = {u: v for u, v in self.err_until.items() if v != float("inf")}
        self.cell_uid = c.uid_of_cell()
        self.cv.delays, self.cv.delay_wires = c.delays, c.delay_wires
        if self.link:
            fresh = self.device._need_reset                    # na een RESET de instellingen opnieuw sturen
            self.odd_stats = 0
            try:
                self.link.send_frames(self.device.frames(c))
            except Exception as e:
                self.device.reset()
                return self.disconnect(f"versturen mislukt: {e}", lost=True)
            self.send_settings(force=fresh)
            self.schedule_save()
            self.set_msg(f"{len(c.order)} nodes gestuurd ({len(c.program)} bytes)"
                         + (f", {len(c.delays)} draad(en) met een sample vertraging" if c.delays else ""))

    # ---- keuze bij verbinden, graph uit de MCU halen -----------------------------------------
    def ask_sync(self):
        n = self.pong["prog_len"]
        dpg.set_value(self.sync_text, f"Op de MCU draait al een graph ({n} bytes programma), en in de editor staat ook een patch.\n\n"
                      "Wil je de graph uit de MCU laden (jouw huidige patch in de editor wordt dan vervangen), "
                      "of de patch uit de editor naar de MCU uploaden (de graph daar wordt dan vervangen)?")
        dpg.configure_item("sync_modal", show=True)
        self.sync_state = "ask"

    def choose_upload(self, *_):
        dpg.configure_item("sync_modal", show=False)
        self.sync_state = None
        self.device.reset()
        self.send_modes()
        self.mark_dirty(0.0)

    def choose_load(self, *_):
        dpg.configure_item("sync_modal", show=False)
        self.request_dump()

    def request_dump(self):
        if not self.link:
            return
        self.sync_state = "dump"
        dv = self.device
        self.dump = DumpReader(dv.prog_bytes, dv.cells, dv.meta_bytes)
        self.set_msg("graph uit de MCU ophalen...")
        self.dump_step(self.dump.start(time.time()))

    def dump_step(self, frame):
        """Stuurt de volgende vraag van de DumpReader. Lukt het ophalen niet, dan de verbinding verbreken: anders zou de volgende
        wijziging in de editor de patch op de MCU overschrijven."""
        if self.dump.failed:
            return self.disconnect("graph uit de MCU ophalen mislukt: er bleven stukken ontbreken. De patch op de MCU is niet veranderd; "
                                   "klik op Connect om het opnieuw te proberen")
        if frame is not None:
            try:
                self.link.send_frames([frame])
            except Exception as e:
                self.disconnect(f"versturen mislukt: {e}", lost=True)

    def on_dump(self, kind, data):
        d = self.dump
        if d is None or self.sync_state != "dump":
            self.on_probe(kind, data)
            return
        frame = d.feed(kind, data, time.time())
        if not d.done:
            return self.dump_step(frame)
        self.sync_state = None
        self.dirty = False                      # connect_to() plande een zending; de patch van de MCU gaat voor op wat er in de editor stond
        prog, cells, meta, how = d.prog, d.cells, d.meta, ""
        mine = self.rate, self.block
        self.use_usb(*d.usb)
        self.use_audio(d.rate or self.pong["sample_rate"], d.block)         # voor het terugrekenen: daar kan de samplerate in zitten
        try:
            g = self.device.adopt(d.plen, d.watch, prog, cells, meta, d.ctrl)
            rec = unpack_patch(meta)            # de complete patch (subpatches, namen), als de editor hem bewaard heeft
            self._recalled_file = None
            if rec is not None:
                try:
                    g = self.device.recall(rec, prog, cells)
                    self._recalled_file = rec.get("file")
                    how = " (complete patch" + (f" '{rec['file']}'" if rec.get("file") else "") + ")"
                except GraphError as e:
                    how = f" (plat: {e})"
            if getattr(g, "has_if", False):                 # plat zou alles altijd aan staan: dan liever niet laden
                raise GraphError("er staat een if-box in, en de complete patch staat niet (goed) op de MCU" + how)
            c = self.device.compile(g, dry=True)
        except GraphError as e:
            self.use_audio(*mine)
            # verbreken: anders overschrijft de volgende wijziging in de editor de patch op de MCU
            return self.disconnect(f"graph uit de MCU laden mislukt: {e}. De patch op de MCU is niet veranderd; om hem te vervangen: "
                                   "open of maak een patch, klik op Connect en kies uploaden")
        self.cv.set_graph(g)
        self.cellvals.clear()
        self.adopt_settings(d.watch)
        self._saved_snapshot = self._snapshot()
        self.cv.fix_overlaps()                              # overlappende boxes uit elkaar (Ctrl+Z zet ze terug)
        self.compiled, self.cell_uid, self.cv.delays, self.cv.delay_wires = c, c.uid_of_cell(), c.delays, c.delay_wires
        self.ovl = d.ovl if d.ovl < len(OVL_LABELS) else 0
        dpg.set_value(self.ovl_combo, OVL_LABELS[self.ovl])
        self._meta_sent = meta                  # wat er nu werkelijk in de meta van de MCU staat
        self.dump = None
        self.set_msg(f"graph uit de MCU geladen: {len(g.nodes)} boxes{how}")
        if c.program != prog:                               # niet precies terug te bouwen: laat de PC het verschil sturen
            self.mark_dirty(0.2)

    # ---- bewaren in de MCU ------------------------------------------------------------------
    def meta_bytes(self):
        """Wat de editor in de meta-ruimte van de MCU zet: posities (per uitgangscel), de mc-tabel en, als er ruimte is,
        de complete patch met subpatches, namen en MIDI-learn (zie compiler.pack_patch)."""
        meta = bytearray(self.device.meta_bytes)
        if self.compiled:
            root, o = self.cv.root, self.device.out_cells
            poff = patch_offset(len(meta))
            for uid, cell in self.compiled.out_cell.items():
                if uid in root.nodes and 2 * cell + 1 < 2 * o:
                    x, y = root.nodes[uid]["pos"]
                    meta[2 * cell], meta[2 * cell + 1] = max(1, min(255, round(x / 16))), max(1, min(255, round(y / 16)))   # nooit 0: (0, 0) betekent 'geen box'
            flat = flatten(root)[0]                             # de mc-tabel volgt de platte graph (die bouwt adopt() terug), ook met subpatches
            if all(u in self.compiled.chan or TYPES[n["type"]]["kind"] == "virtual" for u, n in flat.nodes.items()):
                table = build_mc_table(flat, self.compiled, (poff or len(meta)) - 2 * o)
                if table is None:
                    if not self._mc_warned:
                        self._mc_warned = True
                        self.set_msg("bus-boxen te groot om terug te laden uit de MCU (ze werken wel); laden geeft gewone boxes")
                else:
                    self._mc_warned = False
                    meta[2 * o:2 * o + len(table)] = table
            if poff is not None:
                pk = self.packed_patch()
                if len(pk) <= len(meta) - poff:
                    meta[poff:poff + len(pk)] = pk
                    self._patch_warned = False
                elif not self._patch_warned:
                    self._patch_warned = True
                    self.set_msg(f"patch te groot om compleet in de MCU te bewaren ({len(pk)} bytes); "
                                 "laden uit de MCU geeft dan een platte graph")
                lay = self.touch_packed()                       # erachter: de layout voor een touchscreen
                fits = not lay or touch.add_to_meta(meta, lay)
                if not fits and not self._touch_warned:
                    self.set_msg("de layout voor het touchscreen past niet meer bij de patch in de MCU; stuur hem rechtstreeks naar het scherm")
                self._touch_warned = not fits
        return bytes(meta)

    def packed_patch(self):
        """De patch ingepakt voor de meta-ruimte; onthouden zolang patch en celindeling niet veranderen."""
        key = (self._snapshot(), id(self.compiled), tuple(sorted(self.device._s.bufs.items())))
        if key != self._pk_key:
            name = os.path.basename(self.cur_path) if self.cur_path else self._recalled_file
            self._pk = pack_patch(self.cv.root, self.compiled, self.device._s.bufs, {"file": name} if name else None)
            self._pk_key = key
        return self._pk

    def set_autosave(self, on):
        self.autosave = on
        if not on:
            self.save_at = None                                # een al geplande opslag vervalt

    def schedule_save(self):
        if self.autosave and self.link:
            self.save_at = time.time() + SAVE_DELAY

    def maybe_save(self):
        now = time.time()
        if not self.link or self.pong is None or self.sync_state or self.dirty or self.compiled is None:
            return
        if now - self._meta_check > 0.3:                      # boxes verplaatst? dan ook de posities bewaren
            self._meta_check = now
            try:
                changed = self.meta_bytes() != self._meta_sent
            except GraphError:                                 # de patch heeft nu een fout: niets bewaren
                changed = False
            if self.autosave and self.save_at is None and changed:
                self.schedule_save()
        if self.save_at is not None and now >= self.save_at:
            self.save_now()

    def save_now(self, *_):
        self.save_at = None
        if not self.link or self.pong is None or self.dirty or self.compiled is None:
            return self.set_msg("nog niet verbonden of nog niet gestuurd: niets te bewaren")
        try:
            meta = self.meta_bytes()
        except GraphError as e:
            return self.set_msg(f"niet bewaard: de patch heeft een fout ({e})")
        old, C = self._meta_sent, proto.META_CHUNK
        if old is not None and len(old) != len(meta):
            old = None
        # alleen de stukken die veranderd zijn (de meta is 24 kB); weet de editor niet wat er staat, dan alles
        frames = [proto.msg_meta_write(o, meta[o:o + C]) for o in range(0, len(meta), C) if old is None or old[o:o + C] != meta[o:o + C]]
        frames.append(proto.msg_save())
        try:
            self.link.send_frames(frames)
        except Exception as e:
            return self.disconnect(f"versturen mislukt: {e}", lost=True)
        self._meta_sent = meta
        self.save_inflight = True

    def flush_save(self, timeout=None):
        """Voor het sluiten: een lopende of geplande opslag afmaken (wachten op SAVED)."""
        if self.link and self.save_at is not None and not self.dirty:
            self.save_now()
        end = time.time() + (3.0 if timeout is None else timeout)
        while self.link and self.save_inflight and time.time() < end:
            self.poll_events()
            time.sleep(0.02)

    def resync(self):
        """Begin opnieuw: nieuwe sessie (RESET) en alles opnieuw sturen. Hoogstens een keer per seconde."""
        now = time.time()
        if now - self._last_resync < 1.0:
            return
        self._last_resync = now
        self.device.reset()
        self._meta_sent = None                                 # na een fout of herstart van de MCU: bij de volgende opslag alles sturen
        self.mark_dirty(0.1)

    def poll_events(self):
        fresh_cells = False
        while self.link:
            try:
                ev = self.link.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "cells" and not self.dirty:
                for k, v in enumerate(ev[2]):
                    self.cellvals[ev[1] + k] = v
                fresh_cells = True
            elif kind == "pong":
                if self.pong is not None:
                    continue                                    # een dubbele PONG van een herhaalde ping
                if ev[1]["version"] != SPEC["protocol_version"]:
                    self.set_msg(f"firmware spreekt protocol {ev[1]['version']}, deze editor {SPEC['protocol_version']}: "
                                 "bouw de firmware opnieuw met deze Direk-versie")
                    self.ping_tries = PING_TRIES
                    self.stop_reconnect()                       # opnieuw proberen helpt dan niet
                else:
                    self.pong = ev[1]
                    self.device.configure(self.pong)            # limieten en ondersteunde nodes, en nieuwe sessie
                    canvas_base.MAX_NODES = self.device.out_cells   # de canvas leest hem daar (canvas_base.MAX_NODES)
                    self.set_status("* MCU verbonden", OK_GREEN)
                    if self.pong["flags"] & 2:
                        self.link.profile(False)                # een profiler van een vorige sessie stoppen
                    dpg.configure_item(self.ovl_combo, show=bool(self.pong["flags"] & 4))
                    self.offer_audio()
                    theirs, mine = self.pong["prog_len"] > 0, len(self.cv.root.nodes) > 0
                    back = self.reconnect_port is not None
                    same = back and self.same_device(self.reconnect_pong, self.pong)
                    if back:
                        self.stop_reconnect()
                    if same and mine:                           # opnieuw verbonden met hetzelfde apparaat: de editor
                        self.send_modes()                    # was net nog verbonden, zijn patch gaat zonder vraag mee
                        self.mark_dirty(0.0)
                        self.set_msg(f"opnieuw verbonden met {self.link_port}; de patch uit de editor is opnieuw gestuurd")
                    elif theirs and mine:
                        if back:
                            self.set_msg(f"opnieuw verbonden met {self.link_port}, maar het apparaat is anders dan ervoor")
                        self.ask_sync()
                    elif theirs:
                        self.request_dump()                     # neemt ook de overbelastingsmodus van de MCU over
                    else:
                        self.send_modes()
                        self.mark_dirty(0.0)
            elif kind == "dump":
                self.on_dump(ev[1], ev[2])
            elif kind == "saved":
                self.save_inflight = False
                self.set_msg("graph bewaard in het geheugen van de MCU")
            elif kind == "learned":
                self.on_learned(ev[1], ev[2], ev[3])
            elif kind == "profile":
                self.on_profile(ev[1])
            elif kind == "error" and ev[1] == "BAD_CMD" and ev[2] == SPEC["commands"]["PROFILE"]:
                self.stop_profile("de firmware kan niet meten: geen klok voor de profiler (setProfiler) ingesteld")
            elif kind == "error":
                name, detail = ev[1], ev[2]
                uid = self.compiled.offsets.get(detail) if self.compiled and name in ("BAD_OP", "BAD_IMM", "BAD_ADDR") else None
                if uid is not None:
                    top = self.compiled.owner.get(uid, uid)             # een box in een subpatch: ook de patcher-box rood
                    self.err_until[top] = self.err_until[uid] = time.time() + ERR_SHOW_S
                    uid = top
                self.set_msg(f"MCU-fout {name} ({detail})"
                             + (f" bij '{self.cv.text_of(uid)}'" if uid in self.cv.graph.nodes else ""))
                self.resync()
            elif kind == "stats":
                s = ev[1]
                self.show_stats(s)
                # Een ander programma: de MCU is herstart of er ging een frame verloren. Pas bij de tweede keer op rij: de eerste kan
                # van vlak voor onze laatste wijziging zijn, en een RESET zet alles terug (een sequencer begint hoorbaar opnieuw)
                if self.compiled and not self.dirty:
                    self.odd_stats = self.odd_stats + 1 if s["prog_len"] != len(self.compiled.program) else 0
                    if self.odd_stats >= 2:
                        self.odd_stats = 0
                        self.resync()
            elif kind == "activity":
                a, now = ev[1], time.time()
                self.act = {"in": [v / 255 for v in a["in"]], "out": [v / 255 for v in a["out"]], "t": now}
                for k in ("in", "out"):
                    if a["midi_" + k]:
                        self.midi_t[k] = now
                if "last" in a and a["last"][0] >= 0x80 and a["last_seq"] != self._last_seq:
                    fresh = self._last_seq is not None              # het eerste bericht na verbinden kan al oud zijn
                    self._last_seq = a["last_seq"]
                    self.last_midi = (a["last"], now if fresh else now - 10.0)
                if "last_out" in a and a["last_out"][0] >= 0x80 and a["last_out_seq"] != self._last_out_seq:
                    fresh = self._last_out_seq is not None
                    self._last_out_seq = a["last_out_seq"]
                    self.last_midi_out = (a["last_out"], now if fresh else now - 10.0)
            elif kind == "closed":
                self.disconnect(f"verbinding verbroken: {ev[1]}", lost=True)
            elif kind == "fault":                               # fout in de leesthread; de verbinding werkt door
                where, first, n, tb = ev[1:5]
                self.set_msg(f"interne fout in de leesthread ({where}): {first}" + (f" ({n}x)" if n > 1 else "")
                             + "; de verbinding werkt door (details in Messages)", True)
                if tb:
                    self.add_log(tb.rstrip(), "err")
        if self.sync_state == "dump" and self.link:             # na de wachtrij: wat er al ligt telt nog mee
            self.dump_step(self.dump.tick(time.time()))
        if fresh_cells and not self.dirty:                      # een keer per frame: dit loopt de hele patch door, en er komen er honderden per seconde
            self.sync_bound_widgets()

    # ---- overbelasting ------------------------------------------------------------------------
    def set_overload(self, mode):
        """Keuzelijst: wat de audio doet als de patch te zwaar is. Meteen naar de MCU, en (auto-)opslaan bewaart het daar."""
        self.ovl = mode
        self._send_overload()
        self.schedule_save()

    def send_modes(self):
        """De instellingen van deze patch naar een MCU die hem krijgt."""
        self._send_overload()
        self.send_audio()
        self.send_usb()

    def _send_overload(self):
        if self.link and self.pong is not None and self.pong["flags"] & 4:
            self.link.overload(self.ovl)

    # ---- samplerate en blokgrootte (AUDIO) ----------------------------------------------------
    def audio_dict(self):
        """Voor het patchbestand: alleen wat anders is dan gewoon."""
        return {k: v for k, v, d in zip(("samplerate", "blocksize", "usb_in", "usb_out"), (self.rate, self.block) + self.usb, AUDIO_DEFAULT + (0, 0)) if v != d}

    def use_audio(self, rate, block):
        """Samplerate en blokgrootte van de open patch, zonder iets te sturen. 0 (de MCU kent ze niet): de gewone."""
        self.rate, self.block = int(rate) or AUDIO_DEFAULT[0], int(block) or AUDIO_DEFAULT[1]
        set_audio(self.rate, self.block)
        self.offer_audio()

    def offer_audio(self):
        """De keuzelijsten: wat het verbonden apparaat kan; zonder apparaat alles wat Direk kent."""
        p = self.pong
        rates, (lo, hi) = (p["rates"], p["blocks"]) if p else (AUDIO_RATES, (AUDIO_BLOCKS[0], AUDIO_BLOCKS[-1]))
        dpg.configure_item(self.rate_combo, show=bool(rates), items=[rate_label(r) for r in rates])
        dpg.configure_item(self.block_combo, show=bool(rates), items=[block_label(b) for b in AUDIO_BLOCKS if lo <= b <= hi])
        dpg.set_value(self.rate_combo, rate_label(self.rate))
        dpg.set_value(self.block_combo, block_label(self.block))
        dpg.configure_item(self.usb_combo, show=not p or bool(p["flags"] & 16))
        dpg.set_value(self.usb_combo, usb_label(self.usb))

    def set_audio(self, rate=None, block=None):
        """Een keuze uit de lijst: de patch rekent er opnieuw mee, en het gaat naar de MCU. De audio valt daar even stil."""
        self.use_audio(rate or self.rate, block or self.block)
        self.send_audio()
        self.schedule_save()
        self.mark_dirty(0.0)

    def send_audio(self):
        p = self.pong
        if not self.link or p is None:
            return
        rate, block = self.rate, self.block
        if not p["rates"]:
            rate, block = p["sample_rate"], self.blocksize or block
        elif rate not in p["rates"] or not p["blocks"][0] <= block <= p["blocks"][1]:
            rate = min(p["rates"], key=lambda r: abs(r - rate))
            block = max(p["blocks"][0], min(p["blocks"][1], block))
        if (rate, block) != (self.rate, self.block):
            self.set_msg(f"dit apparaat kan {self.rate / 1000:g} kHz met blokken van {self.block} niet: het wordt {rate / 1000:g} kHz, {block}", True)
            self.use_audio(rate, block)
        if p["rates"]:
            self.link.audio(rate, block)

    # ---- USB-audio (USB_AUDIO) ------------------------------------------------------------------
    def use_usb(self, n_in, n_out):
        """De verdeling van de 8 kanalen in de open patch, zonder iets te sturen. Wat niet bestaat: uit."""
        self.usb = (n_in, n_out) if (n_in, n_out) in USB_LAYOUTS else (0, 0)
        dpg.set_value(self.usb_combo, usb_label(self.usb))

    def set_usb(self, k):
        """Een keuze uit de lijst (nummer in USB_LAYOUTS). De Daisy meldt zich dan opnieuw aan bij de computer; de editor verbindt vanzelf weer."""
        self.use_usb(*USB_LAYOUTS[k])
        self.send_usb()
        self.schedule_save()
        if any(self.usb) and self.rate > 48000:
            self.set_msg("USB-audio werkt tot 48 kHz: kies een lagere sample rate", True)
        elif self.link and self.pong is not None:
            self.set_msg(f"{usb_label(self.usb)}. De Daisy meldt zich opnieuw aan en is even weg")

    def send_usb(self):
        if not self.link or self.pong is None:
            return
        if self.pong["flags"] & 16:
            self.link.usb_audio(*self.usb)
        elif any(self.usb):
            self.set_msg("dit apparaat heeft geen USB-audio: usb.in en usb.out werken hier niet", True)

    # ---- profiler ---------------------------------------------------------------------------
    def set_profile(self, on):
        """Vinkje 'cpu per box': de MCU meet per instructie de rekentijd en stuurt elke seconde een PROFILE."""
        if on and (not self.link or self.pong is None):
            return self.stop_profile("cpu per box: kies eerst een poort en verbind")
        if on and not self.pong["flags"] & 2:
            return self.stop_profile("cpu per box: deze firmware heeft geen klok voor de profiler (setProfiler)")
        self.prof_on, self.prof, self._prof_buf = on, {}, None
        if self.link:
            self.link.profile(on)
        self.set_msg("cpu per box: meten... (elke seconde nieuw)" if on else "", False)

    def stop_profile(self, text):
        self.prof_on, self.prof, self._prof_buf = False, {}, None
        dpg.set_value(self.prof_chk, False)
        self.set_msg(text)

    def on_profile(self, d):
        """Een stuk van een meting: steekproeven per instructie in programmavolgorde. Compleet: per box het deel van de rekentijd."""
        if not self.prof_on:
            return
        if d["first"] == 0:
            self._prof_buf = []
        buf = self._prof_buf
        if buf is None or len(buf) != d["first"]:
            self._prof_buf = None                               # een stuk gemist: wacht op de volgende meting
            return
        buf.extend(d["hits"])
        if len(buf) < d["ninstr"]:
            return
        self._prof_buf = None
        c = self.compiled
        if c is None or self.dirty or d["ninstr"] != len(c.offsets) or not d["total"]:
            return                                              # ander programma dan wat de editor nu heeft
        prof = {}                                               # deel van de rekentijd = deel van een blok
        for off, hits in zip(sorted(c.offsets), buf):
            uid = c.offsets[off]
            prof[uid] = prof.get(uid, 0.0) + 100.0 * hits / d["total"]
        self.prof = prof

    def box_load(self, uid):
        """% van een blok voor een box in de huidige weergave; een patcher telt alles erin op. None: geen instructies."""
        f = self.cv.fid(uid)
        n = self.cv.graph.nodes[uid]
        sub = n.get("sub") if n.get("sub") is not None else (macro_sub(n, f) if TYPES[n["type"]]["kind"] == "macro" else None)
        fids = [f] + ([g for g, _ in walk_fids(sub, f)] if sub is not None else [])   # lookup/bank: de nodes waar hij uit bestaat
        vals = [self.prof[g] for g in fids if g in self.prof]
        return sum(vals) if vals else None

    # ---- MIDI-learn ---------------------------------------------------------------------------
    LEARN_NODES = {"midi.cc": "cc", "midi.ccout": "cc", "midi.note": "ch",
                   "midi.bend": "ch", "midi.noteout": "ch", "midi.nrpn": "nrpn", "midi.nrpnout": "nrpn"}

    LEARN_KINDS = ("controller (CC)", "noot", "pitch bend", "NRPN", "kanaal-aftertouch", "polyfone aftertouch",
                   "program change")                            # soort uit LEARNED, leesbaar

    LEARN_KEYS = ("cc", "note", "bend", "nrpn", "at", "pat", "prog")   # soort uit LEARNED -> 'kind' in node['learn']

    def learn_mode(self, uid):
        """Waar een box op wacht bij MIDI-learn: 'cc', 'nrpn', 'ch' (midi-boxen), 'gate' (toggle/trigger/momentary: een noot),
        'value' (slider/knob/num: CC, NRPN, bend, velocity, aftertouch of program change) of None."""
        w = self.cv.widget(uid)
        if w and self.cv.is_level(uid):                             # een slider of num met een draad is niet te bedienen
            return None
        if w in NOTE_WIDGETS:
            return "gate"
        if w in LEARN_WIDGETS:
            return "value"
        return self.LEARN_NODES.get(self.cv.kind_of(uid)["name"])

    def _arm_learn(self, mode):
        self.link.learn(True, nrpn=mode == "nrpn", any_msg=mode == "value")

    def start_learn(self, only=None):
        """L op geselecteerde midi-boxen en bedieningsboxen: het volgende MIDI-bericht koppelt de eerste (bij een midi-box: vult zijn
        kanaal (en cc) in), het bericht daarna de volgende, enzovoort in leesvolgorde; van een matrix en van de bediening in een
        subpatch komen alle onderdelen langs. only: alleen dit onderdeel. Loopt er al een MIDI-learn, dan stopt L hem (net als Esc)."""
        if self.learn:
            return self.stop_learn("MIDI-learn gestopt")
        cv = self.cv
        todo = cv.learn_items([u for u in cv.sel if u in cv.graph.nodes], lambda p: self.learn_mode(p) is not None) if only is None else [only]
        if not todo:
            return self.set_msg("MIDI-learn: selecteer eerst een of meer midi-boxen (midi.cc, midi.note, ...) of bedieningsboxen "
                                "(slider, knob, num, toggle, trigger, momentary, of een matrix zoals knobs 3 4) en druk op L")
        if not self.link or self.pong is None:
            return self.set_msg("MIDI-learn werkt alleen met een verbonden MCU")
        self.learn = {"todo": [cv.full(p) for p in todo], "n": len(todo), "used": set(), "t": time.time()}
        self._next_learn()

    def _next_learn(self, said=""):
        """Zet de MCU klaar voor het volgende onderdeel van de reeks; said: wat er net geleerd is. Onderdelen die er intussen niet
        meer zijn vallen weg; is alles geweest, dan is de MIDI-learn klaar."""
        lr, cv = self.learn, self.cv
        here = list(cv.path)
        try:
            while lr["todo"]:
                try:
                    cv.path, p = cv.locate(lr["todo"][0])
                    mode = self.learn_mode(p) if cv.has(p) else None
                except (KeyError, IndexError, TypeError):
                    mode = None
                if mode is None:
                    lr["todo"].pop(0)
                    continue
                lr["path"], lr["uid"] = tuple(cv.path), p
                try:
                    self._arm_learn(mode)
                except Exception as e:                              # noqa: BLE001
                    self.learn = None
                    return self.disconnect(f"versturen mislukt: {e}", lost=True)
                count = f" ({lr['n'] - len(lr['todo']) + 1} van {lr['n']})" if lr["n"] > 1 else ""
                return self.set_msg((f"{said}; nu " if said else "MIDI-learn: ")
                                    + f"'{self.item_name(p)}'{count} {self.learn_wait_text(p)} (L of Esc stopt)", False)
            self.learn = None
            self.set_msg((said or "MIDI-learn: de box bestaat niet meer") + (f"; klaar ({lr['n']})" if said and lr["n"] > 1 else ""), False)
        finally:
            cv.path = here

    def item_name(self, p):
        """Hoe box of onderdeel p in een melding heet, bijv. 'knobs 3 4, cel 5'."""
        if self.cv.is_cell(p):
            up = p[:-1] if len(p) > 2 else p[0]
            return f"{self.cv.text_of(up)}, cel {p[-1] + 1}"
        return self.cv.text_of(p)

    def stop_learn(self, text=None):
        """MIDI-learn afbreken (ook op de MCU)."""
        if self.learn and self.link:
            try:
                self.link.learn(False)
            except Exception:                                       # noqa: BLE001  de verbinding is weg; disconnect volgt via 'closed'
                pass
        self.learn = None
        if text:
            self.set_msg(text, False)

    def learning_here(self, uid):
        """Wacht deze box (in het subpatch dat je nu ziet) op MIDI-learn?"""
        return bool(self.learn and self.learn["todo"][0] == self.cv.full(uid))

    def unlearn(self, only=None):
        """Shift+L: de MIDI-learn van de geselecteerde bedieningsboxen loskoppelen."""
        sel = self.cv.learn_items([u for u in self.cv.sel if u in self.cv.graph.nodes],
                                  lambda p: self.cv.widget(p) in LEARN_WIDGETS and bool(self.cv.node(p).get("learn"))) if only is None else [only]
        if not sel:
            return self.set_msg("MIDI-learn loskoppelen: selecteer een gekoppelde bedieningsbox en druk op Shift+L")
        self.cv.clear_learn(sel)
        self.set_msg(f"MIDI-learn losgekoppeld ({len(sel)}x)", False)

    def sync_bound_widgets(self):
        """De stand die de MCU zelf zette (MIDI-learn, een flank op de ingang van een toggle, de ingang van een matrix) overnemen in de boxen en in wat de compiler denkt dat
        de MCU heeft, zonder iets terug te sturen. Een box die je nu met de muis bedient, slaat hij over."""
        c = self.compiled
        if not c or not c.views:
            return
        d = self.cv.drag
        busy = self.cv.fid(d["uid"]) if d and self.cv.has(d.get("uid")) else None
        shadow = self.device._s.shadow
        for f, n in walk_fids(self.cv.root):
            cell = c.views.get(f)
            widget = TYPES[n["type"]].get("widget")
            if f == busy or cell is None or f not in c.mcu_sets:
                continue
            v = self.cellvals.get(cell)
            if widget not in VALUE_WIDGETS:                         # cel van triggers: een teller; een puls laat hem even oplichten
                if v is not None and v != n.get("pulses"):
                    if n.get("pulses") is not None:
                        n["flash"] = time.time()
                    n["pulses"] = v
                continue
            states = states_of(n, TYPES[n["type"]])
            if v is not None and states:                            # het nummer van de stand (MIDI zet het tussen twee standen in)
                v = float(state_index(v, len(states)))
            if v is not None and n.get("val") != v:
                n["val"] = v
                shadow[cell] = to_raw(v)

    def learn_wait_text(self, uid):
        mode = self.learn_mode(uid)
        if self.cv.stepped(uid):
            return "wacht op een regelaar (CC/NRPN), pitch bend, aftertouch, program change of noot (volgende stand)..."
        return {"cc": "wacht op een regelaar (CC)...", "nrpn": "wacht op een NRPN (CC 99/98 + 6)...",
                "gate": "wacht op een noot...",
                "value": "wacht op een regelaar (CC/NRPN), pitch bend, aftertouch, program change of noot (velocity)..."}.get(
            mode, "wacht op een noot, regelaar of pitch bend...")

    def update_learn_text(self, now):
        """Tekst in de werkbalk zolang MIDI-learn loopt (knippert), anders leeg."""
        if not self.learn:
            dpg.set_value(self.learn_text, "")
            return
        on = int((now - self.learn["t"]) * 3) % 2 == 0
        where = "" if self.learn["path"] == tuple(self.cv.path) else " (ander subpatch)"
        dpg.set_value(self.learn_text, f"{'[*]' if on else '[ ]'} MIDI-learn loopt{where} (L/Esc stopt)")

    def on_learned(self, kind, ch, num):
        """Een LEARNED-bericht van de MCU: koppelt het onderdeel dat aan de beurt is en gaat naar het volgende van de reeks."""
        lr = self.learn
        if lr is None:
            return
        ch += 1                                                 # in een MIDI-bericht 0..15, in de boxes en de koppeling 1..16
        cv, here = self.cv, list(self.cv.path)
        full, inside = lr["todo"][0], len(lr["path"]) > len(here)
        try:                                                    # de box kan in een ander subpatch zitten dan wat je nu ziet
            cv.path, uid = cv.locate(full)
            mode = self.learn_mode(uid) if cv.has(uid) else None
        except (KeyError, IndexError, TypeError):
            mode = None
        try:
            if mode is None:
                return self._next_learn()
            wrong = None
            if (kind, ch, num) in lr["used"]:                   # dezelfde regelaar stuurt nog: die is in deze reeks al vergeven
                return self._rearm(mode)
            if mode in ("gate", "value"):
                if mode == "gate" and kind != 1 or kind >= len(self.LEARN_KEYS):
                    wrong = f"dat was een {self.LEARN_KINDS[min(kind, 6)]}; druk een toets (noot) voor deze box"
            elif mode in ("cc", "nrpn"):
                want = 0 if mode == "cc" else 3
                if kind != want:                                # verkeerde soort (bijv. een noot voor een cc-box): blijf wachten
                    wrong = (f"dat was een {self.LEARN_KINDS[min(kind, 3)]}, geen {self.LEARN_KINDS[want]}; "
                             f"beweeg een {'regelaar (CC)' if mode == 'cc' else 'NRPN-regelaar'} voor deze box")
            if wrong:
                if self._rearm(mode):
                    self.set_msg(f"MIDI-learn: {wrong}", False)
                return
            if mode in ("gate", "value"):                       # bedieningsbox: de koppeling zelf, de argumenten blijven
                cv.set_learn(uid, {"kind": self.LEARN_KEYS[kind], "ch": ch, "num": num})
            else:
                args = list(cv.node(uid)["args"])
                if mode == "ch":
                    args = [ch] + args[1:]
                else:
                    args = [ch, num] + (args[2:] if mode == "nrpn" else [])   # nrpn: 'bits' blijft staan
                cv.set_args(uid, args, learn={"kind": ("cc", "note", "bend", "nrpn")[min(kind, 3)], "ch": ch, "num": num})
            lr["used"].add((kind, ch, num))
            said = f"MIDI-learn: '{self.item_name(uid)}' {cv.midi_label(uid)}"
        finally:
            cv.path = here
            try:
                cv.graph                                        # bestaat het subpatch nog?
            except KeyError:
                cv.path = []
        if inside:
            cv.fix_overlaps()                                   # het label maakt de bediening groter, en zo ook de box van het subpatch
        lr["todo"].pop(0)
        self._next_learn(said)

    def _rearm(self, mode):
        """De MCU opnieuw laten luisteren (hij stopt na elk bericht)."""
        try:
            self._arm_learn(mode)
            return True
        except Exception as e:                                  # noqa: BLE001
            self.learn = None
            self.disconnect(f"versturen mislukt: {e}", lost=True)
            return False
