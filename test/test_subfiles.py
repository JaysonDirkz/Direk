"""Subpatches als bestanden in een projectmap (editor/subfiles.py): opslaan, laden met [naam], synchroon of niet.
Zonder GUI: python3 test/test_subfiles.py"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "editor"))
import subfiles  # noqa: E402
from canvas import Canvas, suggestions  # noqa: E402
from compiler import TYPES, Graph, flatten  # noqa: E402
import textmode  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        failed += 1


def make(cv, text, x, y):
    cv.new_box(x, y)
    ok = cv.commit_edit(text)
    if not ok:
        cv.cancel_edit()
        return None
    return max(cv.graph.nodes)


def add_to_sub(cv, uid, text):
    """Iets in de subpatch veranderen: een box erbij (in de subpatch, via openen en sluiten)."""
    cv.enter(uid)
    make(cv, text, 300, 300)
    cv.leave() if hasattr(cv, "leave") else cv.exit_sub()


proj = tempfile.mkdtemp()
folder = os.path.join(proj, "subpatchers")
os.makedirs(folder)
check("is_project: een map met subpatchers/", subfiles.is_project(os.path.join(proj, "a.pd"))
      and not subfiles.is_project(os.path.join(tempfile.mkdtemp(), "los.pd")))
check("project_path: een nieuwe projectmap", subfiles.project_path(os.path.join(tempfile.gettempdir(), "delay"))
      == os.path.join(tempfile.gettempdir(), "delay", "delay.pd"))
check("project_path: in een bestaand project", subfiles.project_path(os.path.join(proj, "b.json")) == os.path.join(proj, "b.pd"))

# patch A maakt echo en slaat op
A = Canvas(); A.sub_folder = folder
ea = make(A, "echo wrap(in(0), , 100) * 0.5", 0, 0)
check("nieuwe subpatch: status nieuw", A.sub_status(ea) == "nieuw", A.sub_status(ea))
left = subfiles.save_all(A.root, folder)
check("opslaan: bestand geschreven, synchroon", left == {} and os.path.exists(os.path.join(folder, "echo.pd"))
      and A.sub_status(ea) == "ok", (left, os.listdir(folder)))
check("het bestand heeft geen standen of synced", 'synced' not in open(os.path.join(folder, "echo.pd")).read())

# patch B gebruikt echo uit het bestand
B = Canvas(); B.sub_folder = folder
check("suggesties: namen uit subpatchers", any(s[0] == "echo" for s in suggestions("ec", subs=subfiles.names_in(folder))))
eb = make(B, "echo", 0, 0)
check("[echo] in een andere patch: uit het bestand", eb is not None and TYPES[B.graph.nodes[eb]["type"]]["kind"] == "sub"
      and len(B.graph.nodes[eb]["sub"].nodes) == len(A.graph.nodes[ea]["sub"].nodes) and B.sub_status(eb) == "ok", B.msg)
C = Canvas(); C.sub_folder = folder
C.new_box(0, 100)
check("[echo code] terwijl echo als bestand bestaat: melding", not C.commit_edit("echo wrap(in(0), , 5)") and "bestand" in C.msg, C.msg)
C.cancel_edit(); C.new_box(0, 100)
check("[echo 1 + 2] (een parameter) terwijl echo als bestand bestaat: melding", not C.commit_edit("echo 1 + 2") and "subpatch" in C.msg, C.msg)
C.cancel_edit()
eb2 = make(B, "echo", 100, 0)
check("tweede box: ook synchroon", B.sub_status(eb2) == "ok")

# B verandert echo en slaat op: het bestand wordt nieuwer dan A
B.enter(eb); make(B, "+ 1", 300, 300); B.leave()
check("B veranderd: status lokaal", B.sub_status(eb) == "lokaal", B.sub_status(eb))
check("B opslaan: geschreven", subfiles.save_all(B.root, folder) == {} and B.sub_status(eb) == "ok")
check("A (niet veranderd): het bestand is nieuwer", A.sub_status(ea) == "nieuwer", A.sub_status(ea))
before = open(os.path.join(folder, "echo.pd")).read()
check("A opslaan overschrijft het nieuwere bestand niet", subfiles.save_all(A.root, folder) == {"echo": "nieuwer"}
      and open(os.path.join(folder, "echo.pd")).read() == before)
check("rechtsklik op A's echo: opnieuw laden en opslaan naar bestand", ("sub_reload", "Reload from File") in A.menu_items(*A.rect(ea)[:2]))

# A verandert ook: allebei veranderd
A.enter(ea); make(A, "* 3", 300, 300); A.leave()
check("A ook veranderd: beide", A.sub_status(ea) == "beide", A.sub_status(ea))
check("opslaan bij beide: niets overschreven", subfiles.save_all(A.root, folder) == {"echo": "beide"}
      and open(os.path.join(folder, "echo.pd")).read() == before)
A.sel = {ea}
check("opnieuw laden uit bestand", A.reload_sub(ea) and A.sub_status(ea) == "ok"
      and len(A.graph.nodes[ea]["sub"].nodes) == len(B.graph.nodes[eb]["sub"].nodes), A.msg)
A.undo()
check("Ctrl+Z na opnieuw laden: weer de eigen versie", A.sub_status(ea) == "beide", A.sub_status(ea))
check("opslaan naar bestand (overschrijven)", A.sub_to_file(ea) and A.sub_status(ea) == "ok" and B.sub_status(eb) == "nieuwer")

# een subpatch met een oude nodenaam (metro was dsy.metro): de subpatch wint
subfiles.write(folder, "metro", A.graph.nodes[ea]["sub"])
M = Canvas(); M.sub_folder = folder
check("suggesties bij 'met': de subpatch metro staat erbij", any(s[0] == "metro" for s in suggestions("met", subs=["metro"])),
      suggestions("met", subs=["metro"]))
mm = make(M, "metro", 0, 0)
check("[metro] met een subpatch-bestand metro: de subpatch, niet dsy.metro", mm is not None
      and TYPES[M.graph.nodes[mm]["type"]]["kind"] == "sub", M.msg)
mm2 = make(M, "metro", 100, 0)
check("nog een [metro]: nog een box van die subpatch", TYPES[M.graph.nodes[mm2]["type"]]["kind"] == "sub")
N = Canvas()
nm = make(N, "metro", 0, 0)
check("zonder subpatch metro: [metro] is nog steeds dsy.metro", TYPES[N.graph.nodes[nm]["type"]]["name"] == "dsy.metro")
cl = make(M, "clip 0 1", 0, 100)
check("een echte nodenaam blijft de node", TYPES[M.graph.nodes[cl]["type"]]["name"] == "clip")

# standen van bedieningsboxen erin zijn per box: geen verschil
B2 = Canvas(); B2.sub_folder = folder
k = make(B2, "knob", 0, 0); s_ = B2.graph.nodes  # noqa
B2.sel = {k}; B2.encapsulate(); kb = next(u for u, n in B2.graph.nodes.items() if TYPES[n["type"]]["kind"] == "sub")
subfiles.save_all(B2.root, folder)
inner = next(iter(B2.graph.nodes[kb]["sub"].nodes.values()))
inner["val"] = 0.7
check("stand van een knob in de subpatch telt niet als verandering", B2.sub_status(kb) == "ok", B2.sub_status(kb))

# synced blijft over opslaan/laden en code editor
d = Graph.from_dict(json.loads(json.dumps(A.root.to_dict())))
check("synced blijft in het patchbestand", next(n for n in d.nodes.values() if n.get("sub") is not None).get("synced"))
txt, keys = textmode.graph_to_text(A.root)
g2 = textmode.text_to_graph(txt, A.root, keys).graph
check("synced blijft na de code editor", g2.nodes[ea].get("synced") == A.graph.nodes[ea].get("synced"))
flatten(Graph.from_dict(A.root.to_dict()))
check("de patch compileert nog", True)

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
