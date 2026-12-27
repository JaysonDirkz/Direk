"""Simulator van het Direk-touchscreen, in de browser. Alleen de standaardbibliotheek van Python (en g++ voor de nagebootste Daisy).

    python touch/sim.py                       wacht op een layout uit de editor (Device > Send to Touchscreen, socket://localhost:7433)
    python touch/sim.py patch.direk           idem, en draait deze patch op een nagebootste Daisy (de echte kern uit core/). De layout staat
                                              dan in die Daisy, en het scherm haalt hem er via MIDI uit

    python touch/sim.py patch.direk --midi "naam van de poort" --lan
                                              de patch draait op een echte Daisy aan die MIDI-poort van deze PC (Windows), en het scherm is
                                              ook op een telefoon of tablet in hetzelfde netwerk te openen

Open http://localhost:8733. Met een echte Daisy kun je ook in de pagina zijn MIDI-poorten kiezen (Chrome of Edge). Zonder --lan luistert alles
alleen op deze computer."""
import argparse
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import StreamRequestHandler, ThreadingTCPServer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "editor"), str(HERE)]
import patchfile  # noqa: E402
import touch  # noqa: E402
import winmidi  # noqa: E402
import protocol as proto  # noqa: E402
from compiler import Device, Graph, GraphError, pack_patch, patch_offset  # noqa: E402

NOTE_S = 0.04                 # een noot duurt minstens zo lang: de Daisy kijkt een keer per blok en mist een kortere (ook NOTE_MS in panel.js)
FILES = {"/": ("sim.html", "text/html"), "/panel.js": ("panel.js", "text/javascript")}


NO_COMPILER = ("geen C++-compiler voor deze computer gevonden (die van de DaisyToolchain bouwt alleen voor de Daisy zelf).\n"
               "Windows, in het UCRT64-venster van MSYS2:  pacman -S mingw-w64-ucrt-x86_64-gcc\n"
               "Of start zonder patch, en gebruik een echte Daisy via MIDI.")


