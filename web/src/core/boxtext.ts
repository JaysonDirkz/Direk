/** De tekst in een box als hij meer dan een node of haakjes heeft (editor/boxtext.py): [wrap(adc(0) + 5, change(), )], [clip(, 0, 1)], en de
 *  code achter de naam van een nieuwe module: [echo wrap(in(0), , 100) * 0.5].
 *
 *      clip(, 0, 1)                een lege plek is een open ingang (pin), net als alles wat aan het einde ontbreekt
 *      change                      een naam zonder haakjes is de node met al zijn ingangen open
 *      wrap(, , 100)               een regel zonder = gaat naar de volgende vrije uitgang van de box
 *      out(1) = change(out(0))     kiest de uitgang; out(n) rechts van = leest wat er naar uitgang n gaat
 *      v = wrap(, , 100)           een naam die alleen in de box bestaat; lezen voor hij een waarde heeft: de vorige sample
 *      svf(, 440).band             een andere uitgang van een node dan de eerste
 *
 *  boxFromText leest een box, boxToText schrijft hem; exprGraph maakt de nodes van een expressiebox en codeModule die van een module.
 *  Zelfde tekst -> zelfde graph (zelfde nummers), zodat de MCU zijn toestand houdt. */
import { Graph } from "./graph";
import {
  argSlots, BANK, BANK_MAX, delayLate, EXPR, GraphError, isExpr, LOOKUP, LOOKUP_NODE, macroError, MAXCH, mcArgsError, mcRole, nOutletsOf, portNr, portsOf, SYSEX_TEXT, typeOf,
  type Arg, type GNode, type Spec,
} from "./nodespec";
import { cmp, LinkSet, must, pyFloat, pyRepr, sortBy, sorted, type Link, type Uid } from "./py";

// ---- namen --------------------------------------------------------------------------------------------------------------
const DOTTED = /^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$/;
const KEYWORDS = new Set(["sub", "for", "in", "return", "blk", "out", "if"]);   // geen naam voor een waarde in een box
const PREFIXES = new Set(["dsy", "midi", "bus"]);      // voorvoegsels van nodenamen
const TEXT_ALIAS = new Map([["bus.==", "bus.eq"], ["?", "if"]]);                // nodenamen die geen geldige functienaam zijn; if(c, a, b) kiest
const BINARY = new Map(Object.entries({ "||": 2, "&&": 3, "|": 4, "^": 5, "&": 6, "==": 7, "!=": 7, "<": 8, ">": 8, "<=": 8, ">=": 8, "<<": 9, ">>": 9,
  "+": 10, "-": 10, "*": 11, "/": 11, "%": 11 }));
const UNARY = new Map([["-", "neg"], ["!", "!"], ["~", "~"]]);                  // tekst -> node
const P_TERNARY = 1, P_UNARY = 12, P_POSTFIX = 13;
/** De eerste ingang staat niet tussen de haakjes: audio.out(3). */
const SINKS = new Set(["audio.out", "bus.audio.out", "digital.out", "analog.out", "usb.out", "midi.ccout", "midi.noteout", "midi.nrpnout", "write", "outlet"]);
const SYMOPS = new Set(["+", "-", "*", "/", "%"]);     // rekenen met een parameter of loopvariabele geeft een argument (i + 2)

/** Fout in de tekst; `line` is het regelnummer (vanaf 1) of null, `unknown` de naam die hier niet bestaat (of null). */
export class TextError extends Error {
  constructor(readonly text: string, readonly line: number | null = null, readonly unknown: string | null = null) { super(line ? `regel ${line}: ${text}` : text); }
}

/** De functienaam van een node in de tekst. */
export function textName(spec: Spec): string {
  const name = [TEXT_ALIAS.get(spec.name) ?? spec.name, ...spec.aliases].find((n) => DOTTED.test(n));   // + -> add
  if (!name) throw new Error(`geen tekstnaam voor ${spec.name}`);
  return name;
}

/** Functienaam (kleine letters) -> node. */
export const FUNCS = new Map([...LOOKUP].filter(([k]) => DOTTED.test(k)));
for (const [k, v] of TEXT_ALIAS) FUNCS.set(v, LOOKUP.get(k)!);

export const fmtNum = (v: number): string => (Number.isInteger(v) && Math.abs(v) < 1e15 ? String(v + 0) : pyFloat(v));

// ---- syntaxboom ---------------------------------------------------------------------------------------------------------
type Attr = string | number;
interface CallAst { t: "call"; fn: string; args: (Ast | null)[]; named: Map<string, Ast>; line: number }
interface NameAst { t: "name"; name: string; line: number }
interface NumAst { t: "num"; v: number; line: number }
type Ast = NumAst | NameAst | CallAst
  | { t: "str"; s: string; line: number }
  | { t: "member"; base: Ast; attr: Attr; line: number }           // base.attr of base[nummer]: een uitgang van een box
  | { t: "op"; op: string; operands: Ast[]; line: number };        // een binaire operator, 'u-'/'u!'/'u~' (unair) of '?:'

const num = (v: number, line = 0): NumAst => ({ t: "num", v, line });
const call = (fn: string, args: (Ast | null)[], named = new Map<string, Ast>(), line = 0): CallAst => ({ t: "call", fn, args, named, line });
const isInt = (v: number) => Number.isInteger(v);
const isCall = (x: Ast, fn: string): x is CallAst => x.t === "call" && x.fn.toLowerCase() === fn;
/** Het nummer n van in(n) en out(n), of null als dat er niet goed staat. */
const portOf = (x: CallAst): number | null => { const a = x.args[0]; return x.args.length === 1 && a?.t === "num" && isInt(a.v) && a.v >= 0 && !x.named.size ? a.v : null; };

