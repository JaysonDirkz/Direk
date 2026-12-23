// De Daisy van de touchscreen-simulator: de echte Engine en Host (core/), in echte tijd op de PC. sim.py bouwt en start dit.
// stdin:   F <hex>  bytes van de editor (het programma);  M <hex>  MIDI van het scherm
// stdout:  R  (klaar om te beginnen);  M <hex>  MIDI naar het scherm
// De MIDI-poort is zo traag als een echte: 3125 bytes per seconde in elke richting.
#include <chrono>
#include <cstdio>
#include <cstring>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <atomic>
#include "Engine.h"
#include "Host.h"

static constexpr size_t kBlock = 48;                 // 1 ms

struct SlowPort : direk::MidiPort {
  std::mutex mx;
  std::deque<uint8_t> in, out;
  float inCredit = 0, outCredit = 0;
  void tick() {                                       // een keer per blok
    const float per = 3.125f;
    inCredit = inCredit + per > 6 ? 6 : inCredit + per;
    outCredit = outCredit + per > 6 ? 6 : outCredit + per;
  }
  size_t read(uint8_t* b, size_t cap) override {
    std::lock_guard<std::mutex> l(mx);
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
    if (!s.empty()) { printf("M %s\n", s.c_str()); fflush(stdout); }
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
  std::mutex feedMx;
  std::deque<uint8_t> feed;
  std::atomic<bool> stop{false};
  std::thread reader([&] {
    std::string line;
    int c;
    auto handle = [&] {
      if (line.size() < 3) return;
      const bool midi = line[0] == 'M';
      std::lock_guard<std::mutex> l(midi ? port.mx : feedMx);
      std::deque<uint8_t>& q = midi ? port.in : feed;
      for (size_t i = 2; i + 1 < line.size(); i += 2) {
        unsigned v;
        if (sscanf(line.c_str() + i, "%2x", &v) != 1) break;
        q.push_back((uint8_t)v);
      }
    };
    while ((c = getchar()) != EOF) { if (c == '\n') { handle(); line.clear(); } else line += (char)c; }
    stop = true;
  });
  puts("R");
  fflush(stdout);
  static float inBuf[direk::kAudioIn][kBlock], outBuf[direk::kAudioOut][kBlock];
  const float* in[direk::kAudioIn];
  float* out[direk::kAudioOut];
  for (int c = 0; c < direk::kAudioIn; c++) in[c] = inBuf[c];
  for (int c = 0; c < direk::kAudioOut; c++) out[c] = outBuf[c];
  auto next = std::chrono::steady_clock::now();
  uint32_t ms = 0;
  while (!stop) {
    port.tick();
    host.audio(in, out, kBlock);
    {
      std::lock_guard<std::mutex> l(feedMx);
      for (int k = 0; k < 2048 && !feed.empty(); k++) { graph.feed(feed.front()); feed.pop_front(); }
    }
    host.loop(ms++);
    next += std::chrono::milliseconds(1);
    std::this_thread::sleep_until(next);
  }
  reader.join();
  return 0;
}
