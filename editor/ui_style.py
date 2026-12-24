"""Editor zonder de klasse zelf: maten en tijden, de kleurmodi (PALETTES, set_palette), voorkeuren, toetsen en
MIDI-berichten als tekst. De kleurnamen (BG, BOX_FILL, ...) wisselen met de kleurmodus: een module die ze gebruikt
roept use_palette(globals()) aan, dan zet set_palette ze ook daar."""
import json
import os
import shutil
import sys
import dearpygui.dearpygui as dpg

from canvas import ALIGN_MENU
from protocol import _ROOT


CANVAS_MARGIN = 300                   # lege ruimte rechts/onder de laatste box (wereldcoordinaten)


FONT = _ROOT / "shared" / "DejaVuSansMono.ttf"   # het lettertype van de hele editor: scherp bij elke zoom (het standaardlettertype is een
                                               # bitmap van 13 pixels)


FONT_PX = 13.54                       # maat waarbij een teken precies canvas.CHAR_W breed is


ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 0.3, 3.0, 1.1


WHEEL_STEP = 60.0   # scrollwiel zonder Ctrl: zoveel pixels schuiven per tik


DEFAULT_UPDATE_HZ = 10


RESET_WAIT = 0.3                      # even wachten na het openen van de poort voor de eerste PING


DOUBLE_CLICK_S = 0.4


ERR_SHOW_S = 3.0


TIP_DELAY = 0.7                       # seconden stilhouden boven een box voor de uitleg


LOAD_WARN = 85                        # % belasting waarbij de statusregel rood wordt


OVL_LABELS = ["overload: ragged", "overload: silence", "overload: repeat", "overload: half speed"]


PROF_WARN = 10                        # % van een blok waarbij het profiler-getal bij een box rood wordt


ERROR_WORDS = ("niet gestuurd", "fout", "mislukt", "verbroken", "geen antwoord", "antwoordde niet", "kies eerst")


