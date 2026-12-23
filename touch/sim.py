"""Simulator van het Direk-touchscreen, in de browser. Alleen de standaardbibliotheek van Python (en g++ voor de nagebootste Daisy).

    python touch/sim.py                       wacht op een layout uit de editor (Device > Send to Touchscreen, socket://localhost:7433)
    python touch/sim.py patch.direk           idem, en draait deze patch op een nagebootste Daisy (de echte kern uit core/)

Open http://localhost:8733. Met een echte Daisy: kies in de pagina zijn MIDI-poorten (Chrome of Edge). Alles luistert alleen op deze computer."""
import argparse
import json
import os
import queue
import shutil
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
sys.path.insert(0, str(ROOT / "editor"))
import patchfile  # noqa: E402
import touch  # noqa: E402
from compiler import Device, Graph, GraphError  # noqa: E402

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


class Sim:
    def __init__(self):
        self.lock = threading.Lock()
        self.layout, self.rev, self.clients = None, 0, []
        self.engine, self.closing = None, False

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
        built = build_engine()
        if built is None:
            raise SystemExit(NO_COMPILER)
        exe, cxx = built
        dev = Device()
        frames = dev.frames(dev.compile(root))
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

    def midi_in(self, text):
        bytes.fromhex(text)                                 # (gooit ValueError op onzin)
        if self.engine:
            with self.lock:
                self.engine.stdin.write(f"M {text}\n")
                self.engine.stdin.flush()

    def close(self):
        self.closing = True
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
