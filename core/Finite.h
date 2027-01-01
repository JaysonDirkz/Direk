// Direk: NaN en oneindig niet onthouden. Alleen wat een box bewaart wordt nagekeken, bij elke sample.
#pragma once
#include <float.h>
#include <math.h>

// PROEF: NaN en oneindig nooit onthouden. 0 = geen controle, 1 = naar 0, 2 = phasor, lfo en slide houden hun vorige waarde (z en delay: 0)
#ifndef DIREK_GUARD
#define DIREK_GUARD 2
#endif

namespace direk {

// x, of `other` als x NaN of oneindig is
static inline float finiteOr(float x, float other) { return fabsf(x) <= FLT_MAX ? x : other; }
// wat een z, een draad met blokvertraging of een delay onthoudt
static inline float stored(float x) { return DIREK_GUARD ? finiteOr(x, 0.0f) : x; }
// De fase (al tussen 0 en 1) en de correctie na een stap: is de stap NaN of oneindig, dan is de fase NaN
static inline void keepPhase(float& t, float& c, float ph, float c0) {
  if (DIREK_GUARD == 0) return;
  const bool good = t <= 1.0f;
  t = good ? t : (DIREK_GUARD == 2 ? ph : 0.0f);
  c = good ? c : (DIREK_GUARD == 2 ? c0 : 0.0f);
}

}  // namespace direk