HELP_KEYS = [
    ("N", "nieuwe box op de muispositie (draad geselecteerd: midden op die draad)"),
    ("dubbelklik / Enter / F2", "tekst van een box bewerken (een geselecteerde box: Enter of F2); typ de naam en argumenten, bijv. clip 0 1 of 0.8; Tab maakt de box af, Enter geeft een nieuwe regel (expressiebox met meerdere uitgangen)"),
    ("slepen uit een uitgang", "draad maken; ook van een ingang naar een uitgang kan"),
    ("slepen op leeg canvas", "selectiebox: kiest boxes en de draden die erdoor lopen (Shift: erbij)"),
    ("Shift + box slepen", "de box laat de draad meteen los (draad loopt door); loslaten boven een draad plaatst hem erin"),
    ("Alt + slepen", "kopieren (Alt mag ook pas tijdens het slepen)"),
    ("Ctrl+C / Ctrl+V", "kopieren en plakken; de selectie staat als JSON op het klembord en is te plakken in een andere editor"),
    ("Ctrl+E", "de selectie samennemen in een subpatch (patcher) met in- en uitgangen; Ctrl+klik opent hem, dubbelklik bewerkt zijn naam, Esc (zonder selectie), Backspace of de knop gaat terug"),
    ("Ctrl+Shift+E", "de selectie in een if-box zetten: rekent alleen als de eerste ingang niet 0 is"),
    ("Esc", "selectie opheffen; zonder selectie: het subpatch sluiten (tijdens bewerken: de bewerking annuleren; tijdens MIDI-learn: stoppen)"),
    ("knob / getalbox", "verticaal slepen verandert de waarde (Shift = fijn). Bij een getalbox bepaalt het cijfer dat je vastpakt de stap: links groot, rechts klein, voorbij het laatste cijfer nog kleiner. De kop van de knob en de linkerrand van de getalbox (of Ctrl+slepen) slepen de box"),
    ("getalbox: getal typen", "kies de getalbox (klik) en typ cijfers, '.' of '-'; Enter zet de waarde (binnen de grenzen), Esc of een klik elders annuleert"),
    ("toggle / trigger", "(altijd vierkant) klikken, of een flank op de ingang (van <= 0 naar > 0), zet de toggle om of geeft een puls van een tick (een blok); slepen verplaatst de box"),
    ("toggle 0 5 7", "standen: twee waarden is een knop, drie of meer een schuifregelaar met een tweede ingang die de stand kiest (vanaf 0); een flank op de eerste ingang geeft de volgende stand"),
    ("slider", "slepen zet de waarde; aan de linker- of bovenrand (of met Ctrl) versleep je de box. Breder dan hoog is hij horizontaal (ook via rechtsklik). Met een draad op de ingang is hij een statusbalk"),
    ("T", "in- en uitgangen van de geselecteerde boxen draaien: ingangen links en uitgangen rechts, of weer boven en onder (ook via rechtsklik)"),
    ("matrix: sliders 3 4 0 10", "rijen, kolommen, min, max; ook knobs, nums, toggles en triggers. Een getal = een rij. Vooraan mag een naam (dan lezen en schrijven read en write de cellen) en row of col (hoe index telt: rij voor rij of kolom voor kolom). Row en col, of index, kiezen een cel, waarde geeft of zet zijn stand; een ingang zonder draad verandert niets (de cel is dan die je het laatst aanraakte). De rand of Ctrl+slepen versleept hem"),
    ("bediening in een subpatch", "staat ook in de box van het subpatch en werkt daar meteen; Ctrl+klik opent het subpatch"),
    ("rechterkant van een box slepen", "box breder of smaller maken (de lichtere zijkant is de greep, bij een gedraaide box de onderkant; bediening en getalbox schaal je aan de rechter- en onderrand). Smaller dan de tekst: die loopt over meer regels. De aansluitingen verdelen zich over de breedte"),
    ("draadeinde slepen", "geselecteerde draden hebben handvatten: sleep er een naar een andere ingang/uitgang; met meerdere draden geselecteerd gaat die kant van allemaal mee (Alt + sleep vanaf een aangesloten ingang kan ook)"),
    ("rechtsklik op een box", "menu: subpatch maken, naam wijzigen, verwijderen, rate forceren; bij een subpatch ook uitklappen en openen"),
    ("R", "rate van de geselecteerde boxen forceren: automatisch -> block -> sample -> automatisch. Automatisch volgt de ingangen "
          "(alles block-rate: de box ook); een geforceerde box heeft een b of s rechtsboven. "
          "MIDI is altijd block-rate; DaisySP en adc/dac zijn altijd sample-rate"),
    ("Ctrl+Z / Ctrl+Y", "ongedaan maken / opnieuw (ook Ctrl+Shift+Z)"),
    ("Ctrl+A", "alles selecteren"),
    ("pijltjes", "selectie schuiven (Shift = 10 stappen)"),
    ("Alt+pijltjes, Alt+H/V", "selectie uitlijnen: links, rechts, boven, onder; Alt+H midden horizontaal, Alt+V midden verticaal. "
                              "Alt+Shift+H/V verdeelt (vanaf drie boxes). Ook via rechtsklik op een groep of Edit > Align / Distribute"),
    ("Delete", "selectie of geselecteerde draden verwijderen"),
    ("B / rechtsklik op een draad", "blokvertraging aan/uit: de draad levert de bron een blok (48 samples) later, blauw gestreept; "
                                    "een lus erdoor rekent per blok (veel sneller dan per sample) en de draad telt als een box"),
    ("CPU per Box", "vinkje in het menu View: de MCU meet elke seconde hoeveel van een blok elke box kost en zet dat boven de box (een patcher telt zijn inhoud op); steekproeven, dus de getallen schommelen wat; kost bijna niets"),
    ("overload: ...", "keuzelijst in het menu Device: wat de audio doet als de patch te zwaar is (een blok rekent langer dan het duurt): rafelig doorrekenen, een blok stilte, het vorige blok herhalen of op halve snelheid (octaaf lager); de editor blijft werken, en haal je een box weg dan herstelt alles. Wordt op de MCU bewaard"),
    ("L", "MIDI-learn: alle geselecteerde midi-boxen en bediening (ook cellen van een matrix en in subpatches) een voor een; wat knippert wacht op een bericht. Nog eens L of Esc stopt"),
    ("Shift+L", "MIDI-learn van de geselecteerde bedieningsboxen loskoppelen"),
    ("F", "alles in beeld"),
    ("scrollwiel", "verticaal schuiven"),
    ("Shift+scrollwiel", "horizontaal schuiven"),
    ("Ctrl+scrollwiel", "zoomen rond de muis"),
    ("F1", "dit hulpvenster"),
]


