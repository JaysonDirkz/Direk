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
//   main:        graph.init(sr); host.setWriter(...); host.setClock(...); host.setMidi(&poort); store.begin(graph);
//                start de audio en USB; daarna  for (;;) host.loop(ms);
//   audio:       host.audio(in, out, n);
//   USB-ontvangst (interrupt): host.rx(buf, n);
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "Engine.h"

// Het langste blok waarvoor de overbelastingsmodi 2, 3 en 4 werken (geheugen: 58 floats per sample). Een blok dat langer is mag, dan
// telt modus 0.
#ifndef DIREK_HOST_BLOCK_MAX
#define DIREK_HOST_BLOCK_MAX DIREK_BLOCK_MAX
#endif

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
  // De volledige duur (in tikken van de klok) van een audio-interrupt, aan te roepen aan het eind van elke audio-interrupt. Host
  // meet zelf alleen process(); wat daar omheen gebeurt (samples omzetten in de driver, MIDI) hoort ook in het blok te passen.
  // Dat deel telt mee in het volgende blok, voor de cpu-meting en de overbelasting. Interrupts zonder audio() (een tweede
  // DMA-stream) tellen mee bij de eerstvolgende met. Zonder deze aanroep telt alleen process().
  // Op een Daisy: platform/daisy/DaisyAudioTime.h.
  void audioIrq(uint32_t ticks) {
    irq_ += ticks;
    if (!calls_) return;
    over_ = irq_ > work_ ? (irq_ - work_) / calls_ : 0;            // twee blokken in een interrupt (te laat): per blok
    irq_ = work_ = calls_ = 0;
  }
  // De zendfunctie van de firmware (USB/serieel), in plaats van graph.setWriter(). Host verzamelt de berichten van een ronde en
  // geeft ze in een keer door: heeft de hoofdlus weinig tijd, dan verstuurt USB per beurt een vol stuk in plaats van een bericht.
  // `fn` geeft true als hij de bytes overneemt; ze blijven dan geldig tot de volgende aanroep die true geeft (async mag dus).
  void setWriter(WriteFn fn, void* user = nullptr) { write_ = fn; writeUser_ = user; g_.setWriter(txFn, this); }
  // Optioneel: de afzender laten wachten (true) of weer doorlaten (false), bijv. met NAK op USB. Zonder deze functie valt weg wat
  // niet in de ring past. Wordt aangeroepen vanuit rx(), audio() en loop(). Op een Daisy: platform/daisy/DaisyUsbFlow.h.
  void setRxHold(void (*fn)(bool hold)) { rxHold_ = fn; }
  // MIDI per blok in de audio-callback. Zonder poort (nullptr) doe je MIDI zelf, dan alles in de hoofdlus (zie Engine.h).
  void setMidi(MidiPort* p) { midi_ = p; }

  // Optioneel: samplerate en blokgrootte uit de editor (zie Engine::setAudioModes). loop() roept `fn` aan als er iets anders gekozen is;
  // die stopt de audio, zet de codec om, roept setAudio() aan en start de audio weer. rate, block: waar je mee begint.
  using AudioFn = void (*)(uint32_t rate, uint16_t block);
  void setAudioModes(AudioFn fn, const uint32_t* rates, uint8_t n, uint16_t lo, uint16_t hi, uint32_t rate, uint16_t block) {
    audioFn_ = fn;
    g_.setAudioModes(rates, n, lo, hi, rate, block);
  }
  // Optioneel, na setAudioModes: ook USB-audio kiezen (Engine::setUsbAudio). `fn` hierboven komt dan ook bij een andere indeling: zet die om
  // met g.usbIn() en g.usbOut(), en geef audio() daarna altijd kAllIn en kAllOut pointers. Op een Daisy: platform/daisy/DaisyUsb.h.
  void setUsbAudio(bool on) { g_.setUsbAudio(on); }
  // Met de audio stil: de graph op deze samplerate, en bij blokken die veel korter zijn dan 1 ms de bediening en MIDI niet vaker dan
  // ongeveer een keer per ms (per blok zou dat vooral cpu kosten).
  void setAudio(uint32_t rate, uint16_t block) {
    if ((float)rate != g_.sampleRate()) g_.init((float)rate);
    g_.setBlocksPerTick((rate + 500u * block) / (1000u * block));
  }

  // De audio-callback: MIDI in (een bericht gaat mee in dit blok), het blok, MIDI uit. MIDI draait ook in een blok dat wordt
  // overgeslagen, dus het loopt in de maat door, ook als de hoofdlus stilstaat (flash schrijven) of de patch te zwaar is.
  // Een ingang mag nullptr zijn (stilte), een uitgang alleen bij USB-audio.
  //
  // Overbelasting: een blok dat langer rekent dan het duurt (met het werk eromheen, zie audioIrq()) is te laat (telt als
  // overrun). Wat er dan gebeurt kiest de editor (keuzelijst 'overbelast: ...', commando OVERLOAD, bewaard met de patch):
  //   0  gewoon doorgaan: de patch hapert rafelig; na 4 te late blokken op rij wordt er een overgeslagen (de uitgang blijft
  //      zoals hij was, dus een oud stuk)
  //   1  na elk te laat blok het volgende overslaan en stilte geven: de patch hakkelt
  //   2  idem, maar het vorige blok herhalen in plaats van stilte (gestotter/gezoem)
  //   3  halve snelheid: de helft van de samples rekenen, elke sample klinkt twee keer (octaaf lager, half tempo) tot hij weer
  //      op volle snelheid past; is ook dat te laat (> ~200%), dan zoals 0
  //   4  geleidelijk een lagere samplerate: elk blok dat (bijna) te lang duurt maakt het volgende een sample korter, tot het past.
  //      De graph rekent dan minder samples voor dezelfde tijd (Engine::process met span), dus toonhoogte en tempo blijven gelijk
  //      en het klinkt alleen doffer; hier worden ze uitgerekt tot het hele blok. Is er weer ruimte, dan gaat het na
  //      kGrowBlocks blokken terug naar het volgende viervoud. Past het ook op een kwart van de samples niet, dan zoals 0
  // Daarnaast heeft de hoofdlus in elke modus recht op 1/kMainShare van de tijd. Vlak onder 100% is geen blok (of maar een enkel blok)
  // te laat, maar blijft er ook niets over. Wat hij tekortkomt telt op; is dat een heel blok, dan wordt er precies een
  // overgeslagen. Ook in modus 3: die gaat pas naar halve snelheid als een blok echt te laat is.
  // Overslaan na te late blokken duurt tot de hoofdlus een hele ronde heeft gedraaid (loop()); anders krijgt hij alleen het restje tot de volgende
  // interrupt, en dat is vaak bijna niets. Zo blijft de editor in alle modi werken en herstelt alles als je een box weghaalt.
  void audio(const float* const* in, float* const* out, size_t n) {
    calls_++;
    if (held_ && !holdOff_ && ++heldBlocks_ > kHoldMax * perMs_) { holdOff_ = true; rxHold_(false); }
    if (midi_) midiIn();
    block(in, out, n);
    if (midi_) midiOut();
  }

  // Zoveel samples rekent het volgende blok: bij modus 4 minder dan het blok lang is, anders altijd 0 (= allemaal)
  size_t reduced() const { return len_ < full_ ? len_ : 0; }

  // Bytes van de editor (USB of serieel); mag in een interrupt. Is de ring bijna vol, dan moet de afzender wachten (setRxHold);
  // past het toch niet, dan valt de rest weg (de editor merkt dat).
  void rx(const uint8_t* buf, size_t n) {
    for (size_t i = 0; i < n; i++) {
      const size_t w = rxW_, nw = (w + 1) % kRx;
      if (nw == rxR_) break;
      rxBuf_[w] = buf[i]; rxW_ = nw;
    }
    // bij elk pakket opnieuw: de driver zet de ontvangst na een pakket zelf weer open
    if (rxHold_ && !holdOff_ && (rxW_ + kRx - rxR_) % kRx > kRx - kRxSpare) { held_ = true; rxHold_(true); }
  }

  // De hoofdlus: wat de editor stuurde naar de graph, dan waarden, dump, opslaan en statistieken terug (poll).
  void loop(uint32_t nowMs) {
    while (rxR_ != rxW_) { g_.feed(rxBuf_[rxR_]); rxR_ = (rxR_ + 1) % kRx; }
    heldBlocks_ = 0; holdOff_ = false;
    if (held_) { held_ = false; rxHold_(false); }
    uint32_t rate; uint16_t block;
    if (audioFn_ && g_.takeAudio(&rate, &block)) audioFn_(rate, block);
    g_.poll(nowMs);
    txFlush();
    mainTick_ = true;                    // voor de overbelasting: de lus heeft een ronde gedraaid
  }

 private:
  static constexpr size_t kBlockMax = DIREK_HOST_BLOCK_MAX;
  static constexpr size_t kRx = 4096;   // ontvangstring: ruim een vol USB-pakket per ms
  static constexpr size_t kRxSpare = 1024;  // zoveel ruimte over: laat de afzender wachten (er kan nog iets onderweg zijn)
  static constexpr uint32_t kHoldMax = 250; // zoveel ms (blokken, als die langer zijn) zonder hoofdlus: laat hem weer door (bijv. een commando naar de bootloader)
  static constexpr size_t kTx = 1024;       // zendbuffer, twee keer: een in gebruik bij USB, een om te vullen
  static constexpr uint32_t kMainShare = 50;   // de hoofdlus heeft recht op 1/50 = 2% van de tijd
  static constexpr uint32_t kShrinkPct = 97;   // modus 4: boven dit deel van het blok een sample korter (de hoofdlus houdt zijn 2%)
  static constexpr uint32_t kGrowPct = 94;     // en pas langer als het dan hier onder blijft
  static constexpr int kGrowBlocks = 100;      // zoveel blokken op rij (bij korte: ms); was de vorige keer langer te zwaar, dan telkens twee keer zo lang
  static constexpr int kGrowMax = 3200;        // tot dit: een patch met af en toe een duur blok springt zo niet heen en weer
  static constexpr int kLateRun = 4;    // modus 0/3/4: zoveel te late blokken op rij, dan een overslaan

  int nIn() const { return g_.usbAudio() ? kAllIn : kAudioIn; }
  int nOut() const { return g_.usbAudio() ? kAllOut : kAudioOut; }

  static bool txFn(const uint8_t* d, size_t n, void* self) { return static_cast<Host*>(self)->tx(d, n); }
  bool tx(const uint8_t* d, size_t n) {
    if (txLen_ + n > kTx) txFlush();
    if (txLen_ + n > kTx) return false;                              // USB nog bezig: de graph probeert het later opnieuw
    memcpy(txBuf_[txIdx_] + txLen_, d, n); txLen_ += n;
    return true;
  }
  void txFlush() {
    if (txLen_ && write_(txBuf_[txIdx_], txLen_, writeUser_)) { txIdx_ ^= 1; txLen_ = 0; }
  }

  // De tijd die de hoofdlus tekortkomt: zijn deel van de verstreken tijd min wat een blok van `us` hem overliet. Wat een blok over
  // de tijd ging (lag_), haalt de audio in het volgende blok eerst in: dat stuk krijgt de hoofdlus niet. Verder achter dan een blok
  // komt de audio niet, dan valt er een interrupt weg.
  void owe(uint32_t us, uint32_t blockUs) {
    const uint32_t busy = lag_ + us;
    lag_ = busy > blockUs ? busy - blockUs : 0;
    if (lag_ > blockUs) lag_ = blockUs;
    const uint32_t due = owed_ + (us > blockUs ? us : blockUs) * 16 / kMainShare, left = busy < blockUs ? (blockUs - busy) * 16 : 0;
    owed_ = due > left ? due - left : 0;                             // in 1/16 us
    if (owed_ > 32 * blockUs) owed_ = 32 * blockUs;                  // hooguit twee blokken: daarna is het weer goed
  }

  // Een blok niet rekenen
  void skip(float* const* out, size_t n, uint8_t mode, uint32_t blockUs) {
    owe(over_ / tpu_, blockUs);
    if (mode == 1 || mode == 2)              // modus 0/3/4: de uitgang onaangeroerd laten (een oud stuk klinkt opnieuw)
      for (int c = 0; c < nOut(); c++)
        for (size_t i = 0; out[c] && i < n; i++) out[c][i] = mode == 2 ? hold_[c][i] : 0.0f;
  }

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
    const uint8_t mode = n <= kBlockMax ? g_.overloadMode() : 0;   // langere blokken: geen opslag voor modus 2/3/4
    const uint32_t blockUs = (uint32_t)(n * 1000000.0f / g_.sampleRate());
    perMs_ = blockUs && blockUs < 1000 ? 1000 / blockUs : 1;
    if (!skipping_ && ((late_ && (mode == 1 || mode == 2)) || lateRun_ >= kLateRun)) { skipping_ = true; mainTick_ = false; }
    if (skipping_) {
      if (!mainTick_) {
        skip(out, n, mode, blockUs);
        return;
      }
      skipping_ = false; late_ = false; lateRun_ = 0;
    }
    if (mode != 3) half_ = false;
    if (mode != 4 || full_ != n) { full_ = n; len_ = n; grow_ = 0; wait_ = kGrowBlocks; grew_ = false; }
    if (owed_ >= 16 * blockUs) { skip(out, n, mode, blockUs); return; }   // de hoofdlus komt een heel blok tekort
    const uint32_t t0 = ticks_();
    if (half_) {
      const size_t h = (n + 1) / 2;
      const float* hi[kAllIn];
      float* ho[kAllOut];
      for (int c = 0; c < nIn(); c++) {
        hi[c] = in[c] ? halfIn_[c] : nullptr;
        if (in[c]) for (size_t i = 0; i < h; i++) halfIn_[c][i] = in[c][2 * i];
      }
      for (int c = 0; c < nOut(); c++) ho[c] = out[c] ? halfOut_[c] : nullptr;
      g_.process(hi, ho, h);
      for (int c = 0; c < nOut(); c++)
        for (size_t i = 0; out[c] && i < n; i++) out[c][i] = halfOut_[c][i / 2];
    } else if (len_ < n) {
      stretch(in, out, n);
    } else {
      g_.process(in, out, n);
    }
    if (mode == 4)
      for (int c = 0; c < nOut(); c++) last_[c] = out[c] ? out[c][n - 1] : 0.0f;
    // het verschil van de ruwe tellerstand klopt ook over de overloop heen
    const uint32_t dt = ticks_() - t0;
    work_ += dt;
    const uint32_t overUs = over_ / tpu_, us = (dt + over_) / tpu_;    // rekenen, en met het werk om het blok heen
    if (us > g_.stats.max_load_us) g_.stats.max_load_us = us > 65535 ? 65535 : (uint16_t)us;
    owe(us, blockUs);
    late_ = us > blockUs;
    if (late_) g_.stats.overruns++;
    const bool least = len_ <= (n + 3) / 4;                          // modus 4: korter kan niet
    lateRun_ = (late_ && (mode == 0 || mode == 3 || (mode == 4 && least))) ? lateRun_ + 1 : 0;   // modus 1/2 slaan al na elk te laat blok over
    if (mode == 2)
      for (int c = 0; c < nOut(); c++) if (out[c]) memcpy(hold_[c], out[c], n * sizeof(float));
    if (mode == 3) {
      if (!half_ && late_) half_ = true;                               // te zwaar: halve snelheid
      else if (half_ && 2 * (us - overUs) + overUs < blockUs * 95 / 100) half_ = false;    // op volle snelheid zou het weer passen
    }
    if (mode == 4) {
      if (us > blockUs * kShrinkPct / 100) {
        if (grew_ && wait_ < kGrowMax) wait_ *= 2;                     // langer was te zwaar: de volgende poging later
        grow_ = 0; grew_ = false;
        if (!least) len_--;
      }
      else if (len_ < n) {
        // naar een viervoud: de rekenlussen gaan per vier samples, en de losse samples erna zijn duurder
        const size_t to = len_ / 4 * 4 + 4 < n ? len_ / 4 * 4 + 4 : n;
        const uint32_t more = overUs + (us - overUs) * (uint32_t)to / (uint32_t)len_;   // zo lang duurt het dan
        if (more >= blockUs * kGrowPct / 100) grow_ = 0;
        else if (++grow_ >= wait_ * (int)perMs_) {
          if (grew_) wait_ = kGrowBlocks;                              // de vorige keer langer ging goed
          grow_ = 0; grew_ = true; len_ = to;
        }
      }
    }
  }

  // Modus 4: het blok met len_ in plaats van n samples rekenen. Rekensample j valt samen met (j + 1) * n / len_ - 1 in het blok, dus de
  // laatste van beide vallen altijd samen. Daartussen een rechte lijn, aan het begin vanaf de laatste sample van het vorige blok: geen
  // tik op de grens, ook niet als len_ verandert of weer n wordt.
  void stretch(const float* const* in, float* const* out, size_t n) {
    const size_t m = len_;
    const float* hi[kAllIn];
    float* ho[kAllOut];
    for (int c = 0; c < nIn(); c++) {
      hi[c] = in[c] ? halfIn_[c] : nullptr;
      if (!in[c]) continue;
      for (size_t j = 0; j < m; j++) {
        const size_t p = (j + 1) * n - m, i = p / m, r = p % m;        // plek p / m in het blok
        halfIn_[c][j] = r ? in[c][i] + (in[c][i + 1] - in[c][i]) * ((float)r / (float)m) : in[c][i];
      }
    }
    for (int c = 0; c < nOut(); c++) ho[c] = out[c] ? halfOut_[c] : nullptr;
    g_.process(hi, ho, m, n);
    if (tabM_ != m || tabN_ != n) {                                    // plek en deel per uitgangssample: alleen bij een andere lengte
      tabM_ = m; tabN_ = n;
      for (size_t i = 0; i < n; i++) {
        const size_t p = (i + 1) * m;                                  // plek p / n, geteld vanaf de laatste van het vorige blok
        const size_t k = (p - 1) / n;
        tabK_[i] = (uint8_t)k; tabF_[i] = (float)(p - k * n) / (float)n;   // tussen k en k + 1; het deel is 0 < f <= 1
      }
    }
    for (int c = 0; c < nOut(); c++) {
      if (!out[c]) continue;
      float y[kBlockMax + 1];
      y[0] = last_[c];
      memcpy(y + 1, halfOut_[c], m * sizeof(float));
      float* const o = out[c];
      for (size_t i = 0; i < n; i++) { const float* const a = y + tabK_[i]; o[i] = a[0] + (a[1] - a[0]) * tabF_[i]; }
    }
  }

  Engine& g_;
  MidiPort* midi_ = nullptr;
  uint32_t (*ticks_)() = nullptr;
  AudioFn audioFn_ = nullptr;
  uint32_t perMs_ = 1;                                               // blokken per ms (1 als een blok langer is)
  uint32_t tpu_ = 1;
  uint32_t irq_ = 0, work_ = 0, calls_ = 0;                          // sinds de vorige audioIrq(): interrupt, process(), blokken
  uint32_t over_ = 0;                                                // tikken per blok buiten process()
  uint8_t rxBuf_[kRx];
  volatile size_t rxW_ = 0, rxR_ = 0;
  void (*rxHold_)(bool) = nullptr;
  volatile bool held_ = false, holdOff_ = false;                      // de afzender wacht; niet meer laten wachten tot de hoofdlus draait
  volatile uint32_t heldBlocks_ = 0;
  WriteFn write_ = nullptr;
  void* writeUser_ = nullptr;
  uint8_t txBuf_[2][kTx];
  size_t txLen_ = 0;
  int txIdx_ = 0;
  uint32_t lag_ = 0;                                                 // zoveel us loopt de audio achter
  uint32_t owed_ = 0;                                                // tijd die de hoofdlus tegoed heeft (1/16 us)
  uint8_t sysex_[Engine::kSysexMax];
  float hold_[kAllOut][kBlockMax];                              // modus 2: het laatste blok
  float halfIn_[kAllIn][kBlockMax], halfOut_[kAllOut][kBlockMax];   // modus 3 en 4
  size_t full_ = 0, len_ = 0;                                        // modus 4: de bloklengte en hoeveel samples daarvan gerekend worden
  int grow_ = 0, wait_ = kGrowBlocks;                                // zoveel blokken op rij kon het langer; zoveel moeten het er zijn
  bool grew_ = false;                                                // de laatste verandering was langer
  float last_[kAllOut] = {};                                       // de laatste sample van het vorige blok
  size_t tabM_ = 0, tabN_ = 0;                                       // voor deze lengtes gelden tabK_ en tabF_
  uint8_t tabK_[kBlockMax];
  float tabF_[kBlockMax];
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
    return ~crc32Add(kCrc32Init, d, n);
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
