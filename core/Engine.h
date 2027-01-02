// Direk Engine: een patch uit de node-editor (PC) draait hier als per-sample float-graph.
//
// Gebruik in je eigen project (zie README.md):
//   1. voeg core/ toe aan C_INCLUDES en core/Engine.cpp aan CPP_SOURCES
//   2. engine.init(samplerate); engine.setWriter(...); engine.setSaver(...)           (eenmalig)
//   3. in je audio-callback:  engine.process(in, out, size);                   (10 in, 10 uit)
//   4. in je hoofdlus:        engine.feed(bytes, n) voor alles wat uit USB/UART komt, en engine.poll(System::GetNow());
//   5. MIDI: engine.midiIn(...) voor elk bericht dat jij ontvangt; while (engine.midiOut(msg)) { stuur msg }
// Of laat stap 3-5, opslaan en de overbelastingsmodi over aan Host.h (Host en FlashStore, zonder libDaisy).
//
// Threads: process() mag in de audio-interrupt draaien, feed/poll in je hoofdlus (niet tegelijk met elkaar). midiIn,
// midiOut en sysexOut horen bij elkaar: of allemaal in de hoofdlus, of allemaal in de audio-callback (midiIn voor process(),
// midiOut/sysexOut erna; dan gaat een bericht dat binnenkomt in hetzelfde blok mee). Ze delen met feed/poll alleen dingen die
// daar tegen kunnen (een LEARN-verzoek, tellers die alleen oplopen). Een nieuw programma wordt in de ongebruikte buffer opgebouwd en tussen twee
// audioblokken omgezet, dus er valt geen audio weg bij het patchen; de toestand (filters, fases) blijft behouden.
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "direk_types.h"

namespace direk {

// CRC-32 (zoals zlib), in delen te rekenen: begin met kCrc32Init, en aan het eind ~. Voor het opslagbeeld en de stukken van een DUMP.
constexpr uint32_t kCrc32Init = 0xFFFFFFFFu;
inline uint32_t crc32Add(uint32_t c, const uint8_t* d, size_t n) {
  for (size_t i = 0; i < n; i++) {
    c ^= d[i];
    for (int k = 0; k < 8; k++) c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
  }
  return c;
}

// grootste opslagbeeld (ca. 29 kB: programma, cellen, meta met de complete patch van de editor); meestal veel kleiner, zie serialize()
// Woorden voor het voorbereide programma (decode()), per programma: 11/16 per byte bytecode. Gewone patches gebruiken er 0,59 a 0,64; een paar
// types zonder ingangen meer (audio.in: 1). validate() weigert wat niet past (TOO_BIG); de editor rekent het zelf na (prep_cap in devcommon.py).
constexpr size_t kDecWords = DIREK_MAX_PROG / 16 * 11;
constexpr size_t kBlobHead = 24;                    // kop van het opslagbeeld
constexpr size_t kBlobMax = kBlobHead + DIREK_MAX_PROG + DIREK_MAX_CELLS / 8 + DIREK_MAX_CELLS * 4 + DIREK_META_BYTES + 1;
constexpr int kAudioIn = DIREK_NADC;     // audiokanalen van dit bord (board.h)
constexpr int kAudioOut = DIREK_NDAC;
constexpr int kUsbCh = DIREK_NUSB;       // 8 kanalen USB-audio, in en uit samen
// Pinnen van de chip (digital.in/out, analog.in/out). Wat een programma gebruikt:
struct GpioUse {
  enum : uint8_t { kFree, kIn, kInUp, kInDown, kOut };   // per digitale pin: vrij, ingang (zwevend, pull-up, pull-down) of uitgang
  uint8_t digital[DIREK_NGPIO];
  uint16_t ain;                                          // bit k: analoge ingang k
  uint8_t aout;                                          // bit k: analoge uitgang k
};
// De aansluiting op de hardware. Op een Daisy: targets/daisy/platform/DaisyGpio.h.
class GpioPort {
 public:
  // Welke pinnen een patch mag gebruiken (bit k = pin of kanaal k); laat weg wat de firmware zelf nodig heeft. De editor weigert de rest.
  virtual uint32_t digitalPins() = 0;
  virtual uint16_t analogIns() = 0;
  virtual uint8_t analogOuts() = 0;
  // Zet de pinnen klaar: in de hoofdlus, voordat een programma met andere pinnen gaat draaien (het vorige draait dan nog). Alles op kFree: los.
  virtual void setup(const GpioUse& use) = 0;
  // Een keer per tick vanuit process(), dus vanuit de audio-interrupt: zonder wachten. Analoog is 0..1.
  virtual bool digitalIn(uint8_t pin) = 0;
  virtual void digitalOut(uint8_t pin, bool high) = 0;
  virtual float analogIn(uint8_t ch) = 0;
  virtual void analogOut(uint8_t ch, float v) = 0;
};

constexpr int kAllIn = kAudioIn + kUsbCh, kAllOut = kAudioOut + kUsbCh;   // met USB-audio (setUsbAudio): usb.in/usb.out komen na audio.in/audio.out

// Bytes naar de PC (USB-CDC of UART). Geef true terug als alles in de verzendbuffer is gekomen; false = busy, de kern probeert later opnieuw.
typedef bool (*WriteFn)(const uint8_t* data, size_t len, void* user);
// Bewaar de blob (permanent: QSPI-flash, SD, ...). true = gelukt. Laad hem bij het opstarten terug met deserialize().
typedef bool (*SaveFn)(const uint8_t* blob, size_t len, void* user);
// Optioneel: opslaan in stappen. Dan begint SaveFn het alleen (true = begonnen) en roept poll() dit aan tot het klaar is:
// 0 = nog bezig, 1 = klaar, -1 = mislukt. Tussen twee stappen gaat de rest van poll() door (meters, waarden naar de editor).
// De blob blijft zolang ongewijzigd staan.
typedef int (*SaveStepFn)(void* user);
// Profiler: zet je steekproeftimer aan (true) of uit (false). Wordt in de hoofdlus aangeroepen (vanuit feed()).
typedef void (*ProfilerFn)(bool on);

struct Stats {
  uint16_t overruns = 0;       // tel zelf op (bijv. elk blok dat langer rekende dan het duurde); wordt na elk STATS-bericht gewist
  uint16_t max_load_us = 0;    // zet zelf: de duur van het langste blok (process() en het werk eromheen) in microseconden (bijv. met de DWT-cyclusteller); wordt na elk STATS-bericht gewist.
                               // De editor rekent hier het cpu-percentage mee uit (t.o.v. de duur van een blok); 0 = niet gemeten
};

class Engine {
 public:
  union DWord { uintptr_t u; float* p; void* v; };   // een woord van het voorbereide programma (intern; publiek voor de blokkernels)
  Engine();

