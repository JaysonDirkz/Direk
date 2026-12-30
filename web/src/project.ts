/** Waar de patch staat: een los bestand, of een projectmap met de modules als bestanden in modules/ (zie core/subfiles.ts). Het canvas leest
 *  die bestanden zonder te wachten: daarom staan ze hier in het geheugen, en kijken we elke seconde of er op schijf iets veranderde (ook een
 *  andere editor kan ze bewerken). */
import { contentHash, fileName, firstSubs, Graph, loads, markSub, SUB_DIRS, subState, subText, type SubFiles, type SubState } from "./core";

/** Wat we van de File System Access API gebruiken (staat niet volledig in de types van TypeScript). */
export interface FileHandle { kind: "file"; name: string; getFile(): Promise<File>; createWritable(): Promise<{ write(t: string): Promise<void>; close(): Promise<void> }>; isSameEntry?(o: Handle): Promise<boolean> }
export interface DirHandle {
  kind: "directory"; name: string; getFileHandle(name: string, o?: { create: boolean }): Promise<FileHandle>; getDirectoryHandle(name: string, o?: { create: boolean }): Promise<DirHandle>;
  values(): AsyncIterable<Handle>;
}
export type Handle = FileHandle | DirHandle;
export const EXT = ".direk";
export const stem = (name: string): string => (name.toLowerCase().endsWith(EXT) ? name.slice(0, -EXT.length) : name);
const isPatch = (h: Handle): h is FileHandle => h.kind === "file" && h.name.toLowerCase().endsWith(EXT);
/** null als het er niet is; een andere fout (geen toestemming) gaat door. */
const maybe = async <T>(p: Promise<T>): Promise<T | null> => { try { return await p; } catch (e) { if ((e as Error).name === "NotFoundError") return null; throw e; } };
export async function writeText(h: FileHandle, text: string) { const w = await h.createWritable(); await w.write(text); await w.close(); }
export async function patchesIn(dir: DirHandle): Promise<FileHandle[]> {
  const out: FileHandle[] = [];
  for await (const h of dir.values()) if (isPatch(h)) out.push(h);
  return out.sort((a, b) => (a.name < b.name ? -1 : 1));
}

/** De map met modules in een projectmap, of null. */
export async function modulesIn(dir: DirHandle): Promise<DirHandle | null> {
  for (const name of SUB_DIRS) { const h = await maybe(dir.getDirectoryHandle(name)); if (h) return h; }
  return null;
}

interface Kept { name: string; stamp: string; g: Graph | null }
export class Project implements SubFiles {
  file: FileHandle | null = null;                      // het bestand van de patch, als we er weer in mogen schrijven
  private subs: DirHandle | null = null;
  private kept = new Map<string, Kept>();              // naam in kleine letters: op Windows is Echo.direk hetzelfde bestand als echo.direk
  private written = new Map<string, string>();         // wat we zelf in elk bestand schreven (hash)
  private refused = new Map<string, string>();         // deze versie van het bestand wilde de gebruiker laten staan: niet steeds opnieuw vragen
  private epoch = 0;                                   // gaat omhoog als we zelf schrijven of een andere map kiezen: een lopende ronde telt dan niet meer
  version = 0;                                         // gaat omhoog als er een bestand veranderde
  get dir(): string { return this.subs?.name ?? SUB_DIRS[0]; }
  get active(): boolean { return !!this.subs; }

  read(name: string): Graph | null { return this.kept.get(fileName(name).toLowerCase())?.g ?? null; }
  wrote(name: string): string | undefined { return this.written.get(fileName(name).toLowerCase()); }
  names(): string[] { return [...this.kept.values()].filter((k) => k.g).map((k) => k.name).sort(); }

  /** Een los bestand, of niets. */
  loose(file: FileHandle | null = null) { this.use(null, file); }
  /** Een patch in map dir. Alleen met een map modules/ of (van vroeger) subpatchers/ erin (create: die komt er) is het een project. */
  async open(dir: DirHandle, file: FileHandle | null, create = false) {
    this.use(await modulesIn(dir) ?? (create ? await dir.getDirectoryHandle(SUB_DIRS[0], { create }) : null), file);
    await this.poll();
  }
  private use(subs: DirHandle | null, file: FileHandle | null) {
    this.epoch++;
    this.version++;
    for (const m of [this.kept, this.written, this.refused]) m.clear();
    [this.subs, this.file] = [subs, file];
  }

  /** Kijkt wat er op schijf veranderde. */
  async poll() {
    const { subs, epoch } = this;
    if (!subs) return;
    const now = new Map<string, Kept>();
    let changed = false;
    for (const h of await patchesIn(subs)) {
      const f = await maybe(h.getFile()), key = stem(h.name).toLowerCase();
      if (!f) continue;                                // net weggehaald
      const stamp = `${f.lastModified} ${f.size}`, was = this.kept.get(key);
      if (was?.stamp === stamp && was.name === stem(h.name)) { now.set(key, was); continue; }
      let g: Graph | null = null;
      try { g = Graph.fromDict(loads(await f.text())); } catch { /* geen geldige patch: dan is hij er voor ons niet */ }
      now.set(key, { name: stem(h.name), stamp, g });
      changed = true;
    }
    if (epoch !== this.epoch || (!changed && now.size === this.kept.size)) return;
    this.kept = now;
    this.version++;
  }

  private async write(name: string, g: Graph) {
    const file = fileName(name), text = subText(g), h = await this.subs!.getFileHandle(file + EXT, { create: true });
    await writeText(h, text);
    const f = await h.getFile();
    this.epoch++;
    this.version++;
    this.kept.set(file.toLowerCase(), { name: file, stamp: `${f.lastModified} ${f.size}`, g: Graph.fromDict(loads(text)) });
    this.written.set(file.toLowerCase(), contentHash(g));
  }
  /** Bij het opslaan van de patch: schrijft nieuwe en hier veranderde modules. Is een bestand door iets anders veranderd, dan vraagt `ask` een keer
   *  voor al die modules samen of ze overschreven mogen worden. Geeft wat niet gelijk loopt met zijn bestand. */
  async saveSubs(root: Graph, ask: (left: Map<string, SubState>) => boolean): Promise<Map<string, SubState>> {
    const left = new Map<string, SubState>(), theirs = (name: string) => contentHash(this.read(name)!);
    if (!this.subs) return left;
    await this.poll();
    for (const [name, n] of firstSubs(root)) {
      const s = subState(n, this);
      if (s === "nieuwer" || s === "beide") { left.set(name, s); continue; }
      if (s !== "ok") await this.write(name, n.sub!);
      markSub(root, name, contentHash(n.sub!));
    }
    const fresh = new Map([...left].filter(([name]) => this.refused.get(name) !== theirs(name)));
    if (!fresh.size) return left;
    const yes = ask(fresh);
    for (const name of fresh.keys()) {
      if (!yes) { this.refused.set(name, theirs(name)); continue; }
      await this.saveOne(root, name);
      left.delete(name);
    }
    return left;
  }
  /** Het bestand van deze module wordt de versie uit de patch. */
  async saveOne(root: Graph, name: string) {
    const n = firstSubs(root).get(name);
    if (!n || !this.subs) return;
    await this.write(name, n.sub!);
    markSub(root, name, contentHash(n.sub!));
  }
}
