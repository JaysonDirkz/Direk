"""Voor test_web.py: laat de C++-kern een patch met subpatch bewaren in zijn nepflash, en schrijft die flash weg.  py -3 test/stored_case.py uit.json"""
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "editor"), str(ROOT / "test")]

import protocol as proto  # noqa: E402
from compiler import Graph, pack_patch, PATCH_OFF  # noqa: E402
from sim7 import Harness7  # noqa: E402
from test_daisy import connect  # noqa: E402

h = Harness7()
h.cmd("AUDDECL 1")
h.cmd("FSBEGIN 0")
dev, _ = connect(h)
g = Graph()
k = g.add_node("knob", [], (40, 40)); g.nodes[k]["val"] = 0.25
s = g.add_node("patcher", ["mix"], (40, 200)); g.nodes[s]["sub"].add_node("slider", [], (20, 20))
d = g.add_node("dac", [0], (40, 300)); g.connect(k, d, 0)
c = dev.compile(g)
h.send_all(dev.frames(c))
h.run(48)
pk = pack_patch(g, c, dev._s.bufs, {"file": "kern.direk"})
for o in range(0, len(pk), proto.META_CHUNK):
    h.send(proto.msg_meta_write(PATCH_OFF + o, pk[o:o + proto.META_CHUNK]))
h.send(proto.msg_audio(32000, 16))
for k in range(2):                                     # twee keer, dus in beide vakken; het tweede is het nieuwste
    h.send(proto.msg_overload(k))
    h.events.clear()
    h.send(proto.msg_save())
    for t in range(1, 2000):
        h.poll(t)
        if h.of("SAVED"):
            break
    else:
        sys.exit(f"niet bewaard {k} {h.errors()}")
h.cmd("UPBEGIN")
flash = b""
for at in range(0, 131072, 128):
    h.events.clear()
    h.send(proto.encode_frame(proto.CMD["UPDATE"], b"\4" + struct.pack("<IB", at, 128)))
    h.cmd("UPLOOP 0")
    flash += h.of("UPDATE")[-1][5:]
h.close()
Path(sys.argv[1]).write_text(json.dumps({"flash": flash.hex(), "patch": g.to_dict()}))