  // Ook als de samplerate verandert (met de audio stil): buffers worden leeg en de DaisySP-boxen beginnen opnieuw.
  void init(float sampleRate);                       // roep voor de eerste process(), feed() en deserialize() aan, na hw.Init() (SDRAM)
  void setWriter(WriteFn fn, void* user = nullptr) { write_ = fn; write_user_ = user; }
  void setSaver(SaveFn fn, void* user = nullptr, SaveStepFn stepFn = nullptr) { save_ = fn; save_user_ = user; saveStep_ = stepFn; }
  // Optioneel: de profiler (rekentijd per box, PROFILE). De kern roept `fn(true)` aan als de editor hem aanzet en `fn(false)` bij uit;
  // zet dan een timer aan die profileSample() zo'n 20000 keer per seconde aanroept, met een hogere interruptprioriteit dan de audio
  // (anders ziet hij nooit wat process() doet). Kies een frequentie die geen veelvoud van de bloksnelheid is (bijv. 19997 Hz).
  // Zonder setProfiler weigert de kern PROFILE.
  void setProfiler(ProfilerFn fn) { profiler_ = fn; }
  // Optioneel: berichten voor de firmware-update (UPDATE) gaan zoals ze zijn naar `fn`; antwoorden met sendUpdate(). Zie Update.h. Zonder
  // setUpdater weigert de kern UPDATE.
  using UpdateFn = void (*)(void* user, const uint8_t* payload, size_t len);
  void setUpdater(UpdateFn fn, void* user) { update_ = fn; updateUser_ = user; }
  bool sendUpdate(const uint8_t* payload, size_t len);   // false: de verbinding is bezig, probeer het later weer
  void profileSample();                              // vanuit de timer-interrupt: telt bij de instructie die nu draait
  bool profiling() const { return profState_ != kProfOff; }
  // Optioneel: wat de audio doet als de patch te zwaar is (een blok rekent langer dan het duurt) kiest de editor (OVERLOAD):
  // 0 = gewoon doorrekenen (rafelig), 1 = een blok overslaan met stilte. De kern bewaart alleen de keuze (ook in het opslagbeeld);
  // jouw audio-callback doet het werk (direk::Host in Host.h doet het). Zonder setOverloadModes(true) weigert de kern OVERLOAD.
  void setOverloadModes(bool on) { ovlOn_ = on; }
  uint8_t overloadMode() const { return ovl_; }
  // Optioneel: samplerate en blokgrootte kiest de editor (AUDIO), uit wat de firmware hier opgeeft: `n` samplerates (hooguit
  // kAudioRates; de tabel moet blijven bestaan) en blokken van lo..hi samples. De kern bewaart de keuze (ook in het opslagbeeld) en
  // zet zelf niets om: vraag in de hoofdlus takeAudio(), en zo ja: stop de audio, zet de codec om, init(rate) en start weer
  // (direk::Host in Host.h vraagt het voor je). rate en block: waar de firmware mee begint. Zonder setAudioModes weigert de kern AUDIO.
  static constexpr uint8_t kAudioRates = 8;
  void setAudioModes(const uint32_t* rates, uint8_t n, uint16_t lo, uint16_t hi, uint32_t rate, uint16_t block);
  bool takeAudio(uint32_t* rate, uint16_t* block);   // true: er is iets anders gekozen dan bij de vorige keer
  // Optioneel, na setAudioModes: de editor kiest hoe de 8 kanalen USB-audio verdeeld zijn (USB_AUDIO): 0, 2, 4, 6 of 8 naar de patch en
  // de rest terug, of uit (0, 0). Ook dit zit in het opslagbeeld, en een andere keuze komt mee met takeAudio(). Zodra dit aan staat
  // hebben in[] en out[] van process() kAllIn en kAllOut pointers. Zonder setUsbAudio kent de kern usb.in en usb.out niet.
  void setUsbAudio(bool on) { usbCan_ = on; }
  bool usbAudio() const { return usbCan_; }
  // Optioneel: pinnen van de chip voor digital.in/out en analog.in/out (GpioPort). Zonder setGpio kent de kern die nodes niet. Roep dit aan voor
  // deserialize().
  void setGpio(GpioPort* p) { gpio_ = p; }
  // Optioneel: de beschrijving van het bord (board::kJson uit board.h, zie tools/gen_board.py): namen van kanalen en pinnen. De editor vraagt
  // hem op met BOARD en kent zo ook een bord dat hij nooit gezien heeft. De tekst moet blijven bestaan. Zonder setBoard weigert de kern BOARD.
  void setBoard(const char* json, size_t len) { board_ = json; boardLen_ = (uint16_t)len; }
  uint8_t usbIn() const { return usbIn_; }
  uint8_t usbOut() const { return usbOut_; }
  // Een tick (blokdeel, bediening, MIDI) om de zoveel process()-aanroepen: voor blokken die veel korter zijn dan 1 ms. Gewoon 1.
  void setBlocksPerTick(uint32_t k) { tickEvery_ = k ? k : 1; tickIn_ = 0; }