PING_TRIES = 6
RECONNECT_S = 1.0                     # na het wegvallen van de poort: zo vaak opnieuw proberen te verbinden


SAVE_DELAY = 10.0                     # seconden rust voordat de graph in het geheugen van de MCU wordt bewaard


DUMP_TIMEOUT = 4.0


LOG_MAX = 300                         # meldingen die het meldingenvenster onthoudt


ROOM_WARN = 0.9                       # deel van een limiet waarbij de ruimte-aanduiding oranje wordt


SUGG_ROW_H = 18


EDIT_H = 24                           # hoogte van het venstertje met het tekstveld (pixels)


EDIT_LINE = 17                        # extra hoogte per regel in het tekstveld


# Kleuren van het canvas: licht in de stijl van Cycling '74 Max (lichtgrijs patcher-vlak, lichte boxen met een donkere rand,
# donkere draden, blauw voor selectie) of donker. set_palette() zet de namen hieronder om; de werkbalk is altijd donker.
WHITE, BLACK = (255, 255, 255, 255), (0, 0, 0, 255)


PALETTES = {
    "licht": {
        "BG": (229, 229, 229, 255),              # patcher-achtergrond
        "BOX_FILL": (248, 248, 248, 255),
        "BOX_SEL_FILL": (222, 232, 252, 255),
        "BOX_LINE": (96, 96, 96, 255),
        "TEXT": (25, 25, 25, 255),
        "CURSOR": (0, 0, 0, 255),                # typcursor in het tekstveld van een box
        "WIRE": (58, 58, 58, 255),               # draden en in-/uitgangen
        "SEL": (46, 108, 232, 255),              # selectie: Max-blauw
        "RED": (214, 48, 49, 255),
        "GRAY": (120, 120, 120, 255),            # bijschriften op het canvas
        "ORANGE": (222, 125, 0, 255),            # draad met een sample vertraging (feedback)
        "BLOCK_WIRE": (0, 150, 190, 255),        # draad met blokvertraging
        "RATE_FILL": (240, 236, 222, 255),          # block-rate box (een keer per tick, ~1 ms)
        "RATE_LINE": (140, 116, 64, 255),           # rand van een block-rate box
        "RATE_WIRE": (150, 126, 72, 255),          # block-rate draad (dunner)
        "GUIDE": (255, 64, 160, 130),            # doorzichtige uitlijnlijn bij het slepen
        "RUBBER": (46, 108, 232, 40),
        "GREEN": (36, 168, 82, 255),
        "SYNC": (190, 140, 0, 255),              # rand van een subpatch die niet synchroon is met zijn bestand
        "TIP_FILL": (255, 253, 225, 255),
        "WIDGET_FILL": (255, 255, 255, 255),     # binnenkant van schuif-, knop- en draadhandvatten en de suggestielijst
        # in- en uitgangen van de MCU: audio groen, MIDI lila, via MIDI-learn gekoppelde boxes oranje (rand en label in dezelfde tint)
        "IO_FILL": {"audio": (214, 238, 220, 255), "midi": (234, 224, 250, 255), "learned": (255, 228, 190, 255)},
        "IO_LINE": {"audio": (52, 140, 80, 255), "midi": (124, 84, 196, 255), "learned": (214, 120, 20, 255)},
        "LEARN_A": (255, 214, 120, 255), "LEARN_B": (255, 250, 230, 255),   # knipperen tijdens MIDI-learn
    },
    "donker": {
        "BG": (36, 37, 40, 255),
        "BOX_FILL": (58, 60, 65, 255),
        "BOX_SEL_FILL": (40, 62, 104, 255),
        "BOX_LINE": (150, 152, 158, 255),
        "TEXT": (228, 228, 228, 255),
        "CURSOR": (240, 240, 240, 255),
        "WIRE": (190, 192, 196, 255),
        "SEL": (96, 156, 255, 255),
        "RED": (245, 96, 96, 255),
        "GRAY": (150, 152, 158, 255),
        "ORANGE": (245, 155, 45, 255),
        "BLOCK_WIRE": (40, 190, 230, 255),
        "RATE_FILL": (66, 62, 50, 255),
        "RATE_LINE": (196, 170, 110, 255),
        "RATE_WIRE": (180, 156, 100, 255),
        "GUIDE": (255, 90, 180, 150),
        "RUBBER": (96, 156, 255, 50),
        "GREEN": (70, 205, 115, 255),
        "SYNC": (235, 190, 50, 255),
        "TIP_FILL": (66, 64, 50, 255),
        "WIDGET_FILL": (34, 35, 38, 255),
        "IO_FILL": {"audio": (36, 72, 48, 255), "midi": (64, 52, 94, 255), "learned": (92, 62, 28, 255)},
        "IO_LINE": {"audio": (95, 195, 125, 255), "midi": (175, 135, 245, 255), "learned": (245, 155, 55, 255)},
        "LEARN_A": (200, 140, 40, 255), "LEARN_B": (92, 76, 40, 255),
    },
    "geel": {                                    # licht: crèmekleurig papier met donkerbruine tekst en draden
        "BG": (240, 230, 190, 255),
        "BOX_FILL": (252, 247, 222, 255),
        "BOX_SEL_FILL": (222, 232, 252, 255),
        "BOX_LINE": (112, 92, 52, 255),
        "TEXT": (50, 38, 15, 255),
        "CURSOR": (40, 30, 10, 255),
        "WIRE": (82, 64, 32, 255),
        "SEL": (46, 108, 232, 255),
        "RED": (204, 42, 42, 255),
        "GRAY": (132, 116, 84, 255),
        "ORANGE": (215, 110, 0, 255),
        "BLOCK_WIRE": (0, 140, 180, 255),
        "RATE_FILL": (228, 234, 246, 255),
        "RATE_LINE": (84, 104, 160, 255),
        "RATE_WIRE": (90, 110, 170, 255),
        "GUIDE": (255, 64, 160, 130),
        "RUBBER": (46, 108, 232, 40),
        "GREEN": (36, 150, 70, 255),
        "SYNC": (170, 110, 0, 255),
        "TIP_FILL": (255, 252, 235, 255),
        "WIDGET_FILL": (255, 252, 238, 255),
        "IO_FILL": {"audio": (220, 236, 200, 255), "midi": (236, 224, 240, 255), "learned": (255, 222, 170, 255)},
        "IO_LINE": {"audio": (52, 140, 80, 255), "midi": (124, 84, 196, 255), "learned": (214, 120, 20, 255)},
        "LEARN_A": (255, 200, 90, 255), "LEARN_B": (255, 248, 220, 255),
    },
    "groen": {                                   # donker: bijna zwart met fel groene tekst en draden, zoals een oude terminal
        "BG": (10, 18, 12, 255),
        "BOX_FILL": (18, 40, 24, 255),
        "BOX_SEL_FILL": (16, 50, 66, 255),
        "BOX_LINE": (60, 150, 85, 255),
        "TEXT": (120, 240, 140, 255),
        "CURSOR": (170, 255, 180, 255),
        "WIRE": (80, 200, 110, 255),
        "SEL": (90, 200, 255, 255),
        "RED": (245, 96, 96, 255),
        "GRAY": (80, 140, 95, 255),
        "ORANGE": (245, 155, 45, 255),
        "BLOCK_WIRE": (40, 190, 230, 255),
        "RATE_FILL": (40, 36, 14, 255),
        "RATE_LINE": (210, 180, 70, 255),
        "RATE_WIRE": (200, 170, 60, 255),
        "GUIDE": (255, 90, 180, 150),
        "RUBBER": (90, 200, 255, 50),
        "GREEN": (150, 255, 120, 255),
        "SYNC": (220, 200, 60, 255),
        "TIP_FILL": (20, 44, 28, 255),
        "WIDGET_FILL": (8, 16, 10, 255),
        "IO_FILL": {"audio": (24, 70, 36, 255), "midi": (52, 44, 84, 255), "learned": (84, 58, 24, 255)},
        "IO_LINE": {"audio": (110, 230, 140, 255), "midi": (175, 135, 245, 255), "learned": (245, 155, 55, 255)},
        "LEARN_A": (200, 140, 40, 255), "LEARN_B": (60, 70, 30, 255),
    },
    "neon": {                                    # Neon Tokyo: nachtblauw-paars met cyaan draden en roze selectie
        "BG": (18, 12, 38, 255),
        "BOX_FILL": (38, 26, 72, 255),
        "BOX_SEL_FILL": (88, 22, 84, 255),
        "BOX_LINE": (142, 92, 240, 255),
        "TEXT": (236, 230, 255, 255),
        "CURSOR": (255, 255, 255, 255),
        "WIRE": (0, 224, 240, 255),
        "SEL": (255, 60, 172, 255),
        "RED": (255, 92, 72, 255),
        "GRAY": (156, 140, 204, 255),
        "ORANGE": (255, 150, 40, 255),
        "BLOCK_WIRE": (110, 140, 255, 255),
        "RATE_FILL": (58, 46, 44, 255),
        "RATE_LINE": (250, 214, 80, 255),
        "RATE_WIRE": (236, 200, 70, 255),
        "GUIDE": (255, 240, 90, 150),
        "RUBBER": (255, 60, 172, 45),
        "GREEN": (60, 255, 160, 255),
        "SYNC": (255, 226, 60, 255),
        "TIP_FILL": (52, 30, 92, 255),
        "WIDGET_FILL": (12, 8, 26, 255),
        "IO_FILL": {"audio": (14, 70, 66, 255), "midi": (74, 36, 124, 255), "learned": (98, 52, 30, 255)},
        "IO_LINE": {"audio": (60, 240, 170, 255), "midi": (198, 130, 255, 255), "learned": (255, 156, 60, 255)},
        "LEARN_A": (214, 120, 30, 255), "LEARN_B": (96, 46, 70, 255),
    },
}


