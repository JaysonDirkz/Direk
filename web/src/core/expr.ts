/** Uitdrukkingen in argumenten ({"expr": "i + 2"}): lezen en uitrekenen, met de regels van Python (daar rekende de editor ze mee uit). */

type Ast =
  | { t: "num"; v: number }
  | { t: "name"; id: string }
  | { t: "bin"; op: string; a: Ast; b: Ast }
  | { t: "neg" | "pos"; a: Ast }
  | { t: "other" };                        // geldige tekst, maar niet iets waar we mee rekenen (een vergelijking, een aanroep, ...)

/** De tekst is geen uitdrukking, of er is niet mee te rekenen (delen door 0). */
export class ExprSyntax extends Error {}
/** De tekst klopt wel, maar bevat iets anders dan rekenen. */
export class ExprUnsupported extends Error {}
/** Een naam zonder waarde. */
export class ExprName extends Error { constructor(readonly id: string) { super(id); } }

const TOKEN = /\s*(?:(?<num>(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][-+]?\d+)?[jJ]?)|(?<name>[\p{L}_][\p{L}\p{N}_]*)|(?<str>"[^"\n]*"|'[^'\n]*')|(?<op>\*\*|\/\/|<<|>>|<=|>=|==|!=|[-+*/%()<>&|^~,.[\]:]))/uy;
const KEYWORDS = new Set(("False None True and as assert async await break class continue def del elif else except finally for from global if import in is "
  + "lambda nonlocal not or pass raise return try while with yield").split(" "));
const BIN: Record<string, number> = { "|": 1, "^": 2, "&": 3, "<<": 4, ">>": 4, "+": 5, "-": 5, "*": 6, "/": 6, "//": 6, "%": 6 };
const OTHER: Ast = { t: "other" };

function parse(text: string): Ast {
  const toks: { k: string; v: string }[] = [];
  const src = text.trim();
  for (TOKEN.lastIndex = 0; TOKEN.lastIndex < src.length;) {
    const m = TOKEN.exec(src);
    if (!m) throw new ExprSyntax(text);
    const g = m.groups!, k = g.num !== undefined ? "num" : g.name !== undefined ? "name" : g.str !== undefined ? "str" : "op";
    toks.push({ k, v: g[k] });
  }
  let i = 0;
  const at = (v: string) => i < toks.length && toks[i].v === v && toks[i].k !== "str";
  const take = (v: string) => at(v) && (i++, true);
  const need = (v: string) => { if (!take(v)) throw new ExprSyntax(text); };

  const test = (): Ast => {                // a if b else c, or, and, not, vergelijken
    const a = or();
    if (!take("if")) return a;
    or();
    need("else");
    test();
    return OTHER;
  };
  const chain = (sub: () => Ast, ...ops: string[]) => (): Ast => {
    let a = sub();
    while (ops.some(take)) { sub(); a = OTHER; }
    return a;
  };
  const not = (): Ast => (take("not") ? (not(), OTHER) : compare());
  const compare = (): Ast => {
    let a = binary(1);
    for (;;) {
      if (["<", ">", "<=", ">=", "==", "!=", "in"].some(take)) { /* een vergelijking */ }
      else if (take("is")) take("not");
      else if (at("not") && toks[i + 1]?.v === "in") i += 2;
      else return a;
      binary(1);
      a = OTHER;
    }
  };
  const and = chain(not, "and"), or = chain(and, "or");
  const binary = (p: number): Ast => {
    if (p > 6) return unary();
    let a = binary(p + 1);
    while (i < toks.length && toks[i].k === "op" && BIN[toks[i].v] === p) {
      const op = toks[i++].v;
      a = { t: "bin", op, a, b: binary(p + 1) };
    }
    return a;
  };
  const unary = (): Ast => {
    if (take("-")) return { t: "neg", a: unary() };
    if (take("+")) return { t: "pos", a: unary() };
    if (take("~")) return unary(), OTHER;
    const a = postfix();
    return take("**") ? (unary(), OTHER) : a;
  };
  const list = (end: string) => {
    while (!take(end)) {
      if (take("*")) binary(1);            // f(a, *b)
      else test();
      if (!at(end)) need(",");
    }
  };
  const postfix = (): Ast => {
    let a = atom();
    for (;;) {
      if (take("(")) list(")");
      else if (take("[")) { if (at("]")) throw new ExprSyntax(text); list("]"); }
      else if (take(".")) { if (toks[i]?.k !== "name" || KEYWORDS.has(toks[i].v)) throw new ExprSyntax(text); i++; }
      else return a;
      a = OTHER;
    }
  };
  const atom = (): Ast => {
    const t = toks[i++];
    if (!t) throw new ExprSyntax(text);
    if (t.k === "num") return number(t.v);
    if (t.k === "str") { while (toks[i]?.k === "str") i++; return OTHER; }
    if (t.k === "name") {
      if (t.v === "True" || t.v === "False" || t.v === "None") return OTHER;
      if (KEYWORDS.has(t.v)) throw new ExprSyntax(text);
      return { t: "name", id: t.v };
    }
    if (t.v === "(") {
      if (take(")")) return OTHER;
      const a = test();
      if (take(")")) return a;
      need(",");
      list(")");
      return OTHER;
    }
    if (t.v === "[") return list("]"), OTHER;
    throw new ExprSyntax(text);
  };
  const number = (s: string): Ast => {
    const digits = s.replace(/_/g, "");
    if (/__|_$|_[.eEjJ]|\._/.test(s) || /^0\d*[1-9]\d*$/.test(digits)) throw new ExprSyntax(text);   // 05 mag niet
    return /[jJ]$/.test(digits) ? OTHER : { t: "num", v: Number(digits) };
  };
  let a = test();
  if (at(",")) { while (take(",")) if (i < toks.length) test(); a = OTHER; }
  if (i < toks.length) throw new ExprSyntax(text);
  return a;
}