  // ---- audio ----------------------------------------------------------------
  // in[0..kAudioIn-1] en out[0..kAudioOut-1]: pointers naar `n` samples; `in` zelf of een nullptr-ingang is stilte, een nullptr-uitgang wordt overgeslagen.
  // Uitgangen die geen audio.out schrijft krijgen 0. Met setUsbAudio(true) volgen daarna de 8 kanalen van usb.in en usb.out.
  // span: voor de tijd van zoveel samples (0 = n). Met n < span rekent de graph op een lagere samplerate, maar toonhoogte en tempo
  // blijven gelijk: phasor/lfo, slide, delay en de DaisySP-boxen rekenen om; de patch zelf blijft de gewone samplerate en blokgrootte
  // zien. De n samples liggen gelijk verdeeld over de span; het uitrekken naar span samples doet de aanroeper. direk::Host gebruikt dit niet.
  void process(const float* const* in, float* const* out, size_t n, size_t span = 0);

  // ---- verbinding met de editor -----------------------------------------------
  void feed(const uint8_t* data, size_t len);        // ontvangen bytes van de PC
  void feed(uint8_t b);
  void poll(uint32_t nowMs);                         // dump, opslaan, waarden en statistieken naar de PC

  // ---- MIDI: jij levert het, de graph geeft het terug ------------------------------
  void midiIn(uint8_t status, uint8_t d1, uint8_t d2 = 0);   // een compleet kanaalbericht (0x80..0xEF), clock/start/stop/continue (F8, FA..FC) of song position (F2)
  void midiIn(const uint8_t* bytes, size_t len);             // ruwe stroom (UART), ook running status en realtime-bytes
  bool midiOut(uint8_t msg[3]);                              // true als er een bericht klaarstond (3 bytes: status, d1, d2)
  size_t sysexOut(uint8_t* buf, size_t cap);                 // een compleet sysex-bericht (F0 ... F7) of 0; cap >= kSysexMax is altijd genoeg
  static constexpr size_t kSysexMax = 256;                   // langste sysex-bericht, met F0 en F7 (midi.sysexoutbuf, midi.sysexout)
  bool learning() const { uint8_t r = learnReq_; return r ? r > 1 : learn_; }   // een LEARN van de editor wacht op het volgende bericht