def _mix(a, b, t):
    """Kleur tussen a (t = 0) en b (t = 1), ondoorzichtig."""
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)


def _display(on, off, sel, red, orange, block, rate, green, sync, audio, midi, learned, guide, line=None, text=None):
    """Palet in de kleuren van een beeldscherm: on brandt, off is het lege scherm. De vlakken zijn mengsels van die twee; wat
    iets betekent (fout, feedback, block-rate, MIDI, ...) houdt een eigen kleur, anders is het niet te onderscheiden.
    line: de randen van boxes, text: de tekst (standaard afgeleid van on)."""
    io = {"audio": audio, "midi": midi, "learned": learned}
    box = _mix(off, on, 0.09)
    return {
        "BG": off + (255,), "BOX_FILL": box, "BOX_SEL_FILL": _mix(off, sel, 0.18), "BOX_LINE": _mix(line or _mix(off, on, 0.6), off, 0),
        "TEXT": (text or on) + (255,), "CURSOR": sel + (255,), "WIRE": _mix(off, on, 0.85), "SEL": sel + (255,), "RED": red + (255,),
        "GRAY": _mix(off, on, 0.75), "ORANGE": orange + (255,), "BLOCK_WIRE": block + (255,),
        "RATE_FILL": _mix(box, rate, 0.1), "RATE_LINE": rate + (255,), "RATE_WIRE": rate + (255,),
        "GUIDE": guide + (150,), "RUBBER": sel + (50,), "GREEN": green + (255,), "SYNC": sync + (255,),
        "TIP_FILL": _mix(off, on, 0.15), "WIDGET_FILL": _mix(off, on, 0.03),
        "IO_FILL": {k: _mix(off, c, 0.2) for k, c in io.items()}, "IO_LINE": {k: c + (255,) for k, c in io.items()},
        "LEARN_A": _mix(off, learned, 0.3), "LEARN_B": _mix(off, learned, 0.12),
    }


