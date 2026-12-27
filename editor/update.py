"""Nieuwe versies van de editor: kijken, downloaden, controleren en vervangen (zie version.py en README, "Nieuwe versies").

direk.json: {"version": "1.1", "url": "Direk.exe", "sha256": "...", "size": 6400000, "notes": "..."}; `url` mag relatief zijn.
Er gebeurt niets zonder klik van de gebruiker, behalve het ophalen van direk.json bij het starten. De som (sha256) vangt een kapotte download;
dat het bestand echt van jou komt, steunt op https van je website.
"""
import hashlib
import json
import os
import sys
from urllib.parse import urljoin, urlsplit

from version import UPDATE_URL, VERSION

INFO_MAX, APP_MAX = 64 * 1024, 200 * 1024 * 1024
OLD, NEW = ".oud", ".nieuw"                  # de vorige versie (weg bij de volgende start), en de download


class UpdateError(Exception):
    pass


def number(v):
    """"1.10" -> (1, 10), om versies te vergelijken."""
    try:
        parts = [int(x) for x in str(v).split(".")]
    except ValueError:
        raise UpdateError(f"onbekend versienummer {v!r}")
    while parts and not parts[-1]:
        parts.pop()
    return tuple(parts)


def _checked_url(url):
    u = urlsplit(url)
    if u.scheme != "https" and not (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")):   # localhost: de test
        raise UpdateError("alleen https")
    return u


def fetch(url, limit, sink, progress=None):
    """Haalt `url` op en geeft elk stuk aan sink(bytes). Geeft het aantal bytes."""
    _checked_url(url)
    return (_fetch_windows if sys.platform == "win32" else _fetch_urllib)(url, limit, sink, progress)


def _fetch_urllib(url, limit, sink, progress):
    import urllib.request
    got = 0
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Direk", "Cache-Control": "no-cache"}), timeout=15) as r:
        _checked_url(r.geturl())
        total = int(r.headers.get("Content-Length") or 0)
        while chunk := r.read(65536):
            got = _take(chunk, got, limit, total, sink, progress)
    return got


def _take(chunk, got, limit, total, sink, progress):
    got += len(chunk)
    if got > limit:
        raise UpdateError("het bestand is te groot")
    sink(chunk)
    if progress:
        progress(got, total)
    return got


def _fetch_windows(url, limit, sink, progress):
    """Via WinHTTP van Windows zelf: dan hoeven OpenSSL en de netwerkmodules van Python niet in de app."""
    import ctypes
    from ctypes import wintypes as w
    u = _checked_url(url)
    h = ctypes.WinDLL("winhttp", use_last_error=True)
    P = ctypes.c_void_p
    for name, args in (("WinHttpOpen", [w.LPCWSTR, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD]), ("WinHttpConnect", [P, w.LPCWSTR, w.WORD, w.DWORD]),
                       ("WinHttpOpenRequest", [P, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, P, w.DWORD])):
        getattr(h, name).argtypes, getattr(h, name).restype = args, P
    h.WinHttpSetTimeouts.argtypes = [P] + [ctypes.c_int] * 4
    h.WinHttpSendRequest.argtypes = [P, w.LPCWSTR, w.DWORD, P, w.DWORD, w.DWORD, P]
    h.WinHttpReceiveResponse.argtypes = [P, P]
    h.WinHttpQueryHeaders.argtypes = [P, w.DWORD, w.LPCWSTR, P, P, P]
    h.WinHttpReadData.argtypes = [P, P, w.DWORD, P]
    h.WinHttpCloseHandle.argtypes = [P]
    handles = []

    def need(v):
        if not v:
            raise UpdateError(f"geen verbinding (Windows-fout {ctypes.get_last_error()})")
        return v

    def opened(v):
        handles.append(need(v))
        return v
    try:
        s = opened(h.WinHttpOpen("Direk", 4, None, None, 0))                                    # 4: de proxy-instelling van Windows
        need(h.WinHttpSetTimeouts(s, 10000, 10000, 15000, 15000))
        c = opened(h.WinHttpConnect(s, u.hostname, u.port or (443 if u.scheme == "https" else 80), 0))
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        r = opened(h.WinHttpOpenRequest(c, "GET", path, None, None, None, (0x00800000 if u.scheme == "https" else 0) | 0x100))   # SECURE | REFRESH
        need(h.WinHttpSendRequest(r, None, 0, None, 0, 0, None))                                 # een omleiding van https naar http weigert WinHTTP
        need(h.WinHttpReceiveResponse(r, None))

        def header(which):
            v, n = w.DWORD(), w.DWORD(4)
            return v.value if h.WinHttpQueryHeaders(r, which | 0x20000000, None, ctypes.byref(v), ctypes.byref(n), None) else 0
        code, total, got = header(19), header(5), 0
        if code != 200:
            raise UpdateError(f"de website antwoordt {code}")
        buf, n = ctypes.create_string_buffer(65536), w.DWORD()
        while True:
            need(h.WinHttpReadData(r, buf, 65536, ctypes.byref(n)))
            if not n.value:
                break
            got = _take(buf.raw[:n.value], got, limit, total, sink, progress)
        if total and got != total:
            raise UpdateError("de download is afgebroken")
        return got
    finally:
        for x in reversed(handles):
            h.WinHttpCloseHandle(x)


def check(url=UPDATE_URL, current=VERSION):
    """Is er een nieuwere versie? Dan zijn gegevens, anders None."""
    if not url:
        return None
    parts = []
    fetch(url, INFO_MAX, parts.append)
    try:
        d = json.loads(b"".join(parts))
        info = {"version": str(d["version"]), "url": urljoin(url, d["url"]), "sha256": str(d["sha256"]).lower(), "size": int(d["size"]),
                "notes": str(d.get("notes", ""))[:2000]}
    except (ValueError, KeyError, TypeError) as e:
        raise UpdateError(f"direk.json klopt niet ({e})")
    _checked_url(info["url"])
    return info if number(info["version"]) > number(current) else None


def app_path():
    """De app die nu draait en zichzelf kan vervangen (alleen de Windows-app), of None."""
    return sys.executable if getattr(sys, "frozen", False) and sys.platform == "win32" else None


def _writable(folder):
    probe = os.path.join(folder, f".direk-{os.getpid()}")
    try:
        with open(probe, "x"):
            pass
        os.remove(probe)
        return True
    except OSError:
        return False


def target_for(app):
    """Waar de nieuwe versie komt: op de plaats van de oude, of in Documenten als daar niets te schrijven valt (het schijfje van de Daisy)."""
    if _writable(os.path.dirname(app)):
        return app
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else home, "Direk.exe")


