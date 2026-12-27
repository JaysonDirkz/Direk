"""Pure Data-stijl node-editor in Dear PyGui (eigen canvas op een drawlist).

Starten:  pip install dearpygui pyserial   en dan   python editor.py

Bediening
  N                 nieuwe box op de muispositie (of midden op de geselecteerde draad: dan komt hij erin); typ de naam,
                    een keuzelijst klapt uit (pijltjes of klik, Tab neemt over), Tab bevestigt, Enter = nieuwe regel
                    (een expressiebox met meerdere regels), Esc annuleert
  dubbelklik        tekst van een box bewerken ("clip 0 0.5": naam gevolgd door argumenten voor de ingangen); ook Enter of F2
  slepen            box verplaatsen; vanaf de uitgang (onderrand) naar een ingang (bovenrand) = draad
  klik op een draad selecteren; Delete verwijdert de selectie (boxes en/of draad)
  slepen op leeg    selectiekader voor boxes, met Alt voor draden (Shift voegt toe)
  Shift+loslaten    na het slepen van een box (of groep) over een draad: de box wordt in die draad geplaatst
  Alt+slepen        kopie van de box (of van de hele selectie, met de draden ertussen) wegslepen
  Ctrl+C / Ctrl+V   selectie kopieren en plakken op de muispositie (zonder muis: iets verschoven)
  scrollwiel        verticaal schuiven; Shift+scrollwiel horizontaal; Ctrl+scrollwiel zoomen (rond de muis)
                    de schuifbalken groeien mee met de boxes
  een getal typen   maakt een constante (bijv. "0.5"); "slider 0 10" is een verticale schuif, "num" een getalbox, "knobs 3 4 0 10" een matrix van 3 x 4 knoppen
  bedieningsboxen   "knob 0 1", "toggle", "trigger", "momentary" (aan zolang je drukt), "num" (sleep over het getal, of kies hem en typ een getal + Enter), "meter" (VU-meter); een klik
                    bedient toggle/trigger, slepen verplaatst ze; bij slider/knob/num sleep je de box aan de linker- of bovenrand of met Ctrl
  tekstveld         muis (cursor, selectie), Ctrl+A = alles selecteren; de box houdt zijn grootte
De vernieuwsnelheid van de getalboxen staat in het menu Device (values/s; hij gaat als SETTINGS naar de MCU).
Bij het verbinden vraagt de editor, als er zowel in de MCU als hier een graph staat, welke je wilt houden. De graph
wordt (na 10 s rust) in het geheugen van de MCU bewaard en start weer bij een herstart, ook als de editor dicht is.
Draden mogen terug naar eerdere boxes of naar de box zelf (feedback). Zo'n draad leest de waarde van de vorige sample
en heeft dikke streepjes; met een z-box maak je de vertraging zelf zichtbaar. Elke wijziging gaat na 50 ms naar de MCU
als verschil met wat daar al staat; de toestand van ongewijzigde boxes (slide, counter, ...) blijft behouden.

De klasse Editor staat hier (opbouw, invoer, zoomen, meldingen, hoofdlus); de rest in: ed_draw.py (tekenen), ed_files.py
(bestanden), ed_device.py (de MCU en MIDI-learn), ed_help.py (uitleg en hulp), ui_style.py (kleuren, voorkeuren,
toetsen).
"""
import collections
import datetime
import inspect
import math
import os
import sys
import time
import traceback
import dearpygui.dearpygui as dpg

import dropfiles
import subfiles
import update
from canvas import ALIGN_MENU, Canvas, box_width, suggestions
from compiler import Device
from link import list_port_names
from nodespec import AUDIO_DEFAULT, set_audio
from ed_device import EditorDevice
from ed_draw import EditorDraw
from ed_files import EditorFiles
from ed_touch import EditorTouch
from ed_help import EditorHelp
from ed_update import EditorUpdate
from patchfile import EXT, is_patch_text
from ui_style import (
    ALIGN_KEYS, ALIGN_LABELS, AUDIO_BLOCKS, AUDIO_RATES, CANVAS_MARGIN, COLOR_MODES, DEFAULT_UPDATE_HZ, DOUBLE_CLICK_S, EDIT_H, EDIT_LINE,
    ERROR_WORDS, ERR_RED, FONT, FONT_PX, PIXEL_FONT, IOBAR_H, IOBAR_W, KEYS_ALT, KEYS_CTRL, KEYS_SHIFT, KEY_A, KEY_B, KEY_BACKSPACE, KEY_C,
    KEY_DELETE, KEY_DOWN, KEY_E, KEY_ENTER, KEY_ESCAPE, KEY_F, KEY_F1, KEY_F2, KEY_L, KEY_LEFT, KEY_N, KEY_PAD_ENTER,
    KEY_R, KEY_RIGHT, KEY_T, KEY_TAB, KEY_UP, KEY_V, KEY_Y, KEY_Z, LOAD_WARN, LOG_MAX, MOUSE_LEFT, MOUSE_RIGHT, NUM_KEYS,
    OK_GREEN, OVL_LABELS, PALETTES, ROOM_WARN, SUGG_ROW_H, TOOL_GRAY, USB_LAYOUTS, VIEWPORT_TITLE, WARN_AMBER, WHEEL_STEP, WHITE,
    ZOOM_MAX, ZOOM_MIN, ZOOM_STEP, block_label, load_prefs, rate_label, save_prefs, set_palette, usb_label, use_palette, _any_down, _press_end)
use_palette(globals())                          # de kleurnamen (BG, BOX_FILL, ...): zie ui_style.set_palette


