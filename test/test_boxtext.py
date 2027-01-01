"""De tekst van een box met haakjes of meerdere regels (editor/boxtext.py): lezen, schrijven, de inhoud van een expressiebox
en van [naam code]. Zonder GUI: python3 test/test_boxtext.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "editor"))
from boxtext import Parser, TextError, box_from_text, box_to_text, code_subpatch, expr_graph, print_expr  # noqa: E402
from compiler import Device, Graph, GraphError, TYPES, port_nr, ports_of  # noqa: E402

failed = 0


def check(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {extra}"))
    if not cond:
        failed += 1


def names(g):
    return sorted(TYPES[n["type"]]["name"] for n in g.nodes.values() if TYPES[n["type"]]["kind"] != "port")


def box(text, *loopvars):
    spec, args = box_from_text(text, loopvars)
    return spec["name"], args


def err(text, *loopvars):
    try:
        spec, args = box_from_text(text, loopvars)
        if spec["kind"] == "expr":
            expr_graph(args[0], loopvars)
        return None
    except TextError as e:
        return str(e)


# ---- een node: een gewone box ------------------------------------------------------------------------------------------
check("een node met getallen: een gewone box", box("clip(, 0, 1)") == ("clip", [0.0, 1.0]), box("clip(, 0, 1)"))
check("lege plek op een ingang met argument: blijft open", box("if(, , 5)")[1] == [None, 5.0], box("if(, , 5)"))
check("oude naam svf: dsy.svf", box("svf(, 440)")[0] == "dsy.svf", box("svf(, 440)"))
check("getallen worden vooraf uitgerekend", box("wrap(, 0, 2 * 50)") == box("wrap(, 0, 100)"), box("wrap(, 0, 2 * 50)"))
check("midi.sysexout: tekst, bytes en lege plekken blijven op hun plek", box('midi.sysexout("ab", , 65, )') == ("midi.sysexout", ["ab", None, 65.0, None]),
      box('midi.sysexout("ab", , 65, )'))
check("een loopvariabele als argument: een uitdrukking", box("adc(i + 2)", "i") == ("audio.in", [{"expr": "i+2"}]), box("adc(i + 2)", "i"))
for t in ("clip(, 0, 1)", "if(, , 5)", "dsy.svf(, 440, 0.5)", 'midi.sysexout("ab", , 65, )', "wrap(adc(0) + 5, change(), 1)",
          "wrap(, , 100)\nchange()", "out(1) = change(out(0))\nout(0) = wrap(, , 3)", "v = wrap(, , 100)\nout(0) = v\nchange(v)"):
    spec, args = box_from_text(t)
    text = args[0] if spec["kind"] == "expr" else box_to_text(spec, args)
    again = box_from_text(text) if "(" in text else None
    check(f"schrijven en weer lezen: {t!r}", again is None or (again[0] is spec and again[1] == args), (text, again))

check("if(c, a, b) in een expressie kiest (de if-box is iets anders)", box("if(, 1, 5)")[0] == "?"
      and names(expr_graph("wrap(if(adc(0), 1, 2) + 1)")) == ["+", "?", "audio.in", "wrap"], box("if(, 1, 5)"))

# ---- vaste schrijfwijze ------------------------------------------------------------------------------------------------
for a, b in (("1+2*3", "1 + 2 * 3"), ("(1+2)*3", "(1 + 2) * 3"), ("a-(b-c)", "a - (b - c)"), ("a?b:c", "a ? b : c"), ("-a*b", "-a * b"),
             ("a<b&&c", "a < b && c"), ("f(,1)", "f(, 1)"), ("x.band", "x.band")):
    e = print_expr(Parser(a).expr())
    check(f"schrijfwijze: {a} -> {b}", e == b and print_expr(Parser(e).expr()) == e, e)

# ---- expressieboxen --------------------------------------------------------------------------------------------------------
g = expr_graph("wrap(adc(0) + 5, change(), 1)")
check("expressie: elke aanroep en operator een node", names(g) == ["+", "audio.in", "change", "wrap"], names(g))
check("... een pin per lege plek, een uitgang", len(ports_of(g, "inlet")) == 1 and len(ports_of(g, "outlet")) == 1)
check("zelfde tekst, zelfde nummers (de MCU houdt zijn toestand)", expr_graph("wrap(adc(0) + 5, change(), 1)").to_dict() == g.to_dict())
g = expr_graph("wrap(, , 100)\nchange(out(0))")
check("twee regels: twee uitgangen; out(0) leest de eerste", len(ports_of(g, "outlet")) == 2 and any(
    TYPES[g.nodes[a]["type"]]["name"] == "wrap" and TYPES[g.nodes[b]["type"]]["name"] == "change" for a, b, _ in g.links))
g = expr_graph("change(out(1))\nwrap(out(0), 0, 9)")
check("out(1) lezen voor hij er is: een sample later", len(g.fixed_delays | g.analyze().broken) >= 1)
g = expr_graph("wrap(in(1), in(0), 100)")
pins = {port_nr(g.nodes[a]): i for a, _b, i in g.links if TYPES[g.nodes[a]["type"]]["name"] == "inlet"}
check("in(n) kiest de pin", pins == {1: 0, 0: 1}, pins)
g = expr_graph("svf(, 440).band")
check(".band: een andere uitgang dan de eerste", [g.outlet_of(l) for l in g.links if TYPES[g.nodes[l[0]]["type"]]["name"] == "dsy.svf"] == [2],
      g.to_dict()["outlets"])
g = Graph()
e = g.add_node("expr", ["adc(0) * 0.5 + adc(1)"], (0, 0)); g.nodes[e]["sub"] = expr_graph("adc(0) * 0.5 + adc(1)")
g.connect(e, g.add_node("dac", [0], (0, 60)), 0)
try:
    check("compileert", len(Device().compile(g).program) > 0)
except GraphError as ex:
    check("compileert", False, ex)

# ---- [naam code] ----------------------------------------------------------------------------------------------------------
g = code_subpatch("x = wrap(in(0), , 100)\nx * 0.5\nchange(x)")
check("[naam code]: losse boxes, de naam blijft binnen", names(g) == ["*", "change", "wrap"], names(g))
check("... [in n] en [out n] met hun nummer", [port_nr(g.nodes[u]) for u in ports_of(g, "inlet")] == [0, 1]
      and [port_nr(g.nodes[u]) for u in ports_of(g, "outlet")] == [0, 1])
check("... netjes neergezet: geen twee op dezelfde plek", len({tuple(n["pos"]) for n in g.nodes.values()}) == len(g.nodes))

# ---- fouten ----------------------------------------------------------------------------------------------------------------
for text, want in (("wrap(x + 1)", "no outside names"), ("dac(adc(0))", "cannot be used"), ("wrap(slider(0, 1))", "cannot be used"), ("foo(2)", "foo"),
                   ("wrap(1", ""), ("adc(0) +", ""), ("adc(0) x", ""), ("svf(adc(0)).bnd", "bnd"), ("out(2) = adc(0)", "output 0"),
                   ("out(0) = adc(0)\nout(0) = adc(1)", "twice"), ("x = y\ny", "no outside names"), ("wrap(i * 2)", "no outside names"),
                   ("wrap(adc(0), 1, 2, 3, 4)", ""), ("mul(adc(99), adc(0))", "")):
    e = err(text)
    check(f"fout: {text!r}", e is not None and want in e, e)
check("met i als loopvariabele mag het wel", err("wrap(adc(0) * i)", "i") is None, err("wrap(adc(0) * i)", "i"))
try:
    expr_graph("adc(0) * gain")
    check("een onbekende naam staat bij de fout (patchfile gebruikt dat)", False)
except TextError as ex:
    check("een onbekende naam staat bij de fout (patchfile gebruikt dat)", ex.unknown == "gain", ex.unknown)

print("\n" + ("ALLES OK" if failed == 0 else f"{failed} TEST(S) GEFAALD"))
sys.exit(1 if failed else 0)