# de looks van het touchscreen (LOOKS in touch/panel.js, branch touchscreen-export), alleen de kleuren
PALETTES.update({
    "oled": _display((255, 255, 255), (0, 0, 0), sel=(70, 150, 255), red=(255, 80, 80), orange=(255, 150, 40), block=(40, 200, 240),
                     rate=(214, 184, 110), green=(70, 225, 120), sync=(240, 220, 60), audio=(90, 210, 130), midi=(185, 145, 255),
                     learned=(255, 160, 60), guide=(255, 90, 180)),
    "vfd": _display((92, 255, 225), (1, 8, 7), sel=(255, 255, 255), red=(255, 90, 80), orange=(255, 150, 40), block=(90, 150, 255),
                    rate=(220, 210, 90), green=(120, 255, 120), sync=(255, 226, 60), audio=(80, 230, 120), midi=(180, 140, 255),
                    learned=(255, 160, 60), guide=(255, 90, 180), line=(31, 125, 112)),
    "crt_groen": _display((43, 255, 106), (1, 6, 2), sel=(225, 255, 232), red=(255, 90, 80), orange=(255, 150, 40), block=(60, 180, 255),
                          rate=(220, 210, 70), green=(180, 255, 80), sync=(255, 226, 60), audio=(60, 225, 200), midi=(180, 140, 255),
                          learned=(255, 160, 60), guide=(255, 90, 180), line=(21, 122, 52)),
    "crt_amber": _display((255, 162, 26), (7, 3, 0), sel=(255, 240, 208), red=(255, 70, 70), orange=(255, 90, 170), block=(70, 180, 255),
                          rate=(214, 226, 90), green=(120, 230, 90), sync=(255, 250, 90), audio=(90, 215, 130), midi=(185, 145, 255),
                          learned=(255, 110, 70), guide=(90, 220, 255), line=(138, 82, 8)),
    "lcd": _display((38, 51, 26), (147, 163, 92), sel=(20, 50, 150), red=(150, 0, 0), orange=(130, 0, 110), block=(0, 78, 84),
                    rate=(112, 56, 0), green=(0, 84, 30), sync=(110, 60, 0), audio=(0, 84, 44), midi=(76, 30, 130),
                    learned=(130, 52, 0), guide=(150, 0, 90), text=(20, 28, 12)),
    "lcd_blauw": _display((228, 241, 255), (22, 56, 196), sel=(255, 250, 60), red=(255, 160, 175), orange=(255, 160, 50),
                          block=(80, 230, 255), rate=(180, 220, 150), green=(130, 255, 160), sync=(255, 220, 60), audio=(120, 245, 170),
                          midi=(222, 180, 255), learned=(255, 180, 90), guide=(255, 130, 210)),
    "plasma": _display((255, 106, 31), (18, 3, 0), sel=(255, 232, 200), red=(255, 60, 90), orange=(255, 110, 200), block=(70, 180, 255),
                       rate=(240, 206, 70), green=(120, 230, 90), sync=(255, 240, 90), audio=(90, 215, 130), midi=(185, 145, 255),
                       learned=(255, 186, 70), guide=(90, 220, 255)),
    "leds": _display((255, 42, 28), (12, 1, 1), sel=(255, 214, 204), red=(255, 240, 70), orange=(255, 160, 40), block=(70, 180, 255),
                     rate=(170, 190, 120), green=(100, 230, 110), sync=(90, 230, 255), audio=(90, 215, 130), midi=(185, 145, 255),
                     learned=(255, 160, 60), guide=(90, 220, 255), text=(255, 92, 76)),
    "neonbuis": _display((255, 31, 143), (3, 2, 5), sel=(255, 240, 248), red=(255, 90, 60), orange=(255, 160, 40), block=(90, 130, 255),
                         rate=(240, 220, 80), green=(70, 255, 150), sync=(255, 226, 60), audio=(70, 235, 160), midi=(190, 135, 255),
                         learned=(255, 160, 60), guide=(255, 240, 90), line=(27, 134, 176), text=(24, 216, 255)),
})


