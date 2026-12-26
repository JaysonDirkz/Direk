// Direk: de DaisySP-objecten van Electrosmith als nodes (intern, gebruikt door Engine.cpp).
//
// Aanzetten: compileer core/EngineDaisySP.cpp mee, link DaisySP (libDaisy-Makefile: DAISYSP_DIR) en zet -DDIREK_DAISYSP
// (libDaisy: C_DEFS += -DDIREK_DAISYSP). Zonder DIREK_DAISYSP is dit bestand leeg en meldt de firmware de DaisySP-nodes niet
// in PONG; de editor weigert ze dan.
//
// Geheugen: elk object staat in de pool van Engine, op het adres in zijn instructie; de editor maakt die indeling (met de
// groottes die de MCU in PONG meldt, zie size()). Bij een PROG_COMMIT wordt een object dat nog niet (met hetzelfde type, op
// hetzelfde adres en met dezelfde buffer) in het draaiende programma zat in de hoofdlus gestart; de rest houdt zijn toestand.
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "direk_types.h"

namespace direk {
namespace dsp {

struct Buf {                 // de buffer van een looper/granular (nullptr/0 = geen buffer)
  float* mem;
  uint32_t size;
};

uint32_t size(uint8_t op);                                            // bytes per instantie (veelvoud van 8)
void init(uint8_t op, void* obj, float sampleRate, Buf buf);          // bouwt (placement-new) en start een instantie in `obj`
void process(uint8_t op, void* obj, const float* in, float* out);     // een sample: DIREK_NIN[op] ingangen, DIREK_NOUT[op] uitgangen
// n samples (blokuitvoering): ingang k leest in[k][s * step[k]] (step 0 = een cel, 1 = een tijdelijke buffer); de uitgangen gaan
// elke sample naar out[0..DIREK_NOUT-1] (de cellen) en, als ob niet nullptr is, naar ob[k * DIREK_BLOCK_MAX + s]
void processBlock(uint8_t op, void* obj, const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n);
// De samplerate waarop de volgende process()/processBlock() draait: rate = deel van de samplerate van init() (<= 1), up = 1 / rate.
// Elk object zet bij zijn volgende aanroep zijn frequenties (x up) en tijden (x rate) opnieuw; zijn toestand blijft.
void setRate(float rate, float up);
// delay in een lus (delay.rd + delay.wr op hetzelfde object): delay.wr schrijft in + fb * y (zoals delay zelf)
void delayWrite(void* obj, float in, float fb, float y);
// delay.wr over een blok: ingangen als pointer + stap (0 = vast)
void delayWriteBlock(void* obj, const float* in, uint32_t si, const float* fb, uint32_t sf, const float* y, uint32_t sy, uint32_t n);
// het gehele deel van de vertraging die delay.rd bij deze time-ingang gebruikt (1..95999): zoveel samples mag een stuk hooguit zijn
uint32_t delaySamples(float time);

}  // namespace dsp
}  // namespace direk
