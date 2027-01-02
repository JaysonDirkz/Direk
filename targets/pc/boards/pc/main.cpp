// Direk op de computer zelf: dezelfde kern als op de Daisy, als WebAssembly in de webpagina. web/src/pc/worklet.ts is de geluidskaart eromheen: die
// roept pc_run() aan voor elk stuk geluid, en geeft de bytes van en naar de editor door. Bouwen: tools/build_pc.py.
// Alles draait op de audiodraad van de browser, ook de hoofdlus (pc_loop): audio en hoofdlus lopen elkaar dus nooit in de weg.
#include "Engine.h"
#include "Host.h"
#include "board.h"

#define API(name) extern "C" __attribute__((export_name(#name), visibility("default")))

using namespace direk;

static Engine graph;
static HostBuffers buffers;
static Host host(graph, buffers);

static constexpr uint32_t kQuantum = 128, kTxMax = 65536;      // zoveel samples vraagt de browser per keer
static float in[kAudioIn][kQuantum], out[kAudioOut][kQuantum];           // wat de browser brengt en haalt
static float bin[kAudioIn][board::kBlockMax], bout[kAudioOut][board::kBlockMax];     // een blok van de patch
static uint8_t rx[1024], tx[kTxMax];
static uint32_t txLen, rate = 48000, block = 48, at;

// MIDI van en naar de browser. Erin: een wachtrij waar hele berichten bij komen; eruit: alles van deze ronde.
struct BrowserMidi : MidiPort {
  uint8_t in[4096], out[4096];
  size_t inLen = 0, inAt = 0, outLen = 0;
  size_t read(uint8_t* buf, size_t cap) override {
    const size_t n = inLen - inAt < cap ? inLen - inAt : cap;
    memcpy(buf, in + inAt, n);
    inAt += n;
    if (inAt == inLen) inAt = inLen = 0;
    return n;
  }
  size_t room() override { return sizeof out - outLen; }
  void write(const uint8_t* buf, size_t n) override { memcpy(out + outLen, buf, n); outLen += n; }
};
static BrowserMidi midi;

static bool write(const uint8_t* d, size_t n, void*) {
  if (txLen + n > kTxMax) return false;
  memcpy(tx + txLen, d, n);
  txLen += (uint32_t)n;
  return true;
}

static void setAudio(uint32_t r, uint16_t b) {
  rate = r; block = b; at = 0;
  memset(bout, 0, sizeof bout);
  host.setAudio(r, b);
}

API(pc_init) void pc_init() {
  graph.init((float)rate);
  host.setWriter(write);
  host.setMidi(&midi);
  host.setAudioModes(setAudio, board::kRates, sizeof board::kRates / sizeof *board::kRates, board::kBlockMin, board::kBlockMax, rate, (uint16_t)block);
  graph.setBoard(board::kJson, sizeof board::kJson - 1);
  host.setAudio(rate, (uint16_t)block);
}
API(pc_in) float* pc_in(int c) { return in[c]; }
API(pc_out) float* pc_out(int c) { return out[c]; }
API(pc_rx) uint8_t* pc_rx() { return rx; }
API(pc_tx) uint8_t* pc_tx() { return tx; }
API(pc_rate) uint32_t pc_rate() { return rate; }
API(pc_block_us) uint32_t pc_block_us() { return block * 1000000u / rate; }

// n bytes van de editor staan in pc_rx()
API(pc_feed) void pc_feed(uint32_t n) { graph.feed(rx, n); }
// De hoofdlus; geeft hoeveel bytes er in pc_tx() voor de editor klaarstaan
API(pc_loop) uint32_t pc_loop(uint32_t ms) {
  txLen = 0;
  host.loop(ms);
  return txLen;
}
// MIDI: n bytes op pc_midi_in() gezet (hooguit pc_midi_room()); pc_midi_take() geeft hoeveel er op pc_midi_out() klaarstaat en begint opnieuw
API(pc_midi_in) uint8_t* pc_midi_in() { return midi.in + midi.inLen; }
API(pc_midi_room) uint32_t pc_midi_room() { return (uint32_t)(sizeof midi.in - midi.inLen); }
API(pc_midi_feed) void pc_midi_feed(uint32_t n) { midi.inLen += n; }
API(pc_midi_out) uint8_t* pc_midi_out() { return midi.out; }
API(pc_midi_take) uint32_t pc_midi_take() {
  const uint32_t n = (uint32_t)midi.outLen;
  midi.outLen = 0;
  return n;
}
// Een blok kostte gemiddeld us microseconden (de browser heeft geen klok die een los blok kan meten)
API(pc_load) void pc_load(uint32_t us) { graph.stats.max_load_us = us > 65535 ? 65535 : (uint16_t)us; }

// n samples (hooguit kQuantum). Het blok van de patch hoeft daar niet in te passen: het geluid komt precies een blok later naar buiten.
API(pc_run) void pc_run(uint32_t n) {
  for (uint32_t i = 0; i < n; i++) {
    for (int c = 0; c < kAudioOut; c++) out[c][i] = bout[c][at];
    for (int c = 0; c < kAudioIn; c++) bin[c][at] = in[c][i];
    if (++at < block) continue;
    at = 0;
    const float* pi[kAudioIn];
    float* po[kAudioOut];
    for (int c = 0; c < kAudioIn; c++) pi[c] = bin[c];
    for (int c = 0; c < kAudioOut; c++) po[c] = bout[c];
    host.audio(pi, po, block);
  }
}