# kleurmodi in het View-menu: (naam in PALETTES, menutekst); DISPLAY_MODES staan daar in een eigen submenu
DISPLAY_MODES = [("oled", "OLED"), ("vfd", "Vacuum Fluorescent"), ("crt_groen", "Green CRT"), ("crt_amber", "Amber CRT"),
                 ("lcd", "Gray-Green LCD"), ("lcd_blauw", "Blue LCD"), ("plasma", "Orange Plasma"), ("leds", "Red LEDs"),
                 ("neonbuis", "Neon Tubes")]
COLOR_MODES = [("licht", "Light Mode"), ("donker", "Dark Mode"), ("geel", "Yellow Mode"), ("groen", "Green Mode"),
               ("neon", "Neon Tokyo")] + DISPLAY_MODES


_PALETTE_USERS = [globals()]                       # de globals() van de modules die de kleurnamen gebruiken (use_palette)
_MODE = ["licht"]


def set_palette(mode):
    """Zet de canvaskleuren (de namen uit PALETTES) op een kleurmodus (een naam uit COLOR_MODES)."""
    _MODE[0] = mode
    for g in _PALETTE_USERS:
        g.update(PALETTES[mode])


def use_palette(g):
    """Een module die de kleurnamen gebruikt roept use_palette(globals()) aan: dan zet set_palette ze ook daar."""
    _PALETTE_USERS.append(g)
    g.update(PALETTES[_MODE[0]])


