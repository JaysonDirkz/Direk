"""Seriele verbinding met de MCU: leest in een eigen thread, levert events via een queue."""
import queue
import threading
import traceback

import protocol as proto

try:
    import serial                       # pyserial
    from serial.tools import list_ports
except ImportError:                     # de rest van de code blijft importeerbaar (tests, headless)
    serial = None
    list_ports = None


def list_port_names():
    return [p.device for p in list_ports.comports()] if list_ports else []


def list_port_labels():
    """[(apparaatnaam, tekst voor de lijst)]; USB-poorten (zoals de Daisy) staan vooraan."""
    if not list_ports:
        return []
    out = []
    for p in list_ports.comports():
        desc = (p.description or "").strip()
        usb = p.vid is not None or "usb" in desc.lower()
        out.append((0 if usb else 1, p.device, f"{p.device} - {desc}" if desc and desc != "n/a" else p.device))
    out.sort(key=lambda t: (t[0], t[1]))
    return [(dev, label) for _, dev, label in out]


def port_ids():
    """{poort: (vid, pid, het deel van het serienummer dat van de chip is)}, van de poorten die dat hebben."""
    return {p.device: (p.vid, p.pid, p.serial_number[:12]) for p in (list_ports.comports() if list_ports else [])
            if p.vid is not None and p.serial_number}


def port_id(port):
    """Welk apparaat zit er op deze poort (zie port_ids), of None."""
    return port_ids().get(port)


def find_port(ident):
    """De poort van dat apparaat, of None. Met andere USB-audio meldt de Daisy zich met een ander serienummer, en krijgt hij een andere COM-poort."""
    return next((port for port, i in port_ids().items() if i == ident), None) if ident else None


class SerialLink:
    """`ser` is een pyserial-achtig object (read/write/close); standaard wordt serial.Serial geopend."""

    def __init__(self, port=None, baud=None, ser=None):
        if ser is None:
            if serial is None:
                raise RuntimeError("pyserial ontbreekt: pip install pyserial")
            try:
                ser = serial.Serial(port, baud or proto.SPEC["baud"], timeout=0.05)
            except FileNotFoundError as e:                  # poort bestaat (net) niet meer, of de naam klopt niet
                raise RuntimeError(f"poort '{port}' niet gevonden ({e}); steek de MCU opnieuw in en klik op Ververs") from e
            except PermissionError as e:
                raise RuntimeError(f"poort '{port}' is in gebruik door een ander programma (seriele monitor?) ({e})") from e
        self.ser = ser
        self.events = queue.Queue()
        self.parser = proto.FrameParser()
        self._faults = {}                   # foutregel -> hoe vaak: een fout die blijft terugkomen niet elke keer melden
        self._wlock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self):
        """De leesthread. Alleen een fout bij het lezen van de poort (poort weggehaald, enz.) stopt hem, met 'closed'. Elke
        andere fout (ontleden, ontcijferen) wordt gemeld met een 'fault'-event; daarna leest hij gewoon door."""
        while not self._stop.is_set():
            try:
                data = self.ser.read(max(1, self.ser.in_waiting))       # wat er al ligt meteen; anders wachten op de eerste byte
            except Exception as e:
                if not self._stop.is_set():                 # bij close() is een leesfout geen nieuws
                    self.events.put(("closed", str(e)))
                return
            try:
                if data:
                    self._handle(data)
            except Exception:                               # een fout in de verwerking: de verbinding blijft
                self._fault("verwerken van ontvangen bytes", reset=True)

    def _handle(self, data):
        try:
            frames = self.parser.feed(data)
        except Exception:                                   # de parser zit in een onbekende toestand: schoon beginnen
            self._fault("ontleden van ontvangen bytes", reset=True)
            return
        for cmd, payload in frames:
            self._dispatch(cmd, payload)

    def _fault(self, where, reset=False):
        """Meldt een fout in de leesthread (de eerste keer met traceback; daarna alleen af en toe met het aantal)."""
        try:
            tb = traceback.format_exc()
            first = tb.strip().splitlines()[-1]
            n = self._faults.get((where, first), 0) + 1
            self._faults[(where, first)] = n
            if reset:
                bad, self.parser = self.parser.bad_frames + 1, proto.FrameParser()
                self.parser.bad_frames = bad
            if n == 1 or n in (10, 100, 1000) or n % 10000 == 0:
                self.events.put(("fault", where, first, n, tb if n == 1 else None))
        except Exception:                                   # melden mag de leesthread nooit laten stoppen
            pass

    def _dispatch(self, cmd, payload):
        ev = proto.EVT
        try:
            if cmd == ev["CELLS"]:
                self.events.put(("cells",) + proto.decode_cells(payload))
            elif cmd == ev["ERROR"]:
                self.events.put(("error",) + proto.decode_error(payload))
            elif cmd == ev["STATS"]:
                self.events.put(("stats", proto.decode_stats(payload)))
            elif cmd == ev["ACTIVITY"]:
                self.events.put(("activity", proto.decode_activity(payload)))
            elif cmd == ev["PONG"]:
                self.events.put(("pong", proto.decode_pong(payload)))
            elif cmd == ev["LEARNED"]:
                self.events.put(("learned",) + proto.decode_learned(payload))
            elif cmd == ev["SAVED"]:
                self.events.put(("saved",))
            elif cmd == ev["DUMP"]:
                self.events.put(("dump",) + proto.decode_dump(payload))
            elif cmd == ev["PROFILE"]:
                self.events.put(("profile", proto.decode_profile(payload)))
            elif cmd == ev["COMMITTED"]:
                self.events.put(("committed", proto.decode_committed(payload)))
        except Exception:                   # een bericht dat niet te ontcijferen is: tellen en (af en toe) melden
            self.parser.bad_frames += 1
            self._fault(f"ontcijferen van bericht {cmd}")

    def _send(self, frame: bytes):
        with self._wlock:
            self.ser.write(frame)

    def send_frames(self, frames):
        for f in frames:
            self._send(f)

    def reset(self):
        self._send(proto.msg_reset())

    def ping(self):
        self._send(proto.msg_ping())

    def profile(self, on=True):
        self._send(proto.msg_profile(on))

    def audio(self, rate, block):
        self._send(proto.msg_audio(rate, block))

    def usb_audio(self, n_in, n_out):
        self._send(proto.msg_usb_audio(n_in, n_out))

    def overload(self, mode):
        self._send(proto.msg_overload(mode))

    def learn(self, on=True, nrpn=False, any_msg=False):
        self._send(proto.msg_learn(on, nrpn, any_msg))

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1.0)
        try:
            self.ser.close()
        except Exception:
            pass