  // ---- permanent geheugen ---------------------------------------------------------
  size_t serialize(uint8_t* buf, size_t cap) const;          // 0 als cap te klein is; kBlobMax bytes is altijd genoeg
  bool deserialize(const uint8_t* buf, size_t len);          // false bij een ongeldig of ander-versie beeld (de graph blijft dan leeg)
  uint8_t* blobBuffer();                                     // werkbuffer van kBlobMax bytes (SAVE gebruikt hem): om een beeld in te
                                                             // laden voor deserialize(), alleen in de hoofdlus
  float sampleRate() const { return sr_; }

  // ---- directe toegang (tests, eigen UI) ----------------------------------------------
  float cell(int i) const { return m_[i]; }
  void setCell(int i, float v) { m_[i] = v; wake(); }
  uint16_t progLen() const { return plen_[active_]; }
  void reset();                                              // wist graph en cellen (zoals RESET van de editor)

  // ---- de geheugenpool ------------------------------------------------------------------------------------
  // Een pool voor alles: cellen (in- en uitgangen van de boxes, parameters, constanten, toestand), DaisySP-objecten en buffers.
  // De EDITOR maakt de indeling; de MCU meldt in PONG hoe groot de pool is en hoeveel bytes elk DaisySP-object nodig heeft,
  // en controleert bij elke PROG_COMMIT alleen of de indeling klopt (binnen de pool, niets overlapt; anders ERROR(BAD_ADDR)).
  // Adressen zijn woorden van 4 bytes. De pool bestaat uit twee stukken achter elkaar in die adresruimte:
  //   snel  (intern RAM)  woorden 0 .. fast/4-1: de cellen (0 .. DIREK_MAX_CELLS-1), daarna kleine objecten
  //   groot (SDRAM)       woorden fast/4 .. (fast+big)/4-1: grote objecten en buffers
  // Standaard eigen arrays van DIREK_POOL_FAST_BYTES (48 kB) en DIREK_POOL_BIG_BYTES (met -DDIREK_POOL_SDRAM in de SDRAM: 64 MB min
  // DIREK_SDRAM_RESERVE = 4 MB voor je eigen DSY_SDRAM_BSS, dus 60 MB; zonder SDRAM 4 MB). Eigen geheugen: setPool() voor de eerste
  // PROG_COMMIT / deserialize(); beide 8-byte uitgelijnd, `fast` minstens 4 * DIREK_MAX_CELLS bytes (anders false en blijft de oude pool).
  bool setPool(void* fast, size_t fastBytes, void* big, size_t bigBytes);
  size_t poolBytes(int part) const { return (size_t)memW_[part] * 4; }    // 0: snel, 1: groot

  Stats stats;
  uint16_t cellsDivMs = 50;                                  // interval tussen CELLS-stukjes (editor: SETTINGS)

