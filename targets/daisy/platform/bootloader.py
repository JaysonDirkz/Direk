"""Zet een draaiende Direk-app op een Daisy in de Daisy-bootloader (zonder tijdslimiet), zodat `make flash` zonder RESET kan.

Stuurt 0x00 "DXC-BOOTLOADER" 0x00 naar de USB-poort van de Daisy (zie daisyUsbCommands in DaisyFirmware.h). Staat de app er nog niet op,
is de poort bezet (bijv. door de editor) of is er geen Daisy, dan meldt het script dat en moet je zelf op RESET drukken;
`make flash` wacht daar toch op. Los van Direk; nodig: pyserial.
"""
import sys
import time

MAGIC = b"\x00DXC-BOOTLOADER\x00"
TRIES = 6                                    # pogingen om de poort te openen, 0,5 s ertussen
DAISY = (0x0483, 0x5740)                     # VID/PID van de USB-CDC-poort van de Daisy (libDaisy)


def send(magic, what, name="bootloader.py"):
    """Stuur `magic` naar elke draaiende Daisy. True als het lukte. Ook gebruikt door boottest.py."""
    try:
        from serial import Serial
        from serial.tools import list_ports
    except ImportError:
        print(f"{name}: pyserial ontbreekt (pip install pyserial)")
        return False
    ports = [p.device for p in list_ports.comports() if (p.vid, p.pid) == DAISY]
    if not ports:
        print(f"{name}: geen draaiende Daisy gevonden")
        return False
    ok = False
    for dev in ports:
        # Kort na het opstarten weigert Windows de poort soms een keer ("apparaat werkt niet"): een paar keer opnieuw proberen.
        for attempt in range(TRIES):
            try:
                with Serial(dev, 115200, timeout=1, write_timeout=1) as s:
                    s.write(magic)
                    s.flush()
                print(f"{name}: {dev} {what}")
                ok = True
                break
            except Exception as e:            # noqa: BLE001  bezet (editor open?) of weg
                if attempt == TRIES - 1:
                    print(f"{name}: {dev} lukt niet ({e}); sluit de editor")
                else:
                    time.sleep(0.5)
    return ok


def main():
    if not send(MAGIC, "naar de bootloader gestuurd"):
        print("bootloader.py: druk zelf op RESET (of hij staat al in de bootloader)")
    time.sleep(0.5)


if __name__ == "__main__":
    main()
    sys.exit(0)
