// USB-audio (USB Audio Class 1.0, zonder driver), het deel dat niets van de hardware weet: de ringbuffers tussen USB en de
// audio-callback, de klokregeling en de descriptors. Alleen een header; test/test_usb_audio.py draait hem op de pc.
// DaisyUsbAudio.h sluit het aan. Namen gezien vanuit de patch: `in` = van de computer naar usb.in, `out` = van usb.out naar de computer.
#pragma once
#include <stdint.h>
#include <string.h>

namespace direk {

constexpr uint32_t kUsbAudioCh = 8;              // kanalen samen (in + uit): meer past er niet op 48 kHz naast de rest

// Een ring van int16-frames. Een kant schrijft (alleen w), de andere leest (alleen r); w en r tellen door. De lezer begint pas als er
// `target` frames liggen en houdt het daar in de buurt; na een gat begint hij opnieuw.
struct UsbRing {
  static constexpr uint32_t kFrames = 512;       // macht van 2
  int16_t* mem = nullptr;
  uint32_t ch = 0, target = 0;
  volatile uint32_t w = 0, r = 0;
  volatile uint32_t lost = 0;                    // gaten terwijl er geluid liep
  bool primed = false;                           // van de lezer

  void reset(int16_t* m, uint32_t channels, uint32_t frames) { mem = m; ch = channels; target = frames; w = r = 0; primed = false; }

  // ---- schrijver: wat niet past valt weg ----
  uint32_t room(uint32_t n) const { const uint32_t free = kFrames - (w - r); return n < free ? n : free; }
  void put(const int16_t* src, uint32_t n) {
    n = room(n);
    for (uint32_t i = 0; i < n; i++) memcpy(at(w + i), src + i * ch, ch * sizeof(int16_t));
    done(w, n);
  }
  void put(const float* const* src, uint32_t n) {
    n = room(n);
    for (uint32_t c = 0; c < ch; c++) {
      const float* const x = src[c];
      for (uint32_t i = 0; i < n; i++) at(w + i)[c] = toInt(x[i]);
    }
    done(w, n);
  }

  // ---- lezer: false = er is (nog) niets, de aanroeper geeft dan stilte ----
  bool ready(uint32_t n) {
    uint32_t fill = w - r;
    if (fill > target + 128) { r = w - target; fill = w - r; }          // te veel: vooruit springen
    if (!primed && fill >= target) primed = true;
    if (!primed) return false;
    if (fill >= n) return true;
    primed = false; lost = lost + 1;
    return false;
  }
  void get(int16_t* dst, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) memcpy(dst + i * ch, at(r + i), ch * sizeof(int16_t));
    done(r, n);
  }
  void get(float* const* dst, uint32_t n) {
    for (uint32_t c = 0; c < ch; c++)
      for (uint32_t i = 0; i < n; i++) dst[c][i] = at(r + i)[c] * (1.0f / 32768.0f);
    done(r, n);
  }
  void drop() { r = w; primed = false; }         // alles weg: de stroom begint opnieuw

  static int16_t toInt(float x) {
    x *= 32768.0f;
    return x >= 32767.0f ? 32767 : x > -32768.0f ? (int16_t)x : x <= -32768.0f ? -32768 : 0;    // NaN: 0
  }

 private:
  int16_t* at(uint32_t k) const { return mem + (k & (kFrames - 1)) * ch; }
  static void done(volatile uint32_t& p, uint32_t n) {
#if defined(__arm__)
    __asm volatile("dmb" ::: "memory");          // eerst de samples, dan de teller
#endif
    p = p + n;
  }
};

// Houdt de audioklok gelijk met die van de computer: de fout in frames tussen wat de audio en wat USB (1000 pakketten per seconde) deed
// -> hoeveel ppm de klok bijgesteld moet worden. Zo blijven de ringen vanzelf op hun plek, zonder samples weg te laten of te herhalen.
struct UsbClock {
  static constexpr float kKp = 36.0f, kKi = 33.0f, kMaxPpm = 290.0f;   // op 48 kHz: ongeveer 0,2 Hz bandbreedte, demping 0,7
  uint32_t fpm = 0;                              // frames per ms (48 op 48 kHz)
  bool have = false;
  uint32_t lastFn = 0, ms = 0, at = 0;
  float frac0 = 0, integ = 0, err = 0, ppm = 0;

