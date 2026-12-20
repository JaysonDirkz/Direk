// Direk host-hulpjes: wat elke firmware rond de Engine nodig heeft. Zonder libDaisy of HAL, dus ook voor andere MCU's;
// alleen een header (niets extra te compileren).
//
//   Host        de audio-callback (MIDI in, het blok met cpu-meting en overbelastingsmodi, MIDI uit), een ontvangstring voor
//               de bytes van de editor (USB/serieel) en de hoofdlus (feed + poll)
//   FlashStore  de patch bij het opstarten laden en bij SAVE bewaren: twee vakken (bestand tegen stroomuitval), alleen
//               sectoren die anders zijn, in stappen (de editor blijft zijn meters krijgen)
//
// De firmware levert alleen de aansluitingen op de hardware: een klok (Host::setClock), een MIDI-poort (MidiPort) en de
// flash (Flash). Gebruik (zie projects/seed_mch_node/main.cpp of examples/seed_basic/main.cpp):
//
//   static direk::Engine graph;   static direk::Host host(graph);   static MijnFlash flash;   static direk::FlashStore<> store(flash, 0);
//   main:        graph.init(sr); graph.setWriter(...); host.setClock(...); host.setMidi(&poort); store.begin(graph);
//                start de audio en USB; daarna  for (;;) host.loop(ms);
//   audio:       host.audio(in, out, n);
//   USB-ontvangst (interrupt): host.rx(buf, n);
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "Engine.h"

namespace direk {

// MIDI als ruwe bytes. Host roept alles aan vanuit de audio-callback, een keer per blok.
class MidiPort {
 public:
  virtual size_t read(uint8_t* buf, size_t cap) = 0;      // wat er sinds de vorige keer binnenkwam (0 = niets)
  virtual size_t room() = 0;                              // zoveel bytes passen er nu in de zendbuffer
  virtual void write(const uint8_t* buf, size_t n) = 0;   // past altijd: Host vraagt eerst room()
  virtual void flush() {}                                 // na het blok: zonder wachten naar de hardware (bijv. de UART-FIFO)
};

class Host {
 public:
  explicit Host(Engine& g) : g_(g) {}

  // Klok voor de cpu-meting: een vrijlopende teller (overlopen mag) en zijn aantal tikken per microseconde. Zet ook de
  // overbelastingsmodi aan (de editor kiest er een, zie audio()). Zonder klok: geen cpu-meting en altijd gewoon doorrekenen.
  void setClock(uint32_t (*ticks)(), uint32_t ticksPerUs) {
    ticks_ = ticks; tpu_ = ticksPerUs ? ticksPerUs : 1;
    g_.setOverloadModes(ticks != nullptr);
  }
  // MIDI per blok in de audio-callback. Zonder poort (nullptr) doe je MIDI zelf, dan alles in de hoofdlus (zie Engine.h).
  void setMidi(MidiPort* p) { midi_ = p; }

  // De audio-callback: MIDI in (een bericht gaat mee in dit blok), het blok, MIDI uit. MIDI draait ook in een blok dat wordt
  // overgeslagen, dus het loopt in de maat door, ook als de hoofdlus stilstaat (flash schrijven) of de patch te zwaar is.
  // Een ingang mag nullptr zijn (stilte), een uitgang niet.
  //
  // Overbelasting: een blok dat langer rekent dan het duurt is te laat (telt als overrun). Wat er dan gebeurt kiest de editor
  // (keuzelijst 'overbelast: ...', commando OVERLOAD, bewaard met de patch):
  //   0  gewoon doorgaan: de patch hapert rafelig; na 4 te late blokken op rij wordt er een overgeslagen (de uitgang blijft
  //      zoals hij was, dus een oud stuk)
  //   1  na elk te laat blok het volgende overslaan en stilte geven: de patch hakkelt
  //   2  idem, maar het vorige blok herhalen in plaats van stilte (gestotter/gezoem)
  //   3  halve snelheid: de helft van de samples rekenen, elke sample klinkt twee keer (octaaf lager, half tempo) tot hij weer
  //      op volle snelheid past; is ook dat te laat (> ~200%), dan zoals 0
  // Overslaan duurt tot de hoofdlus een hele ronde heeft gedraaid (loop()); anders krijgt hij alleen het restje tot de volgende
  // interrupt, en dat is vaak bijna niets. Zo blijft de editor in alle modi werken en herstelt alles als je een box weghaalt.
  void audio(const float* const* in, float* const* out, size_t n) {
    if (midi_) midiIn();
    block(in, out, n);
    if (midi_) midiOut();
  }

