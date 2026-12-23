"""Simulator van het Direk-touchscreen, in de browser. Alleen de standaardbibliotheek van Python (en g++ voor de nagebootste Daisy).

    python touch/sim.py                       wacht op een layout uit de editor (Device > Send to Touchscreen, socket://localhost:7433)
    python touch/sim.py patch.direk           idem, en draait deze patch op een nagebootste Daisy (de echte kern uit core/)

Open http://localhost:8733. Met een echte Daisy: kies in de pagina zijn MIDI-poorten (Chrome of Edge). Alles luistert alleen op deze computer."""
import argparse
import json
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import StreamRequestHandler, ThreadingTCPServer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "editor"))
import patchfile  # noqa: E402
import touch  # noqa: E402
from compiler import Device, Graph, GraphError  # noqa: E402

FILES = {"/": ("sim.html", "text/html"), "/panel.js": ("panel.js", "text/javascript")}


def build_engine():
    """Bouwt engine_sim.cpp in een tijdelijke map; geeft het programma, of None zonder C++-compiler."""
    cxx = shutil.which("g++") or shutil.which("clang++")
    if cxx is None:
        return None
    exe = Path(tempfile.mkdtemp(prefix="direk-sim-")) / "engine_sim"
    core = ROOT / "core"
    subprocess.run([cxx, "-std=c++14", "-O1", "-pthread", "-I", str(core), "-o", str(exe), str(HERE / "engine_sim.cpp"), str(core / "Engine.cpp")],
                   check=True)
    return exe


class Sim:
    def __init__(self):
        self.lock = threading.Lock()
        self.layout, self.rev, self.clients = None, 0, []
        self.engine = None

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
    def start_engine(self, root):
        exe = build_engine()
        if exe is None:
            raise SystemExit("geen g++ of clang++ gevonden: start zonder patch en gebruik een echte Daisy via MIDI")
        dev = Device()
        frames = dev.frames(dev.compile(root))
        self.engine = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.engine.stdout.readline()
        for f in frames:
            self.engine.stdin.write(f"F {f.hex()}\n")
        self.engine.stdin.flush()
        threading.Thread(target=self._from_engine, daemon=True).start()

    def _from_engine(self):
        for line in self.engine.stdout:
            if line.startswith("M "):
                self.tell("midi", line[2:].strip())

    def midi_in(self, text):
        bytes.fromhex(text)                                 # (gooit ValueError op onzin)
        if self.engine:
            with self.lock:
                self.engine.stdin.write(f"M {text}\n")
                self.engine.stdin.flush()

    def close(self):
        if self.engine:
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
                return self.reply(json.dumps({"rev": sim.rev, "layout": sim.layout, "daisy": sim.engine is not None}).encode())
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


def serve(patch=None, web=8733, port=7433):
    """Start alles; geeft (sim, webserver, uploadserver). De servers draaien in eigen threads."""
    sim = Sim()
    if patch:
        root = Graph.from_dict(patchfile.read(patch))
        touch.assign(root)
        sim.set_layout(touch.layout(root, Path(patch).stem)[0])
        sim.start_engine(root)
    servers = Http(("127.0.0.1", web), web_handler(sim)), Tcp(("127.0.0.1", port), upload_handler(sim))
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    return (sim,) + servers


def main():
    ap = argparse.ArgumentParser(description="Simulator van het Direk-touchscreen")
    ap.add_argument("patch", nargs="?", help="een .direk-bestand om op een nagebootste Daisy te draaien")
    ap.add_argument("--web", type=int, default=8733, help="poort van de webpagina")
    ap.add_argument("--port", type=int, default=7433, help="poort waar de editor de layout naartoe stuurt")
    ap.add_argument("--no-browser", action="store_true", help="de browser niet openen")
    a = ap.parse_args()
    try:
        sim, web, _ = serve(a.patch, a.web, a.port)
    except (OSError, patchfile.PatchFileError, GraphError, touch.TouchError) as e:
        raise SystemExit(f"starten mislukt: {e}")
    url = f"http://localhost:{web.server_address[1]}"
    print(f"scherm:  {url}\nupload:  socket://localhost:{a.port}  (Ctrl+C stopt)", flush=True)
    if not a.no_browser:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        sim.close()


if __name__ == "__main__":
    main()