 private:
  // frame-laag
  void handleFrame(uint8_t* data, size_t len);
  bool send(uint8_t cmd, const uint8_t* payload, size_t len);
  void sendError(uint8_t code, uint16_t detail);
  void cmdPing();
  void cmdBoard(const uint8_t* p, size_t len);
  void cmdMemWrite(const uint8_t* p, size_t len);
  void cmdProgWrite(const uint8_t* p, size_t len);
  void cmdProgCommit(const uint8_t* p, size_t len);
  void cmdMetaWrite(const uint8_t* p, size_t len);
  void cmdSettings(const uint8_t* p, size_t len);
  bool validate(const uint8_t* p, size_t len, size_t ctl, uint16_t* at, uint8_t* code) const;
  static bool onBoundary(const uint8_t* p, size_t len, size_t at);   // begint er een instructie op `at` (of is het het einde)?
  bool install(uint8_t slot, uint16_t n, uint16_t ctl, uint16_t* at, uint8_t* code);   // PROG_COMMIT en deserialize
  void cmdDump(const uint8_t* p, size_t len);
  void stepDump();
  void stepProfile(uint32_t now);
  bool sendCells();
  bool sendStats();
  void trackPeaks(const float* const* in, float* const* out, size_t n);
  // de pool
  struct Region { uint32_t a, n; };                         // woorden [a, a+n)
  float* word(uint32_t a) const { return a < memW_[0] ? (float*)mem_[0] + a : (float*)mem_[1] + (a - memW_[0]); }
  bool regionOf(const uint8_t* p, Region* r) const;         // het geheugen van een instructie (buffer of DaisySP-object)
  bool inPool(const Region& r) const;                       // binnen een stuk van de pool, niet in de cellen
  void buildBufTable(uint8_t slot);
  void setPins(const uint8_t* p, size_t len);               // de pinnen van dit programma klaarzetten, als het andere zijn dan nu
  bool isNew(uint8_t slot, const uint8_t* p) const;         // object/buffer zit niet (zo) in het draaiende programma
  bool prepare(uint8_t slot, uint16_t* at);                 // false: een nieuw object/buffer overlapt het draaiende programma
  void startNew(uint8_t slot);                              // nieuwe buffers wissen, nieuwe DaisySP-objecten starten
  // graph
  void decode(uint8_t slot);                                 // bytecode van `slot` -> dec_[slot] (hoofdlus, voor de wissel)
  // w..end over n samples (profiler: curW_ wijst naar de kop die draait)
  void runProg(const DWord* w, const DWord* end, const float* const* in, float* const* out, uint32_t n);
  uint32_t runN_ = 1;                                     // samples van het stuk dat runProg nu draait (midi.sysexoutbuf verandering: alleen de laatste)
  void runIsland(const DWord* w, const DWord* end, const float* const* in, float* const* out, uint32_t s);
  // eigen bloklus voor typen met een ander blokalgoritme (phasor, z, blokvertraging, audio.in/out, delay, DaisySP); false = runGen
  bool runFast(uint8_t op, const DWord* w, uint32_t n, const float* const* in, float* const* out);
  // een instructie, sample s; B: in een blok (een ingang kan een tijdelijke buffer zijn), anders in een eiland (alleen cellen)
  // Wat een instructie in blokmodus nodig heeft, een keer per stuk uit het programma gehaald (runGen): ingangen (pointer en masker:
  // 0 = vast, ~0 = per sample), uitgangscel, tijdelijke uitgangsbuffer, toestand, extra en de imm-bytes
  struct Hoist { const float* P[9]; uint32_t M[9]; float* D; float* O; float* S; uintptr_t X; uint8_t I[4]; };
  template <bool B, int V = -1> inline float step(uint8_t op, const DWord* w, uint32_t s, const float* const* in, float* const* out,
                                    const Hoist* H = nullptr);
  template <uint8_t OP, int V> inline void runTiny(float* __restrict o, const DWord* w, uint32_t n, const float* const* in,
                                                   float* const* out, const Hoist* h);
  template <uint8_t OP> inline void runGen(const DWord* w, uint32_t head, uint32_t n, const float* const* in, float* const* out);
  void setRate(float rate, float up);                      // rate_ en up_, ook voor de DaisySP-boxen
  // midi
  void midiMsg(uint8_t status, uint8_t d1, uint8_t d2);
  void pushMidiOut(uint8_t a, uint8_t b, uint8_t c);
  uint8_t midiOutFree() const { return (uint8_t)((mo_r_ - mo_w_ - 1) & 63); }
  // F0, m[0..] als bytes tot de eerste negatieve waarde, F7; false als het niet past. Met copy: precies n bytes (negatief = 0),
  // en de verstuurde bytes komen in copy[0..n) (modus verandering)
  bool pushSysex(const float* m, uint32_t n, float* copy = nullptr);
  void learnStart();                                                    // LEARN-verzoek van feed() overnemen (MIDI-kant)
  void learnMsg(uint8_t kind, uint8_t ch, uint8_t d1, bool nrpnPart);   // LEARN: meldt het eerste passende bericht
  void learnDone(uint8_t len);
  void nrpnCC(uint8_t ch, uint8_t d1, uint8_t d2);         // CC 99/98/101/100/6/38: NRPN-parser per kanaal
  int nrpnFind(uint32_t key, bool insert);                 // slot in nrpn_ (of -1)

  struct Chan {
    uint8_t cc[128];
    int16_t bend;            // -8192..8191
    uint8_t held[16];        // bit per noot: ingedrukt (voor MIDI-learn)
    uint8_t nvel[128];       // velocity per noot, 0 na het loslaten; bit 7 wisselt bij elk bericht (voor MIDI-learn)
    uint8_t pat[128];        // polyfone aftertouch per noot
    uint8_t press, prog;     // kanaal-aftertouch en het laatste program change
    uint8_t nrpnSel;         // bit 0/1: CC 99/98 ooit ontvangen, bit 2: een NRPN gekozen (en daarna geen RPN)
  };

