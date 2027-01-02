// Direk: NaN en oneindig niet onthouden. Het resultaat is altijd dat van een controle per sample. Een blokkernel bekijkt eerst in een
// keer zijn hele ingang (finiteAll); is alles goed, dan hoeft zijn lus per sample niets meer na te kijken.
#pragma once
#include <stdint.h>
#include <string.h>

// PROEF: 1 = phasor, lfo en slide houden hun vorige waarde, z, een draad met blokvertraging en delay onthouden 0; 0 = geen controle
#ifndef DIREK_GUARD
#define DIREK_GUARD 1
#endif

namespace direk {

static inline uint32_t floatBits(float x) { uint32_t b; memcpy(&b, &x, 4); return b; }
static inline bool isFinite(float x) { return (floatBits(x) << 1) < 0xFF000000u; }
// x, of `other` als x NaN of oneindig is
static inline float finiteOr(float x, float other) { return !DIREK_GUARD || isFinite(x) ? x : other; }

// Alle n samples onder de grens: kFinite = niet NaN of oneindig, kModest = bovendien |x| < 2^126 (dan is ook het verschil van twee
// samples eindig). De optelling zet bit 31 zodra de exponent te groot is.
static constexpr uint32_t kFinite = 0x00800000u, kModest = 0x01000000u, kUsable = 0x34800000u;   // kUsable: |x| < 2^24 (16,7 miljoen)
#if defined(__GNUC__)
__attribute__((noinline))                            // een keer in het geheugen; een aanroep per blok is goedkoop
#endif
inline bool finiteAll(const float* p, uint32_t n, uint32_t limit = kFinite) {
  uint32_t bad = 0, s = 0;
  for (; s + 4 <= n; s += 4) {                       // met de hand uitgerold: gcc doet het hier niet
    const uint32_t a = floatBits(p[s]), b = floatBits(p[s + 1]), c = floatBits(p[s + 2]), d = floatBits(p[s + 3]);
    bad |= ((a & 0x7FFFFFFFu) + limit) | ((b & 0x7FFFFFFFu) + limit) | ((c & 0x7FFFFFFFu) + limit) | ((d & 0x7FFFFFFFu) + limit);
  }
  for (; s < n; s++) bad |= (floatBits(p[s]) & 0x7FFFFFFFu) + limit;
  return (bad >> 31) == 0;
}
static inline bool isUsable(float x) { return (floatBits(x) << 1) < 0x97000000u; }
static inline bool isModest(float x) { return (floatBits(x) << 1) < 0xFE000000u; }
// p zelf als alles eindig is, anders een kopie in tmp met 0 op de foute plekken
inline const float* finiteIn(const float* p, uint32_t n, float* tmp) {
  if (!DIREK_GUARD || (n == 1 ? isFinite(*p) : finiteAll(p, n))) return p;
  for (uint32_t s = 0; s < n; s++) tmp[s] = finiteOr(p[s], 0.0f);
  return tmp;
}

}  // namespace direk