  // Bytes van de editor (USB of serieel); mag in een interrupt. Is de ring vol, dan valt de rest weg (de editor merkt dat).
  void rx(const uint8_t* buf, size_t n) {
    for (size_t i = 0; i < n; i++) {
      const size_t w = rxW_, nw = (w + 1) % kRx;
      if (nw == rxR_) return;
      rxBuf_[w] = buf[i]; rxW_ = nw;
    }
  }

  // De hoofdlus: wat de editor stuurde naar de graph, dan waarden, dump, opslaan en statistieken terug (poll).
  void loop(uint32_t nowMs) {
    while (rxR_ != rxW_) { g_.feed(rxBuf_[rxR_]); rxR_ = (rxR_ + 1) % kRx; }
    g_.poll(nowMs);
    mainTick_ = true;                    // voor de overbelasting: de lus heeft een ronde gedraaid
  }

 private:
  static constexpr size_t kRx = 4096;   // ontvangstring: ruim een vol USB-pakket per ms
  static constexpr int kLateRun = 4;    // modus 0/3: zoveel te late blokken op rij, dan een overslaan

  void midiIn() {
    uint8_t raw[64];
    size_t k;
    while ((k = midi_->read(raw, sizeof raw)) > 0) g_.midiIn(raw, k);
  }
  void midiOut() {
    // alleen ophalen als het zeker past, anders blijft het in de graph wachten (en een sysex-box ook)
    uint8_t msg[3];
    while (midi_->room() >= sizeof msg && g_.midiOut(msg)) {
      const uint8_t k = msg[0] & 0xF0;
      midi_->write(msg, (k == 0xC0 || k == 0xD0) ? 2 : 3);
    }
    size_t sn;
    while (midi_->room() >= sizeof sysex_ && (sn = g_.sysexOut(sysex_, sizeof sysex_)) > 0) midi_->write(sysex_, sn);
    midi_->flush();
  }

  void block(const float* const* in, float* const* out, size_t n) {
    if (!ticks_) { g_.process(in, out, n); return; }
    const uint8_t mode = n <= DIREK_BLOCK_MAX ? g_.overloadMode() : 0;   // langere blokken: geen opslag voor modus 2/3
    const uint32_t blockUs = (uint32_t)(n * 1000000.0f / g_.sampleRate());
    if (!skipping_ && ((late_ && (mode == 1 || mode == 2)) || lateRun_ >= kLateRun)) { skipping_ = true; mainTick_ = false; }
    if (skipping_) {
      if (!mainTick_) {
        if (mode == 1 || mode == 2)          // modus 0/3: de uitgang onaangeroerd laten (een oud stuk klinkt opnieuw)
          for (int c = 0; c < kAudioOut; c++)
            for (size_t i = 0; i < n; i++) out[c][i] = mode == 2 ? hold_[c][i] : 0.0f;
        return;
      }
      skipping_ = false; late_ = false; lateRun_ = 0;
    }
    if (mode != 3) half_ = false;
    const uint32_t t0 = ticks_();
    if (half_) {
      const size_t h = (n + 1) / 2;
      const float* hi[kAudioIn];
      float* ho[kAudioOut];
      for (int c = 0; c < kAudioIn; c++) {
        hi[c] = in[c] ? halfIn_[c] : nullptr;
        if (in[c]) for (size_t i = 0; i < h; i++) halfIn_[c][i] = in[c][2 * i];
      }
      for (int c = 0; c < kAudioOut; c++) ho[c] = halfOut_[c];
      g_.process(hi, ho, h);
      for (int c = 0; c < kAudioOut; c++)
        for (size_t i = 0; i < n; i++) out[c][i] = halfOut_[c][i / 2];
    } else {
      g_.process(in, out, n);
    }
    // het verschil van de ruwe tellerstand klopt ook over de overloop heen
    const uint32_t us = (ticks_() - t0) / tpu_;
    if (us > g_.stats.max_load_us) g_.stats.max_load_us = us > 65535 ? 65535 : (uint16_t)us;
    late_ = us > blockUs;
    if (late_) g_.stats.overruns++;
    lateRun_ = (late_ && (mode == 0 || mode == 3)) ? lateRun_ + 1 : 0;   // modus 1/2 slaan al na elk te laat blok over
    if (mode == 2)
      for (int c = 0; c < kAudioOut; c++) memcpy(hold_[c], out[c], n * sizeof(float));
    if (mode == 3) {
      if (!half_ && late_) half_ = true;                               // te zwaar: halve snelheid
      else if (half_ && 2 * us < blockUs * 95 / 100) half_ = false;    // op volle snelheid zou het weer passen
    }
  }

