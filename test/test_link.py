"""Test voor link.py (de seriele verbinding) met een nep-poort. Draaien: python3 -I test/test_link.py

De leesthread mag alleen stoppen als de poort weg is; elke andere fout wordt gemeld en daarna leest hij door.
"""
import queue
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "editor"))

import protocol as proto  # noqa: E402
from link import SerialLink  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    if cond:
        print("PASS", name)
    else:
        failed += 1
        print("FAIL", name, extra)


class FakeSerial:
    """Geeft de stukken uit `chunks` terug bij read(); een Exception in de rij wordt opgeworpen."""
    def __init__(self):
        self.chunks = queue.Queue()
        self.closed = False
        self.in_waiting = 0

    def read(self, n):
        try:
            item = self.chunks.get(timeout=0.01)
        except queue.Empty:
            return b""
        if isinstance(item, BaseException):
            raise item
        return item

    def write(self, data):
        pass

    def close(self):
        self.closed = True


def events_until(link, pred, timeout=2.0):
    """Verzamelt events tot pred(ev) waar is (of de tijd om is)."""
    out, end = [], time.time() + timeout
    while time.time() < end:
        try:
            ev = link.events.get(timeout=0.02)
        except queue.Empty:
            continue
        out.append(ev)
        if pred(ev):
            break
    return out


SAVED = proto.encode_frame(proto.EVT["SAVED"])
is_saved = lambda ev: ev[0] == "saved"  # noqa: E731

ser = FakeSerial()
link = SerialLink(ser=ser)
ser.chunks.put(SAVED)
check("een goed frame wordt een event", any(is_saved(e) for e in events_until(link, is_saved)))

# een fout in de parser: melden, schone parser, doorlezen
orig_feed = link.parser.feed
calls = [0]


def feed_once_broken(data):
    calls[0] += 1
    if calls[0] == 1:
        raise RuntimeError("parser kapot")
    return orig_feed(data)


link.parser.feed = feed_once_broken
ser.chunks.put(b"\x01\x02")
evs = events_until(link, lambda e: e[0] == "fault")
fault = next((e for e in evs if e[0] == "fault"), None)
check("fout in de parser: een fault-event met traceback", fault is not None and "parser kapot" in fault[2] and fault[4]
      and "Traceback" in fault[4], evs)
check("... de parser is vervangen door een schone", link.parser.feed is not feed_once_broken and link.parser.bad_frames >= 1)
ser.chunks.put(SAVED)
check("... en de verbinding leest door", any(is_saved(e) for e in events_until(link, is_saved)))
check("... de leesthread leeft nog", link._thread.is_alive())

# een bericht dat niet te ontcijferen is (STATS zonder inhoud): melden, tellen, doorlezen
bad0 = link.parser.bad_frames
ser.chunks.put(proto.encode_frame(proto.EVT["STATS"], b""))
evs = events_until(link, lambda e: e[0] == "fault")
check("bericht dat niet te ontcijferen is: gemeld en geteld", any(e[0] == "fault" and "ontcijferen" in e[1] for e in evs)
      and link.parser.bad_frames == bad0 + 1, evs)
for _ in range(30):                                         # dezelfde fout vaak: niet elke keer een event
    ser.chunks.put(proto.encode_frame(proto.EVT["STATS"], b""))
ser.chunks.put(SAVED)
evs = events_until(link, is_saved)
check("een fout die blijft terugkomen: niet elke keer gemeld", sum(e[0] == "fault" for e in evs) <= 1
      and any(is_saved(e) for e in evs), [e[0] for e in evs])

# ruis zonder 0-byte: de buffer groeit niet eindeloos, en daarna komt een goed frame gewoon door
ser.chunks.put(bytes([0x55]) * (proto.FrameParser.MAX_FRAME * 3))
ser.chunks.put(b"\x00" + SAVED)
evs = events_until(link, is_saved)
check("ruis zonder framescheiding: buffer begrensd, daarna weer frames", any(is_saved(e) for e in evs)
      and len(link.parser.buf) < proto.FrameParser.MAX_FRAME)

# een fout in de verwerking buiten de parser (bijv. het doorgeven van een event): ook dan door
orig_dispatch = link._dispatch
link._dispatch = lambda cmd, payload: (_ for _ in ()).throw(ValueError("dispatch kapot"))
ser.chunks.put(SAVED)
evs = events_until(link, lambda e: e[0] == "fault")
link._dispatch = orig_dispatch
check("fout bij het doorgeven: gemeld", any(e[0] == "fault" and "dispatch kapot" in e[2] for e in evs), evs)
ser.chunks.put(SAVED)
check("... en daarna weer events", any(is_saved(e) for e in events_until(link, is_saved)) and link._thread.is_alive())

# de poort is weg: 'closed', en de thread stopt
ser.chunks.put(OSError("poort weg"))
evs = events_until(link, lambda e: e[0] == "closed")
check("leesfout (poort weg): 'closed' met de reden", any(e[0] == "closed" and "poort weg" in e[1] for e in evs), evs)
link._thread.join(timeout=1.0)
check("... en de leesthread stopt", not link._thread.is_alive())
link.close()

# close(): een leesfout tijdens het sluiten is geen 'closed'-melding
ser2 = FakeSerial()
link2 = SerialLink(ser=ser2)
link2._stop.set()
ser2.chunks.put(OSError("handle gesloten"))
link2._thread.join(timeout=1.0)
check("leesfout na close(): geen 'closed'", link2.events.empty() and not link2._thread.is_alive())
link2.close()
check("close() sluit de poort", ser2.closed)
check("geen threads blijven hangen", all(not t.name.startswith("Thread") or not t.is_alive() or t.daemon
                                         for t in threading.enumerate()))


# ---- hetzelfde apparaat terugvinden op een andere poort ----
import types  # noqa: E402
import link as link_mod  # noqa: E402
_real = link_mod.list_ports
def ports(*p):
    link_mod.list_ports = types.SimpleNamespace(comports=lambda: [types.SimpleNamespace(device=d, vid=v, pid=q, serial_number=s) for d, v, q, s in p])
ports(("COM1", None, None, None), ("COM3", 0x483, 0x5740, "ABCDEF123456"), ("COM4", 0x483, 0x5740, "ABCDEF999999D"))
me = link_mod.port_id("COM3")
check("poort: apparaat herkend, zonder serienummer niet", me == (0x483, 0x5740, "ABCDEF123456") and link_mod.port_id("COM1") is None and link_mod.port_id("COM8") is None)
ports(("COM4", 0x483, 0x5740, "ABCDEF999999D"), ("COM9", 0x483, 0x5740, "ABCDEF123456D44"))
check("poort: met USB-audio op een andere poort teruggevonden", link_mod.find_port(me) == "COM9")
ports(("COM4", 0x483, 0x5740, "ABCDEF999999D"))
check("poort: een andere Daisy telt niet", link_mod.find_port(me) is None and link_mod.find_port(None) is None)
link_mod.list_ports = _real


print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