  // NRPN-waarden: open adressering op sleutel 1 + (kanaal << 14 | parameter); 0 = leeg. Alleen de hoofdlus schrijft
  // (eerst de waarde, dan de sleutel), process() leest. Vol: nieuwe parameters worden genegeerd.
  static constexpr int kNrpnSlots = 256;
  // val: 14 bit (na CC 38, 96, 97); msb: 7 bit (na CC 6, 96, 97); coarse: grof deel voor de volgende CC 38, + 0x80 zolang die er nog niet is
  struct NrpnSlot { volatile uint32_t key; volatile uint16_t val; volatile uint8_t msb, coarse; };
  static bool isData(uint8_t cc) { return cc == 6 || cc == 38 || cc == 96 || cc == 97; }
  static bool nrpnOn(const Chan& c) { return c.nrpnSel == 7 && !(c.cc[99] == 127 && c.cc[98] == 127); }   // 127, 127: null
  NrpnSlot nrpn_[kNrpnSlots];

  float* m_ = nullptr;                     // de cellen: het begin van het snelle deel van de pool
  uint8_t (*prog_)[DIREK_MAX_PROG];        // [2]; alleen in de hoofdlus, pas bruikbaar na init() (SDRAM)
  uint16_t plen_[2] = {};
  uint16_t clen_[2] = {};                  // de eerste clen_ bytes: het blokdeel (een keer per blok, zie process()); de rest per sample
  // Vier grote tabellen staan buiten het object (Engine.cpp), zodat ze in een ander geheugen kunnen: dec_ in het DTCM
  // (DIREK_DTCM), prog_ en meta_ in de SDRAM (DIREK_POOL_SDRAM). Er is dus een Engine per firmware, net als bij de standaardpool.
  DWord* dec_[2];                          // voorbereid programma (kDecWords woorden): celadressen als pointers (zie decode())
  uint16_t dlen_[2] = {};
  uint16_t dctl_[2] = {};                  // kop van de eerste instructie na het blokdeel (of dlen_)
  uint16_t dfirst_[2] = {};                // kop van de eerste instructie (er kan toestand/extra voor staan)
  uint16_t ninstr_[2] = {}, nctl_[2] = {}; // aantal instructies, en hoeveel daarvan in het blokdeel
  // delay in een lus (delay.rd ... delay.wr) die niet samen in een eiland zitten: eerst een heel stuk lezen, dan schrijven. Dat kan
  // alleen als het stuk niet langer is dan de vertraging: process() neemt het minimum over deze time-cellen (blokdeel of constante).
  static constexpr uint8_t kMaxDlim = 32, kDlimAll = 0xFF;   // kDlimAll: meer dan kMaxDlim, dan stukken van 1 sample
  const float* dlim_[2][kMaxDlim];
  uint8_t ndlim_[2] = {};
  // profiler: steekproeven per instructie over een meetvenster (ongeveer 1 s). profileSample() (timer-interrupt) telt zolang
  // profState_ = kProfRun; de hoofdlus vraagt kProfFreeze, profileSample() bevestigt met kProfFrozen, dan leest en wist alleen de hoofdlus.
  static constexpr int kMaxInstr = DIREK_MAX_PROG / 4 + 1;   // de kortste instructie is 4 bytes
  enum : uint8_t { kProfOff, kProfRun, kProfFreeze, kProfFrozen };
  uint16_t* profAcc_;                      // kMaxInstr tellers (blijven op 0xFFFF staan)
  // De kop van de instructie die nu draait (bits 8..21 = haar nummer); nullptr = buiten process(), &restW_ = in process() maar
  // tussen de instructies (nummer 0x3FFF). Een pointer opslaan is goedkoper dan een teller bijhouden: dat telt per instructie.
  const DWord* volatile curW_ = nullptr;
  DWord restW_ = {(uintptr_t)0x3FFFu << 8};
  volatile uint32_t profTotal_ = 0, profRest_ = 0; // alle steekproeven in het venster / die in process() buiten de instructies
  volatile uint8_t profState_ = kProfOff;
  bool profDirty_ = false;                 // het programma wisselde in dit venster: niet sturen
  int32_t profSend_ = -1;                  // volgende instructie om te sturen (-1 = niet aan het sturen)
  uint32_t lastProf_ = 0;
  UpdateFn update_ = nullptr;
  void* updateUser_ = nullptr;
  ProfilerFn profiler_ = nullptr;
  bool ovlOn_ = false;                     // setOverloadModes: de firmware kent de overbelastingsmodi
  bool audioOk(uint32_t rate, uint16_t block) const;
  const uint32_t* audRates_ = nullptr;       // AUDIO: wat de firmware kan (setAudioModes), de keuze, en wat er al is ingesteld
  uint8_t audN_ = 0;
  uint16_t audLo_ = 0, audHi_ = 0, audBlock_ = 0, setBlock_ = 0;
  uint32_t audRate_ = 0, setRate_ = 0;
  bool usbCan_ = false;                      // USB_AUDIO: kan het, de keuze, en wat er al is ingesteld
  GpioPort* gpio_ = nullptr;
  GpioUse pins_ = {};                        // wat er nu klaarstaat
  uint8_t usbIn_ = 0, usbOut_ = 0, setUsbIn_ = 0;
  uint8_t setUsbOut_ = 0;
  static bool usbOk(uint8_t in, uint8_t out) { return (!in && !out) || (in + out == kUsbCh && !(in & 1)); }
  uint32_t tickEvery_ = 1, tickIn_ = 0, tickSamps_ = 0;   // een tick om de zoveel blokken; blokken tot de volgende; samples per tick
  volatile uint8_t ovl_ = 0;               // gekozen modus (OVERLOAD), 0 of 1
  volatile uint8_t active_ = 0;
  // idle.skip: zoveel ticks draaien de bediening, de MIDI-waarden en wat daarvan afhangt nog. Elke gebeurtenis (MIDI, MEM_WRITE, een ander
  // programma) zet hem op 2, na de wijziging zelf: komt process() er net tussen, dan ziet de tick erna hem. De tweede tick zet de puls van
  // een trigger terug. evRun_: de keuze voor deze tick; evProg_: het programma van de vorige tick.
  void startTick();
  void wake() {
#if defined(__GNUC__)
    __asm__ volatile("" ::: "memory");     // de compiler laat de wijziging zelf voor deze schrijfactie staan
#endif
    events_ = 2;
  }
  volatile uint8_t events_ = 2;
  bool evRun_ = true;
  uint8_t evProg_ = 0;
  bool patching_ = false;                  // er zijn stukken van een nieuw programma binnen, de PROG_COMMIT nog niet
  bool lost_ = false;                      // er kwam een bericht beschadigd binnen: misschien een stuk van het programma (zie cmdProgCommit)
  uint16_t watch_ = 0;
  uint8_t* meta_;                          // DIREK_META_BYTES; pas bruikbaar na init() (SDRAM)
  bool metaInit_ = false;                  // init() wist meta_ alleen de eerste keer
  struct BufDef { float* mem; uint32_t off, size; };
  BufDef bufs_[2][DIREK_NBUF];                // per programma: waar elke buffer ligt (size 0 = geen)
  const BufDef* curBuf_ = bufs_[0];        // tabel van het programma dat nu draait (alleen audio-kant)
  uint8_t* mem_[2];                        // de pool: 0 snel (intern RAM), 1 groot (SDRAM)
  uint32_t memW_[2];                       // grootte in woorden
  volatile float inPk_[kAudioIn] = {}, outPk_[kAudioOut] = {}; // piek per kanaal sinds het laatste ACTIVITY-bericht
  // aantal MIDI-berichten in/uit: alleen de MIDI- of audio-kant telt op; poll() stuurt het verschil met wat hij al meldde
  volatile uint32_t midiInTot_ = 0, midiOutTot_ = 0;
  uint32_t midiInSent_ = 0, midiOutSent_ = 0;
  uint32_t lastAct_ = 0;
  float invSr_ = 1.0f / DIREK_DEFAULT_SAMPLE_RATE;
  float oscInv_ = 1.0f / DIREK_DEFAULT_SAMPLE_RATE;   // phasor/lfo: tijd per stap (blokdeel: een tick = het hele blok, anders een sample)
  float sr_ = DIREK_DEFAULT_SAMPLE_RATE;
  float meterK_ = 0.99993f;          // meter: verval per sample (ca. 0,3 s tot 1/e bij 48 kHz); init() rekent het uit
  uint32_t blk_ = 0, uptime_ = 0;    // samples van de laatste process(); samples sinds de start (24 bit, op de gewone samplerate)
  uint32_t nom_ = 0;                 // de span van de laatste process(): wat de patch als blokgrootte ziet (= samples per tick)
  float rate_ = 1.0f, up_ = 1.0f;    // n / span en span / n; in het blokdeel is rate_ 1 (dat telt in ticks)