/** De deelexpressies van e. */
function children(e: Ast): Ast[] {
  if (e.t === "call") return [...e.args.filter((a) => a !== null), ...sortBy(e.named, ([k]) => k).map(([, v]) => v)];
  return e.t === "op" ? e.operands : e.t === "member" ? [e.base] : [];
}
/** e met f op elk van zijn deelexpressies. */
function mapAst(e: Ast, f: (x: Ast) => Ast): Ast {
  if (e.t === "call") return { ...e, args: e.args.map((a) => a && f(a)), named: new Map([...e.named].map(([k, v]) => [k, f(v)])) };
  return e.t === "op" ? { ...e, operands: e.operands.map(f) } : e.t === "member" ? { ...e, base: f(e.base) } : e;
}

// ---- lezen: tekst -> syntaxboom -----------------------------------------------------------------------------------------
const TOKEN = new RegExp([/(?<ws>[ \t\r]+)|(?<nl>\n)/, /(?<num>\d+(?:\.\d+)?(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)/, /(?<str>"[^"\n]*")/,
  /(?<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)/, /(?<op>==|!=|<=|>=|&&|\|\||<<|>>|[-+*/%<>!&|^~?:=(),[\].])/].map((r) => r.source).join("|"), "y");
interface Token { kind: string; val: string; line: number }

/** Een regeleinde binnen haakjes telt niet (een expressie mag doorlopen). */
function tokenize(text: string): Token[] {
  const out: Token[] = [];
  let line = 1, depth = 0;
  for (let pos = 0; pos < text.length;) {
    TOKEN.lastIndex = pos;
    const m = TOKEN.exec(text);
    if (!m) throw new TextError(`onbekend teken '${String.fromCodePoint(text.codePointAt(pos)!)}'`, line);
    const [kind, val] = Object.entries(m.groups!).find(([, v]) => v !== undefined)!;
    pos = TOKEN.lastIndex;
    if (kind === "nl") {
      if (!depth) out.push({ kind, val, line });
      line++;
    } else if (kind !== "ws") {
      if (val === "(" || val === "[") depth++;
      else if (val === ")" || val === "]") depth = Math.max(0, depth - 1);
      out.push({ kind, val, line });
    }
  }
  return [...out, { kind: "end", val: "", line }];
}

const shown = (t: Token) => t.val.trim() || "einde van de regel";

class Parser {
  private toks: Token[];
  private i = 0;
  constructor(text: string) { this.toks = tokenize(text); }

  peek(k = 0): Token { return this.toks[Math.min(this.i + k, this.toks.length - 1)]; }
  next(): Token { return must(this.toks[this.i++]); }
  at(val: string, k = 0): boolean { const t = this.peek(k); return t.kind === "op" && t.val === val; }
  private take(val: string): boolean { const ok = this.at(val); if (ok) this.i++; return ok; }
  private expect(val: string) {
    const t = this.next();
    if (t.kind !== "op" || t.val !== val) throw new TextError(`'${val}' verwacht, niet '${shown(t)}'`, t.line);
  }

  expr(): Ast {
    const c = this.binary(2), { line } = this.peek();
    if (!this.take("?")) return c;
    const a = this.expr();
    this.expect(":");
    return { t: "op", op: "?:", operands: [c, a, this.expr()], line };
  }

  private binary(prec: number): Ast {
    if (prec > 11) return this.unary();
    let left = this.binary(prec + 1);
    for (;;) {
      const t = this.peek();
      if (t.kind !== "op" || BINARY.get(t.val) !== prec) return left;
      this.i++;
      left = { t: "op", op: t.val, operands: [left, this.binary(prec + 1)], line: t.line };
    }
  }

  private unary(): Ast {
    const t = this.peek();
    if (t.kind !== "op" || !UNARY.has(t.val)) return this.postfix();
    this.i++;
    const e = this.unary();
    return t.val === "-" && e.t === "num" ? num(-e.v, t.line) : { t: "op", op: `u${t.val}`, operands: [e], line: t.line };   // (een negatief getal)
  }

  private postfix(): Ast {
    let e = this.primary();
    for (;;) {
      const { line } = this.peek();
      if (this.take(".")) {
        const n = this.next();
        if (n.kind !== "name" || n.val.includes(".")) throw new TextError("naam van een uitgang verwacht na de punt", n.line);
        e = { t: "member", base: e, attr: n.val, line };
      } else if (this.take("[")) {
        const n = this.next();
        if (n.kind !== "num" || !isInt(Number(n.val))) throw new TextError("nummer van een uitgang verwacht tussen [ ]", n.line);
        this.expect("]");
        e = { t: "member", base: e, attr: Number(n.val), line };
      } else return e;
    }
  }

  private primary(): Ast {
    const t = this.next(), { kind, val, line } = t;
    if (kind === "num") return num(Number(val), line);
    if (kind === "str") return { t: "str", s: val.slice(1, -1), line };
    if (kind === "op" && val === "(") {
      const e = this.expr();
      this.expect(")");
      return e;
    }
    if (kind !== "name") throw new TextError(`onverwacht '${shown(t)}'`, line);
    if (this.at("(")) return this.call(val, line);
    const [name, ...attrs] = val.split(".");           // f.band: een uitgang van naam f
    return attrs.reduce<Ast>((base, attr) => ({ t: "member", base, attr, line }), { t: "name", name, line });
  }

  private call(fn: string, line: number): Ast {
    const args: (Ast | null)[] = [], named = new Map<string, Ast>();
    this.expect("(");
    if (this.take(")")) return call(fn, args, named, line);
    do {
      if (this.at(",") || this.at(")")) args.push(null);               // open ingang
      else if (this.peek().kind === "name" && this.at(":", 1)) {
        const n = this.next().val;
        this.i++;
        if (named.has(n)) throw new TextError(`'${n}' staat er twee keer`, line);
        named.set(n, this.expr());
      } else {
        if (named.size) throw new TextError("na een ingang bij naam (naam: waarde) komen alleen nog ingangen bij naam", line);
        args.push(this.expr());
      }
    } while (this.take(","));
    this.expect(")");
    while (args.length && args[args.length - 1] === null && fn.toLowerCase() !== "midi.sysexout") args.pop();   // (daar is de lege plek een ingang)
    return call(fn, args, named, line);
  }
}

// ---- schrijven: syntaxboom -> tekst -------------------------------------------------------------------------------------
function precOf(e: Ast): number {
  if (e.t === "op") return e.op === "?:" ? P_TERNARY : e.op.startsWith("u") ? P_UNARY : BINARY.get(e.op)!;
  return e.t === "num" && e.v < 0 ? P_UNARY : P_POSTFIX;
}

function printExpr(e: Ast, need = 0): string {
  const s = print(e);
  return precOf(e) < need ? `(${s})` : s;
}

function print(e: Ast): string {
  if (e.t === "num") return fmtNum(e.v);
  if (e.t === "str") return `"${e.s}"`;
  if (e.t === "name") return e.name;
  if (e.t === "member") return `${printExpr(e.base, P_POSTFIX)}${typeof e.attr === "number" ? `[${e.attr}]` : `.${e.attr}`}`;
  if (e.t === "call") return `${e.fn}(${[...e.args.map((a) => (a ? printExpr(a) : "")), ...[...e.named].map(([k, v]) => `${k}: ${printExpr(v)}`)].join(", ")})`;
  const [a, b, c] = e.operands;
  if (e.op === "?:") return `${printExpr(a, P_TERNARY + 1)} ? ${printExpr(b)} : ${printExpr(c, P_TERNARY)}`;
  if (e.op.startsWith("u")) return `${e.op[1]}${printExpr(a, P_UNARY)}`;
  const p = BINARY.get(e.op)!;
  return `${printExpr(a, p)} ${e.op} ${printExpr(b, p + 1)}`;
}

/** Een argument als expressie: een getal, of een uitdrukking (i + 2). */
const argAst = (a: Arg): Ast | null => (a === null ? null : isExpr(a) ? new Parser(a.expr).expr() : typeof a === "string" ? { t: "str", s: a, line: 0 } : num(a));

// ---- syntaxboom -> nodes ------------------------------------------------------------------------------------------------
type Val = { t: "lit"; v: number } | { t: "str"; s: string } | { t: "sym"; e: Ast }          // sym: rekenen met parameters en loopvariabelen, een argument
  | { t: "node"; u: number } | { t: "out"; u: number; o: number } | { t: "pend"; name: string; attr: Attr | null };   // pend: nog geen waarde
type Pair = { e: Ast | null; v: Val | null };
const isArg = (v: Val): v is Extract<Val, { t: "lit" | "sym" }> => v.t === "lit" || v.t === "sym";
/** Een getal of een uitdrukking in loopvariabelen als argument van een box. */
const toArg = (v: Extract<Val, { t: "lit" | "sym" }>): Arg => (v.t === "lit" ? v.v : { expr: printExpr(v.e).replace(/ /g, "") });

function fold(op: string, a: number, b: number, line: number): number {
  if ((op === "/" && b === 0) || (op === "%" && (b === 0 || !Number.isFinite(a)))) throw new TextError("delen door 0", line);
  return op === "+" ? a + b : op === "-" ? a - b : op === "*" ? a * b : op === "/" ? a / b : a % b;
}

/** Bouwt een graph uit expressies. ports: in(n) mag (een expressiebox of de code van een module). */
class Builder {
  g = new Graph();
  env = new Map<string, Val>();                        // naam in de box -> waarde
  wires: { v: Val; dst: Uid; slot: number; line: number }[] = [];
  inlets = new Map<number, number>();                  // nummer -> box
  outlets = new Map<number, number>();
  private lines = new Map<Uid, number>();              // box -> regel (voor foutmeldingen)

  /** loopvars: de parameters en loopvariabelen hier: vaste getallen. */
  constructor(private loopvars: readonly string[] = [], private ports = false) {}

  make(spec: Spec, args: Arg[], line: number): number {
    const uid = this.g.nextUid++;
    this.g.nodes.set(uid, { type: spec.id, args: [...args], pos: [0, 0] });
    this.lines.set(uid, line);
    return uid;
  }
  private inlet(k: number, line: number): number {
    for (let j = 0; j <= k; j++) if (!this.inlets.has(j)) this.inlets.set(j, this.make(LOOKUP.get("inlet")!, [j], line));
    return this.inlets.get(k)!;
  }
  outletPort(k: number, line: number): number {
    const u = this.make(LOOKUP.get("outlet")!, [k], line);
    this.outlets.set(k, u);
    return u;
  }

  value(e: Ast): Val {
    if (e.t === "num") return { t: "lit", v: e.v };
    if (e.t === "str") return { t: "str", s: e.s };
    if (e.t === "name") {
      if (this.loopvars.includes(e.name)) return { t: "sym", e: { t: "name", name: e.name, line: 0 } };
      return this.env.get(e.name) ?? { t: "pend", name: e.name, attr: null };
    }
    if (e.t === "member") {
      if (e.base.t === "name" && !this.env.has(e.base.name)) return { t: "pend", name: e.base.name, attr: e.attr };
      const b = this.value(e.base);
      if (b.t === "pend") {
        if (b.attr !== null) throw new TextError("een uitgang van een uitgang kan niet", e.line);
        return { ...b, attr: e.attr };
      }
      if (b.t !== "node") throw new TextError("alleen een box met meerdere uitgangen heeft .naam of [nummer]", e.line);
      return { t: "out", u: b.u, o: this.outlet(b.u, e.attr, e.line) };
    }
    if (e.t === "call") {
      if (!isCall(e, "in")) return { t: "node", u: this.call(e) };
      if (!this.ports) throw new TextError("in(n) kan alleen in een box met meerdere nodes of de code van een module", e.line);
      return { t: "node", u: this.inlet(portOf(e)!, e.line) };
    }
    const vals = e.operands.map((o) => this.value(o)), [a, b] = vals;
    if (SYMOPS.has(e.op) && a.t === "lit" && b.t === "lit") return { t: "lit", v: fold(e.op, a.v, b.v, e.line) };
    if (vals.every(isArg) && (SYMOPS.has(e.op) || e.op === "u-")) return { t: "sym", e: { t: "op", op: e.op, operands: vals.map((v) => (v.t === "lit" ? num(v.v) : v.e)), line: 0 } };
    const name = e.op === "?:" ? "?" : BINARY.has(e.op) ? e.op : UNARY.get(e.op[1])!;
    return { t: "node", u: this.nodeFrom(LOOKUP.get(name)!, e.operands.map((o, i) => ({ e: o, v: vals[i] })), new Map(), e.line) };
  }

  /** Het nummer van uitgang `attr` (naam of nummer) van een box. */
  private outlet(uid: Uid, attr: Attr, line: number): number {
    const n = this.g.node(uid), spec = typeOf(n), k = nOutletsOf(n, spec), names = spec.outs.map((o) => o.name);
    if (typeof attr === "number") {
      if (attr >= k) throw new TextError(`${textName(spec)} heeft ${k} uitgang(en)`, line);
      return attr;
    }
    const known = names.filter(Boolean);
    if (!names.includes(attr)) throw new TextError(`${textName(spec)} heeft geen uitgang '${attr}'${known.length ? ` (wel: ${known.join(", ")})` : ""}`, line);
    return names.indexOf(attr);
  }

  private call(e: CallAst): number {
    const fn = e.fn.toLowerCase(), spec = FUNCS.get(fn);
    if (["in", "out", "blk"].includes(fn)) throw new TextError(`${fn}(...) kan hier niet`, e.line);
    if (!spec) throw new TextError(`onbekende functie '${e.fn}'`, e.line);
    const pairs = e.args.map((a): Pair => ({ e: a, v: a && this.value(a) })), named = new Map([...e.named].map(([k, a]): [string, Pair] => [k, { e: a, v: this.value(a) }]));
    return this.nodeFrom(spec, pairs, named, e.line);
  }

  /** midi.sysexout("abc", , 65, x): tekst, vaste bytes en ingangen door elkaar. */
  private sysexNode(spec: Spec, pairs: Pair[], named: Map<string, Pair>, line: number): number {
    if (named.size) throw new TextError("midi.sysexout: geen ingangen bij naam", line);
    const ins = pairs.filter(({ v }) => !v || (v.t !== "str" && !isArg(v)));
    const args = pairs.map(({ v }): Arg => (v?.t === "str" ? v.s : v && isArg(v) ? toArg(v) : null)), err = macroError(spec, args);
    if (err) throw new TextError(err, line);
    const uid = this.make(spec, args, line);
    ins.forEach(({ e, v }, slot) => { if (v) this.wires.push({ v, dst: uid, slot, line: e?.line ?? line }); });
    return uid;
  }

  private nodeFrom(spec: Spec, all: Pair[], named: Map<string, Pair>, line: number): number {
    const role = mcRole(spec), tn = textName(spec), { inputs } = spec, strs: string[] = [];
    if (spec.kind === "sub" || spec.kind === "port") throw new TextError(`${tn} kan niet in een expressie`, line);
    if (spec === SYSEX_TEXT) return this.sysexNode(spec, all, named, line);
    for (const { v } of all) { if (v?.t !== "str") break; strs.push(v.s); }
    const pairs = all.slice(strs.length);
    if (strs.length && !spec.strs.length) throw new TextError(`${tn} heeft geen tekstargumenten`, line);
    if (pairs.some(({ v }) => v?.t === "str")) throw new TextError(`${tn}: tekst ("...") alleen vooraan`, line);
    let nIn = inputs.length, ins: Pair[], rest: Pair[] = [];
    if (spec === BANK) {                               // bank("seq", 8, a, b): grootte, dan de ingangen (de rest open)
      if (named.size) throw new TextError("bank: geen ingangen bij naam", line);
      const size = pairs[0]?.v;
      if (size?.t !== "lit" || !isInt(size.v) || size.v < 1 || size.v > BANK_MAX)
        throw new TextError(`bank: eerst de naam en de grootte (1 t/m ${BANK_MAX}), bijv. bank("seq", 8, a, b)`, line);
      nIn = size.v;
      if (pairs.length - 1 > nIn) throw new TextError(`bank: ${nIn} plekken, maar ${pairs.length - 1} ingangen`, line);
      ins = pairs.slice(1);
    } else if (role === "combine") {
      nIn = pairs.length;
      if (nIn < 1 || nIn > 16) throw new TextError(`bus.join: 1 t/m ${MAXCH} ingangen`, line);
      ins = pairs;
    } else [ins, rest] = [pairs.slice(0, nIn), pairs.slice(nIn)];
    while (ins.length < nIn) ins.push({ e: null, v: null });
    for (const [k, p] of named) {                      // ingangen bij naam
      const i = role === "combine" ? -1 : inputs.findIndex((x) => x.name === k);
      if (i < 0) throw new TextError(`${tn} heeft geen ingang '${k}'`, line);
      if (ins[i].v) throw new TextError(`ingang '${k}' staat er twee keer`, line);
      ins[i] = p;
    }
    const nums = rest.map(({ v }) => {                 // getallen achter de ingangen: imm en nums, of de kanalen
      if (!v || !isArg(v)) throw new TextError(`${tn} heeft ${nIn} ingang(en); daarna komen alleen getallen`, line);
      return toArg(v);
    });
    const lits = new Map<number, Arg>(), consts: { i: number; line: number; val: Arg }[] = [];
    ins.forEach(({ e, v }, i) => {
      if (!v) return;
      if (isArg(v)) {
        if (role === null && spec !== BANK && inputs[i].arg) lits.set(i, toArg(v));
        else if (!spec.hidden_inputs) consts.push({ i, line: e!.line, val: toArg(v) });   // een getal op een ingang zonder argument: een const-box
      } else if (spec.hidden_inputs) throw new TextError(`${tn}: ${inputs[i].name} moet een getal zijn`, line);
    });
    let args: Arg[] = strs;
    if (role === "combine") args = [nIn];
    else if (spec === BANK) args = [...strs, nIn];
    else if (spec === LOOKUP_NODE || role !== null) args = [...strs, ...nums];   // lookup(idx, 4, 5, 8, 3): de waarden achter de ingang
    else {
      const slots = argSlots(spec), last = nums.length ? slots.length : slots.reduce((m, i, k) => (lits.has(i) ? k + 1 : m), 0);
      if (nums.length > (spec.imm ? 1 : 0) + spec.nums.length) throw new TextError(`${tn}: te veel argumenten`, line);
      args = [...strs, ...slots.slice(0, last).map((i) => lits.get(i) ?? null), ...nums];   // null: een lege plek (de ingang houdt zijn pin)
    }
    const uid = this.make(spec, args, line), err = mcArgsError(spec, args);
    if (err) throw new TextError(err, line);
    if (role === null) this.asText(() => this.g.resolveArgs(uid), () => line);
    for (const c of consts) this.wires.push({ v: { t: "node", u: this.make(LOOKUP.get("const")!, [c.val], c.line) }, dst: uid, slot: c.i, line: c.line });
    ins.forEach(({ e, v }, slot) => { if (v && !isArg(v) && v.t !== "str") this.wires.push({ v, dst: uid, slot, line: e?.line ?? line }); });
    return uid;
  }

  /** f(), met een GraphError als TextError op regel line(fout). */
  private asText<T>(f: () => T, line: (e: GraphError) => number | null): T {
    try { return f(); } catch (e) { throw e instanceof GraphError ? new TextError(e.message, line(e)) : e; }
  }

  /** Een waarde -> bron, uitgang, en of hij gelezen wordt voor hij er is. */
  private resolve(from: Val, line: number): { src: number; out: number; fwd: boolean } {
    const seen = new Set<string>();
    let v = from;
    while (v.t === "pend") {
      const { name, attr } = v;
      if (seen.has(name)) throw new TextError(`'${name}' verwijst naar zichzelf zonder box ertussen`, line);
      seen.add(name);
      const b = this.env.get(name);
      if (!b) throw new TextError(`'${name}' bestaat niet`, line);
      if (attr === null) v = b;
      else if (b.t === "node") v = { t: "out", u: b.u, o: this.outlet(b.u, attr, line) };
      else if (b.t === "pend" && b.attr === null) v = { ...b, attr };
      else throw new TextError(`'${name}' heeft geen uitgang '${attr}'`, line);
    }
    if (v.t === "out") return { src: v.u, out: v.o, fwd: seen.size > 0 };
    if (v.t !== "node") throw new Error("geen box");
    const n = this.g.node(v.u);
    if (!nOutletsOf(n, typeOf(n))) throw new TextError(`${textName(typeOf(n))} heeft geen uitgang`, line);
    return { src: v.u, out: 0, fwd: seen.size > 0 };
  }

  finish(): Graph {
    const { g } = this, forward: Link[] = [], todo = this.wires.map((w) => ({ ...w, ...this.resolve(w.v, w.line) }));
    // vooruitverwijzingen als laatste: de analyse breekt een lus op de laatst gemaakte draad
    for (const { src, out, fwd, dst, slot, line } of sortBy(todo, (t) => t.fwd)) {
      this.asText(() => g.connect(src, dst, slot, out), () => line);
      if (fwd) forward.push([src, dst, slot]);
    }
    const kind = (u: Uid) => g.spec(u).kind, normal = (u: Uid) => kind(u) === "op" || kind(u) === "mc";
    const want = new LinkSet(forward.filter((l) => normal(l[0]) && normal(l[1]) && !delayLate(g, l)));
    const asWanted = () => { const { broken } = g.analyze(); return broken.size === want.size && [...want].every((l) => broken.has(l)); };
    this.asText(() => {
      if (asWanted()) return;
      g.fixedDelays = new LinkSet(want);
      if (!asWanted()) throw new TextError("de volgorde van de regels geeft een lus die niet klopt");
    }, (e) => (e.uid === null ? null : this.lines.get(e.uid) ?? null));
    for (const l of forward) if (kind(l[0]) === "port" || kind(l[1]) === "port") g.fixedDelays.add(l);   // de analyse van de platte graph ziet ze (flatten)
    return g;
  }
}

// ---- de tekst van een box -----------------------------------------------------------------------------------------------
const boxSink = (spec: Spec): boolean => SINKS.has(spec.name) && !spec.strs.length && spec.kind !== "port";

/** Een regel in een box: bare (naar de volgende vrije uitgang), name (een naam in de box) of out (out(k) = e). */
type Line = { t: "bare"; e: Ast } | { t: "name"; to: string; e: Ast } | { t: "out"; to: number; e: Ast };

/** De drie namen die het meest op `word` lijken, zoals difflib.get_close_matches in Python. */
export function closeMatches(word: string, names: Iterable<string>, n = 3, cutoff = 0.5): string[] {
  const same = (a: string, b: string): number => {     // aantal tekens in de langste gelijke stukken
    let best = 0, ai = 0, bi = 0, prev: number[] = [];
    for (let i = 0; i < a.length; i++) {
      const row: number[] = [];
      for (let j = 0; j < b.length; j++) {
        if (a[i] !== b[j]) continue;
        row[j] = (prev[j - 1] ?? 0) + 1;
        if (row[j] > best) [best, ai, bi] = [row[j], i - row[j] + 1, j - row[j] + 1];
      }
      prev = row;
    }
    return best && best + same(a.slice(0, ai), b.slice(0, bi)) + same(a.slice(ai + best), b.slice(bi + best));
  };
  return [...names].map((x) => ({ x, r: x.length + word.length ? (2 * same(x, word)) / (x.length + word.length) : 1 })).filter((p) => p.r >= cutoff)
    .sort((a, b) => cmp(b.r, a.r) || cmp(b.x, a.x)).slice(0, n).map((p) => p.x);
}

/** Leest de tekst van een box: een of meer regels. Een naam zonder haakjes in een argument wordt een aanroep met alle ingangen open
 *  (change -> change()); andere namen mogen alleen als ze in de box een waarde krijgen, of een loopvariabele zijn. Gooit TextError. */
function boxProgram(text: string, loopvars: readonly string[]): Line[] {
  const p = new Parser(text), prog: Line[] = [];
  for (;;) {
    while (p.peek().kind === "nl") p.next();
    if (p.peek().kind === "end") break;
    const { line } = p.peek(), e = p.expr();
    if (p.at("=")) {
      p.next();
      const v = p.expr(), k = isCall(e, "out") ? portOf(e) : null;
      if (e.t === "name") {
        if (KEYWORDS.has(e.name) || PREFIXES.has(e.name) || loopvars.includes(e.name)) throw new TextError(`'${e.name}' kan geen naam zijn`, line);
        prog.push({ t: "name", to: e.name, e: v });
      } else if (k !== null) prog.push({ t: "out", to: k, e: v });
      else throw new TextError("links van = staat een naam of out(n)", line);
    } else prog.push({ t: "bare", e });
    if (!["nl", "end"].includes(p.peek().kind)) {
      if (prog.length === 1 && prog[0].t === "bare" && e.t === "name")
        throw new TextError(`schrijf de argumenten tussen haakjes met komma's, bijv. ${e.name}(, 0, 1)`, line);
      throw new TextError(`na de expressie staat nog '${p.peek().val}'`, line);
    }
  }
  if (!prog.length) throw new TextError("lege tekst", 1);
  const [one] = prog;
  if (prog.length === 1 && one.t === "bare" && one.e.t === "name" && !loopvars.includes(one.e.name)) {
    const nm = one.e.name, close = closeMatches(nm.toLowerCase(), [...LOOKUP.keys()].filter((k) => k.includes(".") || /^[A-Za-z_]\w*$/.test(k)));
    throw new TextError(`onbekende node '${nm}'${close.length ? ` - bedoel je: ${close.join(", ")}?` : ""}`, 1);
  }
  const names = prog.flatMap((l) => (l.t === "name" ? [l.to] : [])), dup = names.find((n) => names.indexOf(n) !== names.lastIndexOf(n));
  if (dup !== undefined) throw new TextError(`'${dup}' krijgt twee keer een waarde`, 1);

  const calls = (x: Ast): Ast => {
    if (x.t === "name") {
      if (loopvars.includes(x.name) || names.includes(x.name)) return x;
      if (FUNCS.has(x.name.toLowerCase())) return call(x.name, [], undefined, x.line);
      if (loopvars.length) throw new TextError(`'${x.name}' is geen getal (namen hier: ${loopvars.join(", ")})`, x.line, x.name);
      throw new TextError(`'${x.name}': geen namen van buiten in een box; laat de plek leeg, dan komt er een pin voor een draad`, x.line, x.name);
    }
    const fn = x.t === "call" ? x.fn.toLowerCase() : "", n = x.t === "call" ? portOf(x) : null;
    if (fn === "in") {                                 // in(n): deze plek is ingang n (een lege plek telt door)
      if (n === null) throw new TextError("in(n): n is het nummer van de ingang (0, 1, ...)", x.line);
      return x;
    }
    if (fn === "out") {                                // out(n) lezen: wat er naar uitgang n gaat
      if (n === null) throw new TextError("out(n): n is het nummer van de uitgang (0, 1, ...)", x.line);
      return { t: "name", name: `out(${n + 0})`, line: x.line };
    }
    return mapAst(x, calls);
  };
  return prog.map((l) => ({ ...l, e: calls(l.e) }));
}

/** De tekst van een box in de vaste schrijfwijze, een regel per opdracht. */
const programText = (prog: Line[]): string =>
  prog.map((l) => (l.t === "bare" ? "" : l.t === "name" ? `${l.to} = ` : `out(${l.to}) = `) + printExpr(l.e)).join("\n");

/** Boxtekst met haakjes -> [node, args]. Is het een node, dan die node (met lege plekken als null); zijn het er meer, dan een expressiebox
 *  (EXPR, [expressie]) waarvan exprGraph de inhoud maakt. loopvars: de loopvariabelen op deze plek. Gooit TextError. */
export function boxFromText(text: string, loopvars: readonly string[] = []): [Spec, Arg[]] {
  const t = text.trim(), sp = LOOKUP.get(t.toLowerCase());
  if (!t) throw new TextError("lege tekst", 1);
  if (sp && !sp.internal && sp.kind !== "expr") return [sp, []];       // een naam zonder haakjes: alle ingangen open
  const prog = boxProgram(t, loopvars), [{ e }] = prog;
  if (prog.length > 1 || prog[0].t !== "bare") {       // meerdere regels of out(n)/naam =: altijd een expressiebox
    exprGraph(t, loopvars);
    return [EXPR, [programText(prog)]];
  }
  const fn = e.t === "call" ? FUNCS.get(e.fn.toLowerCase()) : undefined;
  const one = e.t === "call" && fn && boxSink(fn) ? { ...e, args: [null, ...e.args] } : e;             // audio.out(3): de eerste ingang is de pin
  const nested = e.t === "member" || children(e).some((c) => ["call", "op", "member"].includes(c.t)), b = new Builder(loopvars);
  let v: Val | null = null;
  try { v = b.value(one); } catch (err) {
    if (!(err instanceof TextError) || !nested) throw err;             // een node: zijn eigen melding
  }
  if (v && isArg(v)) return [LOOKUP.get("const")!, [toArg(v)]];
  if (v?.t === "node" && b.g.nodes.size === 1 && !b.wires.length) {
    const n = b.g.node(v.u);
    return [typeOf(n), [...n.args]];
  }
  exprGraph(t, loopvars);                              // meerdere nodes: controleren
  return [EXPR, [printExpr(e)]];
}

const EXPR_NOT = ["sub", "port", "loop", "if", "comment", "virtual", "expr"];
/** Mag deze node in een expressiebox? */
export const exprOk = (s: Spec): boolean => !(s.widget || s.grid || s.viewer || EXPR_NOT.includes(s.kind) || mcRole(s) || SINKS.has(s.name) || s === SYSEX_TEXT || s.internal);

/** De inhoud van een expressiebox: de nodes van de regels, een inlet per lege plek (van links naar rechts en van boven naar onder, ook de
 *  ingangen die aan het einde van een aanroep ontbreken) en de outlets: out(k) = x gaat naar uitgang k, een regel zonder = naar de volgende
 *  vrije uitgang(en) (alle uitgangen van zijn buitenste aanroep). Gooit TextError. */
export function exprGraph(text: string, loopvars: readonly string[] = []): Graph {
  const prog = boxProgram(text.trim(), loopvars), forced = new Set<number>();   // ingangen die in(n) zelf kiest: een lege plek slaat ze over
  let pin = 0, nextOut = 0;
  const walk = (x: Ast) => {
    if (isCall(x, "in")) forced.add(portOf(x)!);
    children(x).forEach(walk);
  };
  prog.forEach((l) => walk(l.e));

  const fill = (x: Ast): Ast => {
    if (x.t !== "call") return mapAst(x, fill);
    const fn = x.fn.toLowerCase(), spec = FUNCS.get(fn);
    if (fn === "in") return x;
    if (fn === "out" || fn === "blk") throw new TextError(`${fn}(...) kan niet in een box`, x.line);
    if (!spec) throw new TextError(`onbekende functie '${x.fn}'`, x.line);
    if (!exprOk(spec)) throw new TextError(`${textName(spec)} kan niet in een box met meerdere nodes`, x.line);
    // een lege plek op een ingang is een pin (niet op een tekstargument, een ingang bij naam of een getal achter de ingangen)
    const firstNum = x.args.findIndex((a) => a?.t !== "str"), nstr = firstNum < 0 ? x.args.length : firstNum, nIn = spec.hidden_inputs ? 0 : spec.inputs.length;
    const args = [...x.args, ...Array<null>(Math.max(0, nstr + nIn - x.args.length)).fill(null)].map((a, i) => {
      if (a) return fill(a);
      if (i < nstr || i >= nstr + nIn || x.named.has(spec.inputs[i - nstr].name)) return null;
      while (forced.has(pin)) pin++;
      return call("in", [num(pin++)], undefined, x.line);
    });
    return { ...x, args, named: new Map([...x.named].map(([k, v]) => [k, fill(v)])) };
  };

  const b = new Builder(loopvars, true), fixed = new Set(prog.flatMap((l) => (l.t === "out" ? [l.to] : []))), outs = new Map<number, Val>();
  const val = ({ e }: Line): Val => {
    const v = b.value(fill(e));
    if (isArg(v)) return { t: "node", u: b.make(LOOKUP.get("const")!, [toArg(v)], e.line) };
    if (v.t === "pend") throw new TextError(`'${v.name}' heeft hier (nog) geen waarde: geef het een waarde voor je het leest`, e.line);
    if (v.t === "str") throw new TextError("geen geldige expressie voor een box", e.line);
    return v;
  };
  const put = (j: number, v: Val, line: number) => {
    if (outs.has(j)) throw new TextError(`uitgang ${j} krijgt twee keer een waarde`, line);
    outs.set(j, v);
    b.env.set(`out(${j})`, v);
  };
  for (const l of prog) {
    const v = val(l);
    if (l.t === "name") b.env.set(l.to, v);
    else if (l.t === "out") put(l.to, v, l.e.line);
    else {
      const n: GNode | null = v.t === "node" ? b.g.node(v.u) : null, k = n ? nOutletsOf(n, typeOf(n)) : 1;
      for (let j = 0; j < Math.max(1, k); j++) {
        while (fixed.has(nextOut) || outs.has(nextOut)) nextOut++;
        put(nextOut, k > 1 && v.t === "node" ? { t: "out", u: v.u, o: j } : v, l.e.line);
      }
    }
  }
  if (!outs.size) throw new TextError("de box heeft geen uitgang: schrijf een regel zonder = of out(n) = ...", 1);
  const nrs = sorted(outs.keys()), gap = nrs.findIndex((j, k) => j !== k);
  if (gap >= 0) throw new TextError(`uitgang ${gap} heeft geen waarde`, 1);
  for (const j of nrs) b.wires.push({ v: outs.get(j)!, dst: b.outletPort(j, 1), slot: 0, line: 1 });
  const g = b.finish();
  for (const [k, u] of b.inlets) g.node(u).pos = [20 * k, 0];
  for (const [j, u] of b.outlets) g.node(u).pos = [20 * j, 200];
  return g;
}

/** De inhoud van een module uit [naam code]: dezelfde regels als een expressiebox, maar als losse boxen met [in n] en [out n], netjes
 *  neergezet. Gooit TextError. */
export function codeModule(code: string, loopvars: readonly string[] = []): Graph {
  const g = exprGraph(code, loopvars), level = new Map<Uid, number>(), xAt = new Map<number, number>();
  for (const [u, n] of g.nodes) if (typeOf(n).kind !== "port") level.set(u, 0);
  const { broken } = g.analyze(), wires = g.links.filter((l) => level.has(l[0]) && level.has(l[1]) && !broken.has(l) && !g.fixedDelays.has(l));
  for (let i = 0; i < level.size; i++) for (const l of wires) level.set(l[1], Math.max(level.get(l[1])!, level.get(l[0])! + 1));   // laag = langste weg vanaf de ingangen
  const shownArg = (a: Arg) => (typeof a === "number" ? pyFloat(a) : typeof a === "string" ? a : pyRepr(a));
  for (const [u, k] of sortBy(level, ([u, k]) => [k, u])) {
    const n = g.node(u), x = xAt.get(k) ?? 20;
    n.pos = [x, 70 + 50 * k];
    xAt.set(k, x + Math.max(60, 30 + 8 * [...textName(typeOf(n)) + n.args.map((a) => ` ${shownArg(a)}`).join("")].length));
  }
  const bottom = 70 + 50 * (Math.max(-1, ...level.values()) + 1);
  for (const [kind, y] of [["inlet", 10], ["outlet", bottom]] as const) for (const u of portsOf(g, kind)) g.node(u).pos = [20 + 70 * portNr(g.node(u))!, y];
  return g;
}

/** [node, args] -> boxtekst, de omgekeerde van boxFromText. */
export function boxToText(spec: Spec, args: Arg[]): string {
  if (spec === SYSEX_TEXT) return printExpr(call(spec.name, args.map(argAst)));   // midi.sysexout("abc", , 65, ): ook een lege plek aan het eind
  if (!args.length) return spec.name;
  const strs = args.filter((a) => typeof a === "string"), nums = args.filter((a) => typeof a !== "string"), slots = mcRole(spec) === null ? argSlots(spec) : [];
  const ins: (Ast | null)[] = spec.inputs.map((_, i) => argAst(nums[slots.indexOf(i)] ?? null));
  const parts = [...strs.map(argAst), ...(boxSink(spec) ? ins.slice(1) : ins), ...nums.slice(slots.length).map(argAst)];
  while (parts.length && parts[parts.length - 1] === null) parts.pop();
  return printExpr(call(textName(spec), parts));
}