def download(info, target, progress=None):
    """Haalt de nieuwe versie op naast `target` en controleert hem. Geeft het pad van de download."""
    path, digest = target + NEW, hashlib.sha256()
    try:
        with open(path, "wb") as f:
            def sink(chunk):
                f.write(chunk)
                digest.update(chunk)
            got = fetch(info["url"], min(APP_MAX, info["size"]), sink, progress)
        if got != info["size"] or digest.hexdigest() != info["sha256"]:
            raise UpdateError("de download is beschadigd (de som klopt niet)")
        return path
    except BaseException:
        _remove(path)
        raise


def install(path, target):
    """Zet de download op zijn plaats. Een draaiende exe laat zich in Windows niet wissen, wel hernoemen."""
    old = target + OLD
    _remove(old)
    moved = os.path.exists(target)
    if moved:
        os.replace(target, old)
    try:
        os.replace(path, target)
    except OSError:
        if moved:
            os.replace(old, target)
        raise


def start(target):
    for k in [k for k in os.environ if k.startswith(("_MEIPASS", "_PYI"))]:      # anders denkt de nieuwe app dat hij al uitgepakt is
        del os.environ[k]
    os.startfile(target, cwd=os.getcwd())


def clean_up(app):
    """Na het starten: de vorige versie en een afgebroken download weg."""
    for end in (OLD, NEW):
        _remove(app + end)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