  Chan chan_[16];
  uint8_t mo_[64][3];
  volatile uint8_t mo_w_ = 0, mo_r_ = 0;
  uint8_t so_[1024];                       // sysex-uitgang: hele berichten achter elkaar (F0 ... F7), de audio-kant schrijft
  volatile uint16_t so_w_ = 0, so_r_ = 0;
  // ruwe MIDI-ingang (midi.in, block-rate): de hoofdlus zet elk bericht in deze ring, process() haalt er een per tick uit
  volatile uint8_t mi_[64][3];
  volatile uint8_t mi_w_ = 0, mi_r_ = 0;
  float rawSt_[DIREK_BLOCK_MAX] = {}, rawD1_[DIREK_BLOCK_MAX] = {}, rawD2_[DIREK_BLOCK_MAX] = {}, rawNew_[DIREK_BLOCK_MAX] = {}; // [0]: het bericht van deze tick
  float rawLast_[3] = {};                  // het laatst gehaalde bericht (blijft staan tot er een nieuw is)
  // midi.clock: de MIDI-kant telt en zet, process() kijkt een keer per tick wat er bij kwam
  volatile uint32_t clkPos_ = 0, clkLast_ = 0, clkCont_ = 0;   // nummer van de volgende clock sinds start, van de laatste, en waar continue verdergaat
  volatile uint8_t clkN_ = 0, clkStarts_ = 0, clkConts_ = 0, clkRun_ = 0;
  uint8_t clkNSeen_ = 0, clkStartsSeen_ = 0, clkContsSeen_ = 0;
  uint8_t clkTick_ = 0;                    // aantal clocks in deze tick
  bool clkTickStart_ = false, clkTickCont_ = false;
  // midi.note: alleen de notenberichten, letterlijk; process() haalt er een per tick uit
  volatile uint8_t mn_[32][3];
  volatile uint8_t mn_w_ = 0, mn_r_ = 0;
  uint8_t noteMsg_[3] = {};                // het notenbericht van deze tick
  bool noteNew_ = false;
  uint32_t up0_ = 0;                       // uptime_ bij de eerste sample van het stuk
  float tmp_[DIREK_TMP_BUFS][DIREK_BLOCK_MAX];    // tijdelijke buffers: een draad tussen boxes die per blok rekenen
  float junk_[DIREK_BLOCK_MAX];               // kernels met toestand zonder lezer in het blok schrijven hierheen (een lus, geen test)
  volatile uint8_t lastIn_[3] = {}, lastSeq_ = 0; // laatst ontvangen bericht en volgnummer, voor de editor (ACTIVITY)
  bool savedSend_ = false;                 // SAVED moet nog naar de editor (USB was bezig)
  bool saving_ = false;                    // opslaan in stappen loopt (SaveStepFn)
  SaveStepFn saveStep_ = nullptr;
  // cellen die de editor beheert (MEM_WRITE zonder toestandsvlag: constanten, standen van knoppen/sliders/getalboxen, triggers):
  // alleen die gaan in het opslagbeeld. De rest is toestand (fases, tellers) of wordt elke sample opnieuw berekend; die begint na een herstart op 0.
  uint8_t keep_[DIREK_MAX_CELLS / 8] = {};
  volatile uint8_t learnReq_ = 0;          // LEARN-commando (feed): modus + 1; de MIDI-kant neemt het over bij het volgende bericht
  volatile uint8_t lastOut_[3] = {}, lastOutSeq_ = 0; // laatst verzonden bericht en volgnummer (gezet in de audio-interrupt)
  volatile bool learn_ = false;
  volatile bool learnNrpn_ = false;        // LEARN 2: wacht alleen op een NRPN (CC 99/98 + 6/38), geen losse CC/noot/bend
  volatile bool learnAny_ = false;         // LEARN 3: CC, noot, bend of NRPN; de CC's van een NRPN (99/98/101/100, en 6/38 erna) tellen niet los
  volatile bool learned_ = false;
  uint8_t learnedMsg_[4] = {};             // soort (0 CC, 1 noot, 2 bend, 3 NRPN, 4 kanaal-AT, 5 poly-AT, 6 program), kanaal, nummer (NRPN: MSB en LSB)
  uint8_t learnedLen_ = 3;
  int16_t learnHeld_ = -1;                 // LEARN 3: de ingedrukte noot die nog wacht (-1 = geen); aftertouch erop gaat voor
  uint8_t learnHeldCh_ = 0;
  uint8_t mstatus_ = 0, mdata_[2] = {}, mcount_ = 0;
  bool msysex_ = false;

  WriteFn write_ = nullptr;
  void* write_user_ = nullptr;
  SaveFn save_ = nullptr;
  void* save_user_ = nullptr;

  const char* board_ = nullptr;
  uint16_t boardLen_ = 0;

  uint8_t rx_[640];
  size_t rxLen_ = 0;
  bool rxOverflow_ = false;
  bool pongReq_ = false, saveReq_ = false;
  bool dumpOn_ = false;                    // er loopt een gevraagd stuk (cmdDump, stepDump)
  uint8_t dumpKind_ = 0;                   // 0 kop, 1 programma, 2 cellen, 3 meta
  uint32_t dumpFirst_ = 0, dumpAt_ = 0, dumpEnd_ = 0;   // in bytes
  uint32_t dumpCrc_ = 0;                   // over wat er van dit stuk verstuurd is
  uint16_t sweep_ = 0;
  uint32_t lastCells_ = 0, lastStats_ = 0;
  bool timeInit_ = false;
};

}  // namespace direk
