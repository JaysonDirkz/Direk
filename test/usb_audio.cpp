// Proef voor targets/daisy/platform/UsbAudioParts.h zonder hardware (test_usb_audio.py bouwt en leest hem):
//   desc <in> <uit> <rate>         de descriptors in hex
//   sim <in> <uit> <rate> <blok> <ppm> <last%> <s>   de audioklok loopt <ppm> anders dan die van de computer; het blok rekent <last>% van zijn duur.
//                                  Print: gaten na 5 s, gaten totaal, samples die niet op hun voorganger volgen (heen, terug), kleinste en
//                                  grootste vulling van beide ringen na 5 s, bijstelling in ppm
//   conv                           float -> int16
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include "../targets/daisy/platform/UsbAudioParts.h"
using namespace direk;

static int sim(uint32_t in, uint32_t out, uint32_t rate, uint32_t block, double ppm, double load, double secs) {
  static int16_t mem[UsbRing::kFrames * kUsbAudioCh];
  UsbRing a, b; UsbClock clk;
  clk.fpm = rate / 1000;
  a.reset(mem, in, clk.fpm + block + 16); b.reset(mem + UsbRing::kFrames * in, out, clk.fpm + block * 3 / 2 + 16);
  const uint32_t fpm = clk.fpm;
  double tAudio = 0.00037, tEnd = -1, tUsb = 0, trim = 0;         // volgende blok, einde van het blok dat rekent, volgende SOF
  uint32_t frames = 0, fn = 2040, sent = 0, made = 0; double stamp = 0;
  uint32_t early = 0; long jumpA = 0, jumpB = 0; int lastA = -1, lastB = -1;
  uint32_t lo[2] = {9999, 9999}, hi[2] = {0, 0};
  static float buf[kUsbAudioCh][128]; float* d[kUsbAudioCh]; const float* s[kUsbAudioCh];
  static int16_t pkt[48 * kUsbAudioCh];
  for (uint32_t c = 0; c < kUsbAudioCh; c++) { d[c] = buf[c]; s[c] = buf[c]; }
  auto count = [](uint32_t k) { return (int)(k % 30000) + 1; };                      // een oplopend getal als geluid; 0 = stilte
  bool warm = false;
  while (tUsb < secs) {
    if (!warm && tUsb > 5) { warm = true; early = a.lost + b.lost; }
    if (tEnd >= 0 && tEnd <= tUsb && tEnd <= tAudio) {                               // blok klaar: terug naar de computer
      if (out) { for (uint32_t c = 0; c < out; c++) for (uint32_t i = 0; i < block; i++) buf[c][i] = (count(made + i) + (c ? 1 : 0)) / 32768.0f; made += block; b.put(s, block); }
      tEnd = -1;
    } else if (tAudio <= tUsb) {
      frames += block; stamp = tAudio;
      if (in && a.ready(block)) {
        a.get(d, block);
        for (uint32_t i = 0; i < block; i++) {
          const int v = (int)lrintf(buf[0][i] * 32768.0f);
          for (uint32_t c = 1; c < in; c++) if ((int)lrintf(buf[c][i] * 32768.0f) != v + 1) jumpA += 1000000;   // kanalen door elkaar
          if (warm && lastA > 0 && v != lastA % 30000 + 1) jumpA++;
          lastA = v;
        }
      }
      if (warm && in) { const uint32_t f = a.w - a.r + block; if (f < lo[0]) lo[0] = f; if (f > hi[0]) hi[0] = f; }
      const double len = block / (rate * (1 + (ppm + trim) * 1e-6));
      tEnd = tAudio + len * load / 100; tAudio += len;
    } else {                                                                         // SOF: een pakket heen, een terug
      double frac = (tUsb - stamp) * rate; if (frac > block) frac = block;
      trim = clk.step(fn & 0x7FF, frames, (float)frac, false); fn++;
      if (in) { for (uint32_t i = 0; i < fpm; i++) for (uint32_t c = 0; c < in; c++) pkt[i * in + c] = (int16_t)(count(sent + i) + (c ? 1 : 0)); sent += fpm; a.put(pkt, fpm); }
      if (out) {
        if (warm) { const uint32_t f = b.w - b.r; if (f < lo[1]) lo[1] = f; if (f > hi[1]) hi[1] = f; }
        if (b.ready(fpm)) {
          b.get(pkt, fpm);
          for (uint32_t i = 0; i < fpm; i++) {
            const int v = pkt[i * out];
            for (uint32_t c = 1; c < out; c++) if (pkt[i * out + c] != v + 1) jumpB += 1000000;
            if (warm && lastB > 0 && v != lastB % 30000 + 1) jumpB++;
            lastB = v;
          }
        }
      }
      tUsb += 0.001;
    }
  }
  printf("%u %u %ld %ld %u %u %u %u %.2f\n", (unsigned)(a.lost + b.lost - early), (unsigned)(a.lost + b.lost), jumpA, jumpB, lo[0], hi[0], lo[1], hi[1], clk.ppm);
  return 0;
}

int main(int argc, char** argv) {
  auto n = [&](int k) { return argc > k ? atof(argv[k]) : 0.0; };
  if (!strcmp(argv[1], "desc")) {
    uint8_t d[kUsbAudioDesc + 64], k = 0;
    const uint32_t len = usbAudioDesc(d, 3, 4, 5, (uint32_t)n(2), (uint32_t)n(3), (uint32_t)n(4), &k);
    printf("%d %d ", k, len <= kUsbAudioDesc);
    for (uint32_t i = 0; i < len; i++) printf("%02x", d[i]);
    printf("\n");
    return 0;
  }
  if (!strcmp(argv[1], "conv")) {
    for (float x : {0.0f, 0.5f, -0.5f, 1.0f, -1.0f, 7.0f, -7.0f, 1e30f, -1e30f, INFINITY, -INFINITY, NAN}) printf("%d ", UsbRing::toInt(x));
    printf("\n");
    return 0;
  }
  return sim((uint32_t)n(2), (uint32_t)n(3), (uint32_t)n(4), (uint32_t)n(5), n(6), n(7), n(8));
}
