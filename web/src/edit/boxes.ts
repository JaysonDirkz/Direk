/** Wat je in een box typt lezen, en de keuzelijst daarbij. */
import {
  notHere, argNames, argSlots, boxFromText, canLabel, closeMatches, COMMENT, countError, evalExpr, GraphError, IO, isExpr, LOOKUP, macroError, maxArgs, mcArgsError, mcRole, named, pyParse, splitArgs, strsError,
  SYSEX_TEXT, TextError, type Arg, type Env, type Spec,
} from "../core";

/** De tekst in de box klopt niet; de melding is voor de gebruiker. */
export class BoxTextError extends Error {}

const PORT_WORDS: Record<string, string> = { in: "inlet", inlet: "inlet", out: "outlet", outlet: "outlet" };
/** Nooit een parameternaam. */
export const FREE_NOT = new Set(["in", "out", "blk", "sub", "module", "for", "return", "if", "param", "loop", "comment"]);
const IDENT = /^[\p{L}_][\p{L}\p{N}_]*$/u, EXPR_TOKEN = /^[A-Za-z_0-9.+*/%()-]+$/;
export const isIdent = (w: string): boolean => IDENT.test(w);
export const words = (t: string): string[] => t.split(/\s+/).filter(Boolean);
const own = <T>(o: Record<string, T>, k: string): T | undefined => (Object.hasOwn(o, k) ? o[k] : undefined);
/** Een gewoon getal, of null (ook bij inf en nan). */
const number = (t: string): number | null => { const v = pyParse(t); return v !== null && Number.isFinite(v) ? v : null; };

/** Haalt de eigen naam achteraan van de tekst af: 'audio.in 2 gitaar links' -> ['audio.in 2', 'gitaar links']. Hij begint bij het eerste woord dat
 *  geen getal of bekende naam (`known`: parameters, loopvariabelen) is; tussen aanhalingstekens mag alles. Zijn alle argumenten al gegeven,
 *  dan is ook een bekende naam de eigen naam: 'knob 10 400 2 0.1 bpm' met een parameter bpm. */