  Engine& g_;
  MidiPort* midi_ = nullptr;
  uint32_t (*ticks_)() = nullptr;
  uint32_t tpu_ = 1;
  uint8_t rxBuf_[kRx];
  volatile size_t rxW_ = 0, rxR_ = 0;
  uint8_t sysex_[Engine::kSysexMax];
  float hold_[kAudioOut][DIREK_BLOCK_MAX];                              // modus 2: het laatste blok
  float halfIn_[kAudioIn][DIREK_BLOCK_MAX], halfOut_[kAudioOut][DIREK_BLOCK_MAX];   // modus 3
  bool late_ = false, half_ = false, skipping_ = false;
  int lateRun_ = 0;                                                  // te late blokken op rij
  volatile bool mainTick_ = true;                                    // de hoofdlus heeft een ronde gedraaid
};

// Flash met sectoren die je apart wist. Adressen zijn offsets in de flash.
class Flash {
 public:
  virtual bool read(uint32_t off, uint8_t* dst, uint32_t n) = 0;
  virtual bool erase(uint32_t off) = 0;                               // de hele sector die bij off begint
  virtual bool write(uint32_t off, const uint8_t* src, uint32_t n) = 0;   // binnen een gewiste sector
};

// De patch in de flash, in twee vakken (A op `base`, B direct erna, elk kSlot bytes, `base` op een sectorgrens). Elk vak:
// een kop [magic 'NGF2'][volgnummer][lengte][CRC32 van het beeld] (4 x uint32) en dan het beeld van serialize().
// Laden: het geldige vak (CRC klopt) met het hoogste volgnummer. Opslaan gaat in het andere vak, met de kop als allerlaatste:
// valt de stroom weg tijdens een SAVE, dan is dat vak ongeldig en laadt de vorige patch gewoon. Is het beeld gelijk aan het
// geladen vak, dan wordt er niets geschreven. In het doelvak worden alleen sectoren gewist en geschreven die anders zijn.
// In stappen (SaveStepFn): per poll() hooguit een sector wissen of schrijven, zodat de editor tussendoor zijn meters krijgt.
// kSector: de wisgrootte van je flash (QSPI op de Daisy: 4 kB). MIDI en audio lopen door zolang de flash-functies geen
// interrupts uitzetten en de code niet uit dezelfde flash draait.
template <uint32_t kSector = 4096>
class FlashStore {
 public:
  static constexpr uint32_t kHead = 16;
  static constexpr uint32_t kSlot = (kHead + (uint32_t)kBlobMax + kSector - 1) / kSector * kSector;   // ruimte per vak

  FlashStore(Flash& f, uint32_t base) : f_(f), base_(base) {}

  // Eenmalig, na graph.init() en voor de audio start: SAVE aansluiten en de bewaarde patch laden. true als er een patch kwam.
  bool begin(Engine& g) {
    g.setSaver(startFn, this, stepFn);
    uint8_t* buf = g.blobBuffer();
    Head h[2];
    bool ok[2];
    for (int s = 0; s < 2; s++) ok[s] = readSlot(s, h[s], buf);
    int order[2] = {0, 1};                                            // nieuwste eerst
    if (ok[0] && ok[1] && (int32_t)(h[1].seq - h[0].seq) > 0) { order[0] = 1; order[1] = 0; }
    for (int s : order) {
      if (!ok[s] || !readSlot(s, h[s], buf) || !g.deserialize(buf, h[s].len)) continue;
      cur_ = s; seq_ = h[s].seq; len_ = h[s].len; crc_ = h[s].crc;
      return true;
    }
    if (ok[0] || ok[1]) seq_ = ok[0] && ok[1] ? ((int32_t)(h[1].seq - h[0].seq) > 0 ? h[1].seq : h[0].seq) : (ok[0] ? h[0].seq : h[1].seq);
    return false;
  }