/** a // b zoals Python: 1 // 0.1 is 9, want 0.1 is net iets meer dan een tiende. */
function floorDiv(a: number, b: number): number {
  const rest = a % b, q = Math.round((a - rest) / b);
  return rest && rest < 0 !== b < 0 ? q - 1 : q;
}

const cache = new Map<string, Ast>();

/** De waarde van een uitdrukking; `value` geeft die van een naam. */
export function evalText(text: string, value: (id: string) => number): number {
  let ast = cache.get(text);
  if (!ast) {
    ast = parse(text);
    if (cache.size > 4000) cache.clear();
    cache.set(text, ast);
  }
  const zero = (b: number) => { if (b === 0) throw new ExprSyntax(text); return b; };
  const ev = (n: Ast): number => {
    if (n.t === "num") return n.v;
    if (n.t === "name") return value(n.id);
    if (n.t === "neg") return -ev(n.a);
    if (n.t === "pos") return ev(n.a);
    if (n.t !== "bin" || !"+-*//%".includes(n.op)) throw new ExprUnsupported(text);
    const a = ev(n.a), b = ev(n.b);
    switch (n.op) {
      case "+": return a + b;
      case "-": return a - b;
      case "*": return a * b;
      case "/": return a / zero(b);
      case "//": return floorDiv(a, zero(b));
      default: if (!Number.isFinite(a)) throw new ExprSyntax(text); return a % zero(b);
    }
  };
  return ev(ast);
}

/** De namen in een tekst die alleen rekent (getallen, namen, + - * / // % en haakjes); null als er iets anders in staat. */
export function sumNames(text: string): string[] | null {
  let ast: Ast;
  try { ast = parse(text); } catch (e) {
    if (e instanceof ExprSyntax) return null;
    throw e;
  }
  const names: string[] = [], walk = (n: Ast): boolean => {
    if (n.t === "name") names.push(n.id);
    if (n.t === "neg" || n.t === "pos") return walk(n.a);
    return n.t === "bin" ? ["+", "-", "*", "/", "//", "%"].includes(n.op) && walk(n.a) && walk(n.b) : n.t !== "other";
  };
  return walk(ast) ? names : null;
}
