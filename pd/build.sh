#!/bin/sh
# Bouwt de proef-external direk/daisy.dll (Windows, 64 bit) met MinGW-w64 tegen de Pd-headers en pd.dll van Pd vanilla.
# Werkt ook in plugdata (standalone): die laadt zijn eigen Pd.dll, met dezelfde functies. Typ in een patch [direk/daisy];
# Pd vindt hem als de map direk/ naast de patch of in het zoekpad staat.
set -e
PD="${PD:-/c/Program Files/Pd}"
cd "$(dirname "$0")"
gcc -O2 -Wall -shared -o direk/daisy.dll direk/daisy.c -I"$PD/src" "$PD/bin/pd.dll"
echo "klaar: $(pwd)/direk/daisy.dll"