def find_compiler():
    """De eerste g++ of clang++ in het pad (of op de gewone plek van MSYS2) die voor deze computer bouwt, of None. De DaisyToolchain heeft een
    g++ die voor de ARM van de Daisy bouwt: die slaan we over."""
    dirs = os.environ.get("PATH", "").split(os.pathsep)
    if sys.platform == "win32":
        dirs += [rf"C:\msys64\{d}\bin" for d in ("ucrt64", "mingw64", "clang64")]
    for d in filter(None, dirs):
        for name in ("g++", "clang++"):
            cxx = shutil.which(name, path=d)
            if cxx is None:
                continue
            try:
                target = subprocess.run([cxx, "-dumpmachine"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=20).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            if target.strip() and "-none" not in target:     # arm-none-eabi: zonder besturingssysteem
                return cxx
    return None


def build_engine():
    """Bouwt engine_sim.cpp in een tijdelijke map; geeft (programma, compiler), of None zonder C++-compiler."""
    cxx = find_compiler()
    if cxx is None:
        return None
    exe = Path(tempfile.mkdtemp(prefix="direk-sim-")) / "engine_sim"
    core = ROOT / "core"
    r = subprocess.run([cxx, "-std=c++14", "-O1", "-I", str(core), "-o", str(exe), str(HERE / "engine_sim.cpp"), str(core / "Engine.cpp")],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    if r.returncode:
        raise SystemExit(f"de nagebootste Daisy bouwen met {cxx} mislukt:\n{r.stdout}")
    return exe, cxx


def meta_frames(dev, c, root, name):
    """De meta-ruimte zoals de editor hem opslaat (Editor.meta_bytes, zonder de posities): de patch met de layout erachter."""
    meta, at = bytearray(dev.meta_bytes), patch_offset(dev.meta_bytes)
    pk = pack_patch(root, c, dev._s.bufs, {"file": name})
    if at + len(pk) <= len(meta):
        meta[at:at + len(pk)] = pk
    if not touch.add_to_meta(meta, touch.pack(touch.layout(root, name)[0])):
        raise touch.TouchError("de layout past niet bij de patch in de Daisy")
    C = proto.META_CHUNK
    return [proto.msg_meta_write(o, bytes(meta[o:o + C])) for o in range(0, len(meta), C) if any(meta[o:o + C])]


class Sim:
    def __init__(self):
        self.lock = threading.Lock()
        self.layout, self.rev, self.clients = None, 0, []
        self.engine, self.port, self.closing = None, None, False
        self.out_lock, self.on_at = threading.Lock(), {}     # een POST gaat heel naar de Daisy, ook met twee schermen

    # ---- naar de browser ----
    def tell(self, event, data):
        with self.lock:
            for q in list(self.clients):
                try:
                    q.put_nowait((event, data))
                except queue.Full:                          # een tabblad dat niet meer leest: het verbindt vanzelf opnieuw
                    self.clients.remove(q)

    def set_layout(self, lay):
        self.layout, self.rev = lay, self.rev + 1
        self.tell("layout", str(self.rev))
        print(f"layout ontvangen: {sum(len(p['items']) for p in lay['pages'])} onderdelen op {len(lay['pages'])} pagina('s)", flush=True)

    # ---- de nagebootste Daisy ----
    def start_engine(self, root, name=""):
        built = build_engine()
        if built is None:
            raise SystemExit(NO_COMPILER)
        exe, cxx = built
        dev = Device()
        c = dev.compile(root)
        frames = dev.frames(c) + meta_frames(dev, c, root, name)
        env = dict(os.environ, PATH=os.path.dirname(cxx) + os.pathsep + os.environ.get("PATH", ""))   # Windows: de DLL's van de compiler
        self.engine = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
        for f in frames:
            self.engine.stdin.write(f"F {f.hex()}\n")
        threading.Thread(target=self._run_engine, daemon=True).start()

    def _run_engine(self):
        """Laat de Daisy in echte tijd lopen: elke paar ms de blokken die sinds de vorige keer nodig waren."""
        last = time.monotonic()
        try:
            while True:
                time.sleep(0.004)
                n = int((time.monotonic() - last) * 1000)
                if n < 1:
                    continue
                last += n / 1000
                with self.lock:
                    self.engine.stdin.write(f"T {min(n, 200)}\n")   # stond de PC even stil: niet alles inhalen
                    self.engine.stdin.flush()
                for line in self.engine.stdout:
                    if line.startswith("."):
                        break
                    self.tell("midi", line[2:].strip())
                else:
                    raise OSError("programma gestopt")
        except (OSError, ValueError) as e:
            if not self.closing:
                print(f"de nagebootste Daisy is gestopt: {e}", flush=True)

    # ---- een echte Daisy, aan een MIDI-poort van deze computer ----
    def start_midi(self, name, out=None):
        self.port = winmidi.Port(name, out)
        threading.Thread(target=self._run_midi, daemon=True).start()

    def _run_midi(self):
        q = self.port.received
        while not self.closing:
            data = q.get()
            time.sleep(0.004)                               # wat vlak na elkaar komt in een keer naar de browser
            while not q.empty():
                data += q.get()
            self.tell("midi", data.hex())

    def daisy(self):
        """Hoe de Daisy achter deze simulator in de pagina heet, of None."""
        return "nagebootste Daisy" if self.engine else f"Daisy via {self.port.name}" if self.port else None

    def midi_in(self, text):
        """MIDI van een scherm. Via wifi kunnen noot aan en uit tegelijk aankomen: dan wacht de uit, anders mist de Daisy de tik."""
        data, now, out = bytes.fromhex(text), time.monotonic(), b""   # (fromhex gooit ValueError op onzin)
        with self.out_lock:
            for m in winmidi.split(data):
                kind, key = m[0] & 0xF0, (m[0] & 15, m[1])
                if kind == 0x90 and m[2]:
                    self.on_at[key] = now
                elif kind in (0x80, 0x90):
                    wait = self.on_at.get(key, 0) + NOTE_S - now
                    if wait > 0:
                        threading.Timer(wait, self._late, (m,)).start()
                        continue
                out += m
            if out:
                self._send(out)

    def _late(self, data):
        try:
            with self.out_lock:
                self._send(data)
        except (OSError, ValueError):
            pass                                            # intussen gestopt

    def _send(self, data):
        if self.port:
            self.port.send(data)
        if self.engine:
            with self.lock:
                self.engine.stdin.write(f"M {data.hex()}\n")
                self.engine.stdin.flush()

    def close(self):
        self.closing = True
        if self.port:
            self.port.close()
        if self.engine:
            with self.lock:
                self.engine.stdin.close()
            self.engine.wait(timeout=3)


def web_handler(sim):
    class Web(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json", code=200):
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in FILES:
                name, kind = FILES[self.path]
                return self.reply((HERE / name).read_bytes(), kind)
            if self.path == "/layout":
                return self.reply(json.dumps({"rev": sim.rev, "layout": sim.layout, "daisy": sim.daisy()}).encode())
            if self.path == "/events":
                return self.events()
            self.reply(b"{}", code=404)

        def events(self):
            q = queue.Queue(2000)
            with sim.lock:
                sim.clients.append(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(b": hallo\n\n")
                while True:
                    try:
                        ev, data = q.get(timeout=10)
                        self.wfile.write(f"event: {ev}\ndata: {data}\n\n".encode())
                    except queue.Empty:
                        self.wfile.write(b": nog hier\n\n")
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                self.close_connection = True
                with sim.lock:
                    if q in sim.clients:
                        sim.clients.remove(q)

        def do_POST(self):
            size = min(int(self.headers.get("Content-Length") or 0), 65536)
            body = self.rfile.read(size).decode("ascii", "replace")
            origin = self.headers.get("Origin")
            if self.path != "/midi" or origin and origin != f"http://{self.headers.get('Host')}":
                return self.reply(b"{}", code=404)
            try:
                sim.midi_in(body)
            except (ValueError, OSError):
                return self.reply(b"{}", code=400)
            self.reply(b"{}")
    return Web


def upload_handler(sim):
    class Upload(StreamRequestHandler):
        """De USB-poort van het scherm, als TCP."""
        def handle(self):
            rx = touch.Receiver(sim.set_layout)
            while True:
                data = self.request.recv(4096)
                if not data:
                    return
                back = rx.feed(data)
                if back:
                    self.request.sendall(back)
    return Upload


class Tcp(ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True


class Http(ThreadingHTTPServer):
    daemon_threads = True


def lan_address():
    """Het adres van deze computer in het lokale netwerk, of None. Er wordt niets verstuurd: connect() kiest bij UDP alleen de route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        except OSError:
            return None
    return None if ip.startswith(("127.", "0.")) else ip


def serve(patch=None, web=8733, port=7433, midi=None, lan=None, midi_out=None):
    """Start alles; geeft (sim, webserver, uploadserver). De servers draaien in eigen threads. midi: poort van een echte Daisy (dan geen
    nagebootste), midi_out: de poort naar de Daisy als dat een andere is; lan: ook op dit adres naar de webpagina luisteren (de upload blijft altijd op deze computer)."""
    sim = Sim()
    if patch:
        root = Graph.from_dict(patchfile.read(patch))
        touch.assign(root)
        if midi:                                            # (of er een layout in die Daisy staat weten we niet: dit is dan de eerste)
            sim.set_layout(touch.layout(root, Path(patch).stem)[0])
        else:
            sim.start_engine(root, Path(patch).stem)
    servers = Http(("127.0.0.1", web), web_handler(sim)), Tcp(("127.0.0.1", port), upload_handler(sim))
    extra = (Http((lan, servers[0].server_address[1]), web_handler(sim)),) if lan else ()
    if midi:
        sim.start_midi(midi, midi_out)
    for s in servers + extra:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return (sim,) + servers


def main():
    ap = argparse.ArgumentParser(description="Simulator van het Direk-touchscreen")
    ap.add_argument("patch", nargs="?", help="een .direk-bestand om op een nagebootste Daisy te draaien")
    ap.add_argument("--web", type=int, default=8733, help="poort van de webpagina")
    ap.add_argument("--port", type=int, default=7433, help="poort waar de editor de layout naartoe stuurt")
    ap.add_argument("--midi", metavar="POORT", help="een echte Daisy aan deze MIDI-poort van de PC (Windows), in plaats van de nagebootste")
    ap.add_argument("--midi-out", metavar="POORT", help="de poort naar de Daisy toe, als dat een andere is dan --midi")
    ap.add_argument("--lan", action="store_true", help="de webpagina ook in het lokale netwerk aanbieden, voor een telefoon of tablet")
    ap.add_argument("--no-browser", action="store_true", help="de browser niet openen")
    a = ap.parse_args()
    lan = lan_address() if a.lan else None
    if a.lan and lan is None:
        raise SystemExit("starten mislukt: deze computer heeft geen adres in een lokaal netwerk")
    try:
        sim, web, _ = serve(a.patch, a.web, a.port, a.midi, lan, a.midi_out)
    except (winmidi.MidiError, OSError, patchfile.PatchFileError, GraphError, touch.TouchError) as e:
        raise SystemExit(f"starten mislukt: {e}")
    url = f"http://localhost:{web.server_address[1]}"
    print(f"scherm:  {url}\nupload:  socket://localhost:{a.port}  (Ctrl+C stopt)", flush=True)
    if lan:
        print(f"telefoon: http://{lan}:{web.server_address[1]}  (iedereen in dit netwerk kan het scherm nu bedienen)", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        sim.close()


if __name__ == "__main__":
    main()
