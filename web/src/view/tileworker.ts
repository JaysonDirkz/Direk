/** De thread die de tegels tekent. Berichten: eerst het lettertype, dan wat er aan de tekening verandert (fresh: een andere patch), en per tegel een vraag. */
import { Drawing, paintTile, TILE, type Delta } from "./paint";

export type Ask = { font: ArrayBuffer } | { delta: Delta; fresh: boolean; version: number } | { layer: number; s: number; i: number; j: number };
export interface Answer { version: number; layer: number; i: number; j: number; image: ImageBitmap }

const self_ = self as unknown as { onmessage: ((e: MessageEvent<Ask>) => void) | null; postMessage(m: Answer, t: Transferable[]): void; fonts: FontFaceSet };
let drawing = new Drawing(), version = 0;
const canvas = new OffscreenCanvas(TILE, TILE), g = canvas.getContext("2d", { alpha: false, willReadFrequently: true })!;

let ready: Promise<unknown> = Promise.resolve();

function answer(data: Ask) {
  if ("font" in data) return;
  if ("delta" in data) {
    if (data.fresh) drawing = new Drawing();
    drawing.apply(data.delta);
    ({ version } = data);
  } else {
    paintTile(g, drawing, data.s, data.i, data.j);
    const { layer, i, j } = data, image = canvas.transferToImageBitmap();
    self_.postMessage({ version, layer, i, j, image }, [image]);
  }
}
self_.onmessage = ({ data }) => {
  if ("font" in data) {
    const f = new FontFace("DirekMono", data.font);
    self_.fonts.add(f);
    ready = f.load();
  }
  void ready.then(() => answer(data));                 // (geen tegel met een ander lettertype)
};
