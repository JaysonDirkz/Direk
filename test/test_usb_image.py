"""Test tools/usb_image.py: het schijfje DIREK. Leest het beeld terug zoals een pc het doet (FAT12, lange namen)."""
import os
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import usb_image

FAILS = 0


def ok(name, cond, info=""):
    global FAILS
    FAILS += not cond
    print(("PASS " if cond else "FAIL ") + name, "" if cond else info)


def read(img):
    """{naam: (bytes, korte naam, alleen-lezen)} en het volumelabel."""
    size, cl, res, nfat, nroot, total, _, flen = struct.unpack_from("<HBHBHHBH", img, 11)
    fat, rootat = img[res * size:], (res + nfat * flen) * size
    data = rootat + nroot * 32
    nxt = lambda c: (struct.unpack_from("<H", fat, c * 3 // 2)[0] >> (4 if c & 1 else 0)) & 0xFFF
    files, label, long = {}, None, ""
    for k in range(nroot):
        e = img[rootat + 32 * k:rootat + 32 * k + 32]
        if not e[0]:
            break
        if e[11] == 0x0F:
            part = (e[1:11] + e[14:26] + e[28:32]).decode("utf-16-le").split("\0")[0]
            check = 0
            long, want = part + long, e[13]
        elif e[11] & 8:
            label = e[:11].decode().strip()
        else:
            for ch in e[:11]:
                check = (((check & 1) << 7) + (check >> 1) + ch) & 0xFF
            assert check == want, "controlegetal van de lange naam"
            c, n = struct.unpack_from("<HI", e, 26)
            body = b""
            while c and c < 0xFF8:
                body += img[data + (c - 2) * cl * size:data + (c - 1) * cl * size]
                c = nxt(c)
            files[long] = (body[:n], e[:11], bool(e[11] & 1))
            long = ""
    return files, label, total * size


def main():
    big = os.urandom(6_500_123)
    now = time.time()
    img = usb_image.build([("Direk.exe", big, now), ("Lees mij over de editor.txt", b"hallo", now), ("Lees mij ook.txt", b"", now), ("exact.bin", b"x" * 8192, now)])
    files, label, total = read(img)
    ok("kop: zoals DaisyUsbDrive.h hem zoekt", img[3:11] == b"DIREK   " and img[510:512] == b"\x55\xaa" and struct.unpack_from("<H", img, 19)[0] * 512 == total)
    ok("de laatste 4 kB van de 8 MB flash blijft vrij (lezen zet de chip vast)", 0xC0000 + usb_image.ROOM <= 0x7FF000)
    ok("label en grootte", label == "DIREK" and total == usb_image.ROOM, str((label, total)))
    ok("alle bestanden, met lange naam", list(files) == ["Direk.exe", "Lees mij over de editor.txt", "Lees mij ook.txt", "exact.bin"], str(list(files)))
    ok("inhoud gelijk", files["Direk.exe"][0] == big and files["Lees mij over de editor.txt"][0] == b"hallo" and files["Lees mij ook.txt"][0] == b"" and files["exact.bin"][0] == b"x" * 8192)
    ok("korte namen verschillen, alles alleen-lezen", len({f[1] for f in files.values()}) == 4 and all(f[2] for f in files.values()), str([f[1] for f in files.values()]))
    ok("het beeld is alleen het gebruikte deel", len(img) < 6_500_123 + 40_000, str(len(img)))
    try:
        usb_image.build([("groot.bin", b"x" * usb_image.ROOM, now)])
        ok("te groot: een fout", False)
    except ValueError as e:
        ok("te groot: een fout", "past niet" in str(e))
    print("ALLES OK" if not FAILS else f"{FAILS} FOUT")
    return FAILS


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
