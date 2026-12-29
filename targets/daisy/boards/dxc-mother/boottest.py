"""Herhaal het opstarten van de Daisy en tel hoe vaak COM6 daarna niet werkt.

    python boottest.py reset 20    20x DXC-RESET (zoals de RESET-knop: bootloader 2 s, dan de app)
    python boottest.py flash 5     5x make flash (bootloader.py + dfu-util, dan de app)

Per ronde: wachten tot de poort er is, openen, PING -> PONG. Mislukt dat 14 s lang, dan stopt het (dan is RESET nodig).
Nodig: de app met DXC-RESET (main.cpp), pyserial, en de editor dicht. Gemaakt om het opstartprobleem te vinden: met de audio
gestart voor USB, en USB pas daarna boven de audio, mislukte ~1 op 3 keer opstarten (Windows foutcode 10, vaak zonder serienummer).
"""
import subprocess, sys, time, queue
import os
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "..", "platform"), os.path.join(HERE, "..", "..", "..", "..", "editor")]
from serial.tools import list_ports
from link import SerialLink
from bootloader import send, DAISY

PROJ = HERE
PY = sys.executable                              # make flash roept bootloader.py aan met dezelfde Python


def present():
    return [p.device for p in list_ports.comports() if (p.vid, p.pid) == DAISY]


def wait_gone(t=5):
    end = time.time() + t
    while time.time() < end and present():
        time.sleep(0.05)


def ping_until(t0, limit=14):
    """-> (s tot COM6 er was, s tot PONG, laatste fout) of None-velden."""
    seen, err = None, None
    while time.time() - t0 < limit:
        if not present():
            time.sleep(0.1)
            continue
        if seen is None:
            seen = time.time() - t0
        try:
            link = SerialLink(present()[0])
        except Exception as e:                 # noqa: BLE001
            err = str(e)[:90]
            time.sleep(0.3)
            continue
        link.ping()
        end = time.time() + 1.5
        while time.time() < end:
            try:
                ev = link.events.get(timeout=0.05)
            except queue.Empty:
                continue
            if ev[0] == "pong":
                link.close()
                return seen, time.time() - t0, None
        link.close()
        err = "geen PONG"
    return seen, None, err


def main():
    how = sys.argv[1] if len(sys.argv) > 1 else "reset"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    ok = 0
    for i in range(1, n + 1):
        t0 = time.time()
        if how == "reset":
            if not send(b"\x00DXC-RESET\x00", "herstart", "boottest"):
                print(f"{i}: kon de herstart niet sturen"); break
            wait_gone()
        else:
            r = subprocess.run(["make", "flash", f"PYTHON={PY}"], cwd=PROJ, capture_output=True, text=True, timeout=150)
            if "File downloaded successfully" not in r.stdout + r.stderr:
                print(f"{i}: flash mislukt"); break
            t0 = time.time()
        seen, pong, err = ping_until(t0)
        if pong is not None:
            ok += 1
            print(f"{i}: OK  COM6 na {seen:.1f} s, PONG na {pong:.1f} s")
        else:
            print(f"{i}: MISLUKT  COM6 {'na %.1f s' % seen if seen is not None else 'niet gezien'}; {err}")
            break
    print(f"{ok} van {i} goed")


if __name__ == "__main__":
    main()