set_palette("licht")


PREFS_PATH = os.path.join(os.path.expanduser("~"), ".direk.json")   # voorkeuren van de editor (kleurmodus)
OLD_PREFS_PATH = os.path.join(os.path.expanduser("~"), ".daisyvizz.json")   # van voor de naam Direk


def _adopt_old_prefs():
    """Eenmalig: de voorkeuren van voor de naam Direk overnemen (kopie; het oude bestand blijft voor een oudere versie)."""
    try:
        if not os.path.exists(PREFS_PATH) and os.path.exists(OLD_PREFS_PATH):
            shutil.copyfile(OLD_PREFS_PATH, PREFS_PATH)
    except OSError:
        pass


_adopt_old_prefs()


def load_prefs():
    try:
        with open(PREFS_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(prefs):
    try:
        with open(PREFS_PATH, "w", encoding="utf-8") as f:
            json.dump(prefs, f)
    except OSError:
        pass                                            # geen schrijfrechten: dan alleen voor deze sessie


# werkbalk (donker venster van Dear PyGui)
TOOL_GRAY = (175, 205, 230, 255)


OK_GREEN, WARN_AMBER, ERR_RED = (90, 230, 130, 255), (255, 200, 80, 255), (255, 110, 110, 255)


VIEWPORT_TITLE = "Direk"


IOBAR_W, IOBAR_H = 720, 22            # IO-balk bovenin: peilmeters, MIDI-lampjes, samplerate/cpu en het laatste MIDI-bericht


BAR_DARK, BAR_OFF = (60, 64, 72, 255), (90, 96, 106, 255)


MIDI_KINDS = {0x80: "noot uit", 0x90: "noot aan", 0xA0: "aftertouch", 0xB0: "CC", 0xC0: "program", 0xD0: "kanaaldruk", 0xE0: "pitch bend"}


MIDI_SYS = {0xF2: "song position", 0xFA: "start", 0xFB: "continue", 0xFC: "stop"}


def format_midi(st, d1, d2):
    """Een MIDI-bericht leesbaar: 'CC 74 = 127, kanaal 1  [B0 4A 7F]' (kanalen 1..16 zoals op apparaten)."""
    if st == 0xF0:                                     # sysex (midi.sysexout): F0 en de eerste twee bytes
        return f"sysex  [F0 {d1:02X} {d2:02X} ...]"
    if st in MIDI_SYS:                                 # start, stop en continue (de clock zelf toont de Daisy niet)
        return MIDI_SYS[st] + (f" {(d2 << 7) | d1}  [F2 {d1:02X} {d2:02X}]" if st == 0xF2 else f"  [{st:02X}]")
    kind = st & 0xF0
    if kind == 0x90 and d2 == 0:
        kind = 0x80
    if kind in (0x80, 0x90):
        what = f"{MIDI_KINDS[kind]} {d1}" + (f" aanslag {d2}" if kind == 0x90 else "")
    elif kind == 0xA0:
        what = f"aftertouch noot {d1} = {d2}"
    elif kind == 0xB0:
        what = f"CC {d1} = {d2}"
    elif kind in (0xC0, 0xD0):
        what = f"{MIDI_KINDS[kind]} {d1}"
    elif kind == 0xE0:
        what = f"pitch bend {((d2 << 7) | d1) - 8192:+d}"
    else:
        what = "?"
    return f"{what}, kanaal {(st & 15) + 1}  [{st:02X} {d1:02X} {d2:02X}]"


def _key(*names):
    """Eerste bestaande toetsconstante; versies van Dear PyGui verschillen hierin."""
    for n in names:
        v = getattr(dpg, n, None)
        if isinstance(v, int):
            return v
    return None


KEY_N, KEY_C, KEY_V = _key("mvKey_N"), _key("mvKey_C"), _key("mvKey_V")


KEY_UP, KEY_DOWN, KEY_TAB = _key("mvKey_Up"), _key("mvKey_Down"), _key("mvKey_Tab")


KEY_DELETE = _key("mvKey_Delete")


KEY_L = _key("mvKey_L")


KEY_B = _key("mvKey_B")


KEY_E, KEY_BACKSPACE = _key("mvKey_E"), _key("mvKey_Back")


KEY_Z, KEY_Y, KEY_A, KEY_F, KEY_F1 = (_key("mvKey_Z"), _key("mvKey_Y"), _key("mvKey_A"), _key("mvKey_F"), _key("mvKey_F1"))


KEY_LEFT, KEY_RIGHT = _key("mvKey_Left"), _key("mvKey_Right")


KEY_ENTER, KEY_F2 = _key("mvKey_Return", "mvKey_Enter"), _key("mvKey_F2")


KEY_R = _key("mvKey_R")


KEY_T = _key("mvKey_T")


ALIGN_LABELS = {label: mode for mode, label, _key in ALIGN_MENU}


KEY_H = _key("mvKey_H")


ALIGN_KEYS = {(KEY_LEFT, False): "links", (KEY_RIGHT, False): "rechts", (KEY_UP, False): "boven", (KEY_DOWN, False): "onder",
              (KEY_H, False): "midden horizontaal", (KEY_V, False): "midden verticaal",
              (KEY_H, True): "verdeel horizontaal", (KEY_V, True): "verdeel verticaal"}   # (toets, Shift) met Alt


KEY_ESCAPE = _key("mvKey_Escape")


KEY_PAD_ENTER = _key("mvKey_NumPadEnter")


# een getal typen in een getalbox: toets -> teken (cijfers boven en op het numpad, punt/komma, min)
NUM_KEYS = [(k, ch) for names, ch in
            [((f"mvKey_{d}", f"mvKey_NumPad{d}"), str(d)) for d in range(10)]
            + [(("mvKey_Period", "mvKey_Decimal", "mvKey_Comma"), "."), (("mvKey_Minus", "mvKey_Subtract"), "-")]
            for k in (_key(n) for n in names) if k is not None]


def _mods(*names):
    return [k for k in (_key(n) for n in names) if k is not None]


KEYS_CTRL = _mods("mvKey_LControl", "mvKey_RControl", "mvKey_Control", "mvKey_ModCtrl")


KEYS_SHIFT = _mods("mvKey_LShift", "mvKey_RShift", "mvKey_Shift", "mvKey_ModShift")


KEYS_ALT = _mods("mvKey_LAlt", "mvKey_RAlt", "mvKey_Alt", "mvKey_ModAlt")


MOUSE_LEFT = getattr(dpg, "mvMouseButton_Left", 0)


MOUSE_RIGHT = getattr(dpg, "mvMouseButton_Right", 1)


def _press_end():
    """Stuurt een End-toets naar het venster (alleen Windows): een opnieuw gemaakt tekstveld zet de cursor vooraan en Dear
    PyGui kan de cursor niet zetten. Geeft False als het niet kan."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        VK_END, KEYUP = 0x23, 0x0002
        ctypes.windll.user32.keybd_event(VK_END, 0, 0, 0)
        ctypes.windll.user32.keybd_event(VK_END, 0, KEYUP, 0)
        return True
    except Exception:
        return False


def _any_down(keys):
    return any(dpg.is_key_down(k) for k in keys)