class Editor(EditorDraw, EditorFiles, EditorDevice, EditorTouch, EditorHelp, EditorUpdate):
    def __init__(self):
        self.cv = Canvas()
        self.link = None
        self.device = Device()
        self.compiled = None
        self.cell_uid = {}              # uitgangscel -> uid van het laatst gecompileerde programma
        self.pong = None
        self.ping_tries = 0
        self._last_resync = 0.0
        self.odd_stats = 0                                      # STATS op rij met een andere programmalengte (zie poll_events)
        self.sync_state = None          # None | 'ask' (popup open) | 'dump' (graph wordt uit de MCU gelezen)
        self.dump = None
        self.autosave = True
        self.save_at = None
        self.save_inflight = False
        self._meta_sent = None
        self._meta_check = 0.0
        self.sugg, self.sugg_sel, self._sugg_text, self._sugg_rect = [], -1, None, None
        self._end_in = 0                # frames tot de End-toets na het overnemen van een suggestie
        self._last_path = ()
        self.act = None                 # laatste ACTIVITY: {'in','out','t'}; MIDI-flitsen en cpu staan hieronder
        self.midi_t = {"in": 0.0, "out": 0.0}
        self.last_midi, self._last_seq = None, None   # laatst ontvangen MIDI-bericht: ((status, d1, d2), tijd)
        self.last_midi_out, self._last_out_seq = None, None   # laatst verzonden MIDI-bericht (protocol 22)
        self.learn = None               # MIDI-learn loopt: {'todo': paden van wat nog moet, 'used': wat al geleerd is, 't': begintijd}
        self._touch_key, self._touch_pk, self._touch_warned = None, None, False   # idem, van de layout voor het touchscreen
        self._pk_key, self._pk = None, b""            # cache van de ingepakte patch (meta-ruimte)
        self._patch_warned = False
        self._recalled_file = None      # bestandsnaam uit een patch die uit de MCU is teruggehaald
        self.cpu = None                 # cpu-belasting in procenten, of None als de MCU hem niet meet
        self.blocksize = 0
        self.cellvals = {}              # cel -> laatste waarde van de MCU (alleen cellen met een getalbox)
        self.zoom = 1.0
        self.wheel = 0.0
        self.pending_scroll = None
        self._scroll_tries = 0      # zo vaak wordt pending_scroll nog gezet (DPG kapt af tot het tekengebied groot genoeg is)
        self.update_hz = DEFAULT_UPDATE_HZ
        self._settings_sent = None
        self._edit_tag_alive = False
        self.err_until = {}             # uid -> tijdstip tot wanneer de box rood is
        self.prof_on = False            # profiler aan (vinkje 'cpu per box')
        self.rate, self.block = AUDIO_DEFAULT   # samplerate en blokgrootte van de patch (AUDIO)
        set_audio(*AUDIO_DEFAULT)
        self.usb = (0, 0)               # USB-audio van de patch (USB_AUDIO): kanalen usb.in, usb.out
        self.ovl = 0                    # overbelastingsmodus (OVERLOAD), zie OVL_LABELS
        self.prof = {}                  # box in de platte graph -> % van een blok, uit de laatste PROFILE-meting
        self._prof_buf = None           # cycli van de meting die nog binnenkomt (meerdere frames)
        self.dirty = False
        self.push_at = 0.0
        self.note = ""
        self._prev_down = False
        self._t_click, self._p_click = 0.0, (0, 0)
        self._shown_edit = None
        self._edit_rect = None
        self._edit_w, self._edit_zoom, self._edit_w0, self._edit_hh = 140, 1.0, 140, 24
        self._edit_at = None
        self._port_map = {}
        self.cur_path, self._saved_snapshot, self._load_pending = None, None, False
        self.sub_status, self._sub_check = {}, 0.0      # subpatch-naam -> status t.o.v. zijn bestand (zie subfiles)
        self.link_port = None           # de poort van de huidige (of laatste) verbinding
        self.reconnect_port = None      # poort weggevallen: deze opnieuw proberen (tot het lukt of de gebruiker iets kiest)
        self.reconnect_pong, self.reconnect_at, self.reconnect_tries = None, None, 0   # PONG van voor het wegvallen
        self.auto_connect_at = None
        self.init_update()
        self._mc_warned = False
        self._canvas_size = (2000, 1200)
        self._focus_in = 0
        self.note_err = False
        self._shown_msg = None                                    # (tekst, kleur) van de meldingsregel
        self._scene, self._drawn = None, None                     # sleutel van de patch in dit frame, en van alles wat er nu getekend staat
        self._live, self._live_drawn, self._parts = [], None, None   # boxen met waarden en hun lagen, sleutel daarvan, opname (put)
        self._tip_hit = (None, None, None)                        # (muis, scene, wat eronder ligt)
        self.probed, self._probe_t, self._probe_n = {}, 0.0, 0     # cel -> waarde op de draad onder de muis; wanneer gevraagd, teller
        self._mouse, self._tip_key, self._tip_since, self._tip = (0, 0, False), None, 0.0, None
        self.help_open = False
        self._edit_theme = None
        self.fonts, self._tiles = {}, {}                          # lettertypen; rasters van de kleurmodi (zie ed_draw.draw_tiles)
        self.prefs = load_prefs()
        self.mode = self.prefs.get("mode")
        if self.mode not in PALETTES:                   # oude voorkeuren hadden alleen "dark": true/false
            self.mode = "donker" if self.prefs.get("dark") else "licht"
        set_palette(self.mode)
        self._was_editing = False
        self._crash_count = {}          # (stap, foutregel) -> hoe vaak: een fout die blijft terugkomen niet elk frame melden
        self.log = collections.deque(maxlen=LOG_MAX)   # (tijd, tekst, soort): alle meldingen, voor het meldingenvenster
        self.log_open, self._log_shown, self._log_unseen = False, None, 0
        self._last_cv_msg = ""

    # ---- UI opbouw ---------------------------------------------------------------
    def build(self):
        dpg.create_context()
        dpg.configure_app(manual_callback_management=True)   # callbacks in de hoofdlus, zie run_callbacks()
        if FONT.is_file():
            with dpg.font_registry():
                self.fonts["text"] = dpg.add_font(str(FONT), FONT_PX)
                if PIXEL_FONT.is_file():
                    self.fonts["pixel"] = dpg.add_font(str(PIXEL_FONT), FONT_PX)
                dpg.bind_font(self.fonts["text"])
        self.build_help()
        self.build_log()
        self.build_touch()
        with dpg.window(tag="sync_modal", modal=True, show=False, no_close=True, label="Verbonden met de MCU",
                        pos=[220, 180], width=480, autosize=False):
            self.sync_text = dpg.add_text("", wrap=450)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Laad de graph uit de MCU", callback=self.choose_load)
                dpg.add_button(label="Upload mijn patch naar de MCU", callback=self.choose_upload)
        with dpg.window(tag="load_modal", modal=True, show=False, no_close=True, label="Patch niet opgeslagen",
                        pos=[220, 180], width=480, autosize=False):
            self.load_text = dpg.add_text("", wrap=450)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Opslaan en laden", callback=lambda *_: self.load_answer("save"))
                dpg.add_button(label="Laden zonder opslaan", callback=lambda *_: self.load_answer("discard"))
                dpg.add_button(label="Annuleren", callback=lambda *_: self.load_answer("cancel"))
        with dpg.window(tag="update_modal", modal=True, show=False, label="Nieuwe versie", pos=[220, 180], width=480, autosize=False):
            self.upd_text = dpg.add_text("", wrap=450)
            with dpg.group(horizontal=True):
                self.upd_go = dpg.add_button(label="Downloaden en opnieuw starten", callback=lambda *_: self.run_update())
                dpg.add_button(label="Later", callback=lambda *_: dpg.configure_item("update_modal", show=False))
        with dpg.window(tag="wire_menu", popup=True, show=False, no_title_bar=True, autosize=True):   # rechtsklik op een draad
            dpg.add_button(tag="wire_menu_blk", label="Block Delay On (B)", callback=lambda *_: self.wire_menu_do("blk"))
            dpg.add_button(label="Delete Wire (Delete)", callback=lambda *_: self.wire_menu_do("del"))
        with dpg.window(tag="box_menu", popup=True, show=False, no_title_bar=True, autosize=True):   # rechtsklik op een box
            pass
        # Openen: bestandskiezer (werkt op elk systeem; slepen werkt niet overal)
        with dpg.file_dialog(directory_selector=False, show=False, modal=True, tag="open_dlg", width=640, height=420,
                             callback=self.on_open, cancel_callback=lambda *_: None):
            dpg.add_file_extension(EXT, color=(150, 255, 150, 255))
        # Opslaan als: bestandskiezer (verborgen tot de knop)
        with dpg.file_dialog(directory_selector=False, show=False, modal=True, tag="saveas_dlg", width=640, height=420,
                             default_filename="patch", callback=self.on_save_as, cancel_callback=lambda *_: None):
            dpg.add_file_extension(EXT, color=(150, 255, 150, 255))
        with dpg.window(tag="main", menubar=True):
            with dpg.menu_bar():                           # de menubalk (Engelse namen)
                with dpg.menu(label="File"):
                    dpg.add_menu_item(label="Open...", callback=self.open_file)
                    dpg.add_menu_item(label="Load", callback=self.request_load)
                    dpg.add_menu_item(label="Save", callback=self.save)
                    dpg.add_menu_item(label="Save As...", callback=self.save_as)
                with dpg.menu(label="Edit"):
                    dpg.add_menu_item(label="Undo", shortcut="Ctrl+Z", callback=lambda *_: self.do_undo())
                    dpg.add_menu_item(label="Redo", shortcut="Ctrl+Y", callback=lambda *_: self.do_redo())
                    dpg.add_separator()
                    dpg.add_menu_item(label="New Box", shortcut="N", callback=lambda *_: self.new_box_at(None))
                    dpg.add_menu_item(label="Encapsulate", shortcut="Ctrl+E", callback=lambda *_: self.do_encapsulate())
                    dpg.add_menu_item(label="Put in If", shortcut="Ctrl+Shift+E", callback=lambda *_: self.do_encapsulate(cond=True))
                    with dpg.menu(label="Align / Distribute"):
                        for _mode, label, key in ALIGN_MENU:
                            dpg.add_menu_item(label=label, shortcut=key, callback=lambda s, a, u: self.on_align(s, u),
                                              user_data=label)
                with dpg.menu(label="View"):
                    dpg.add_menu_item(label="Fit All", shortcut="F", callback=lambda *_: self.fit_view())
                    dpg.add_menu_item(label="Back", shortcut="Esc", callback=lambda *_: self.do_leave())
                    dpg.add_separator()
                    mode_item = lambda m, lab: dpg.add_menu_item(label=lab, check=True, default_value=m == self.mode,
                                                                 callback=lambda s, a, u: self.set_mode(u), user_data=m)
                    self.mode_items = {m: mode_item(m, lab) for m, lab in COLOR_MODES}
                    dpg.add_separator()
                    self.prof_chk = dpg.add_menu_item(label="CPU per Box", check=True, default_value=False,
                                                      callback=lambda s, v: self.set_profile(bool(v)))
                with dpg.menu(label="Device"):
                    dpg.add_menu_item(label="Refresh Ports", callback=lambda *_: self.auto_select_port())
                    dpg.add_menu_item(label="Resend Patch", callback=lambda *_: self.mark_dirty(0.0))
                    dpg.add_menu_item(label="Store on Device Now", callback=lambda *_: self.save_now())
                    dpg.add_menu_item(label="Auto-Store on Device", check=True, default_value=True,
                                      callback=lambda s, v: self.set_autosave(bool(v)))
                    dpg.add_menu_item(label="Send to Touchscreen...", callback=self.open_touch)
                    self.update_input = dpg.add_input_int(label="values/s", default_value=self.update_hz, width=70, step=0,
                                                          min_value=1, max_value=100, min_clamped=True, max_clamped=True,
                                                          callback=self.on_settings)
                    self.rate_combo = dpg.add_combo([rate_label(r) for r in AUDIO_RATES], default_value=rate_label(self.rate), width=190,
                                                    callback=lambda s, v: self.set_audio(rate=round(float(v.split()[2]) * 1000)))
                    self.block_combo = dpg.add_combo([block_label(b) for b in AUDIO_BLOCKS], default_value=block_label(self.block), width=190,
                                                     callback=lambda s, v: self.set_audio(block=int(v.split()[-1])))
                    self.usb_combo = dpg.add_combo([usb_label(u) for u in USB_LAYOUTS], default_value=usb_label(self.usb), width=190,
                                                   callback=lambda s, v: self.set_usb([usb_label(u) for u in USB_LAYOUTS].index(v)))
                    self.ovl_combo = dpg.add_combo(OVL_LABELS, default_value=OVL_LABELS[0], width=190, show=False,
                                                   callback=lambda s, v: self.set_overload(OVL_LABELS.index(v)))
                with dpg.menu(label="Help"):
                    dpg.add_menu_item(label="Keys and Mouse", shortcut="F1", callback=lambda *_: self.toggle_help())
                self.log_btn = dpg.add_menu_item(label="Messages", callback=lambda *_: self.toggle_log())
                # rechts in de menubalk: het bestand, de poort en de verbinding (dat scheelt een regel)
                dpg.add_spacer(width=16)
                self.file_name = dpg.add_input_text(default_value="patch" + EXT, width=180, hint="file")
                with dpg.tooltip(self.file_name):
                    dpg.add_text("het patchbestand (File > Load leest dit bestand, Save schrijft het)")
                dpg.add_spacer(width=8)
                self.port_combo = dpg.add_combo(list_port_names(), width=170, callback=self.on_port_combo)
                self.connect_btn = dpg.add_button(label="Connect", callback=self.toggle_connect)
                self.upd_btn = dpg.add_button(label="", show=False, callback=lambda *_: self.show_update())   # alleen als er een nieuwe versie is
                self.status = dpg.add_text("o niet verbonden", color=ERR_RED)
                try:                                       # in de menubalk hebben invoervelden geen kader: geef ze er een
                    with dpg.theme() as field_theme:
                        with dpg.theme_component(dpg.mvAll):
                            dpg.add_theme_color(dpg.mvThemeCol_FrameBg, (58, 62, 72, 255))
                            dpg.add_theme_color(dpg.mvThemeCol_FrameBgHovered, (72, 78, 92, 255))
                            dpg.add_theme_color(dpg.mvThemeCol_Button, (58, 62, 72, 255))
                    for item in (self.file_name, self.port_combo, self.connect_btn):
                        dpg.bind_item_theme(item, field_theme)
                except Exception:                          # noqa: BLE001 (dan het standaardthema)
                    pass
            # een regel: IO-balk (peilmeters, MIDI-lampjes, samplerate/blok/cpu, laatste MIDI-berichten), ruimte, MIDI-learn
            # een drawlist kan zelf geen tooltip krijgen: zet hem in een group en hang de tooltip daaraan
            with dpg.group(horizontal=True):
                with dpg.group(tag="iobar_grp"):
                    dpg.add_drawlist(IOBAR_W, IOBAR_H, tag="iobar")
                with dpg.tooltip("iobar_grp"):
                    dpg.add_text("audio in 0..9 en uit 0..9 (piek, rood = vol), MIDI in/uit,\n"
                                 "samplerate, blokgrootte, cpu en het laatst ontvangen en verzonden MIDI-bericht (kanaal 1..16)")
                with dpg.group(tag="room_grp"):
                    self.room_text = dpg.add_text("", color=TOOL_GRAY)
                with dpg.tooltip("room_grp"):
                    dpg.add_text("Wat het programma op de MCU gebruikt van wat er past:\n"
                                 "boxes = uitgangscellen (een per box, bij bus-boxen een per kanaal),\n"
                                 "programma = bytes bytecode (elke draad kost 2 bytes),\n"
                                 "cellen = alle cellen (boxes, constanten, toestand).")
                self.learn_text = dpg.add_text("", color=WARN_AMBER)
            # een regel: terug uit een subpatch (alleen daar te zien), waar je bent, en de laatste melding
            with dpg.group(horizontal=True):
                self.back_btn = dpg.add_button(label="< Back (Esc)", show=False, callback=lambda *_: self.do_leave())
                self.crumb = dpg.add_text("")
                self.msg_item = dpg.add_text("")
            with dpg.child_window(tag="area", border=False, no_scroll_with_mouse=True, horizontal_scrollbar=True,
                                  width=-1, height=-1):
                dpg.add_drawlist(2000, 1200, tag="canvas")
            self.set_canvas_font("area")
        with dpg.handler_registry():
            dpg.add_mouse_wheel_handler(callback=lambda s, d: setattr(self, "wheel", self.wheel + (d if isinstance(d, (int, float)) else 0)))

    # ---- invoer (elk frame gepolld) -------------------------------------------------
    def handle_input(self):
        cv = self.cv
        typing = any(dpg.is_item_active(i) for i in (self.file_name, self.update_input, self.help_filter))   # niet reageren op toetsen in een invoerveld
        was_editing = self._was_editing                      # de Enter die een bewerking afsluit opent geen nieuwe
        hovered = bool(dpg.is_item_hovered("area") or dpg.is_item_hovered("canvas"))
        mx, my = dpg.get_drawing_mouse_pos()
        mx, my = mx / self.zoom, my / self.zoom                # wereldcoordinaten
        self._mouse = (mx, my, hovered)
        self.apply_wheel(hovered, (mx, my))

        if self.sync_state == "ask" or self._load_pending:
            return                                           # de popup is modaal
        esc = KEY_ESCAPE is not None and dpg.is_key_pressed(KEY_ESCAPE)
        if cv.typing is not None and (typing or cv.edit is not None):
            cv.type_num_done(apply=False)                 # een invoerveld of boxbewerking neemt het over
        if cv.typing is not None and not typing:             # een getal typen in een getalbox (zoals Max/Pd)
            if esc:
                cv.type_num_done(apply=False)
                return
            if any(k is not None and dpg.is_key_pressed(k) for k in (KEY_ENTER, KEY_PAD_ENTER)):
                cv.type_num_done()
                return
            if KEY_BACKSPACE is not None and dpg.is_key_pressed(KEY_BACKSPACE):
                cv.type_num_back()
        if cv.hanging:                                    # een draad aan de muis (klik - beweeg - klik): geen andere toetsen
            if esc or dpg.is_mouse_button_clicked(MOUSE_RIGHT):
                cv.cancel_wire()
            typing = True
        elif cv.edit is None and self.learn and esc:
            self.stop_learn("MIDI-learn gestopt")
        elif cv.edit is None and esc and not was_editing and not cv.drag:
            if cv.sel or cv.sel_links:
                cv.sel, cv.sel_links = set(), set()          # Esc deselecteert eerst de selectie ...
            else:
                self.do_leave()                              # ... en sluit dan het subpatch (terug naar het niveau erboven)
        if cv.edit is not None:
            if KEY_ESCAPE is not None and dpg.is_key_pressed(KEY_ESCAPE):
                cv.cancel_edit()
            elif self.sugg:
                if KEY_DOWN is not None and dpg.is_key_pressed(KEY_DOWN):
                    self.sugg_sel = min(len(self.sugg) - 1, self.sugg_sel + 1)
                if KEY_UP is not None and dpg.is_key_pressed(KEY_UP):
                    self.sugg_sel = max(0, self.sugg_sel - 1)
                if KEY_TAB is not None and dpg.is_key_pressed(KEY_TAB):
                    self.accept_suggestion(max(0, self.sugg_sel))
            elif KEY_TAB is not None and dpg.is_key_pressed(KEY_TAB):
                self.on_edit_enter("edit_input", dpg.get_value("edit_input") or "")   # Tab maakt de box af
        elif not typing:
            ctrl, shift = _any_down(KEYS_CTRL), _any_down(KEYS_SHIFT)
            if not ctrl and not shift and not _any_down(KEYS_ALT):
                for key, ch in NUM_KEYS:                     # cijfers bij een geselecteerde getalbox: typen
                    if dpg.is_key_pressed(key):
                        cv.type_num(ch)
            if cv.typing is not None:
                pass                                         # tijdens het typen geen andere toetsen (Enter, Backspace, pijltjes)
            elif ctrl:
                if KEY_C is not None and dpg.is_key_pressed(KEY_C):
                    self.do_copy()
                if KEY_V is not None and dpg.is_key_pressed(KEY_V):
                    self.do_paste((mx, my) if hovered else None)
                if KEY_Z is not None and dpg.is_key_pressed(KEY_Z):
                    self.do_redo() if shift else self.do_undo()
                if KEY_Y is not None and dpg.is_key_pressed(KEY_Y):
                    self.do_redo()
                if KEY_E is not None and dpg.is_key_pressed(KEY_E):
                    self.do_encapsulate(cond=shift)          # met Shift: in een if-box
                if KEY_A is not None and dpg.is_key_pressed(KEY_A):
                    cv.select_all()
            elif KEY_N is not None and dpg.is_key_pressed(KEY_N) and not _any_down(KEYS_ALT):
                self.new_box_at((mx, my) if hovered else None)
            elif KEY_L is not None and dpg.is_key_pressed(KEY_L):
                self.unlearn() if shift else self.start_learn()
            elif KEY_F is not None and dpg.is_key_pressed(KEY_F):
                self.fit_view()
            elif KEY_B is not None and dpg.is_key_pressed(KEY_B):
                cv.toggle_block_delay()
            elif KEY_R is not None and dpg.is_key_pressed(KEY_R):
                cv.cycle_rate()                              # rate forceren: automatisch -> block -> sample
            elif KEY_T is not None and dpg.is_key_pressed(KEY_T):
                cv.flip()                                    # ingangen links en uitgangen rechts, of terug
            elif not was_editing and any(k is not None and dpg.is_key_pressed(k) for k in (KEY_ENTER, KEY_F2)):
                cv.edit_selected()                           # Enter of F2: de geselecteerde box hernoemen / bewerken
            alt = _any_down(KEYS_ALT)
            free = cv.typing is None                         # tijdens het typen in een getalbox doen deze toetsen niets
            if free and alt and not ctrl:                    # Alt+pijltjes, Alt+H/V (met Shift: verdelen): uitlijnen
                for (key, sh), mode in ALIGN_KEYS.items():
                    if key is not None and sh == shift and dpg.is_key_pressed(key):
                        if not cv.align(mode) and cv.msg:
                            self.set_msg(cv.msg, True)
            step = 10 if shift else 1
            for key, dx, dy in ((KEY_LEFT, -step, 0), (KEY_RIGHT, step, 0), (KEY_UP, 0, -step), (KEY_DOWN, 0, step)):
                if free and key is not None and not ctrl and not alt and cv.sel and dpg.is_key_pressed(key):
                    cv.nudge(dx, dy)
            if KEY_F1 is not None and dpg.is_key_pressed(KEY_F1):
                self.toggle_help()
            if free and KEY_DELETE is not None and dpg.is_key_pressed(KEY_DELETE):
                cv.delete_selection()
            if free and KEY_BACKSPACE is not None and dpg.is_key_pressed(KEY_BACKSPACE) and not cv.sel and not cv.sel_links:
                self.do_leave()

        if hovered and cv.edit is None and not cv.drag and dpg.is_mouse_button_clicked(MOUSE_RIGHT):
            self.wire_menu(mx, my)
        down = bool(dpg.is_mouse_button_down(MOUSE_LEFT))
        pressed, released = down and not self._prev_down, self._prev_down and not down
        self._prev_down = down
        if pressed and not hovered:
            cv.cancel_wire()                                 # een klik buiten het canvas (menu, knop)
        if pressed and hovered:
            if cv.edit is not None:
                r = self._edit_rect
                pad = 6 / self.zoom
                if dpg.is_item_hovered("edit_input") or (r and r[0] - pad <= mx <= r[0] + r[2] + pad and r[1] - pad <= my <= r[1] + r[3] + pad):
                    return                                   # klik in het tekstveld zelf: cursor/selectie met de muis
                sr = self._sugg_rect
                if self.sugg and sr and sr[0] <= mx <= sr[0] + sr[2] and sr[1] <= my <= sr[1] + sr[3]:
                    self.accept_suggestion(int((my - sr[1]) * self.zoom // SUGG_ROW_H))
                    return                                   # klik in de keuzelijst
                cv.finish_edit(dpg.get_value("edit_input"))  # klik elders: tekst toepassen of laten vallen
            now = time.time()
            double = (now - self._t_click < DOUBLE_CLICK_S and abs(mx - self._p_click[0]) < 6
                      and abs(my - self._p_click[1]) < 6)
            self._t_click, self._p_click = (0.0, (0, 0)) if double else (now, (mx, my))
            cv.mouse_down(mx, my, shift=_any_down(KEYS_SHIFT), double=double, alt=_any_down(KEYS_ALT), ctrl=_any_down(KEYS_CTRL))
        elif cv.drag and (down or cv.hanging):
            cv.mouse_move(mx, my, shift=_any_down(KEYS_SHIFT), alt=_any_down(KEYS_ALT))
        if released:
            cv.mouse_up(mx, my, shift=_any_down(KEYS_SHIFT))

    # ---- zoomen en schuifbalken ----------------------------------------------------------
    def _area_size(self):
        try:
            w, h = dpg.get_item_rect_size("area")
            return float(w), float(h)
        except Exception:
            return 1000.0, 600.0

    def apply_wheel(self, hovered, world):
        """Scrollwiel: verticaal schuiven, met Shift horizontaal, met Ctrl zoomen rond de muis."""
        w, self.wheel = self.wheel, 0.0
        if not w or not hovered:
            return
        if _any_down(KEYS_CTRL):
            self.apply_zoom(w, world)
            return
        horizontal = _any_down(KEYS_SHIFT)
        try:
            if self.pending_scroll is not None:
                cur = self.pending_scroll[0 if horizontal else 1]
            else:
                cur = dpg.get_x_scroll("area") if horizontal else dpg.get_y_scroll("area")
            aw, ah = self._area_size()
            cw, ch = self._canvas_size
            top = max(0.0, (cw - aw) if horizontal else (ch - ah))
            new = max(0.0, min(top, cur - w * WHEEL_STEP))
            if self.pending_scroll is not None:
                sx, sy = self.pending_scroll
                self._set_scroll((new, sy) if horizontal else (sx, new))
            elif horizontal:
                dpg.set_x_scroll("area", new)
            else:
                dpg.set_y_scroll("area", new)
        except Exception:
            pass

    def _set_scroll(self, xy):
        self.pending_scroll = (max(0.0, xy[0]), max(0.0, xy[1]))
        self._scroll_tries = 3

    def apply_zoom(self, w, world):
        """Ctrl+scrollwiel: zoom rond de muis (het punt onder de muis blijft staan)."""
        old = self.zoom
        self.zoom = max(ZOOM_MIN, min(ZOOM_MAX, old * ZOOM_STEP ** w))
        if self.zoom == old:
            return
        # het punt onder de muis (op het canvas: world * old) moet onder de muis blijven: de scrollpositie schuift mee met
        # wat dat punt opschuift. (get_item_rect_min werkt niet op een child window: daarom niet via schermcoordinaten.)
        try:
            if self.pending_scroll is not None:
                sx0, sy0 = self.pending_scroll
            else:
                sx0, sy0 = dpg.get_x_scroll("area"), dpg.get_y_scroll("area")
            self._set_scroll((sx0 + world[0] * (self.zoom - old), sy0 + world[1] * (self.zoom - old)))
        except Exception:
            self.pending_scroll = None

    def _canvas_offset(self):
        """Waar het tekengebied binnen het schuifvenster begint (opvulling): tekstvelden staan in venstercoordinaten."""
        try:
            x, y = dpg.get_item_pos("canvas")
            return float(x), float(y)
        except Exception:
            return 0.0, 0.0

    def update_canvas_size(self):
        """Tekengebied = alle boxes (plus marge) bij de huidige zoom, minimaal zo groot als het venster."""
        ex, ey = self.cv.extent()
        aw, ah = self._area_size()
        w = max(aw, (ex + CANVAS_MARGIN) * self.zoom)
        h = max(ah, (ey + CANVAS_MARGIN) * self.zoom)
        if (int(w), int(h)) != tuple(map(int, self._canvas_size)) or not self._drawn:
            dpg.configure_item("canvas", width=int(w), height=int(h))
        self._canvas_size = (w, h)
        if self.pending_scroll is not None:                     # een paar frames na elkaar: DPG kapt af op de oude grootte
            sx, sy = self.pending_scroll                        # zolang het vergrote tekengebied nog niet meetelt
            self._scroll_tries -= 1
            if self._scroll_tries <= 0:
                self.pending_scroll = None
            try:
                dpg.set_x_scroll("area", max(0.0, sx))
                dpg.set_y_scroll("area", max(0.0, sy))
            except Exception:
                pass

    def new_box_at(self, pos):
        if pos is None:                                      # geen muis boven het canvas: onder elkaar
            k = len(self.cv.graph.nodes) % 12
            pos = (30 + 24 * k, 30 + 26 * k)
        self.cv.new_box(pos[0], pos[1])

    def on_edit_enter(self, sender, text):
        if self.sugg and self.sugg_sel >= 0:                 # een keuze uit de lijst: overnemen, nog niet bevestigen
            return self.accept_suggestion(self.sugg_sel)
        self.cv.commit_edit(text)

    def accept_suggestion(self, idx):
        if not 0 <= idx < len(self.sugg):
            return
        text = self.sugg[idx][0] + " "
        dpg.set_value("edit_input", text)
        if self.cv.edit is not None:                         # een actief veld negeert set_value: maak het opnieuw met deze tekst
            self.cv.edit.text = text
            self._shown_edit = None
            self._end_in = 4                                 # daarna de cursor achter de tekst zetten (zie _press_end)
        self._sugg_text, self.sugg, self.sugg_sel = text, [], -1
        self._focus_in = 2                                   # het tekstveld houdt de focus om argumenten te typen

    def update_suggestions(self):
        if self.cv.edit is None:
            self.sugg, self._sugg_text, self.sugg_sel, self._sugg_rect = [], None, -1, None
            return
        text = dpg.get_value("edit_input") or ""
        if text != self._sugg_text:
            self._sugg_text = text
            subs = set(self.cv.patcher_names()) | set(subfiles.names_in(self.cv.sub_folder) if self.cv.sub_folder else ())
            self.sugg = suggestions(text, subs=sorted(subs))
            self.sugg_sel = 0 if self.sugg else -1             # de eerste suggestie is altijd gekozen
        ed = self.cv.edit
        self._sugg_rect = (ed.x, ed.y + 26 / self.zoom, 300 / self.zoom, SUGG_ROW_H * len(self.sugg) / self.zoom) if self.sugg else None

    def _edit_pos(self, ed):
        """Plek van het tekstveld in viewport-coordinaten (het venstertje ligt boven het canvas, ook als dat geschoven is)."""
        try:
            cx, cy = dpg.get_item_rect_min("canvas")
        except Exception:
            cx, cy = self._canvas_offset()
        return [int(cx + ed.x * self.zoom), int(cy + ed.y * self.zoom)]

    def sync_edit_widget(self):
        """Toont een echt tekstveld precies boven de box die bewerkt wordt. Het veld staat in een eigen randloos venstertje
        boven het canvas: zo gaat een klik in het veld (cursor verzetten, selecteren) naar het veld en niet naar het canvas
        eronder, dat anders de focus pakt. Het venstertje wordt elke keer nieuw gemaakt: een verborgen veld dat opnieuw
        getoond wordt, krijgt de focus niet betrouwbaar (alleen de eerste keer)."""
        ed, z = self.cv.edit, self.zoom
        if ed is not self._shown_edit:
            if self._edit_tag_alive:
                dpg.delete_item("edit_win")
                self._edit_tag_alive = False
            if ed is not None:
                if ed.uid is not None and ed.uid in self.cv.graph.nodes:
                    w = max(self.cv.rect(ed.uid)[2], box_width(ed.text))        # de box houdt zijn grootte
                else:
                    w = max(60, box_width(ed.text))
                self._edit_w = w
                self._edit_w0 = w
                self._edit_at = self._edit_pos(ed)
                self._edit_hh = self._edit_h(ed.text)
                with dpg.window(tag="edit_win", pos=self._edit_at, width=int(w * z), height=self._edit_hh, no_title_bar=True,
                                no_resize=True, no_move=True, no_scrollbar=True, no_collapse=True, no_background=True,
                                no_saved_settings=True):
                    dpg.add_input_text(tag="edit_input", default_value=ed.text, multiline=True, width=int(w * z),
                                       height=self._edit_h(ed.text))         # Enter: nieuwe regel; Tab maakt af
                self.style_edit_input()
                dpg.set_value("edit_input", ed.text)
                self._edit_tag_alive = True
                self._edit_rect = (ed.x, ed.y, w, self._edit_hh / z)
                self._focus_in = 2                           # focus een frame later, als het veld getekend is
                self._edit_zoom = z
            else:
                self._edit_rect = None
            self._shown_edit = ed
        elif ed is not None:                                    # het veld groeit mee met wat je typt (en met zoom en schuiven)
            text = dpg.get_value("edit_input") or ""
            w = max(self._edit_w0, box_width(text) + 12)
            at = self._edit_pos(ed)
            hh = self._edit_h(text)
            if w != self._edit_w or self._edit_zoom != z or at != self._edit_at or hh != self._edit_hh:
                self._edit_w, self._edit_zoom, self._edit_at, self._edit_hh = w, z, at, hh
                dpg.configure_item("edit_win", pos=at, width=int(w * z), height=hh)
                dpg.configure_item("edit_input", width=int(w * z), height=hh)
            self._edit_rect = (ed.x, ed.y, self._edit_w, hh / z)
        if self._focus_in:
            self._focus_in -= 1
            if self._focus_in == 0 and self.cv.edit is not None:
                dpg.focus_item("edit_input")
        if self._end_in:
            self._end_in -= 1
            if self._end_in == 0 and self.cv.edit is not None:
                _press_end()

    def _edit_h(self, text):
        """Hoogte (pixels) van het tekstveld: een regel EDIT_H, elke regel meer EDIT_LINE."""
        return EDIT_H + text.count("\n") * EDIT_LINE

    def set_mode(self, mode):
        """Kleurmodus van het canvas (een naam uit COLOR_MODES); onthouden in de voorkeuren (PREFS_PATH)."""
        self.mode = mode
        set_palette(mode)
        for m, item in getattr(self, "mode_items", {}).items():   # een vinkje, ook als de gekozen modus opnieuw is aangeklikt
            try:
                dpg.set_value(item, m == mode)
            except Exception:
                pass
        if self._edit_theme not in (None, False):          # het tekstveld van een box: thema opnieuw opbouwen met de nieuwe kleuren
            try:
                dpg.delete_item(self._edit_theme)
            except Exception:
                pass
            self._edit_theme = None
        self.set_canvas_font("area")
        self.prefs.pop("dark", None)
        self.prefs["mode"] = mode
        save_prefs(self.prefs)

    def set_canvas_font(self, item):
        """Het lettertype van het canvas (item "area") of het tekstveld van een box: displayletters bij een kleurmodus met beeldpunten."""
        font = self.fonts.get("pixel" if LOOK and LOOK.get("pixel") else "text") or self.fonts.get("text")
        if font is not None:
            dpg.bind_item_font(item, font)

    def style_edit_input(self):
        """Het tekstveld krijgt de kleuren van een Max-box (licht met een blauwe rand); mislukt dat, dan blijft het standaardthema."""
        try:
            if self._edit_theme is False:
                return
            if self._edit_theme is None:
                with dpg.theme() as th:
                    with dpg.theme_component(dpg.mvAll):       # het venstertje zelf: geen rand of opvulling
                        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 0, 0)
                        dpg.add_theme_style(dpg.mvStyleVar_WindowBorderSize, 0)
                        dpg.add_theme_style(dpg.mvStyleVar_WindowMinSize, 1, 1)
                    with dpg.theme_component(dpg.mvInputText):
                        dpg.add_theme_color(dpg.mvThemeCol_FrameBg, BOX_SEL_FILL)
                        dpg.add_theme_color(dpg.mvThemeCol_Text, TEXT)
                        dpg.add_theme_color(dpg.mvThemeCol_Border, SEL)
                        dpg.add_theme_color(dpg.mvThemeCol_InputTextCursor, CURSOR)
                        dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 1)
                self._edit_theme = th
            dpg.bind_item_theme("edit_win", self._edit_theme)
            self.set_canvas_font("edit_win")
        except Exception:
            self._edit_theme = False

    def process_canvas_events(self):
        for ev in self.cv.pop_events():
            if ev[0] == "structure":
                self.mark_dirty()
            elif ev[0] == "param":
                self.mark_dirty(0.0)                            # alleen een argument: meteen sturen

    def wire_menu(self, mx, my):
        """Rechtsklik op een draad: menuutje met blokvertraging aan/uit en verwijderen. Op een box: het boxmenu."""
        h = self.cv.hit(mx, my)
        if h is not None and h[0] != "link":
            return self.box_menu(mx, my)
        if h is None:
            return
        link = h[1]
        self.cv.sel, self.cv.sel_links = set(), {link}
        self._menu_link = link
        dpg.configure_item("wire_menu_blk", label=("Block Delay Off" if link in self.cv.graph.block_delays else "Block Delay On") + " (B)")
        dpg.configure_item("wire_menu", pos=dpg.get_mouse_pos(local=False), show=True)

    def box_menu(self, mx, my):
        """Rechtsklik op een box of selectie: subpatch maken, naam wijzigen, verwijderen; bij een subpatch ook uitklappen
        en openen. Het menu wordt elke keer opnieuw opgebouwd, want de keuzes hangen af van wat er geselecteerd is."""
        items = self.cv.menu_items(mx, my)
        if not items:
            return
        dpg.delete_item("box_menu", children_only=True)
        for what, label in items:
            dpg.add_button(label=label, parent="box_menu", callback=lambda s, a, u: self.box_menu_do(u), user_data=what)
        dpg.configure_item("box_menu", pos=dpg.get_mouse_pos(local=False), show=True)

    def box_menu_do(self, what):
        dpg.configure_item("box_menu", show=False)
        depth = len(self.cv.path)
        if what in ("learn", "learn_one", "unlearn_one"):
            one = None if what == "learn" else self.cv.focus
            if what == "learn" or one is not None and self.cv.has(one):
                self.unlearn(one) if what == "unlearn_one" else self.start_learn(one)
            return
        self.cv.menu_do(what)
        if what.startswith("sub_"):
            self.refresh_sub_status()
        if len(self.cv.path) != depth:
            self.after_view_change()                            # subpatch geopend

    def wire_menu_do(self, what):
        dpg.configure_item("wire_menu", show=False)
        link = getattr(self, "_menu_link", None)
        if link is None or link not in self.cv.graph.links:
            return
        if what == "blk":
            self.cv.toggle_block_delay([link])
        else:
            self.cv.sel, self.cv.sel_links = set(), {link}
            self.cv.delete_selection()

    def _dashed_poly(self, pts, col, on=6.0, off=4.0, z=1.0, thick=1.5):
        """Streepjeslijn langs een reeks punten; het patroon loopt door over de bochten."""
        on, off = on * z, off * z
        phase = 0.0                                          # hoe ver we in het patroon (on + off) zijn
        dash = []
        for p, q in zip(pts, pts[1:]):
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            t = 0.0
            while t < L:
                drawing = phase < on
                step = min(L - t, (on - phase) if drawing else (on + off - phase))
                a = (p[0] + (q[0] - p[0]) * t / L, p[1] + (q[1] - p[1]) * t / L)
                t += step
                b = (p[0] + (q[0] - p[0]) * t / L, p[1] + (q[1] - p[1]) * t / L)
                if drawing:
                    if not dash:
                        dash.append(a)
                    dash.append(b)
                phase += step
                if phase >= on and dash:
                    self.ink("draw_polyline", dash, color=col, thickness=thick, parent="canvas")
                    dash = []
                if phase >= on + off - 1e-9:
                    phase = 0.0
        if len(dash) > 1:
            self.ink("draw_polyline", dash, color=col, thickness=thick, parent="canvas")

    def set_msg(self, text, error=None):
        """Melding onder de werkbalk; meldingen over een fout blijven rood staan tot er iets nieuws te melden is."""
        self.note = text
        self.note_err = any(w in text.lower() for w in ERROR_WORDS) if error is None else error
        if text:
            self.add_log(text, "err" if self.note_err else "info")

    # ---- meldingenvenster -----------------------------------------------------------------
    def add_log(self, text, kind="info"):
        """Bewaart een melding (met tijd) voor het meldingenvenster; dezelfde melding direct na elkaar telt een keer."""
        if self.log and self.log[-1][1] == text:
            return
        self.log.append((time.time(), text, kind))
        if not self.log_open and kind == "err":
            self._log_unseen += 1

    def build_log(self):
        with dpg.window(tag="log_win", label="Meldingen", show=False, width=700, height=360, pos=[160, 110],
                        on_close=lambda *_: self.toggle_log(False)):
            dpg.add_button(label="Wissen", callback=lambda *_: self.clear_log())
            with dpg.child_window(tag="log_list", border=True, height=-1):
                pass

    def toggle_log(self, show=None):
        self.log_open = (not self.log_open) if show is None else show
        dpg.configure_item("log_win", show=self.log_open)
        if self.log_open:
            self._log_unseen, self._log_shown = 0, None       # opnieuw vullen

    def clear_log(self):
        self.log.clear()
        self._log_unseen, self._log_shown = 0, None

    def update_log(self):
        """Werkt de knop (aantal nieuwe fouten) en, als het venster open is, de lijst bij."""
        dpg.configure_item(self.log_btn, label=f"Messages ({self._log_unseen})" if self._log_unseen else "Messages")
        key = (len(self.log), self.log[-1] if self.log else None)
        if not self.log_open or key == self._log_shown:
            return
        self._log_shown = key
        dpg.delete_item("log_list", children_only=True)
        colors = {"err": ERR_RED, "warn": WARN_AMBER, "info": WHITE}
        for t, text, kind in reversed(self.log):              # nieuwste bovenaan
            dpg.add_text(f"{datetime.datetime.fromtimestamp(t):%H:%M:%S}  {text}", parent="log_list", wrap=660, color=colors.get(kind, WHITE))

    def update_room(self, c):
        """Toont hoeveel boxes, programmabytes en cellen het programma gebruikt van wat de MCU heeft."""
        dv = self.device
        used = [("boxes", c.boxes_used, dv.out_cells, ""), ("programma", len(c.program), dv.prog_bytes, " B"),
                ("cellen", c.cells_used, dv.cells, "")]
        dpg.set_value(self.room_text, "   ".join(f"{name} {u}/{cap}{unit}" for name, u, cap, unit in used))
        full = any(cap and u >= ROOM_WARN * cap for _n, u, cap, _x in used)
        dpg.configure_item(self.room_text, color=WARN_AMBER if full else TOOL_GRAY)

    def show_stats(self, s):
        """Statusregel: verbonden, programmagrootte en hoe vol de MCU zit (duur van de langste process() t.o.v. een blok)."""
        parts = ["* MCU", f"{s['prog_len']} B"]
        color = OK_GREEN
        self.blocksize = s.get("blocksize", 0)
        sr = s["sample_rate"]
        if self.pong:
            self.pong["sample_rate"] = sr                        # de IO-balk toont wat de MCU echt doet
        self.cpu = round(100 * s["max_load_us"] * sr / (self.blocksize * 1e6)) if s["max_load_us"] and self.blocksize else None
        if self.cpu is not None:
            parts.append(f"{s['max_load_us']} us/blok")
            if self.cpu >= LOAD_WARN:
                color = ERR_RED
        used, cap = self.device.mem_usage()                      # de pool op de MCU: de editor maakt de indeling, dus weet hij wat er bezet is
        parts.append(f"geheugen {used / 1048576:.1f} / {cap / 1048576:.0f} MB")
        if s["overruns"]:
            parts.append(f"{s['overruns']} overruns/s")
            color = ERR_RED
        self.set_status(" | ".join(parts), color)

    def set_status(self, text, color):
        dpg.set_value(self.status, text)
        dpg.configure_item(self.status, color=color)

    # ---- ongedaan maken, uitlijnen, beeld --------------------------------------------------------
    def do_encapsulate(self, cond=False):
        self.cv.encapsulate(cond=cond)

    def do_leave(self):
        if self.cv.leave():
            self.after_view_change()

    def after_view_change(self):
        dpg.set_value(self.crumb, self.cv.breadcrumb() if self.cv.path else "")
        dpg.configure_item(self.back_btn, show=bool(self.cv.path))
        self.fit_view()

    def do_copy(self):
        """Ctrl+C: de selectie als JSON op het systeemklembord, zodat je hem ook in een andere geopende editor kunt plakken."""
        if self.cv.copy_selection():
            try:
                dpg.set_clipboard_text(self.cv.clipboard_json)
            except Exception:                                   # noqa: BLE001  geen systeemklembord beschikbaar: het interne klembord blijft werken
                pass

    def do_paste(self, pos):
        """Ctrl+V: JSON van het systeemklembord (ook uit een andere editor); anders het interne klembord."""
        try:
            text = dpg.get_clipboard_text()
        except Exception:                                       # noqa: BLE001
            text = ""
        if text and self.cv.paste_json(text, pos):
            if is_patch_text(text):                   # de inhoud van een patchbestand: zeg wat er gebeurd is
                self.set_msg(f"patch geplakt als {len(self.cv.sel)} boxes in deze weergave (Ctrl+Z maakt het ongedaan)")
        else:
            self.cv.paste(pos)

    def do_undo(self):
        self.cv.undo()

    def do_redo(self):
        self.cv.redo()

    def on_align(self, sender, label):
        mode = ALIGN_LABELS.get(label)
        if mode:
            self.cv.align(mode)

    def fit_view(self):
        """Zoom en scroll zo dat alle boxes in beeld zijn."""
        b = self.cv.bounds()
        if b is None:
            return self.set_msg("er zijn geen boxes om in beeld te brengen", False)
        aw, ah = self._area_size()
        m = 30
        w, h = max(1.0, b[2] - b[0]), max(1.0, b[3] - b[1])
        self.zoom = max(ZOOM_MIN, min(1.5, (aw - 2 * m) / w, (ah - 2 * m) / h))
        self._set_scroll(((b[0] - m / self.zoom) * self.zoom, (b[1] - m / self.zoom) * self.zoom))

    # ---- hoofdlus ---------------------------------------------------------------------------------
    def frame(self):
        """Een frame van de hoofdlus. Elke stap staat los: gaat er in een stap iets onverwachts mis, dan meldt guarded()
        het, herstelt de editor zich en lopen de andere stappen gewoon door (de editor valt nooit om)."""
        for step in (self.run_callbacks, self.auto_connect, self.maybe_reconnect, self.take_dropped, self.show_load_modal, self.check_sub_files,
                     self.handle_input, self.process_canvas_events, self.sync_edit_widget,
                     self.update_suggestions, self.poll_events, self.poll_touch, self.poll_update, self.maybe_save, self.maybe_push, self.draw_changes,
                     self.update_log, self.cv.mark_good):
            self.guarded(step)
        self._was_editing = self.cv.edit is not None         # stond er aan het eind van dit frame een bewerking open?

    def auto_connect(self):
        if self.auto_connect_at is not None and time.time() >= self.auto_connect_at:
            self.auto_connect_at = None
            if not self.link:
                label = dpg.get_value(self.port_combo)
                self.connect_to(self._port_map.get(label, label))

    def take_dropped(self):
        dropped = dropfiles.take()
        if dropped:
            self.open_dropped(dropped)

    def check_sub_files(self):
        if self.cv.sub_folder and time.time() - self._sub_check > 1.0:   # ook een ander programma kan een bestand veranderen
            self.refresh_sub_status()

    def maybe_push(self):
        if self.dirty and time.time() >= self.push_at:
            self.push_program()

    def run_callbacks(self):
        """De callbacks van knoppen, menu's en velden lopen in de hoofdlus (manual_callback_management), elk bewaakt
        door guarded(): niet in een eigen thread van Dear PyGui, waar een fout ongezien een halve toestand achterliet."""
        for job in dpg.get_callback_queue() or []:
            if job and job[0] is not None:
                self.guarded(_call_job, job, where=getattr(job[0], "__name__", "callback"))

    # ---- onverwachte fouten -------------------------------------------------------------------
    def guarded(self, fn, *args, where=None):
        """Roept fn aan; een onverwachte fout komt met traceback in de meldingen, daarna herstelt de editor zich."""
        try:
            return fn(*args)
        except Exception as e:
            self.on_crash(where or getattr(fn, "__name__", "callback"), e)

    def recover_ui(self, graph_changed):
        """De editor na een onverwachte fout weer in een kloppende toestand: geen halve bewerking of sleepactie, en de MCU
        krijgt de herstelde graph."""
        if graph_changed:
            self.mark_dirty()

    def on_crash(self, where, exc):
        tb = traceback.format_exc()
        first = tb.strip().splitlines()[-1]
        key = (where, first)
        n = self._crash_count.get(key, 0) + 1
        self._crash_count[key] = n
        try:
            fixed = self.cv.recover()
        except Exception:                                 # het herstel zelf mag ook nooit de editor laten vallen
            fixed = "herstellen mislukt"
        try:
            self.recover_ui(bool(fixed))
        except Exception:
            pass
        if n == 1 or n in (10, 100, 1000) or n % 10000 == 0:   # een fout die elk frame terugkomt: niet elk frame melden
            text = f"interne fout in {where}: {first}" + (f" ({n}x)" if n > 1 else "") + (f"; {fixed}" if fixed else "") \
                   + "; de editor werkt door (details in Messages)"
            try:
                self.set_msg(text, True)
                if n == 1:
                    self.add_log(tb.rstrip(), "err")
            except Exception:
                pass
            try:
                sys.stderr.write(tb)                  # een exe zonder console heeft geen stderr
            except Exception:
                pass

    def run(self):
        self.build()
        dpg.create_viewport(title=VIEWPORT_TITLE, width=1280, height=760)
        dpg.setup_dearpygui()
        dpg.show_viewport()
        dpg.render_dearpygui_frame()                                # het venster moet bestaan voordat we het slepen aanzetten
        dropfiles.install(VIEWPORT_TITLE)
        dpg.set_primary_window("main", True)
        self.start_update_check()
        self.guarded(self.auto_select_port)                        # precies een poort: die kiezen en verbinden
        while dpg.is_dearpygui_running():
            self.frame()
            self.guarded(dpg.render_dearpygui_frame)
        self.guarded(self.flush_save)        # bewaren afmaken; verder sturen we bij het sluiten niets: de graph blijft draaien
        if self.link:
            self.link.close()
        dpg.destroy_context()
        if self.upd_done:
            update.start(self.upd_done)


def _call_job(job):
    """Een callback uit de wachtrij van Dear PyGui, met zoveel argumenten als de functie vraagt (zoals dpg.run_callbacks)."""
    fn, args = job[0], list(job[1:4])
    try:
        ps = inspect.signature(fn).parameters.values()
        if not any(p.kind == p.VAR_POSITIONAL for p in ps):
            args = args[:len(ps)]
    except (TypeError, ValueError):                    # ingebouwde functie zonder handtekening: alle argumenten
        pass
    fn(*args)


def leave_readonly_dir():
    """De app start in de map waar hij staat, en daar komen ook de patches. Kan daar niets bewaard worden (het schijfje van de Daisy, of
    "/" bij een macOS-app), ga dan naar Documenten of anders de thuismap."""
    probe = os.path.join(os.getcwd(), f".direk-{os.getpid()}")
    try:
        with open(probe, "x"):
            pass
        os.remove(probe)
        return
    except OSError:
        pass
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    os.chdir(docs if os.path.isdir(docs) else home)


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        leave_readonly_dir()
    Editor().run()
