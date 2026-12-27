// De Daisy van de touchscreen-simulator: de echte Engine en Host (core/) op de PC. sim.py bouwt en start dit, en geeft de tijd aan.
// Zonder threads: niet elke g++ voor Windows kent die.
// stdin:   F <hex>  bytes van de editor (het programma, en de meta-ruimte met de layout);  M <hex>  MIDI van het scherm;  T <n>  reken n blokken van 1 ms
// stdout:  M <hex>  MIDI naar het scherm;  .  de blokken van T zijn klaar
// De MIDI-poort is zo traag als een echte: 3125 bytes per seconde in elke richting.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
#include "Engine.h"
#include "Host.h"

static constexpr size_t kBlock = 48;                 // 1 ms

struct SlowPort : direk::MidiPort {
  std::deque<uint8_t> in, out;
  float inCredit = 0, outCredit = 0;
  void tick() {                                       // een keer per blok
    const float per = 3.125f;
    inCredit = inCredit + per > 6 ? 6 : inCredit + per;
    outCredit = outCredit + per > 6 ? 6 : outCredit + per;
  }
  size_t read(uint8_t* b, size_t cap) override {
    size_t n = 0;
    while (n < cap && !in.empty() && inCredit >= 1) { b[n++] = in.front(); in.pop_front(); inCredit -= 1; }
    return n;
  }
  size_t room() override { return out.size() < 1023 ? 1023 - out.size() : 0; }
  void write(const uint8_t* b, size_t n) override { out.insert(out.end(), b, b + n); }
  void flush() override {
    std::string s;
    char h[3];
    while (!out.empty() && outCredit >= 1) { snprintf(h, sizeof h, "%02x", out.front()); s += h; out.pop_front(); outCredit -= 1; }
    if (!s.empty()) printf("M %s\n", s.c_str());
  }
};

static direk::Engine graph;
static direk::Host host(graph);
static SlowPort port;
static bool dropTx(const uint8_t*, size_t, void*) { return true; }      // er luistert geen editor

int main() {
  graph.init(48000.0f);
  graph.setWriter(dropTx);
  host.setMidi(&port);
  static float inBuf[direk::kAudioIn][kBlock], outBuf[direk::kAudioOut][kBlock];
  const float* in[direk::kAllIn] = {};                // de rest is USB-audio: die is er hier niet
  float* out[direk::kAllOut] = {};
  for (int c = 0; c < direk::kAudioIn; c++) in[c] = inBuf[c];
  for (int c = 0; c < direk::kAudioOut; c++) out[c] = outBuf[c];
  uint32_t ms = 0;
  std::string line;
  int c;
  while ((c = getchar()) != EOF) {
    if (c != '\n') { line += (char)c; continue; }
    if (!line.empty() && line[0] == 'T') {
      for (int n = atoi(line.c_str() + 1); n > 0; n--) {
        port.tick();
        host.audio(in, out, kBlock);
        host.loop(ms++);
      }
      puts(".");
      fflush(stdout);
    } else {
      for (size_t i = 2; i + 1 < line.size(); i += 2) {
        unsigned v;
        if (sscanf(line.c_str() + i, "%2x", &v) != 1) break;
        if (line[0] == 'M') port.in.push_back((uint8_t)v);
        else graph.feed((uint8_t)v);
      }
    }
    line.clear();
  }
  return 0;
}