  // de rest wordt door de graph aangeroepen (SAVE in poll)
  bool start(const uint8_t* blob, size_t len) {
    blob_ = blob; blen_ = (uint32_t)len;
    const uint32_t crc = crc32(blob, len);
    if (cur_ >= 0 && len == len_ && crc == crc_) { nsec_ = 0; idx_ = 0; same_ = true; return true; }   // niets veranderd
    same_ = false;
    tgt_ = cur_ == 0 ? 1 : 0;
    const uint32_t v[4] = {kMagic, seq_ + 1, blen_, crc};
    for (int k = 0; k < 4; k++)
      for (int b = 0; b < 4; b++) head_[4 * k + b] = (uint8_t)(v[k] >> (8 * b));
    ncrc_ = crc;
    nsec_ = (kHead + blen_ + kSector - 1) / kSector;
    idx_ = 0; erased_ = false;
    return true;
  }

  int step() {
    if (same_) return 1;
    while (idx_ < nsec_) {
      const uint32_t sec = idx_ + 1 < nsec_ ? idx_ + 1 : 0;          // sector 0 (met de kop) als laatste
      const uint32_t addr = base_ + (uint32_t)tgt_ * kSlot + sec * kSector;
      if (erased_) {                                                  // stap 2: schrijven
        if (!f_.write(addr, buf_, kSector)) return -1;
        erased_ = false; idx_++;
        return 0;
      }
      if (!f_.read(addr, buf_, kSector)) return -1;                   // stap 1: vergelijken, en zo nodig wissen
      bool diff = false;
      for (uint32_t i = 0; i < kSector; i++) {
        const uint32_t r = sec * kSector + i;                         // plek in het vak
        if (r >= kHead + blen_) break;
        const uint8_t v = r < kHead ? head_[r] : blob_[r - kHead];
        if (buf_[i] != v) { buf_[i] = v; diff = true; }
      }
      if (!diff) { idx_++; continue; }                                // gelijk: meteen door naar de volgende sector
      if (!f_.erase(addr)) return -1;
      erased_ = true;
      return 0;
    }
    cur_ = tgt_; seq_++; len_ = blen_; crc_ = ncrc_;                    // het nieuwe vak is compleet
    return 1;
  }

  // ter info (tests, diagnose): het vak van de geladen/laatst bewaarde patch (-1 = geen) en zijn volgnummer
  int slot() const { return cur_; }
  uint32_t seq() const { return seq_; }

  static uint32_t crc32(const uint8_t* d, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) {
      c ^= d[i];
      for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
    }
    return ~c;
  }

 private:
  static constexpr uint32_t kMagic = 0x3246474Eu;                     // 'NGF2'
  struct Head { uint32_t seq, len, crc; };

  // kop lezen en het beeld in buf, true als het vak geldig is
  bool readSlot(int s, Head& h, uint8_t* buf) {
    uint8_t b[kHead];
    const uint32_t at = base_ + (uint32_t)s * kSlot;
    if (!f_.read(at, b, kHead)) return false;
    uint32_t v[4];
    for (int k = 0; k < 4; k++) v[k] = b[4 * k] | (uint32_t)b[4 * k + 1] << 8 | (uint32_t)b[4 * k + 2] << 16 | (uint32_t)b[4 * k + 3] << 24;
    if (v[0] != kMagic || v[2] == 0 || v[2] > kBlobMax) return false;
    h.seq = v[1]; h.len = v[2]; h.crc = v[3];
    return f_.read(at + kHead, buf, h.len) && crc32(buf, h.len) == h.crc;
  }

  static bool startFn(const uint8_t* blob, size_t len, void* self) { return static_cast<FlashStore*>(self)->start(blob, len); }
  static int stepFn(void* self) { return static_cast<FlashStore*>(self)->step(); }

  Flash& f_;
  uint32_t base_;
  int cur_ = -1, tgt_ = 0;                  // vak van de geldige patch; vak waar nu in geschreven wordt
  uint32_t seq_ = 0, len_ = 0, crc_ = 0;    // van het geldige vak
  const uint8_t* blob_ = nullptr;
  uint32_t blen_ = 0, ncrc_ = 0, nsec_ = 0, idx_ = 0;
  bool erased_ = false, same_ = false;
  uint8_t head_[kHead];
  uint8_t buf_[kSector];
};

}  // namespace direk