export function splitLabel(text: string, known: readonly string[]): [text: string, label: string | null] {
  const st = text.trim(), m = /^([^\s(]+)\s*/.exec(st), spec = m && LOOKUP.get(m[1].toLowerCase()), whole: [string, null] = [st, null];
  if (!m || !spec || !canLabel(spec)) return whole;
  const cut = (at: number): [string, string | null] => [st.slice(0, at).trim(), words(st.slice(at).replaceAll('"', "")).join(" ") || null];
  if (st[m[0].length] === "(") {                       // audio.in(2) gitaar
    let depth = 0, at = m[0].length;
    do depth += st[at] === "(" ? 1 : st[at] === ")" ? -1 : 0; while (depth && ++at < st.length);
    return /^\s*["\p{L}_]/u.test(st.slice(at + 1)) ? cut(at + 1) : whole;
  }
  let given = 0;
  for (const w of st.slice(m[0].length).matchAll(/\S+/g)) {
    const full = given++ >= maxArgs(spec);
    const names = /^["\p{L}_]/u.test(w[0]) ? w[0].match(/[\p{L}_][\p{L}\p{N}_]*/gu) ?? [] : null;
    if (!names || (w[0][0] !== '"' && (/[+*/%()=]/.test(w[0]) || (!full && names.every((k) => known.includes(k)))))) continue;
    return cut(m[0].length + w.index);
  }
  return whole;
}

/** 'clip 0 0.5' -> [node, [0, 0.5]]. Met haakjes is het een expressie (zie boxFromText). loopvars: de namen die hier een waarde hebben. */
export function parseBoxText(text: string, loopvars: readonly string[] = []): [Spec, Arg[]] {
  const st = text.trim(), w = words(st.replaceAll(",", ".")), first = (w[0] ?? "").toLowerCase();
  if (w.length === 2 && (first === "module" || first === "sub") && isIdent(w[1])) return [named("module"), [w[1]]];        // (sub of sub 3 blijft aftrekken)
  if (first === "module") throw new BoxTextError("module: geef een naam, bijv. module echo");
  const port = own(PORT_WORDS, first);
  if (port && !st.includes("(")) {                     // [in 0], [in 0 naam], [out 1]
    const nrs = w.slice(1).map(pyParse).filter((v) => v !== null), names = w.slice(1).filter((x) => pyParse(x) === null);
    if (nrs.length > 1 || names.length > 1 || nrs.some((v) => !Number.isInteger(v) || v < 0))
      throw new BoxTextError(`${w[0]}: een nummer (0, 1, ...) en eventueel een naam, bijv. ${w[0]} 0 mix`);
    return [named(port), [...names, ...nrs]];
  }
  if (/[(\n]/.test(st) && !st.startsWith("//") && !["comment", "for", "loop"].includes(st.toLowerCase().split(" ")[0])) {
    try { return boxFromText(st, loopvars); } catch (e) {
      if (e instanceof TextError) throw new BoxTextError(e.text);
      throw e;
    }
  }
  const [spec, args] = parseOwn(text, loopvars);
  if (spec.kind === "expr") throw new BoxTextError("typ een expressie met haakjes, bijv. wrap(audio.in(0) + 5)");
  return [spec, args];
}

/** De gewone notatie: naam en argumenten met spaties ('clip 0 0.5', 'for i 0 8', '0.5'). */
function parseOwn(text: string, loopvars: readonly string[]): [Spec, Arg[]] {
  const st = text.trim();
  if (st.startsWith("//") || st.toLowerCase().split(" ")[0] === "comment") {
    const rest = words(st.slice(st.startsWith("//") ? 2 : 7)).join(" ");
    return [COMMENT, rest ? [rest] : []];
  }
  const tokens = words(text.replaceAll(",", "."));     // decimale komma mag ook
  if (!tokens.length) throw new BoxTextError("lege tekst");
  const num = number(tokens[0]);
  if (num !== null) {                                  // een los getal is een constante
    if (tokens.length > 1) throw new BoxTextError(`na het getal ${tokens[0]} mag niets meer staan`);
    return [named("const"), [num]];
  }
  const spec = LOOKUP.get(tokens[0].toLowerCase());
  if (!spec) {
    const close = closeMatches(tokens[0].toLowerCase(), LOOKUP.keys());
    throw new BoxTextError(`onbekende node '${tokens[0]}'${close.length ? ` - bedoel je: ${close.join(", ")}?` : ""}`);
  }
  if (spec === SYSEX_TEXT) throw new BoxTextError('midi.sysexout: met haakjes, bijv. midi.sysexout("abc", , 65) (een lege plek is een ingang)');
  if (spec.kind === "if" && (tokens.length > 2 || tokens.slice(1).some((t) => number(t) !== null)))
    throw new BoxTextError("if heeft alleen een naam (mag ook weg); de voorwaarde is zijn eerste ingang. Kiezen tussen twee waarden is ? a b");
  const { name } = spec, args: Arg[] = [];
  let rest = tokens.slice(1);
  if (spec.strs.length) {                              // leidende woorden: buffernaam, modus
    let k = 0;
    while (k < rest.length && k < spec.strs.length && number(rest[k]) === null) args.push(rest[k++]);
    rest = rest.slice(k);
  }
  for (const t of rest) {
    const v = number(t);
    if (v !== null) { args.push(v); continue; }
    const names = t.match(/[A-Za-z_][A-Za-z0-9_]*/g) ?? [];
    if (loopvars.length && names.length && names.every((n) => loopvars.includes(n)) && EXPR_TOKEN.test(t)) {
      try { evalExpr(t, new Map(loopvars.map((k) => [k, 0])) as Env); } catch (e) {
        if (e instanceof GraphError) throw new BoxTextError(e.message);
        throw e;
      }
      args.push({ expr: t });
      continue;
    }
    throw new BoxTextError(`'${t}' is geen getal${names.length && loopvars.length ? ` (namen hier: ${loopvars.join(", ")})` : ""}`);
  }
  const m = maxArgs(spec), slots = argSlots(spec), check = (err: string | null) => { if (err) throw new BoxTextError(err); };
  if (spec.strs.length) {
    const [given, nums] = splitArgs(args);
    if (given.length) check(strsError(spec, given));   // een ontbrekende naam meldt de compiler op de box zelf
    if (nums.length > m - spec.strs.length) throw new BoxTextError(`${name}: te veel getallen`);
  }
  if (mcRole(spec)) check(mcArgsError(spec, args, true));
  check(countError(spec, args));
  if (spec.kind === "macro") check(macroError(spec, args, true));
  if (args.length > m) {
    const extra = args[m], word = isExpr(extra) ? extra.expr : String(extra), why = `'${word}' is er een te veel${isExpr(extra) ? " (een parameter of loopvariabele met die naam telt als waarde)" : ""}`;
    throw new BoxTextError(m ? `${name} heeft hoogstens ${m} argument${m === 1 ? "" : "en"}; ${why}` : `${name} heeft geen argumenten; ${why}`);
  }
  if (spec.imm && args.length > slots.length && !isExpr(args[slots.length])) {
    const v = args[slots.length] as number, count = IO[spec.imm.io];
    if (!Number.isInteger(v) || v < 0 || v >= count) throw new BoxTextError(`${name}: nummer moet 0 t/m ${count - 1} zijn`);
  }
  return [spec, args];
}

const lower = (l: string[]) => l.map((x) => x.toLowerCase());
/** Is `word` alleen een oude naam van een node (metro voor dsy.metro)? Die verliest van een module met die naam. */
export function legacyOnly(word: string): boolean {
  const w = word.toLowerCase(), spec = LOOKUP.get(w);
  return !!spec && lower(spec.legacy).includes(w) && w !== spec.name.toLowerCase() && !lower(spec.aliases).includes(w);
}

export type Suggestion = [name: string, args: string, doc: string];
/** De keuzelijst zolang je de naam nog typt. subs: de namen van modules in deze patch; die komen eerst. */
export function suggestions(text: string, subs: string[] = [], limit = 8): Suggestion[] {
  const t = text.trim().toLowerCase();
  if (!t || text.trimStart().includes(" ") || number(t.replaceAll(",", ".")) !== null) return [];
  const mine = subs.filter((s) => s.toLowerCase().startsWith(t) && (!LOOKUP.has(s.toLowerCase()) || legacyOnly(s))).map((s): Suggestion => [s, "", "module"]);
  if (mine.length) return [...mine, ...suggestions(text, [], limit).filter((x) => !mine.some((o) => o[0] === x[0]))].slice(0, limit);
  const shown = [...LOOKUP].filter(([k, s]) => !lower(s.legacy).includes(k) && s.kind !== "expr" && !notHere(s)).map(([k]) => k), some = (f: (k: string) => boolean) => { const l = shown.filter(f); return l.length ? l : null; };
  const best = new Map<number, string>();
  for (const k of some((x) => x.startsWith(t)) ?? some((x) => x.includes(t)) ?? closeMatches(t, shown, limit, 0.6)) {
    const spec = LOOKUP.get(k)!, name = spec.name.toLowerCase(), cur = best.get(spec.id);
    if (cur === undefined || k === name || (cur !== name && k.length < cur.length)) best.set(spec.id, k);
  }
  return [...best.values()].sort((a, b) => Number(a !== t) - Number(b !== t) || a.length - b.length || (a < b ? -1 : 1)).slice(0, limit)
    .map((k) => { const s = LOOKUP.get(k)!; return [k, argNames(s).join(" "), s.doc ?? ""]; });
}