  // Elke ms (SOF): fn = framenummer van USB (11 bits), af + frac = frames die de audio nu heeft gedaan, gap = er zat een pauze voor.
  float step(uint32_t fn, uint32_t af, float frac, bool gap) {
    if (!have || gap) { have = true; ms = 0; at = af; frac0 = frac; lastFn = fn; return ppm; }
    ms += (fn - lastFn) & 0x7FF; lastFn = fn;
    err = ((float)(int32_t)(af - ms * fpm - at) + frac - frac0) * 48.0f / (float)fpm;
    if (err > 200.0f || err < -200.0f) { have = false; return ppm; }    // te ver weg: opnieuw beginnen
    integ = lim(integ - kKi * err * 0.001f);
    return ppm = lim(integ - kKp * err);
  }
  static float lim(float x) { return x > kMaxPpm ? kMaxPpm : x < -kMaxPpm ? -kMaxPpm : x; }
};

// Welke indelingen er kunnen: samen precies 8, even aantallen (Windows weigert oneven), of niets
inline bool usbLayoutOk(uint32_t in, uint32_t out) { return (!in && !out) || (in + out == kUsbAudioCh && !(in & 1)); }

// De interfaces voor audio, vanaf nummer `itf`: besturing, dan per richting een met de stroom. Geeft het aantal bytes (hooguit
// kUsbAudioDesc); *n = aantal interfaces. ep: het nummer van de endpoints (OUT ep en IN 0x80 | ep). str: naam (string-index).
constexpr uint32_t kUsbAudioDesc = 8 + 9 + 10 + 2 * (12 + 9) + 2 * (9 + 9 + 7 + 11 + 9 + 7);
inline uint32_t usbAudioDesc(uint8_t* d, uint8_t itf, uint8_t ep, uint8_t str, uint32_t in, uint32_t out, uint32_t rate, uint8_t* n) {
  uint8_t* p = d;
  auto put = [&p](const uint8_t* b, uint32_t len) { memcpy(p, b, len); p += len; };
#define DIREK_D(...) do { const uint8_t b[] = {__VA_ARGS__}; put(b, sizeof b); } while (0)
  const uint8_t streams = (uint8_t)((in ? 1 : 0) + (out ? 1 : 0));
  const uint8_t hdr = (uint8_t)(8 + streams), ac = (uint8_t)(hdr + 21 * streams);
  const uint8_t inItf = (uint8_t)(itf + 1), outItf = (uint8_t)(itf + (in ? 2 : 1));
  *n = (uint8_t)(1 + streams);
  DIREK_D(8, 0x0B, itf, *n, 0x01, 0x01, 0x00, str);                     // deze interfaces horen bij elkaar
  DIREK_D(9, 0x04, itf, 0, 0, 0x01, 0x01, 0x00, str);                   // besturing
  if (streams == 2) DIREK_D(10, 0x24, 0x01, 0x00, 0x01, ac, 0, 2, inItf, outItf);
  else DIREK_D(9, 0x24, 0x01, 0x00, 0x01, ac, 0, 1, (uint8_t)(itf + 1));
  if (in) {
    const uint16_t pos = in == 2 ? 0x0003 : in == 4 ? 0x0033 : in == 6 ? 0x003F : 0x063F;   // luidsprekerplekken die Windows kent
    DIREK_D(12, 0x24, 0x02, 1, 0x01, 0x01, 0, (uint8_t)in, (uint8_t)pos, (uint8_t)(pos >> 8), 0, 0);   // van USB ...
    DIREK_D(9, 0x24, 0x03, 2, 0x01, 0x03, 0, 1, 0);                                         // ... naar "luidsprekers"
  }
  if (out) {                                                            // "lijn": als microfoon gaf Windows alleen stilte
    DIREK_D(12, 0x24, 0x02, 3, 0x03, 0x06, 0, (uint8_t)out, 0, 0, 0, 0);
    DIREK_D(9, 0x24, 0x03, 4, 0x01, 0x01, 0, 3, 0);
  }
  auto stream = [&](uint8_t i, uint8_t term, uint32_t ch, uint8_t addr) {
    const uint32_t bytes = rate / 1000 * ch * 2;
    DIREK_D(9, 0x04, i, 0, 0, 0x01, 0x02, 0x00, 0);                     // stand 0: stil, kost geen USB-tijd
    DIREK_D(9, 0x04, i, 1, 1, 0x01, 0x02, 0x00, 0);
    DIREK_D(7, 0x24, 0x01, term, 1, 0x01, 0x00);
    DIREK_D(11, 0x24, 0x02, 0x01, (uint8_t)ch, 2, 16, 1, (uint8_t)rate, (uint8_t)(rate >> 8), (uint8_t)(rate >> 16));
    DIREK_D(9, 0x05, addr, 0x0D, (uint8_t)bytes, (uint8_t)(bytes >> 8), 1, 0, 0);   // isochroon, synchroon
    DIREK_D(7, 0x25, 0x01, 0, 0, 0, 0);
  };
  if (in) stream(inItf, 1, in, ep);
  if (out) stream(outItf, 4, out, (uint8_t)(0x80 | ep));
#undef DIREK_D
  return (uint32_t)(p - d);
}

}  // namespace direk
