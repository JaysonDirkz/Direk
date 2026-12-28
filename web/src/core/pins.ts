/** De pinnen van de Daisy Seed achter digital.in/out en analog.in/out: hoe ze heten, en of een patch er niet twee dingen tegelijk mee doet. */
import { GraphError, isExpr, typeOf, type GNode } from "./nodespec";
import { SPEC, type Gpio } from "./protocol";
import type { Uid } from "./py";

const pinOf: Record<string, (n: number) => number | undefined> = {
  "digital.in": (n) => n, "digital.out": (n) => n, "analog.in": (n) => SPEC.analog_pins[n], "analog.out": (n) => SPEC.dac_pins[n],
};
const mask: Record<string, keyof Gpio> = { "digital.in": "digital", "digital.out": "digital", "analog.in": "ain", "analog.out": "aout" };

/** 'D15 (A0)' voor een box die een pin gebruikt; null bij een andere box of een uitdrukking. */
export function pinName(n: GNode, nr = immOf(n)): string | null {
  const { name } = typeOf(n), pin = nr === null ? undefined : pinOf[name]?.(nr);
  if (pin === undefined) return null;
  const a = SPEC.analog_pins.indexOf(pin);
  return `D${pin}${a < 0 ? "" : ` (A${a})`}`;
}
/** Het nummer in de box (achter de ingangen), of null als het een uitdrukking is. */
function immOf(n: GNode): number | null {
  const spec = typeOf(n), a = n.args[spec.inputs.filter((i) => i.arg).length];
  return a === undefined ? spec.imm?.default ?? null : isExpr(a) || typeof a !== "number" ? null : a;
}

/** Een pin kan maar een ding tegelijk, en alleen als de firmware hem vrijgeeft (free: uit PONG; null: onbekend). imm: het uitgerekende nummer. */
export function checkPins(nodes: Iterable<[Uid, GNode, number]>, free: Gpio | null) {
  const used = new Map<number, { role: string; name: string }>();
  for (const [u, n, imm] of nodes) {
    const spec = typeOf(n), pin = pinOf[spec.name]?.(imm);
    if (pin === undefined) continue;
    const text = `${spec.name} ${imm}`, pull = spec.name === "digital.in" ? n.args[1] ?? spec.nums[0].default : "", role = `${spec.name} ${pull}`, was = used.get(pin);
    if (free && !((free[mask[spec.name]] >> imm) & 1)) throw new GraphError(`${text}: pin ${pinName(n, imm)} is niet vrij op deze Daisy (de firmware gebruikt hem zelf)`, u);
    if (was && was.role !== role) throw new GraphError(`${text}: pin ${pinName(n, imm)} is al in gebruik door ${was.name}${was.name === text ? " met een andere pull" : ""}`, u);
    used.set(pin, { role, name: text });
  }
}
