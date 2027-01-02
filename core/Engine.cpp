#include "Engine.h"

#include <math.h>
#include <string.h>

#ifdef DIREK_DAISYSP
#include "EngineDaisySP.h"
#endif

namespace direk {

// ---- hulpfuncties ---------------------------------------------------------
static uint8_t crc8(const uint8_t* d, size_t n) {
  uint8_t crc = 0;
  while (n--) {
    crc ^= *d++;
    for (int k = 0; k < 8; k++) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
  }
  return crc;
}

static size_t cobsEncode(const uint8_t* in, size_t n, uint8_t* out) {
  size_t r = 0, w = 1, codeIdx = 0;
  uint8_t code = 1;
  while (r < n) {
    if (in[r] == 0) {
      out[codeIdx] = code; code = 1; codeIdx = w++; r++;
    } else {
      out[w++] = in[r++]; code++;
      if (code == 0xFF) { out[codeIdx] = code; code = 1; codeIdx = w++; }
    }
  }
  out[codeIdx] = code;
  return w;
}

// in-place; geeft 0 bij een fout
static size_t cobsDecode(uint8_t* buf, size_t n) {
  size_t r = 0, w = 0;
  while (r < n) {
    uint8_t code = buf[r++];
    if (code == 0) return 0;
    size_t k = code - 1;
    if (r + k > n) return 0;
    while (k--) buf[w++] = buf[r++];
    if (code != 0xFF && r < n) buf[w++] = 0;
  }
  return w;
}

static inline uint16_t rd16(const uint8_t* p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static inline void wr16(uint8_t* p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static inline float rdf(const uint8_t* p) { float f; memcpy(&f, p, 4); return f; }
static inline void wrf(uint8_t* p, float f) { memcpy(p, &f, 4); }

static inline float b2f(bool b) { return b ? 1.0f : 0.0f; }
static inline float phaseShift(float t, float shift) {   // fase t (0..1) verschoven, weer in [0, 1): afronding kan precies 1 geven
  float x = t + shift;
  x -= floorf(x);
  return x < 1.0f ? x : 0.0f;
}
static inline int32_t toInt(float x) {           // het gehele deel (naar beneden) voor de bit-nodes
  if (!(x > -1e9f)) return -1000000000;
  if (x > 1e9f) return 1000000000;
  return (int32_t)floorf(x);
}
static inline int chanOf(float x) { int c = (int)(x + 0.5f) - 1; return c < 0 ? 0 : (c > 15 ? 15 : c); }   // kanaal 1..16 -> 0..15 zoals in een MIDI-bericht
static inline int ccOf(float x) { int c = (int)(x + 0.5f); return c < 0 ? 0 : (c > 127 ? 127 : c); }
static inline int nrpnOf(float x) { int c = (int)(x + 0.5f); return c < 0 ? 0 : (c > 16383 ? 16383 : c); }
static inline uint32_t nrpnKey(int ch, int num) { return 1u + (((uint32_t)ch << 14) | (uint32_t)num); }

// het aantal gezette bits in een bitmap van DIREK_MAX_CELLS bits (keep_: de bewaarde cellen)
static unsigned countBits(const uint8_t* bits) {
  unsigned n = 0;
  for (int i = 0; i < DIREK_MAX_CELLS; i++) n += (bits[i >> 3] >> (i & 7)) & 1;
  return n;
}

static inline uint32_t rd32(const uint8_t* p) { return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static inline void wr32(uint8_t* p, uint32_t v) { for (int k = 0; k < 4; k++) p[k] = (uint8_t)(v >> (8 * k)); }
static inline uint32_t rd24(const uint8_t* p) { return ((uint32_t)p[0] << 16) | ((uint32_t)p[1] << 8) | p[2]; }

// Instructie: [op][dst u16][toestand u16?][ingangen u16...][imm?][ruwe bytes]. Celadressen zijn u16 (little-endian);
// immAt(op) is waar de bytes na de celadressen beginnen.
static inline uint8_t immAt(uint8_t op) { return (uint8_t)((DIREK_NSTATE[op] ? 6 : 4) + 2 * DIREK_NIN[op]); }
// Draad met blokvertraging (zb.rd/zb.wr, hetzelfde object in de pool): woord 0 = schrijfplek, 1 = vooruit gelezen samples (zb.rd
// telt op, zb.wr af), 2.. = ring van DIREK_BLOCK_MAX samples. zb.rd leest de sample van een blok (de blokgrootte van process(), hooguit
// DIREK_BLOCK_MAX) eerder. Een stuk is nooit langer dan het blok, dus eerst een heel stuk lezen en dan schrijven kan altijd.
static constexpr uint32_t kZbRing = DIREK_BLOCK_MAX;
static inline uint32_t zbIdx(float x) { return (uint32_t)(x >= 0.0f ? x : 0.0f) % kZbRing; }   // een cel kan alles bevatten
static inline uint32_t zbAhead(float x) { return x >= 0.0f ? (x <= (float)kZbRing ? (uint32_t)x : kZbRing) : 0u; }   // 0..kZbRing

// het soort object: delay en delay.rd (een delay in een lus) zijn hetzelfde object, dus een delay die in of uit een lus gaat houdt zijn inhoud
static inline uint8_t objType(uint8_t op) { return op == DIREK_DSP_DELAY_RD ? (uint8_t)DIREK_DSP_DELAY : op; }
static_assert(DIREK_MAX_PROG / 4 + 1 < 0x3FFF, "de kop van een voorbereide instructie heeft 14 bits voor haar nummer (0x3FFF = geen)");

// ---- de geheugenpool ------------------------------------------------------------------------------------------------
// Snel deel (intern RAM): de cellen en kleine objecten. Groot deel: met -DDIREK_POOL_SDRAM in de Daisy SDRAM (zelfde sectie als
// DSY_SDRAM_BSS uit libDaisy) en standaard alles wat er van de 64 MB overblijft na DIREK_SDRAM_RESERVE (4 MB voor je eigen
// DSY_SDRAM_BSS-variabelen); zonder SDRAM 4 MB. Zet ze met -D om, of geef je eigen geheugen met setPool().
#if defined(DIREK_POOL_SDRAM) && !defined(DIREK_POOL_ATTR)
#define DIREK_POOL_ATTR __attribute__((section(".sdram_bss")))
#endif
#ifndef DIREK_POOL_ATTR
#define DIREK_POOL_ATTR
#endif
#ifndef DIREK_POOL_FAST_BYTES
#define DIREK_POOL_FAST_BYTES DIREK_POOL_FAST_DEFAULT
#endif
#ifndef DIREK_POOL_BIG_BYTES
#if defined(DIREK_POOL_SDRAM)
#ifndef DIREK_SDRAM_RESERVE
#define DIREK_SDRAM_RESERVE (4u * 1024u * 1024u)
#endif
#define DIREK_POOL_BIG_BYTES (64u * 1024u * 1024u - DIREK_SDRAM_RESERVE - (uint32_t)((kBlobMax + 7) / 8 * 8) - DIREK_META_BYTES - 2 * DIREK_MAX_PROG)   // het opslagbeeld, de meta en de bytecode staan er ook
#else
#define DIREK_POOL_BIG_BYTES (4u * 1024u * 1024u)
#endif
#endif
static_assert((DIREK_POOL_FAST_BYTES) % 8 == 0 && (DIREK_POOL_FAST_BYTES) >= 4 * DIREK_MAX_CELLS, "het snelle deel van de pool begint met de cellen");
static_assert((DIREK_POOL_BIG_BYTES) % 8 == 0 && ((uint64_t)(DIREK_POOL_FAST_BYTES) + (DIREK_POOL_BIG_BYTES)) / 4 < (1u << 24), "pooladressen zijn 24 bit");
alignas(8) static uint8_t g_poolFast[DIREK_POOL_FAST_BYTES];
// het opslagbeeld voor SAVE: alleen in de hoofdlus gebruikt, dus mag het in de (tragere) SDRAM
static uint8_t g_blob[kBlobMax] DIREK_POOL_ATTR;
uint8_t* Engine::blobBuffer() { return g_blob; }
alignas(8) static uint8_t g_meta[DIREK_META_BYTES] DIREK_POOL_ATTR;     // alleen in de hoofdlus gebruikt
alignas(8) static uint8_t g_prog[2][DIREK_MAX_PROG] DIREK_POOL_ATTR;    // de ontvangen bytecode, ook alleen in de hoofdlus: de audio leest dec_
alignas(8) static uint8_t g_poolBig[(DIREK_POOL_BIG_BYTES) > 0 ? (DIREK_POOL_BIG_BYTES) : 8] DIREK_POOL_ATTR;

// Het voorbereide programma: met -DDIREK_DTCM in het DTCM (zelfde sectie als DSY_DTCM_BSS uit
// libDaisy), zonder wachttijd en buiten het SRAM. Die sectie wordt bij het opstarten niet gewist: dat hoeft niet, want dec_ wordt
// alleen gelezen tot dlen_ (0 tot de eerste decode()), en de tellers van de profiler worden gewist als het meten begint.
#if defined(DIREK_DTCM) && !defined(DIREK_FAST_ATTR)
#define DIREK_FAST_ATTR __attribute__((section(".dtcmram_bss")))
#endif
#ifndef DIREK_FAST_ATTR
#define DIREK_FAST_ATTR
#endif
static Engine::DWord g_dec[2][kDecWords] DIREK_FAST_ATTR;
static uint16_t g_profAcc[DIREK_MAX_PROG / 4 + 1] DIREK_FAST_ATTR;

// De velden hebben hun beginwaarde in Engine.h; hier de pool en de grote tabellen.
Engine::Engine() {
  mem_[0] = g_poolFast; memW_[0] = (DIREK_POOL_FAST_BYTES) / 4;
  mem_[1] = g_poolBig; memW_[1] = (DIREK_POOL_BIG_BYTES) / 4;
  m_ = (float*)mem_[0];
  memset(m_, 0, DIREK_MAX_CELLS * sizeof(float));
  dec_[0] = g_dec[0]; dec_[1] = g_dec[1];
  profAcc_ = g_profAcc;
  prog_ = g_prog;
  meta_ = g_meta;                                        // deze twee niet hier wissen: de SDRAM werkt pas na hw.Init()
  memset(chan_, 0, sizeof chan_);
  memset((void*)nrpn_, 0, sizeof nrpn_);
  memset(bufs_, 0, sizeof bufs_);
}

void Engine::init(float sampleRate) {
  sr_ = sampleRate > 1.0f ? sampleRate : (float)DIREK_DEFAULT_SAMPLE_RATE;
  invSr_ = 1.0f / sr_;
  oscInv_ = invSr_;
  meterK_ = expf(-1.0f / (0.3f * sr_));
  if (!metaInit_) { memset(prog_, 0, sizeof g_prog); memset(meta_, 0, DIREK_META_BYTES); metaInit_ = true; }
  if (plen_[active_]) startNew(active_);                 // andere samplerate: alles wat ervan afhangt opnieuw
  tickIn_ = 0;
  wake();
}

void Engine::setAudioModes(const uint32_t* rates, uint8_t n, uint16_t lo, uint16_t hi, uint32_t rate, uint16_t block) {
  audRates_ = rates; audN_ = n < kAudioRates ? n : kAudioRates;
  audLo_ = lo; audHi_ = hi;
  audRate_ = setRate_ = rate; audBlock_ = setBlock_ = block;
}

bool Engine::audioOk(uint32_t rate, uint16_t block) const {
  if (block < audLo_ || block > audHi_) return false;
  for (uint8_t k = 0; k < audN_; k++) if (audRates_[k] == rate) return true;
  return false;
}

bool Engine::takeAudio(uint32_t* rate, uint16_t* block) {
  if (audRate_ == setRate_ && audBlock_ == setBlock_ && usbIn_ == setUsbIn_ && usbOut_ == setUsbOut_) return false;
  setUsbIn_ = usbIn_; setUsbOut_ = usbOut_;
  *rate = setRate_ = audRate_; *block = setBlock_ = audBlock_;
  return true;
}

// ---- DaisySP-instanties --------------------------------------------------------------------
static inline bool isDsp(uint8_t op) { return op >= DIREK_DSP_FIRST && op < DIREK_NTYPES; }

static inline bool usbOp(uint8_t op) { return op == DIREK_USB_IN || op == DIREK_USB_OUT; }   // alleen met setUsbAudio
static inline bool gpioOp(uint8_t op) { return op >= DIREK_DIGITAL_IN && op <= DIREK_ANALOG_OUT; }                 // alleen met setGpio
static inline bool supported(uint8_t op) {
#ifdef DIREK_DAISYSP
  if (DIREK_SUPPORTED_DSP[op >> 3] & (1u << (op & 7))) return true;
#endif
  return (DIREK_SUPPORTED[op >> 3] & (1u << (op & 7))) != 0;
}

bool Engine::setPool(void* fast, size_t fastBytes, void* big, size_t bigBytes) {
  if (!fast || fastBytes < 4 * DIREK_MAX_CELLS || ((uintptr_t)fast & 7) || (big && ((uintptr_t)big & 7))) return false;
  if (!big) bigBytes = 0;
  if (((uint64_t)fastBytes + bigBytes) / 4 >= (1u << 24)) return false;
  mem_[0] = (uint8_t*)fast; memW_[0] = (uint32_t)(fastBytes / 8 * 2);
  mem_[1] = (uint8_t*)big; memW_[1] = (uint32_t)(bigBytes / 8 * 2);
  m_ = (float*)fast;
  memset(m_, 0, DIREK_MAX_CELLS * sizeof(float));
  plen_[0] = plen_[1] = 0; dlen_[0] = dlen_[1] = 0;     // een programma in de oude pool klopt niet meer
  clen_[0] = clen_[1] = 0; dctl_[0] = dctl_[1] = 0;
  memset(bufs_, 0, sizeof bufs_);
  return true;
}

// Het geheugen van een instructie in de pool: een buffer ([id][begin u24][grootte u24], in woorden) of een DaisySP-object
// ([adres u24], grootte = wat het object op deze firmware nodig heeft).
bool Engine::regionOf(const uint8_t* p, Region* r) const {
  const uint8_t op = p[0];
  const uint8_t* q = p + immAt(op);
  if (op == DIREK_BUFFER) { r->a = rd24(q + 1); r->n = rd24(q + 4); return true; }
  if (op == DIREK_ZB_RD) { r->a = rd24(q); r->n = 2 + kZbRing; return true; }   // zb.wr schrijft hetzelfde object (geen eigen gebied)
#ifdef DIREK_DAISYSP
  if (isDsp(op)) { r->a = rd24(q); r->n = dsp::size(op) / 4; return true; }
#endif
  return false;
}

// helemaal in het snelle of helemaal in het grote deel, en niet in de cellen
bool Engine::inPool(const Region& r) const {
  if (r.n == 0 || r.a < DIREK_MAX_CELLS) return false;
  const uint64_t e = (uint64_t)r.a + r.n;
  return e <= memW_[0] || (r.a >= memW_[0] && e <= (uint64_t)memW_[0] + memW_[1]);
}

// Zit het object of de buffer van instructie p (programma `slot`) al precies zo in het draaiende programma? Dan houdt het zijn
// toestand/inhoud. Een DaisySP-object: zelfde type op hetzelfde adres (en met dezelfde buffer); een buffer: zelfde plek en grootte.
bool Engine::isNew(uint8_t slot, const uint8_t* p) const {
  const uint8_t a = active_;
  if (slot == a) return true;
  Region r;
  if (!regionOf(p, &r)) return false;
  const uint8_t op = p[0];
  const uint8_t ia = immAt(op);
  const uint8_t* q = p + ia;
  const uint8_t* o = prog_[a];
  for (uint16_t pc = 0; pc < plen_[a]; pc += DIREK_ILEN[o[pc]]) {
    if (objType(o[pc]) != objType(op)) continue;
    Region ro;
    if (!regionOf(o + pc, &ro) || ro.a != r.a || ro.n != r.n) continue;
    if (op != DIREK_BUFFER && DIREK_ILEN[op] - ia > 3) {                          // looper/granular: ook dezelfde buffer
      const BufDef &nb = bufs_[slot][q[3]], &ob = bufs_[a][o[pc + ia + 3]];
      if (nb.off != ob.off || nb.size != ob.size) continue;
    }
    return false;
  }
  return true;
}

// Een nieuw object of een nieuwe buffer wordt in de hoofdlus gestart/gewist terwijl het draaiende programma nog loopt: het mag
// dus niets overlappen wat dat programma gebruikt. De editor zorgt daarvoor (geheugen dat vrijkomt gebruikt hij pas bij de
// volgende wissel); deze controle vangt een fout op voordat het audio (of een object met pointers) beschadigt.
bool Engine::prepare(uint8_t slot, uint16_t* at) {
  const uint8_t a = active_;
  const uint8_t* p = prog_[slot];
  const uint8_t* o = prog_[a];
  for (uint16_t pc = 0; pc < plen_[slot]; pc += DIREK_ILEN[p[pc]]) {
    Region r;
    if (!regionOf(p + pc, &r) || !isNew(slot, p + pc)) continue;
    for (uint16_t oc = 0; slot != a && oc < plen_[a]; oc += DIREK_ILEN[o[oc]]) {
      Region ro;
      if (regionOf(o + oc, &ro) && r.a < ro.a + ro.n && ro.a < r.a + r.n) { *at = pc; return false; }
    }
  }
  return true;
}

void Engine::startNew(uint8_t slot) {
  const uint8_t* p = prog_[slot];
  for (uint16_t pc = 0; pc < plen_[slot]; pc += DIREK_ILEN[p[pc]]) {
    Region r;
    if (!regionOf(p + pc, &r) || !isNew(slot, p + pc)) continue;
    const uint8_t op = p[pc];
    if (op == DIREK_BUFFER || op == DIREK_ZB_RD) { memset(word(r.a), 0, r.n * sizeof(float)); continue; }   // een nieuwe buffer/blokdraad begint leeg
#ifdef DIREK_DAISYSP
    const uint8_t* q = p + pc + immAt(op);
    dsp::Buf b = {nullptr, 0};
    if (DIREK_ILEN[op] - immAt(op) > 3 && bufs_[slot][q[3]].size) { b.mem = bufs_[slot][q[3]].mem; b.size = bufs_[slot][q[3]].size; }
    dsp::init(op, word(r.a), sr_, b);
#endif
  }
}

void Engine::reset() {
  uint8_t other = active_ ^ 1;
  plen_[other] = 0; dlen_[other] = 0;
  memset(bufs_[other], 0, sizeof bufs_[other]);
  active_ = other;                         // de audio draait vanaf het volgende blok een lege graph
  patching_ = lost_ = false;
  watch_ = 0;
  sweep_ = 0;
  setPins(nullptr, 0);
  for (int i = 0; i < DIREK_MAX_CELLS; i++) m_[i] = 0;
  memset(keep_, 0, sizeof keep_);          // de editor schrijft daarna alles opnieuw
}

// ---- verbinding: binnenkomend ------------------------------------------------
void Engine::feed(uint8_t b) {
  if (b != 0) {
    if (rxLen_ < sizeof rx_) rx_[rxLen_++] = b; else rxOverflow_ = true;
    return;
  }
  if (rxOverflow_) { lost_ = true; sendError(DIREK_ERR_BAD_LEN, 0); }
  else if (rxLen_ > 0) handleFrame(rx_, rxLen_);
  rxLen_ = 0;
  rxOverflow_ = false;
}

void Engine::feed(const uint8_t* data, size_t len) {
  for (size_t i = 0; i < len; i++) feed(data[i]);
}

void Engine::handleFrame(uint8_t* data, size_t len) {
  size_t n = cobsDecode(data, len);
  if (n < 2) { lost_ = true; sendError(DIREK_ERR_BAD_LEN, 0); return; }
  if (crc8(data, n - 1) != data[n - 1]) { lost_ = true; sendError(DIREK_ERR_BAD_CRC, 0); return; }
  const uint8_t* p = data + 1;
  size_t plen = n - 2;
  switch (data[0]) {
    case DIREK_CMD_PING:                        // het begin van een verbinding: een overdracht die nog half openstond komt niet meer af,
      if (patching_) saveReq_ = false;          // en een SAVE die daarop wachtte zou cellen en meta van de ene patch bij het programma van de andere zetten
      patching_ = lost_ = false;
      cmdPing();
      break;
    case DIREK_CMD_RESET:       reset(); break;
    case DIREK_CMD_MEM_WRITE:   cmdMemWrite(p, plen); break;
    case DIREK_CMD_PROG_WRITE:  cmdProgWrite(p, plen); break;
    case DIREK_CMD_PROG_COMMIT: cmdProgCommit(p, plen); break;
    case DIREK_CMD_META_WRITE:  cmdMetaWrite(p, plen); break;
    case DIREK_CMD_SETTINGS:    cmdSettings(p, plen); break;
    case DIREK_CMD_SAVE:
      if (!save_) sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_SAVE); else saveReq_ = true;
      break;
    case DIREK_CMD_DUMP:        cmdDump(p, plen); break;
    case DIREK_CMD_OVERLOAD:                    // wat de audio doet bij overbelasting (0 of 1), zie setOverloadModes
      if (plen != 1) { sendError(DIREK_ERR_BAD_LEN, 0); break; }
      if (!ovlOn_) { sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_OVERLOAD); break; }
      if (p[0] > 1) { sendError(DIREK_ERR_BAD_VALUE, p[0]); break; }
      ovl_ = p[0];
      break;
    case DIREK_CMD_AUDIO: {                     // samplerate (u32) en blokgrootte (u16), zie setAudioModes
      if (plen != 6) { sendError(DIREK_ERR_BAD_LEN, 0); break; }
      if (!audN_) { sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_AUDIO); break; }
      const uint32_t rate = rd32(p);
      const uint16_t block = rd16(p + 4);
      if (!audioOk(rate, block)) { sendError(DIREK_ERR_BAD_VALUE, block); break; }
      audRate_ = rate; audBlock_ = block;
      break;
    }
    case DIREK_CMD_USB_AUDIO:                   // kanalen naar de patch, kanalen terug, zie setUsbAudio
      if (plen != 2) { sendError(DIREK_ERR_BAD_LEN, 0); break; }
      if (!usbCan_) { sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_USB_AUDIO); break; }
      if (!usbOk(p[0], p[1])) { sendError(DIREK_ERR_BAD_VALUE, p[0]); break; }
      usbIn_ = p[0]; usbOut_ = p[1];
      break;
    case DIREK_CMD_PROFILE:                     // 1 = rekentijd per box meten en elke seconde sturen, 0 = uit
      if (plen != 1) { sendError(DIREK_ERR_BAD_LEN, 0); break; }
      if (!profiler_) { sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_PROFILE); break; }
      if (p[0]) {
        if (profState_ == kProfOff) {
          memset(profAcc_, 0, sizeof g_profAcc);
          profTotal_ = profRest_ = 0; profDirty_ = false; profSend_ = -1; lastProf_ = lastStats_;
          profState_ = kProfRun;
          profiler_(true);
        }
      } else if (profState_ != kProfOff) {
        profiler_(false);
        profState_ = kProfOff; profSend_ = -1;
      }
      break;
    case DIREK_CMD_LEARN:
      // niet hier zelf zetten: midiIn() kan in een interrupt draaien en midden in een learn zitten. Het verzoek gaat
      // mee met het volgende bericht (zonder bericht valt er ook niets te leren); zie learnStart()
      if (plen != 1) { sendError(DIREK_ERR_BAD_LEN, 0); break; }
      learnReq_ = (uint8_t)(p[0] + 1);
      break;
    case DIREK_CMD_BOARD:       cmdBoard(p, plen); break;
    case DIREK_CMD_UPDATE:                      // nieuwe firmware, zie Update.h
      if (update_) update_(updateUser_, p, plen); else sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_UPDATE);
      break;
    default: sendError(DIREK_ERR_BAD_CMD, data[0]);
  }
}

void Engine::cmdPing() {
  constexpr int kNdsp = DIREK_NTYPES - DIREK_DSP_FIRST;
  uint8_t b[10 + DIREK_BITMAP_BYTES + 11 + 10 + 2 * kNdsp + 7 + 4 * kAudioRates + 7];
  b[0] = DIREK_PROTOCOL_VERSION; wr16(b + 1, DIREK_MAX_CELLS); wr16(b + 3, DIREK_OUT_CELLS); b[5] = DIREK_NTYPES;
  wr16(b + 6, DIREK_MAX_PROG); wr16(b + 8, DIREK_META_BYTES);
  for (int i = 0; i < DIREK_BITMAP_BYTES; i++) {
    b[10 + i] = DIREK_SUPPORTED[i];
#ifdef DIREK_DAISYSP
    b[10 + i] |= DIREK_SUPPORTED_DSP[i];
#endif
  }
  for (int t = 0; t < DIREK_NTYPES; t++)
    if ((usbOp((uint8_t)t) && !usbCan_) || (gpioOp((uint8_t)t) && !gpio_)) b[10 + t / 8] &= (uint8_t)~(1u << (t & 7));
  uint8_t* q = b + 10 + DIREK_BITMAP_BYTES;
  wr16(q, plen_[active_]); wr16(q + 2, DIREK_REPORT_HZ); wr16(q + 4, cellsDivMs);
  wr32(q + 6, (uint32_t)(sr_ + 0.5f));
  q[10] = (uint8_t)(1 | (profiler_ ? 2 : 0) | (ovlOn_ ? 4 : 0) | (audN_ ? 8 : 0) | (usbCan_ ? 16 : 0) | (board_ ? 32 : 0));   // bit 0: MIDI (+ learn), 1: profiler, 2: OVERLOAD, 3: AUDIO, 4: USB_AUDIO, 5: BOARD
  // de pool (bytes, snel en groot) en de grootte van elk DaisySP-object op deze firmware (in eenheden van 8 bytes; 0 = niet ingebouwd)
  q += 11;
  const uint32_t fb = memW_[0] * 4, bb = memW_[1] * 4;
  for (int k = 0; k < 4; k++) { q[k] = (uint8_t)(fb >> (8 * k)); q[4 + k] = (uint8_t)(bb >> (8 * k)); }
  q[8] = DIREK_DSP_FIRST; q[9] = (uint8_t)kNdsp;
  for (int k = 0; k < kNdsp; k++) {
#ifdef DIREK_DAISYSP
    wr16(q + 10 + 2 * k, (uint16_t)(dsp::size((uint8_t)(DIREK_DSP_FIRST + k)) / 8));
#else
    wr16(q + 10 + 2 * k, 0);
#endif
  }
  // AUDIO: de gekozen blokgrootte, kleinste en grootste blok, en de samplerates
  q += 10 + 2 * kNdsp;
  wr16(q, audBlock_); wr16(q + 2, audLo_); wr16(q + 4, audHi_); q[6] = audN_;
  for (uint8_t k = 0; k < audN_; k++) wr32(q + 7 + 4 * k, audRates_[k]);
  // de pinnen die een patch mag gebruiken: digitaal u32, analoog in u16, analoog uit u8 (bit k = pin of kanaal k)
  q += 7 + 4 * audN_;
  wr32(q, gpio_ ? gpio_->digitalPins() : 0); wr16(q + 4, gpio_ ? gpio_->analogIns() : 0); q[6] = gpio_ ? gpio_->analogOuts() : 0;
  if (!send(DIREK_EVT_PONG, b, (size_t)(q - b) + 7)) pongReq_ = true;
}

// Een stuk van de beschrijving van het bord vanaf een plek: [plek u16][lengte van alles u16][hooguit 128 bytes]
void Engine::cmdBoard(const uint8_t* p, size_t len) {
  if (len != 2) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  if (!board_) { sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_BOARD); return; }
  const uint16_t at = rd16(p);
  if (at >= boardLen_) { sendError(DIREK_ERR_BAD_VALUE, at); return; }
  const size_t n = boardLen_ - at < 128 ? boardLen_ - at : 128;
  uint8_t b[4 + 128];
  wr16(b, at); wr16(b + 2, boardLen_);
  memcpy(b + 4, board_ + at, n);
  send(DIREK_EVT_BOARD, b, 4 + n);                       // USB bezig: de editor vraagt het opnieuw
}

void Engine::cmdMemWrite(const uint8_t* p, size_t len) {
  if (len < 3) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  // [adres u16][n][n x float32]; bit 7 van n (versie 25): toestand, alleen een beginwaarde -> niet in het opslagbeeld
  unsigned addr = rd16(p), n = p[2] & 0x7Fu;
  const bool keep = !(p[2] & 0x80u);
  if (n == 0 || len != 3 + 4 * n) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  if (addr + n > DIREK_MAX_CELLS) { sendError(DIREK_ERR_BAD_ADDR, (uint16_t)addr); return; }
  for (unsigned i = 0; i < n; i++) {
    m_[addr + i] = rdf(p + 3 + 4 * i);
    const uint8_t bit = (uint8_t)(1u << ((addr + i) & 7));
    if (keep) keep_[(addr + i) >> 3] |= bit; else keep_[(addr + i) >> 3] &= (uint8_t)~bit;
  }
  wake();
}

void Engine::cmdProgWrite(const uint8_t* p, size_t len) {
  if (len < 3) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  size_t off = rd16(p), n = len - 2;
  if (off + n > DIREK_MAX_PROG) { sendError(DIREK_ERR_TOO_BIG, (uint16_t)off); return; }
  uint8_t other = active_ ^ 1;
  if (!patching_) {                                      // begin van een wissel: de nieuwe buffer start als kopie van de draaiende
    memcpy(prog_[other], prog_[active_], DIREK_MAX_PROG);
    plen_[other] = plen_[active_];
    clen_[other] = clen_[active_];
    patching_ = true;
  }
  memcpy(prog_[other] + off, p + 2, n);
}

// de buffertabel van een (gevalideerd) programma; ids zonder buffer-instructie krijgen grootte 0 (read geeft 0, write doet niets)
void Engine::buildBufTable(uint8_t slot) {
  memset(bufs_[slot], 0, sizeof bufs_[slot]);
  const uint8_t* p = prog_[slot];
  for (uint16_t pc = 0; pc < plen_[slot]; pc += DIREK_ILEN[p[pc]]) {
    if (p[pc] != DIREK_BUFFER) continue;
    const uint8_t* q = p + pc + immAt(DIREK_BUFFER);        // [op][dst][id begin(3) grootte(3)], in woorden
    BufDef& b = bufs_[slot][q[0]];
    b.off = rd24(q + 1); b.size = rd24(q + 4); b.mem = word(b.off);
  }
}

// Staat er in p[0..len) een instructie `rdOp` met pooladres a (zb.rd bij een zb.wr, delay.rd bij een delay.wr)?
static bool hasReader(const uint8_t* p, size_t len, uint8_t rdOp, uint32_t a) {
  for (size_t rc = 0; rc < len; rc += DIREK_ILEN[p[rc]]) {
    if (p[rc] >= DIREK_NTYPES || DIREK_ILEN[p[rc]] == 0) return false;   // verderop is nog niets gecontroleerd
    if (p[rc] == rdOp && rc + DIREK_ILEN[p[rc]] <= len && rd24(p + rc + immAt(rdOp)) == a) return true;
  }
  return false;
}

// een matrix (sliders, knobs, nums, toggles, triggers, momentaries)
static constexpr bool gridOp(uint8_t op) { return op >= DIREK_SLIDERS && op <= DIREK_MOMENTARIES; }
static constexpr unsigned kMaxStates = 64;                 // standen van een toggle (toggle 0 5 7)

// ctl: het blokdeel (bytes); daar geen tijdelijke buffers en geen eiland (het draait een keer, op sample 0)
bool Engine::validate(const uint8_t* p, size_t len, size_t ctl, uint16_t* at, uint8_t* code) const {
#define FAIL(c) do { *code = (c); return false; } while (0)
  size_t words = 0;                                      // van het voorbereide programma (zelfde telling als decode())
  size_t pc = 0, skipEnd = 0;                            // skipEnd: het einde van wat de laatste if.skip overslaat
  bool skipIsl = false;
  while (pc < len) {
    *at = (uint16_t)pc;
    uint8_t op = p[pc];
    if (op >= DIREK_NTYPES) FAIL(DIREK_ERR_BAD_OP);
    uint8_t il = DIREK_ILEN[op];
    if (il == 0 || pc + il > len || !supported(op) || (usbOp(op) && !usbCan_) || (gpioOp(op) && !gpio_)) FAIL(DIREK_ERR_BAD_OP);
    words += 3u + DIREK_NIN[op] + (il > immAt(op) || op == DIREK_NOISE ? 2u : (DIREK_NSTATE[op] ? 1u : 0u));
    if (words > kDecWords) FAIL(DIREK_ERR_TOO_BIG);
    if ((unsigned)rd16(p + pc + 1) + DIREK_NOUT[op] > DIREK_OUT_CELLS) FAIL(DIREK_ERR_BAD_ADDR);   // alle uitgangscellen (midi.in: 4)
    const uint8_t ob = p[pc + 3], obuf = ob & DIREK_OB_NONE;    // [op][dst][ob]: bit 7 eiland, bit 0..6 uitgangsbuffer
    if (obuf != DIREK_OB_NONE && obuf + DIREK_NOUT[op] > DIREK_TMP_BUFS) FAIL(DIREK_ERR_BAD_ADDR);
    if (pc < ctl && ob != DIREK_OB_NONE) FAIL(DIREK_ERR_BAD_ADDR);
    // in een eiland schrijft alleen tmp.put een tijdelijke buffer (dan hoeft de rest het niet te controleren); tmp.put moet er een hebben
    if ((op == DIREK_TMP_PUT) != (obuf != DIREK_OB_NONE) && (op == DIREK_TMP_PUT || (ob & DIREK_OB_ISLAND))) FAIL(DIREK_ERR_BAD_ADDR);
    if (pc < skipEnd && (pc + il > skipEnd || op == DIREK_IF_SKIP || op == DIREK_IDLE_SKIP || (skipIsl && !(ob & DIREK_OB_ISLAND)))) FAIL(DIREK_ERR_BAD_ADDR);
    if (op == DIREK_IF_SKIP) {                             // hele instructies, binnen hetzelfde deel; een if.skip in een eiland blijft erin
      if (rd16(p + pc + 4) >= DIREK_MAX_CELLS || obuf != DIREK_OB_NONE) FAIL(DIREK_ERR_BAD_ADDR);
      skipEnd = pc + il + rd16(p + pc + 6);
      skipIsl = (ob & DIREK_OB_ISLAND) != 0;
      if (skipEnd > (pc < ctl ? ctl : len)) FAIL(DIREK_ERR_BAD_ADDR);
    }
    if (op == DIREK_IDLE_SKIP) {                           // alleen in het blokdeel
      skipEnd = pc + il + rd16(p + pc + 4);
      skipIsl = false;
      if (pc >= ctl || skipEnd > ctl) FAIL(DIREK_ERR_BAD_ADDR);
    }
    if (gridOp(op)) {                                      // [draden][rijen][kolommen]: de cellen staan achter de vier uitgangen
      const uint8_t* g = p + pc + immAt(op);               // (toggles: ook [standen], met hun waarden achter de cellen)
      const unsigned cells = (unsigned)g[1] * g[2], ns = op == DIREK_TOGGLES ? g[3] : 0;
      if ((g[0] & 0x7F) > (op == DIREK_TOGGLES ? 31 : 15) || cells < 1 || cells > 64 || ns == 1 || ns > kMaxStates) FAIL(DIREK_ERR_BAD_IMM);
      if ((unsigned)rd16(p + pc + 1) + DIREK_NOUT[op] + cells + ns > DIREK_OUT_CELLS) FAIL(DIREK_ERR_BAD_ADDR);
    }
    if (op == DIREK_GRID_READ || op == DIREK_GRID_WRITE) {  // [modus][cellen][standen]; de cellen (en hun waarden) zijn uitgangscellen
      const uint8_t* g = p + pc + immAt(op);
      const unsigned at0 = rd16(p + pc + (op == DIREK_GRID_READ ? 6 : 10));
      if (g[0] > 3 || g[1] < 1 || g[1] > 64 || g[2] > kMaxStates) FAIL(DIREK_ERR_BAD_IMM);
      if (at0 + g[1] + (g[2] > 1 ? g[2] : 0u) > DIREK_OUT_CELLS) FAIL(DIREK_ERR_BAD_ADDR);
    }
    if (op == DIREK_TOGGLE) {                              // [standen | 128 als index een draad heeft]: stand en waarden achter de uitgang
      const unsigned ns = p[pc + immAt(op)] & 127u;
      if (ns == 1 || ns > kMaxStates) FAIL(DIREK_ERR_BAD_IMM);
      if (ns && (unsigned)rd16(p + pc + 1) + 2 + ns > DIREK_OUT_CELLS) FAIL(DIREK_ERR_BAD_ADDR);
    }
    // if.hold vult altijd een tijdelijke buffer (dus nooit in het blokdeel of een eiland)
    if (op == DIREK_IF_HOLD && (rd16(p + pc + 4) >= DIREK_MAX_CELLS || obuf == DIREK_OB_NONE)) FAIL(DIREK_ERR_BAD_ADDR);
    uint8_t nst = DIREK_NSTATE[op], ib = 4;
    if (nst) {
      if ((unsigned)rd16(p + pc + 4) + nst > DIREK_MAX_CELLS) FAIL(DIREK_ERR_BAD_ADDR);
      ib = 6;
    }
    uint8_t nin = DIREK_NIN[op];
    for (uint8_t k = 0; k < nin; k++) {
      const uint16_t ad = rd16(p + pc + ib + 2 * k);       // een cel, of DIREK_TMP_ADDR + id: een tijdelijke buffer (niet in het blokdeel)
      if (ad < DIREK_MAX_CELLS) {
        if (op == DIREK_TMP_GET) FAIL(DIREK_ERR_BAD_ADDR);   // tmp.get leest altijd een buffer
        continue;
      }
      // niet in het blokdeel, en in een eiland alleen tmp.get: daar leest een box alleen cellen (snel, per sample)
      if (ad < DIREK_TMP_ADDR || ad - DIREK_TMP_ADDR >= DIREK_TMP_BUFS || pc < ctl || ((ob & DIREK_OB_ISLAND) && op != DIREK_TMP_GET)) FAIL(DIREK_ERR_BAD_ADDR);
    }
    // delay.rd: de vertraging moet voor het stuk vastliggen (cel), zie process(); delay.wr: hoort bij een delay.rd op hetzelfde adres
    if (op == DIREK_DSP_DELAY_RD && rd16(p + pc + 4) >= DIREK_MAX_CELLS) FAIL(DIREK_ERR_BAD_ADDR);
    // zb.wr: hoort bij een zb.rd op hetzelfde pooladres
    if (op == DIREK_ZB_WR && !hasReader(p, len, DIREK_ZB_RD, rd24(p + pc + immAt(op)))) FAIL(DIREK_ERR_BAD_ADDR);
    if (op == DIREK_DELAY_WR) {
#ifdef DIREK_DAISYSP
      if (!hasReader(p, len, DIREK_DSP_DELAY_RD, rd24(p + pc + immAt(op)))) FAIL(DIREK_ERR_BAD_ADDR);
#else
      FAIL(DIREK_ERR_BAD_OP);
#endif
    }
    const uint8_t* q = p + pc + immAt(op);
    uint8_t lim = DIREK_IMMLIM[op];
    if (lim && q[0] >= lim) FAIL(DIREK_ERR_BAD_IMM);
    if (gpioOp(op)) {                                    // alleen in het blokdeel, en een pin die van de patch is
      const uint32_t may = op == DIREK_ANALOG_IN ? gpio_->analogIns() : op == DIREK_ANALOG_OUT ? gpio_->analogOuts() : gpio_->digitalPins();
      if (pc >= ctl) FAIL(DIREK_ERR_BAD_ADDR);
      if (!(may >> q[0] & 1u)) FAIL(DIREK_ERR_BAD_IMM);
    }
    if (op == DIREK_BUFFER || op == DIREK_READ || op == DIREK_WRITE) {
      if (q[0] >= DIREK_NBUF || (op != DIREK_BUFFER && q[1] > 3)) FAIL(DIREK_ERR_BAD_IMM);
    }
    if (op == DIREK_MIDI_SYSEXOUTBUF && (q[0] >= DIREK_NBUF || q[1] > 2)) FAIL(DIREK_ERR_BAD_IMM);
    if (isDsp(op) && il - immAt(op) > 3 && q[3] >= DIREK_NBUF) FAIL(DIREK_ERR_BAD_IMM);
    Region r;
    if (regionOf(p + pc, &r)) {                          // buffer/DaisySP-object: in de pool, uitgelijnd, en niet over een ander heen
      if (!inPool(r) || (op != DIREK_BUFFER && (r.a & 1))) FAIL(DIREK_ERR_BAD_ADDR);
      for (size_t rc = 0; rc < pc; rc += DIREK_ILEN[p[rc]]) {
        Region o;
        if (regionOf(p + rc, &o) && r.a < o.a + o.n && o.a < r.a + r.n) FAIL(DIREK_ERR_BAD_ADDR);
      }
    }
    pc += il;
  }
  return true;
#undef FAIL
}

void Engine::setPins(const uint8_t* p, size_t len) {
  if (!gpio_) return;
  GpioUse u;
  memset(&u, 0, sizeof u);                               // ook de opvulling: memcmp hieronder
  for (size_t pc = 0; pc < len; pc += DIREK_ILEN[p[pc]]) {
    const uint8_t op = p[pc], *q = p + pc + immAt(op);
    if (op == DIREK_DIGITAL_IN) { if (u.digital[q[0]] != GpioUse::kOut) u.digital[q[0]] = q[1] == 1 ? GpioUse::kInUp : q[1] == 255 ? GpioUse::kInDown : GpioUse::kIn; }
    else if (op == DIREK_DIGITAL_OUT) u.digital[q[0]] = GpioUse::kOut;
    else if (op == DIREK_ANALOG_IN) u.ain |= (uint16_t)(1u << q[0]);
    else if (op == DIREK_ANALOG_OUT) u.aout |= (uint8_t)(1u << q[0]);
  }
  if (!memcmp(&u, &pins_, sizeof u)) return;
  memcpy(&pins_, &u, sizeof u);
  gpio_->setup(pins_);
}

bool Engine::onBoundary(const uint8_t* p, size_t len, size_t at) {
  size_t pc = 0;
  while (pc < at && pc < len) pc += DIREK_ILEN[p[pc]];
  return pc == at;
}

// Het programma in prog_[slot] (n bytes, de eerste ctl het blokdeel) klaarzetten voor de wissel: controleren, de buffertabel,
// adressen -> pointers (de audio-kant rekent niets meer uit), nieuwe buffers wissen en nieuwe DaisySP-objecten starten (de rest
// houdt zijn toestand). false met foutcode en plek: het draaiende programma blijft ongemoeid.
bool Engine::install(uint8_t slot, uint16_t n, uint16_t ctl, uint16_t* at, uint8_t* code) {
  if (!validate(prog_[slot], n, ctl, at, code)) return false;
  if (ctl > n || !onBoundary(prog_[slot], n, ctl)) { *code = DIREK_ERR_BAD_VALUE; *at = ctl; return false; }
  plen_[slot] = n;
  clen_[slot] = ctl;
  buildBufTable(slot);
  if (!prepare(slot, at)) {                              // een nieuw object over geheugen dat nu nog in gebruik is
    plen_[slot] = 0; dlen_[slot] = 0;
    *code = DIREK_ERR_BAD_ADDR;
    return false;
  }
  decode(slot);
  startNew(slot);
  setPins(prog_[slot], n);
  return true;
}

// PROG_COMMIT(lengte, watch[, blokdeel]): blokdeel = de lengte (bytes) van het begin van het programma dat maar een keer per
// blok draait; zonder (4 bytes) draait alles per sample.
void Engine::cmdProgCommit(const uint8_t* p, size_t len) {
  if (len != 4 && len != 6) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  size_t n = rd16(p);
  uint16_t watch = rd16(p + 2);
  uint16_t ctl = len == 6 ? rd16(p + 4) : 0;
  if (n > DIREK_MAX_PROG) { sendError(DIREK_ERR_TOO_BIG, 0); return; }
  if (watch > DIREK_OUT_CELLS) { sendError(DIREK_ERR_BAD_ADDR, watch); return; }
  if (lost_) {                                           // er mist misschien een stuk: niet installeren, de editor stuurt na een fout alles opnieuw
    patching_ = lost_ = false;
    sendError(DIREK_ERR_BAD_CRC, 0);
    return;
  }
  uint8_t other = active_ ^ 1;
  if (!patching_) {                                      // alleen de lengte/watch is veranderd (of niets): kopieer de draaiende
    memcpy(prog_[other], prog_[active_], DIREK_MAX_PROG);
  }
  uint16_t at = 0;
  uint8_t code = 0;
  if (!install(other, (uint16_t)n, ctl, &at, &code)) {
    patching_ = false;                                   // de draaiende graph blijft ongemoeid
    sendError(code, at);
    return;
  }
  watch_ = watch;
  if (sweep_ >= watch_) sweep_ = 0;
  active_ = other;                                       // de wissel: een enkele schrijfactie, het audioblok erna draait het nieuwe programma
  wake();
  patching_ = false;
  uint8_t b[2];
  wr16(b, (uint16_t)n);
  send(DIREK_EVT_COMMITTED, b, 2);
}

void Engine::cmdMetaWrite(const uint8_t* p, size_t len) {
  if (len < 3) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  size_t off = rd16(p), n = len - 2;
  if (off + n > DIREK_META_BYTES) { sendError(DIREK_ERR_BAD_ADDR, (uint16_t)off); return; }
  memcpy(meta_ + off, p + 2, n);
}

void Engine::cmdSettings(const uint8_t* p, size_t len) {
  if (len != 4) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  uint16_t div = rd16(p + 2);                            // p[0..1] (report_hz) wordt genegeerd: de graph draait op de samplerate
  if (div == 0) { sendError(DIREK_ERR_BAD_VALUE, 0); return; }
  cellsDivMs = div;
}

// ---- verbinding: uitgaand --------------------------------------------------------
bool Engine::send(uint8_t cmd, const uint8_t* payload, size_t len) {
  if (!write_ || len > 200) return false;
  uint8_t body[210], enc[230];
  body[0] = cmd;
  memcpy(body + 1, payload, len);
  body[1 + len] = crc8(body, 1 + len);
  size_t n = cobsEncode(body, len + 2, enc);
  enc[n++] = 0;
  return write_(enc, n, write_user_);
}

bool Engine::sendUpdate(const uint8_t* payload, size_t len) { return send(DIREK_EVT_UPDATE, payload, len); }

void Engine::sendError(uint8_t code, uint16_t detail) {
  uint8_t b[3] = {code, (uint8_t)detail, (uint8_t)(detail >> 8)};   // detail u16: celadres of offset in het programma
  send(DIREK_EVT_ERROR, b, 3);
}

bool Engine::sendCells() {
  unsigned n = watch_ - sweep_;
  if (n > 16) n = 16;
  uint8_t b[3 + 4 * 16];
  wr16(b, sweep_); b[2] = (uint8_t)n;
  for (unsigned i = 0; i < n; i++) wrf(b + 3 + 4 * i, m_[sweep_ + i]);
  if (!send(DIREK_EVT_CELLS, b, 3 + 4 * n)) return false;
  sweep_ = (uint16_t)(sweep_ + n);
  if (sweep_ >= watch_) sweep_ = 0;
  return true;
}

bool Engine::sendStats() {
  uint8_t b[13];
  b[0] = DIREK_PROTOCOL_VERSION; wr32(b + 9, (uint32_t)(sr_ + 0.5f)); wr16(b + 1, stats.overruns); wr16(b + 3, stats.max_load_us); wr16(b + 5, plen_[active_]); wr16(b + 7, (uint16_t)blk_);
  if (!send(DIREK_EVT_STATS, b, 13)) return false;
  stats.max_load_us = 0; stats.overruns = 0;               // beide per STATS-periode
  return true;
}

// DUMP(soort, eerste, aantal): de editor haalt de graph op in stukken en vraagt het volgende pas als hij het vorige heeft. Zo staat er
// nooit meer onderweg dan een stuk, en merkt hij het als er iets ontbreekt (zie DESIGN.md, "Uitlezen"). Offsets in bytes, ook bij cellen.
// Een nieuwe vraag vervangt een lopende.
void Engine::cmdDump(const uint8_t* p, size_t len) {
  if (len != 5) { sendError(DIREK_ERR_BAD_LEN, 0); return; }
  if (p[0] > 3) { sendError(DIREK_ERR_BAD_VALUE, p[0]); return; }
  if (p[0] == 0 && !patching_) lost_ = false;            // de editor leest alles opnieuw: wat hij daarna stuurt is weer heel
  const uint32_t size[4] = {0, plen_[active_], 4 * DIREK_MAX_CELLS, DIREK_META_BYTES};
  dumpKind_ = p[0];
  uint32_t first = rd16(p + 1), end = first + rd16(p + 3);
  if (dumpKind_ == 2) { first &= ~3u; end = (end + 3) & ~3u; }
  if (end > size[dumpKind_]) end = size[dumpKind_];
  if (first > end) first = end;
  dumpFirst_ = dumpAt_ = first; dumpEnd_ = end;
  dumpCrc_ = kCrc32Init;
  dumpOn_ = true;
}

// Het gevraagde stuk: berichten zolang de verzendbuffer ruimte heeft, en dan END(soort, eerste, aantal, crc32) over wat er gestuurd is.
void Engine::stepDump() {
  uint8_t b[3 + 64];
  const uint8_t a = active_;
  if (dumpOn_ && dumpKind_ == 0) {
    unsigned e = DIREK_META_BYTES;                         // de meta is groot (24 kB) maar meestal grotendeels leeg: de editor vraagt hem
    while (e > 0 && meta_[e - 1] == 0) e--;                // tot de laatste byte die niet 0 is
    b[0] = 0; wr16(b + 1, plen_[a]); wr16(b + 3, watch_); wr16(b + 5, clen_[a]); b[7] = ovl_; wr16(b + 8, (uint16_t)e);
    wr32(b + 10, audRate_); wr16(b + 14, audBlock_);
    b[16] = usbIn_; b[17] = usbOut_;
    if (send(DIREK_EVT_DUMP, b, 18)) dumpOn_ = false;
    return;
  }
  while (dumpOn_) {
    if (dumpAt_ >= dumpEnd_) {
      const uint32_t crc = ~dumpCrc_;
      b[0] = 4; b[1] = dumpKind_; wr16(b + 2, (uint16_t)dumpFirst_); wr16(b + 4, (uint16_t)(dumpEnd_ - dumpFirst_));
      wr16(b + 6, (uint16_t)crc); wr16(b + 8, (uint16_t)(crc >> 16));
      if (send(DIREK_EVT_DUMP, b, 10)) dumpOn_ = false;
      return;
    }
    const unsigned n = dumpEnd_ - dumpAt_ > 64 ? 64 : (unsigned)(dumpEnd_ - dumpAt_);
    b[0] = dumpKind_; wr16(b + 1, (uint16_t)dumpAt_);
    if (dumpKind_ == 1) memcpy(b + 3, prog_[a] + dumpAt_, n);
    else if (dumpKind_ == 3) memcpy(b + 3, meta_ + dumpAt_, n);
    else for (unsigned i = 0; i < n; i += 4) wrf(b + 3 + i, m_[(dumpAt_ + i) / 4]);
    if (!send(DIREK_EVT_DUMP, b, 3 + n)) return;           // vol: straks hetzelfde stukje opnieuw
    dumpCrc_ = crc32Add(dumpCrc_, b + 3, n);
    dumpAt_ += n;
  }
}

static inline uint8_t peakByte(float pk) { const float v = pk * 255.0f; return v >= 255.0f ? 255 : (uint8_t)v; }   // meter: 0..255

void Engine::poll(uint32_t now) {
  if (!timeInit_) { timeInit_ = true; lastCells_ = lastStats_ = now; }
  if (pongReq_) { pongReq_ = false; cmdPing(); }
  if (learned_) {
    uint8_t b[4] = {learnedMsg_[0], learnedMsg_[1], learnedMsg_[2], learnedMsg_[3]};
    if (send(DIREK_EVT_LEARNED, b, learnedLen_)) learned_ = false;
  }
  if (saving_) {                                         // opslaan in stappen: een stap per poll(), de rest van poll() loopt door
    const int r = saveStep_(save_user_);
    if (r) {
      saving_ = false;
      if (r > 0) savedSend_ = true; else sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_SAVE);
    }
  } else if (saveReq_ && !patching_) {
    size_t n = serialize(g_blob, sizeof g_blob);
    bool ok = n && save_ && save_(g_blob, n, save_user_);
    saveReq_ = false;
    if (!ok) sendError(DIREK_ERR_BAD_CMD, DIREK_CMD_SAVE);
    else if (saveStep_) saving_ = true;
    else savedSend_ = true;
  }
  if (savedSend_) { uint8_t one = 1; if (send(DIREK_EVT_SAVED, &one, 1)) savedSend_ = false; }   // opnieuw tot USB hem aanneemt
  stepDump();
  stepProfile(now);
  if (watch_ && (uint32_t)(now - lastCells_) >= cellsDivMs) {
    if (sendCells()) lastCells_ = now;
  }
  // pas als hij echt weg is de klok verzetten: met CELLS elke ms is USB vaak net bezig, en dan bleef STATS anders steeds weg
  if ((uint32_t)(now - lastStats_) >= 1000 && sendStats()) lastStats_ = now;
  if ((uint32_t)(now - lastAct_) >= 50) {                // audio- en MIDI-activiteit voor de meters in de editor (20 keer per seconde)
    // [aantal in][aantal uit][pieken in][pieken uit][MIDI: 10 bytes]
    uint8_t msg[2 + kAudioIn + kAudioOut + 10], *const b = msg + 2;
    msg[0] = kAudioIn; msg[1] = kAudioOut;
    for (int i = 0; i < kAudioIn; i++) b[i] = peakByte(inPk_[i]);
    for (int i = 0; i < kAudioOut; i++) b[kAudioIn + i] = peakByte(outPk_[i]);
    const uint32_t ti = midiInTot_, to = midiOutTot_;     // een keer lezen: de MIDI-/audio-kant telt intussen misschien door
    b[kAudioIn + kAudioOut] = (uint8_t)(ti - midiInSent_ < 255 ? ti - midiInSent_ : 255);
    b[kAudioIn + kAudioOut + 1] = (uint8_t)(to - midiOutSent_ < 255 ? to - midiOutSent_ : 255);
    // het laatst ontvangen MIDI-bericht (de editor toont het) en een volgnummer, zodat hij ziet of er iets nieuws kwam
    b[kAudioIn + kAudioOut + 2] = lastIn_[0]; b[kAudioIn + kAudioOut + 3] = lastIn_[1]; b[kAudioIn + kAudioOut + 4] = lastIn_[2];
    b[kAudioIn + kAudioOut + 5] = lastSeq_;
    // en het laatst verzonden bericht met zijn volgnummer (versie 22); volgnummer eerst lezen: komt er tussendoor een nieuw
    // bericht, dan ziet de editor bij het volgende ACTIVITY-bericht een ander volgnummer en neemt hij dat over
    b[kAudioIn + kAudioOut + 9] = lastOutSeq_;
    b[kAudioIn + kAudioOut + 6] = lastOut_[0]; b[kAudioIn + kAudioOut + 7] = lastOut_[1]; b[kAudioIn + kAudioOut + 8] = lastOut_[2];
    if (send(DIREK_EVT_ACTIVITY, msg, sizeof msg)) {
      lastAct_ = now;
      for (int i = 0; i < kAudioIn; i++) inPk_[i] = 0.0f;
      for (int i = 0; i < kAudioOut; i++) outPk_[i] = 0.0f;
      midiInSent_ = ti; midiOutSent_ = to;
    }
  }
}

// Profiler, de timer-interrupt (hogere prioriteit dan de audio): een steekproef van wat er nu draait.
void Engine::profileSample() {
  const uint8_t st = profState_;
  if (st == kProfFreeze) { profState_ = kProfFrozen; return; }   // de hoofdlus mag het venster nu lezen
  if (st != kProfRun) return;
  profTotal_ = profTotal_ + 1;
  const DWord* const c = curW_;
  if (!c) return;                                        // buiten process()
  const uint32_t i = ((uint32_t)c->u >> 8) & 0x3FFFu;    // het nummer staat in de kop
  if (i < (uint32_t)kMaxInstr) { if (profAcc_[i] != 0xFFFFu) profAcc_[i]++; }
  else profRest_ = profRest_ + 1;
}

// Profiler, de hoofdlus: elke seconde het venster bevriezen, de steekproeven per instructie sturen en opnieuw beginnen.
// PROFILE: [eerste u16][n u8][instructies u16][steekproeven u32][in process() buiten de instructies u32][n x treffers u32].
// Treffers / steekproeven = het deel van de rekentijd van de processor (en dus van een blok) dat die instructie kost.
void Engine::stepProfile(uint32_t now) {
  if (profState_ == kProfOff) return;
  if (profState_ == kProfRun) {
    if ((uint32_t)(now - lastProf_) >= 1000) profState_ = kProfFreeze;
    return;
  }
  if (profState_ != kProfFrozen) return;                 // wacht tot de audio-kant het venster heeft dichtgedaan
  const uint16_t n = ninstr_[active_];
  if (profSend_ < 0) profSend_ = (profDirty_ || !profTotal_ || !n) ? n : 0;
  while (profSend_ < n) {
    constexpr int kPer = 40;
    uint8_t b[13 + 4 * kPer];
    const int k = n - profSend_ < kPer ? n - profSend_ : kPer;
    wr16(b, (uint16_t)profSend_); b[2] = (uint8_t)k; wr16(b + 3, n);
    const uint32_t tot = profTotal_, rest = profRest_;
    for (int j = 0; j < 4; j++) { b[5 + j] = (uint8_t)(tot >> (8 * j)); b[9 + j] = (uint8_t)(rest >> (8 * j)); }
    for (int i = 0; i < k; i++) {
      const uint32_t c = profAcc_[profSend_ + i];
      for (int j = 0; j < 4; j++) b[13 + 4 * i + j] = (uint8_t)(c >> (8 * j));
    }
    if (!send(DIREK_EVT_PROFILE, b, 13 + 4 * k)) return;    // verzendbuffer vol: straks verder
    profSend_ += k;
  }
  memset(profAcc_, 0, sizeof g_profAcc);
  profTotal_ = profRest_ = 0; profDirty_ = false; profSend_ = -1; lastProf_ = now;
  profState_ = kProfRun;
}

// ---- permanent geheugen --------------------------------------------------------------
// Beeld: [0xB9][versie][ntypes][plen u16][watch u16][div u16][blokdeel u16][overbelasting u8][metalengte u16][aantal cellen u16][samplerate u32][blokgrootte u16][usb in][usb uit]
//        [programma][bitmap van de bewaarde cellen, 256 bytes][hun waarden x4][meta tot de laatste gebruikte byte][crc8]
// Alleen de cellen die de editor beheert (keep_) en alleen de gebruikte meta: meestal een paar kB in plaats van 29 kB, en een
// sequencer die loopt verandert het beeld niet (zijn toestand gaat er niet in).
size_t Engine::serialize(uint8_t* buf, size_t cap) const {
  const uint8_t a = active_;
  const size_t plen = plen_[a];
  const unsigned ncell = countBits(keep_);
  unsigned mlen = DIREK_META_BYTES;
  while (mlen > 0 && meta_[mlen - 1] == 0) mlen--;
  const size_t total = kBlobHead + plen + sizeof keep_ + 4 * ncell + mlen + 1;
  if (cap < total) return 0;
  memset(buf, 0, kBlobHead);
  buf[0] = 0xB9; buf[1] = DIREK_PROTOCOL_VERSION; buf[2] = DIREK_NTYPES;
  wr16(buf + 3, (uint16_t)plen); wr16(buf + 5, watch_); wr16(buf + 7, cellsDivMs); wr16(buf + 9, clen_[a]); buf[11] = ovl_;
  wr16(buf + 12, (uint16_t)mlen); wr16(buf + 14, (uint16_t)ncell);
  wr32(buf + 16, audRate_); wr16(buf + 20, audBlock_); buf[22] = usbIn_; buf[23] = usbOut_;
  uint8_t* q = buf + kBlobHead;
  memcpy(q, prog_[a], plen); q += plen;
  memcpy(q, keep_, sizeof keep_); q += sizeof keep_;
  for (int i = 0; i < DIREK_MAX_CELLS; i++)
    if ((keep_[i >> 3] >> (i & 7)) & 1) { wrf(q, m_[i]); q += 4; }
  memcpy(q, meta_, mlen); q += mlen;
  *q = crc8(buf, total - 1);
  return total;
}

bool Engine::deserialize(const uint8_t* buf, size_t len) {
  if (len < kBlobHead + 1 || buf[0] != 0xB9 || buf[1] != DIREK_PROTOCOL_VERSION || buf[2] != DIREK_NTYPES) return false;
  size_t plen = rd16(buf + 3), mlen = rd16(buf + 12), ncell = rd16(buf + 14);
  if (plen > DIREK_MAX_PROG || rd16(buf + 5) > DIREK_OUT_CELLS || mlen > DIREK_META_BYTES || ncell > DIREK_MAX_CELLS) return false;
  size_t total = kBlobHead + plen + sizeof keep_ + 4 * ncell + mlen + 1;
  if (len < total || crc8(buf, total - 1) != buf[total - 1]) return false;
  if (countBits(buf + kBlobHead + plen) != ncell) return false;
  uint16_t div = rd16(buf + 7);
  uint8_t other = active_ ^ 1;
  memcpy(prog_[other], buf + kBlobHead, plen);
  uint16_t at; uint8_t code;
  if (!install(other, (uint16_t)plen, rd16(buf + 9), &at, &code)) return false;
  const uint8_t* q = buf + kBlobHead + plen;
  memcpy(keep_, q, sizeof keep_); q += sizeof keep_;
  for (int i = 0; i < DIREK_MAX_CELLS; i++)                 // bewaarde cellen terug, de rest (toestand) begint op 0
    if ((keep_[i >> 3] >> (i & 7)) & 1) { m_[i] = rdf(q); q += 4; } else m_[i] = 0.0f;
  memset(meta_, 0, DIREK_META_BYTES);
  memcpy(meta_, q, mlen);
  watch_ = rd16(buf + 5); sweep_ = 0; patching_ = false;
  if (div) cellsDivMs = div;
  ovl_ = buf[11] <= 1 ? buf[11] : 0;
  if (audioOk(rd32(buf + 16), rd16(buf + 20))) { audRate_ = rd32(buf + 16); audBlock_ = rd16(buf + 20); }
  if (usbCan_ && usbOk(buf[22], buf[23])) { usbIn_ = buf[22]; usbOut_ = buf[23]; }
  active_ = other;
  wake();
  return true;
}

// ---- MIDI -------------------------------------------------------------------------------
void Engine::pushMidiOut(uint8_t a, uint8_t b, uint8_t c) {
  uint8_t w = mo_w_, nw = (uint8_t)((w + 1) & 63);
  if (nw == mo_r_) return;                                // vol: verlies liever een bericht dan de audio te blokkeren
  mo_[w][0] = a; mo_[w][1] = b; mo_[w][2] = c;
  mo_w_ = nw;
  midiOutTot_ = midiOutTot_ + 1;
  lastOut_[0] = a; lastOut_[1] = b; lastOut_[2] = c;     // voor de editor (ACTIVITY)
  lastOutSeq_ = (uint8_t)(lastOutSeq_ + 1);
}

bool Engine::midiOut(uint8_t msg[3]) {
  uint8_t r = mo_r_;
  if (r == mo_w_) return false;
  msg[0] = mo_[r][0]; msg[1] = mo_[r][1]; msg[2] = mo_[r][2];
  mo_r_ = (uint8_t)((r + 1) & 63);
  return true;
}

static inline uint8_t sysexByte(float x) {              // afgerond, begrensd op 0..127 (negatief en NaN: 0)
  x += 0.5f;
  return x >= 127.0f ? 127 : (x >= 1.0f ? (uint8_t)x : 0);
}

bool Engine::pushSysex(const float* m, uint32_t n, float* copy) {
  // het bericht gaat er alleen in als het helemaal past (nooit half); de hoofdlus haalt het er met sysexOut() uit
  uint32_t len = 0;
  if (copy) len = n < kSysexMax - 2 ? n : (uint32_t)(kSysexMax - 2);
  else while (len < n && len < kSysexMax - 2 && !(m[len] < 0.0f)) len++;
  const uint16_t mask = sizeof(so_) - 1, w = so_w_;
  if ((uint32_t)((so_r_ - w - 1) & mask) < len + 2) return false;
  uint16_t at = w;
  so_[at] = 0xF0; at = (uint16_t)((at + 1) & mask);
  uint8_t b0 = 0, b1 = 0;
  for (uint32_t k = 0; k < len; k++) {
    uint8_t b = sysexByte(m[k]);
    if (copy) copy[k] = (float)b;
    if (k == 0) b0 = b; else if (k == 1) b1 = b;
    so_[at] = b; at = (uint16_t)((at + 1) & mask);
  }
  so_[at] = 0xF7; at = (uint16_t)((at + 1) & mask);
  so_w_ = at;
  midiOutTot_ = midiOutTot_ + 1;
  lastOut_[0] = 0xF0; lastOut_[1] = b0; lastOut_[2] = b1;   // voor de editor (ACTIVITY): F0 en de eerste twee bytes
  lastOutSeq_ = (uint8_t)(lastOutSeq_ + 1);
  return true;
}

size_t Engine::sysexOut(uint8_t* buf, size_t cap) {
  const uint16_t mask = sizeof(so_) - 1, w = so_w_;
  uint16_t r = so_r_;
  if (r == w) return 0;
  size_t n = 0;
  while (r != w) {
    uint8_t b = so_[r]; r = (uint16_t)((r + 1) & mask);
    if (n < cap) buf[n] = b;
    n++;
    if (b == 0xF7) break;
  }
  so_r_ = r;
  return n <= cap ? n : 0;                                // te kleine buf: het bericht vervalt
}

void Engine::midiIn(uint8_t status, uint8_t d1, uint8_t d2) { midiMsg(status, d1 & 127, d2 & 127); }

void Engine::midiIn(const uint8_t* bytes, size_t len) {
  for (size_t i = 0; i < len; i++) {
    uint8_t b = bytes[i];
    if (b >= 0xF8) { midiMsg(b, 0, 0); continue; }        // realtime (clock, start, ...): mag midden in een bericht zitten
    if (b >= 0xF0) { msysex_ = (b == 0xF0); mstatus_ = b == 0xF2 ? b : 0; mcount_ = 0; continue; }   // F2: song position, twee databytes
    if (b & 0x80) { mstatus_ = b; mcount_ = 0; msysex_ = false; continue; }
    if (msysex_ || !mstatus_) continue;
    mdata_[mcount_++] = b;
    uint8_t need = ((mstatus_ & 0xF0) == 0xC0 || (mstatus_ & 0xF0) == 0xD0) ? 1 : 2;
    if (mcount_ >= need) {
      midiMsg(mstatus_, mdata_[0], need == 2 ? mdata_[1] : 0); mcount_ = 0;
      if (mstatus_ >= 0xF0) mstatus_ = 0;                 // running status (mstatus_ blijft) geldt alleen voor kanaalberichten
    }
  }
}

void Engine::midiMsg(uint8_t status, uint8_t d1, uint8_t d2) {
  if (status < 0x80) return;
  if (status == 0xF8) { clkLast_ = clkPos_; clkPos_ = clkPos_ + 1; clkN_ = clkN_ + 1; return; }   // clock: niet in ACTIVITY (24 per kwartnoot)
  if (status >= 0xF0 && status != 0xF2 && status != 0xFA && status != 0xFB && status != 0xFC) return;
  uint8_t kind = status & 0xF0, ch = status & 15;
  if (learnReq_) learnStart();
  midiInTot_ = midiInTot_ + 1;
  lastIn_[0] = status; lastIn_[1] = d1; lastIn_[2] = d2;
  lastSeq_ = (uint8_t)(lastSeq_ + 1);
  if (status >= 0xF0) {                                    // start, stop, continue, song position (in zestienden): voor midi.clock
    if (status == 0xF2) { clkCont_ = 6u * (((uint32_t)d2 << 7) | d1); return; }
    if (status == 0xFA) { clkPos_ = 0; clkStarts_ = clkStarts_ + 1; }
    else if (status == 0xFB) { if (!clkRun_) clkPos_ = clkCont_; clkConts_ = clkConts_ + 1; }
    else if (clkRun_) clkCont_ = clkPos_;                  // stop: hier gaat continue verder
    clkRun_ = status != 0xFC;
    return;
  }
  {                                                        // ruw, zoals ontvangen, voor midi.in; vol: dit bericht valt weg
    uint8_t w = mi_w_, nw = (uint8_t)((w + 1) & 63);
    if (nw != mi_r_) {
      mi_[w][0] = status; mi_[w][1] = d1; mi_[w][2] = d2;
      mi_w_ = nw;
    }
  }
  if (kind == 0x90 || kind == 0x80) {                      // letterlijk, voor midi.note; vol: dit bericht valt weg
    const uint8_t w = mn_w_, nw = (uint8_t)((w + 1) & 31);
    if (nw != mn_r_) { mn_[w][0] = status; mn_[w][1] = d1; mn_[w][2] = d2; mn_w_ = nw; }
  }
  Chan& c = chan_[ch];
  if (kind == 0x90 && d2 == 0) kind = 0x80;                // voor MIDI-learn telt vel 0 als loslaten
  const bool nrpnPart = kind == 0xB0 && (d1 == 99 || d1 == 98 || d1 == 101 || d1 == 100 || (isData(d1) && nrpnOn(c)));
  if (learn_ && !learned_) learnMsg(kind, ch, d1, nrpnPart);
  if (kind == 0xB0) {
    c.cc[d1] = d2;
    nrpnCC(ch, d1, d2);
  } else if (kind == 0xE0) {
    c.bend = (int16_t)(((d2 << 7) | d1) - 8192);
  } else if (kind == 0xA0) {
    c.pat[d1] = d2;
  } else if (kind == 0xD0) {
    c.press = d1;
  } else if (kind == 0xC0) {
    c.prog = d1;
  } else if (kind == 0x90 || kind == 0x80) {
    const uint8_t bit = (uint8_t)(1u << (d1 & 7));       // voor MIDI-learn
    if (kind == 0x90) c.held[d1 >> 3] |= bit; else c.held[d1 >> 3] &= (uint8_t)~bit;
    c.nvel[d1] = (uint8_t)((kind == 0x90 ? d2 : 0) | (~c.nvel[d1] & 0x80));
  }
  wake();                                                 // na de wijziging: de volgende tick draait wat van MIDI afhangt
}

// LEARN-verzoek van feed() overnemen (aan de MIDI-kant, zodat het nooit midden in een learnMsg() verandert).
void Engine::learnStart() {
  const uint8_t m = (uint8_t)(learnReq_ - 1);
  learnReq_ = 0;
  learned_ = false;
  learnNrpn_ = m == 2;                   // 1: CC, noot of bend; 2: alleen NRPN; 3: alles (een NRPN als NRPN)
  learnAny_ = m == 3;
  learnHeld_ = -1;
  learn_ = m != 0;
}

// LEARN: het eerste passende bericht melden. Soorten: 0 CC, 1 noot, 2 bend, 3 NRPN (in nrpnCC), 4 kanaal-aftertouch,
// 5 polyfone aftertouch, 6 program change. LEARN 1 kent alleen CC, noot en bend; LEARN 3 alles, maar een noot pas bij
// het loslaten, zodat aftertouch die je erna geeft voorgaat. De CC's van een NRPN tellen bij LEARN 3 niet als losse CC.
void Engine::learnMsg(uint8_t kind, uint8_t ch, uint8_t d1, bool nrpnPart) {
  int k = -1, num = d1;
  if (!learnAny_) {
    if (learnNrpn_) return;
    if (kind == 0xB0) k = 0;
    else if (kind == 0x90) k = 1;
    else if (kind == 0xE0) { k = 2; num = 0; }
  } else if (kind == 0x90) {
    if (learnHeld_ < 0) { learnHeld_ = d1; learnHeldCh_ = ch; }
  } else if (kind == 0x80) {
    if (learnHeld_ == d1 && learnHeldCh_ == ch) k = 1;
  } else if (kind == 0xB0) {
    if (!nrpnPart) k = 0;
  } else if (kind == 0xE0) { k = 2; num = 0; }
  else if (kind == 0xD0) { k = 4; num = 0; }
  else if (kind == 0xA0) k = 5;
  else if (kind == 0xC0) k = 6;
  if (k < 0) return;
  learnedMsg_[0] = (uint8_t)k; learnedMsg_[1] = ch; learnedMsg_[2] = (uint8_t)num;
  learnDone(3);
}

// LEARN: het bericht in learnedMsg_ (len bytes) is gevonden; poll() meldt het
void Engine::learnDone(uint8_t len) {
  learnedLen_ = len;
  learnHeld_ = -1;
  learn_ = false;
  learned_ = true;
}

// ---- NRPN -------------------------------------------------------------------------------
// Slot van een NRPN-sleutel (zie nrpnKey), of -1. insert: maak hem aan als hij er nog niet is (alleen de hoofdlus).
int Engine::nrpnFind(uint32_t key, bool insert) {
  uint32_t h = (key * 2654435761u) >> 24;                  // 8 bits: kNrpnSlots = 256
  for (int i = 0; i < kNrpnSlots; i++) {
    int s = (int)((h + (uint32_t)i) & (kNrpnSlots - 1));
    uint32_t k = nrpn_[s].key;
    if (k == key) return s;
    if (k == 0) {
      if (!insert) return -1;
      nrpn_[s].val = 0; nrpn_[s].msb = 0; nrpn_[s].coarse = 0;   // eerst de waarde, dan de sleutel: process() ziet nooit een half slot
      nrpn_[s].key = key;
      return s;
    }
  }
  return -1;                                               // vol
}

// NRPN volgens de MIDI-standaard: CC 99 en 98 kiezen de parameter (volgorde maakt niet uit) en die blijft per kanaal gekozen tot CC 101/100
// (RPN) of het null-nummer (127, 127). CC 6 is het grove deel, CC 38 het fijne, CC 96/97 een stap omhoog/omlaag; andere berichten ertussen mogen.
// Een verschil: de 14-bits waarde (val) wacht na CC 6 op CC 38, zodat hij nooit half bijgewerkt is. De 7-bits waarde (msb) volgt CC 6 meteen.
void Engine::nrpnCC(uint8_t ch, uint8_t d1, uint8_t d2) {
  Chan& c = chan_[ch];
  if (d1 == 99) c.nrpnSel |= 1 | 4;
  else if (d1 == 98) c.nrpnSel |= 2 | 4;
  else if (d1 == 101 || d1 == 100) c.nrpnSel &= 3;
  if (!isData(d1) || !nrpnOn(c)) return;
  if (learn_ && !learned_ && (learnNrpn_ || (learnAny_ && d1 != 6))) {
    learnedMsg_[0] = 3; learnedMsg_[1] = ch; learnedMsg_[2] = c.cc[99]; learnedMsg_[3] = c.cc[98];
    learnDone(4);
  }
  const int s = nrpnFind(nrpnKey(ch, (c.cc[99] << 7) | c.cc[98]), true);
  if (s < 0) return;
  NrpnSlot& p = nrpn_[s];
  if (d1 == 6) { p.msb = d2; p.coarse = d2 | 0x80; return; }   // 0x80: nog geen CC 38 na deze CC 6
  int val = ((p.coarse & 127) << 7) | d2;                  // CC 38
  if (d1 != 38) {                                          // CC 96/97: een stap vanaf de laatste waarde (na CC 6 zonder 38: fijn deel 0)
    const int step = d1 == 96 ? 1 : -1, m = p.msb + step;
    val = (p.coarse & 0x80 ? (p.coarse & 127) << 7 : p.val) + step;
    val = val < 0 ? 0 : (val > 16383 ? 16383 : val);
    p.msb = (uint8_t)(m < 0 ? 0 : (m > 127 ? 127 : m));
  }
  p.val = (uint16_t)val;
  p.coarse = (uint8_t)(val >> 7);
}

// ---- de graph, per sample -----------------------------------------------------------------------
void Engine::trackPeaks(const float* const* in, float* const* out, size_t n) {
  for (int ch = 0; ch < kAudioIn; ch++) {
    if (!in || !in[ch]) continue;
    float pk = inPk_[ch];
    for (size_t i = 0; i < n; i++) { float a = fabsf(in[ch][i]); if (a > pk) pk = a; }
    inPk_[ch] = pk;
  }
  for (int ch = 0; ch < kAudioOut; ch++) {
    if (!out || !out[ch]) continue;
    float pk = outPk_[ch];
    for (size_t i = 0; i < n; i++) { float a = fabsf(out[ch][i]); if (a > pk) pk = a; }
    outPk_[ch] = pk;
  }
}

// Het begin van een tick: hooguit een noten- en een ruw MIDI-bericht, de clocks sinds de vorige, en of de bediening iets te doen heeft.
void Engine::startTick() {
  const uint8_t nr = mn_r_;                              // midi.note: hooguit een notenbericht per tick, de rest wacht
  noteNew_ = nr != mn_w_;
  if (noteNew_) {
    for (int i = 0; i < 3; i++) noteMsg_[i] = mn_[nr][i];
    mn_r_ = (uint8_t)((nr + 1) & 31);
    wake();
  }
  evRun_ = events_ != 0;                                 // idle.skip: draaien de bediening en MIDI deze tick?
  if (evRun_) events_ = (uint8_t)(events_ - 1);
  {                                                      // midi.clock: wat er sinds de vorige tick binnenkwam
    const uint8_t n8 = clkN_, st = clkStarts_, co = clkConts_;
    clkTick_ = (uint8_t)(n8 - clkNSeen_); clkTickStart_ = st != clkStartsSeen_; clkTickCont_ = co != clkContsSeen_;
    clkNSeen_ = n8; clkStartsSeen_ = st; clkContsSeen_ = co;
  }
  {                                                      // ruwe MIDI (midi.in, block-rate): hooguit een bericht per tick
    const uint8_t r = mi_r_;
    if (r != mi_w_) {
      rawLast_[0] = mi_[r][0]; rawLast_[1] = mi_[r][1]; rawLast_[2] = mi_[r][2]; rawNew_[0] = 1.0f;
      mi_r_ = (uint8_t)((r + 1) & 63);
    } else {
      rawNew_[0] = 0.0f;
    }
    rawSt_[0] = rawLast_[0]; rawD1_[0] = rawLast_[1]; rawD2_[0] = rawLast_[2];
  }
}

void Engine::process(const float* const* in, float* const* out, size_t n, size_t span) {
  if (!span) span = n;
  const uint8_t a = active_;
  const uint16_t plen = plen_[a];
  const DWord* const dec = dec_[a];
  const uint16_t dlen = dlen_[a], dctl = dctl_[a], dfirst = dfirst_[a];
  const int nin = usbCan_ ? kAllIn : kAudioIn, nout = usbCan_ ? kAllOut : kAudioOut;
  for (int ch = 0; ch < nout; ch++) if (out && out[ch]) memset(out[ch], 0, n * sizeof(float));
  if (nom_ != (uint32_t)span || evProg_ != a) { evProg_ = a; tickIn_ = 0; wake(); }   // ander programma of andere blokgrootte (blocksize)
  blk_ = (uint32_t)n; nom_ = (uint32_t)span;
  const bool prof = profState_ != kProfOff;
  if (prof) curW_ = &restW_;                             // profiler: in process(), (nog) niet in een instructie
  curBuf_ = bufs_[a];
  // de kanalen, met achteraan een lege plek: daar wijst decode() een kanaal naar toe dat dit bord niet heeft
  const float* inC[kAllIn + 1];
  float* outC[kAllOut + 1];
  for (int ch = 0; ch < nin; ch++) inC[ch] = in ? in[ch] : nullptr;
  for (int ch = 0; ch < nout; ch++) outC[ch] = out ? out[ch] : nullptr;
  inC[kAllIn] = nullptr; outC[kAllOut] = nullptr;
  // een tick: het blokdeel, en wat er sinds de vorige tick aan bediening en MIDI binnenkwam (gewoon elk blok, zie setBlocksPerTick)
  const bool tick = tickIn_ == 0;
  if (tick) { tickIn_ = tickEvery_; tickSamps_ = (uint32_t)span * tickEvery_; startTick(); }
  tickIn_--;
  if (!plen) { mi_r_ = mi_w_; trackPeaks(in, nullptr, n); uptime_ = (uptime_ + nom_) & 0xFFFFFFu; curW_ = nullptr; return; }
  up0_ = uptime_;
  // blokdeel (block-rate): een keer per tick. phasor/lfo stappen er met de tickduur (oscInv_); de rest
  // (samplerate, ms2s, ...) blijft in samples, want die waarden gaan naar audio-boxen.
  if (tick) {
    oscInv_ = invSr_ * (float)tickSamps_;
    setRate(1.0f, 1.0f);
    runProg(dec + dfirst, dec + dctl, inC, outC, 1);
  }
  if (n == span) oscInv_ = invSr_;
  else {                                                 // lagere samplerate: elke stap duurt langer
    setRate((float)n / (float)span, (float)span / (float)n);
    oscInv_ = invSr_ * up_;
  }
  // de rest in stukken van hooguit DIREK_BLOCK_MAX samples (zo groot zijn de tijdelijke buffers), en niet langer dan de kortste
  // vertraging van een delay in een lus die eerst een heel stuk leest en dan schrijft (dlim_; de time-cellen staan na het blokdeel vast)
  uint32_t lim = DIREK_BLOCK_MAX;
#ifdef DIREK_DAISYSP
  if (ndlim_[a] == kDlimAll) lim = 1;
  else
    for (uint8_t k = 0; k < ndlim_[a]; k++) {
      const uint32_t d = dsp::delaySamples(*dlim_[a][k]);
      if (d < lim) lim = d;
    }
#endif
  for (size_t base = 0, cn = 0; base < n; base += cn) {
    cn = n - base < lim ? n - base : lim;
    if (base) {
      for (int ch = 0; ch < nin; ch++) inC[ch] = (in && in[ch]) ? in[ch] + base : nullptr;
      for (int ch = 0; ch < nout; ch++) outC[ch] = (out && out[ch]) ? out[ch] + base : nullptr;
    }
    up0_ = uptime_ + (uint32_t)(base * span / n);
    runProg(dec + dctl, dec + dlen, inC, outC, (uint32_t)cn);
  }
  trackPeaks(in, out, n);
  uptime_ = (uptime_ + nom_) & 0xFFFFFFu;
  curW_ = nullptr;
}

void Engine::setRate(float rate, float up) {
  rate_ = rate; up_ = up;
#ifdef DIREK_DAISYSP
  dsp::setRate(rate, up);
#endif
}

// Het voorbereide programma (zie decode()): per instructie [extra?][toestand?][kop][dst][ob][ingangen...]; w wijst naar de kop.
// Alles staat zo op een vaste afstand van de kop, voor elk type: geen tabel nodig om een ingang, toestand of extra te vinden.
// Een ingang is een cel of een tijdelijke buffer (bit 0 van de pointer: dan telt sample s mee); ob is de tijdelijke uitgangsbuffer
// (of nullptr). De kop: op | nummer van de instructie << 8 (14 bits, voor de profiler) | stap naar de volgende kop << 22 (8 bits) | heeft ob (bit 30) | eiland (bit 31).
// Het ob-bit in de kop spaart per instructie een load en vergelijking (de kop staat al in een register).
static constexpr uint32_t kIsland = 0x80000000u, kHasOb = 0x40000000u, kStepMask = 0xFFu;

// Een rij of kolom van een matrix: naar beneden afgerond en begrensd op 0..n-1 (NaN: 0)
static inline uint32_t gridIndex(float x, uint32_t n) { return x >= (float)n ? n - 1 : (x >= 1.0f ? (uint32_t)x : 0u); }

// De plek in een buffer of matrix van n > 0 voor index x (read, write, grid.read, grid.write), naar beneden afgerond; mode is wat er
// buiten 0..n-1 gebeurt: 0 clip, 1 wrap, 2 fold, 3 zero (geeft -1: nergens)
static inline int64_t placeOf(float x, int64_t n, uint8_t mode) {
  int64_t i = (int64_t)floorf(x);
  if (i >= 0 && i < n) return i;
  switch (mode) {
    case 0: return i < 0 ? 0 : n - 1;
    case 1: i %= n; return i < 0 ? i + n : i;
    case 2: {
      if (n == 1) return 0;
      const int64_t per = 2 * (n - 1);
      i %= per; if (i < 0) i += per;
      return i > n - 1 ? per - i : i;
    }
    default: return -1;
  }
}

// x binnen de grenzen a en b van een matrix (in elke volgorde); gelijk: geen grenzen
static inline float bounded(float x, float a, float b) {
  if (a == b) return x;
  const float lo = a < b ? a : b, hi = a < b ? b : a;
  return x < lo ? lo : (x > hi ? hi : x);
}

// gate en selector: de gekozen plek (naar beneden afgerond; buiten 0..7 of NaN: 8, dus geen enkele)
static inline uint32_t choice(float c) { return (c >= 0.0f && c < 8.0f) ? (uint32_t)c : 8u; }

// De berekening van elk type, voor sample s: de enige plek waar een node staat. Een eiland roept dit per sample aan (B = false:
// de ingangen zijn cellen); de blokkernel runGen in een lus over de samples, met een vaste `op` (de compiler haalt de switch weg)
// en de ingangen in P/M, die runGen een keer per instructie uit het programma haalt (zo blijven ze in registers: het programma
// zelf kan de compiler niet per sample vasthouden, want een uitgang kan er in zijn ogen naar wijzen).
template <bool B, int V>
#if defined(__GNUC__)
__attribute__((always_inline))
#endif
inline float Engine::step(uint8_t op, const DWord* w, uint32_t s, const float* const* in, float* const* out, const Hoist* H) {
    float* const dst = B ? H->D : w[1].p;
#define INA(k) (w[3 + (k)].u)
// V >= 0 (runTiny): bit k = ingang k per sample, al bekend bij het compileren (dan geen masker per sample en een vaste ingang buiten de lus)
#define IN(k) (B ? (V < 0 ? H->P[k][s & H->M[k]] : (((V >> (k)) & 1) ? H->P[k][s] : H->P[k][0])) : *w[3 + (k)].p)
#define INP(k) ((float*)(INA(k) & ~(uintptr_t)1))
#define ST(k) ((B ? H->S : w[-1].p)[k])
#define EXTRA (w[-2])                                                           // de eerste vier imm-bytes, of het DaisySP-object
#define XU (B ? H->X : EXTRA.u)
#define IMM (B ? H->I : (const uint8_t*)&EXTRA)
    float v = 0.0f;
    switch (op) {
      case DIREK_ADD: v = IN(0) + IN(1); break;
      case DIREK_SUB: v = IN(0) - IN(1); break;
      case DIREK_MUL: v = IN(0) * IN(1); break;
      case DIREK_DIV: { float b = IN(1); v = b == 0.0f ? 0.0f : IN(0) / b; break; }
      case DIREK_MOD: { float b = IN(1); v = b == 0.0f ? 0.0f : fmodf(IN(0), b); break; }
      case DIREK_NEG: v = -IN(0); break;
      case DIREK_IF_HOLD: v = *dst; break;                 // (draait alleen per blok, zie runFast)
      case DIREK_ABS: v = fabsf(IN(0)); break;
      case DIREK_EQ:  v = b2f(IN(0) == IN(1)); break;
      case DIREK_NE:  v = b2f(IN(0) != IN(1)); break;
      case DIREK_LT:  v = b2f(IN(0) < IN(1)); break;
      case DIREK_GT:  v = b2f(IN(0) > IN(1)); break;
      case DIREK_LE:  v = b2f(IN(0) <= IN(1)); break;
      case DIREK_GE:  v = b2f(IN(0) >= IN(1)); break;
      case DIREK_LAND: v = b2f(IN(0) != 0.0f && IN(1) != 0.0f); break;
      case DIREK_LOR:  v = b2f(IN(0) != 0.0f || IN(1) != 0.0f); break;
      case DIREK_LNOT: v = b2f(IN(0) == 0.0f); break;
      case DIREK_BAND: v = (float)(toInt(IN(0)) & toInt(IN(1))); break;
      case DIREK_BOR:  v = (float)(toInt(IN(0)) | toInt(IN(1))); break;
      case DIREK_BXOR: v = (float)(toInt(IN(0)) ^ toInt(IN(1))); break;
      case DIREK_BNOT: v = (float)(~toInt(IN(0))); break;
      case DIREK_SHL: { int32_t k = toInt(IN(1)); k = k < 0 ? 0 : (k > 15 ? 15 : k); v = (float)((int64_t)toInt(IN(0)) * ((int64_t)1 << k)); break; }
      case DIREK_SHR: { int32_t k = toInt(IN(1)); k = k < 0 ? 0 : (k > 15 ? 15 : k); v = (float)(toInt(IN(0)) >> k); break; }
      case DIREK_SEL: v = IN(0) != 0.0f ? IN(1) : IN(2); break;
      case DIREK_MIN: { float x = IN(0), y = IN(1); v = x < y ? x : y; break; }
      case DIREK_MAX: { float x = IN(0), y = IN(1); v = x > y ? x : y; break; }
      case DIREK_CLIP: { float x = IN(0), lo = IN(1), hi = IN(2); if (x < lo) x = lo; if (x > hi) x = hi; v = x; break; }
      case DIREK_WRAP: {
        float x = IN(0), lo = IN(1), r = IN(2) - lo;
        if (r <= 0.0f) { v = lo; break; }
        float t = fmodf(x - lo, r);
        if (t < 0.0f) t += r;
        v = lo + t;
        break;
      }
      case DIREK_FOLD: {
        float x = IN(0), lo = IN(1), r = IN(2) - lo;
        if (r <= 0.0f) { v = lo; break; }
        float t = fmodf(x - lo, 2.0f * r);
        if (t < 0.0f) t += 2.0f * r;
        if (t > r) t = 2.0f * r - t;
        v = lo + t;
        break;
      }
      case DIREK_MAP: {
        float x = IN(0), inlo = IN(1), din = IN(2) - inlo, outlo = IN(3);
        v = din == 0.0f ? outlo : outlo + (x - inlo) * (IN(4) - outlo) / din;
        break;
      }
      case DIREK_SLIDE: {
        float x = IN(0), y = ST(0);
        float sl = x > y ? IN(1) : IN(2);                    // in samples
        if (!B) sl *= rate_;                                 // lagere samplerate: minder samples voor dezelfde tijd (B: zie runGen)
        if (sl <= 1.0f) y = x; else y += (x - y) / sl;
        y = finiteOr(y, ST(0));
        ST(0) = y;
        v = y;
        break;
      }
      case DIREK_Z: v = finiteOr(IN(0), 0.0f); break;       // in een lus: draait na zijn lezers, dus die zien de vorige sample
      case DIREK_ZS: v = ST(0); ST(0) = finiteOr(IN(0), 0.0f); break;   // z buiten een lus: met toestand, draait na zijn bron
      case DIREK_TMP_GET: v = INP(0)[s]; break;             // eiland: sample s van een blokbuffer in de cel van de box die hem vulde
      case DIREK_TMP_PUT: v = IN(0); w[2].p[s] = v; break;  // eiland: de cel (dst = dezelfde cel) per sample naar de buffer
      case DIREK_ZB_RD: {                                     // draad met blokvertraging: de bron van een blok eerder
        float* const st = (float*)EXTRA.v;
        const uint32_t D = blk_ == 0 ? 1u : (blk_ < kZbRing ? blk_ : kZbRing);
        const uint32_t rp = zbAhead(st[1]);
        v = st[2 + (zbIdx(st[0]) + rp + kZbRing - D) % kZbRing];
        st[1] = (float)(rp + 1);
        break;
      }
      case DIREK_ZB_WR: {                                     // de bron de ring in; dst (de cel van zb.rd) blijft
        float* const st = (float*)EXTRA.v;
        const uint32_t wi = zbIdx(st[0]), rp = zbAhead(st[1]);
        st[2 + wi] = finiteOr(IN(0), 0.0f);
        st[0] = (float)((wi + 1) % kZbRing);
        st[1] = (float)(rp ? rp - 1 : 0);
        v = *dst;
        break;
      }
      case DIREK_DELAY_WR:                                    // delay in een lus: in + feedback * y de lijn in; dst = de cel van de delay
        v = IN(2);
#ifdef DIREK_DAISYSP
        dsp::delayWrite(EXTRA.v, IN(0), IN(1), v);
#endif
        break;
      case DIREK_NUM: v = IN(0); break;       // getalbox zonder draad: de ingang is zijn eigen cel, daar schrijft de pc de stand in
      case DIREK_SLIDER: v = *dst; break;
      case DIREK_KNOB: v = *dst; break;                      // de pc schrijft de stand in de eigen cel
      case DIREK_TOGGLE: {                                   // idem; een stijgende flank op de ingang zet hem om. ST(0): 0 = net gemaakt
        const float hi = IN(0) > 0.0f ? 2.0f : 1.0f;         // (dan alleen onthouden: niet omzetten bij het laden), 1 = laag, 2 = hoog
        const bool step = hi == 2.0f && ST(0) == 1.0f;
        const uint8_t im = IMM[0];
        if (im == 0) {
          if (step) *dst = *dst != 0.0f ? 0.0f : 1.0f;
          ST(0) = hi;
          v = *dst;
          break;
        }
        // Met standen (toggle 0 5 7): dst[1] = de gekozen stand (vanaf 0), dst[2 + k] = de waarde van stand k. IMM: aantal, + 128 als er een
        // draad op index zit: alleen een verandering daarvan telt (ST(1) = de vorige waarde).
        const uint32_t n = im & 127u;
        uint32_t k = gridIndex(dst[1], n);
        if (step) k = k + 1 < n ? k + 1 : 0;
        if (im & 128u) {
          const float x = IN(1);
          if (ST(0) != 0.0f && x != ST(1) && x == x) k = gridIndex(x, n);
          ST(1) = x;
        }
        ST(0) = hi;
        dst[1] = (float)k;
        v = dst[2 + k];
        break;
      }
      case DIREK_TRIGGER: {                                  // de pc telt per klik ST(0) op; een nieuwe stand geeft een sample lang 1
        float c = ST(0);
        const float hi = IN(0) > 0.0f ? 2.0f : 1.0f;         // of een stijgende flank op de ingang (ST(2) zoals bij toggle)
        v = c != ST(1) || (hi == 2.0f && ST(2) == 1.0f) ? 1.0f : 0.0f;
        ST(1) = c; ST(2) = hi;
        break;
      }
      case DIREK_MOMENTARY: {                                // de pc en midi.bind schrijven 1 (ingedrukt) of 0 (los) in de eigen cel; een wisseling
        const float hi = IN(0) > 0.0f ? 2.0f : 1.0f;         // op de ingang doet hetzelfde. ST(0) zoals bij toggle; net gemaakt of geladen: los
        if (hi != ST(0)) *dst = hi - 1.0f;
        ST(0) = hi;
        v = *dst;
        break;
      }
      case DIREK_SLIDERS: case DIREK_KNOBS: case DIREK_NUMS: case DIREK_TOGGLES: case DIREK_TRIGGERS: case DIREK_MOMENTARIES: {
        // Matrix: dst[0..3] = gekozen rij, kolom, waarde en celnummer, dst[4 + k] = de stand van cel k (bij triggers: een teller van pulsen).
        // Alleen de gekozen cel kost tijd. IMM: [welke ingangen een draad hebben: rij, kolom, waarde, index (bit 0..3); bit 7: de cellen
        // zijn kolom voor kolom genummerd in plaats van rij voor rij][rijen][kolommen]. Toestand: ST(0) aanraking in de editor
        // (volgnummer x 128 + cel + 1), ST(1) wat daarvan gezien is, ST(2) 0 = net gemaakt, -1 = tweede tick, 1 = niets, k + 2 = MIDI raakte
        // cel k aan, ST(3) de vorige waarde op de ingang. De eerste twee ticks alleen onthouden, zodat er bij het laden niets verandert (een
        // audio-ingang levert pas in de tweede tick zijn waarde). Toggles met standen: IMM[3] = hoeveel, een cel is dan het nummer van zijn
        // stand (vanaf 0) en de waarden staan achter de cellen; stand is ingang 4 (bit 4), ST(4) de vorige waarde daarvan.
        // Momentaries: ST(3) is het nummer + 1 van de cel die de ingang waarde ingedrukt houdt, 0 = geen.
        const uint8_t* const g = IMM;
        const uint32_t cols = g[2], cells = (uint32_t)g[1] * cols, run = (g[0] & 0x80) ? g[1] : cols;   // run: zoveel cellen op een rij (of kolom)
        const bool made = ST(2) == 0.0f, fresh = ST(2) <= 0.0f, click = ST(0) != ST(1);
        uint32_t t = cells;                                    // de aangeraakte cel; cells = geen
        if (ST(2) > 1.0f) t = (uint32_t)ST(2) - 2;
        if (click) t = ((uint32_t)ST(0) & 127u) - 1u;
        if (t > cells) t = cells;
        ST(1) = ST(0); ST(2) = made ? -1.0f : 1.0f;
        uint32_t r = gridIndex((g[0] & 1) ? IN(0) : dst[0], g[1]), c = gridIndex((g[0] & 2) ? IN(1) : dst[1], cols);
        const uint32_t to = (g[0] & 8) ? gridIndex(IN(3), cells) : t;   // de cel die index of een aanraking kiest
        if (to < cells) {
          const uint32_t a = to / run, b = to % run;
          if (!(g[0] & 1)) r = (g[0] & 0x80) ? b : a;
          if (!(g[0] & 2)) c = (g[0] & 0x80) ? a : b;
        }
        const uint32_t k = (g[0] & 0x80) ? c * run + r : r * run + c;
        float* const cell = dst + 4;
        bool pulse = !made && t == k;                         // (alleen voor triggers)
        if (op == DIREK_TRIGGERS && click && !made && t < cells) cell[t] += 1.0f;
        if (op == DIREK_MOMENTARIES) {
          if (made) for (uint32_t i = 0; i < cells; i++) cell[i] = 0.0f;   // ingedrukt bewaard: na het laden weer los
          const uint32_t was = (uint32_t)ST(3), now = (g[0] & 4) && IN(2) > 0.0f ? k + 1 : 0;
          if (now != was) {
            if (was && was <= cells) cell[was - 1] = 0.0f;
            if (now) cell[now - 1] = 1.0f;
            ST(3) = (float)now;
          }
        } else if (g[0] & 4) {
          const float x = IN(2);
          if (op == DIREK_TRIGGERS) {
            if (!fresh && x > 0.0f && !(ST(3) > 0.0f)) { pulse = true; cell[k] += 1.0f; }
          } else if (!fresh && x != ST(3) && x == x) {
            float y = x;
            if (op == DIREK_TOGGLES) {
              y = x > 0.0f ? 1.0f : 0.0f;
              if (g[3] > 2) {                                  // drie of meer standen: een flank geeft de volgende
                y = (float)gridIndex(cell[k], g[3]);
                if (x > 0.0f && !(ST(3) > 0.0f)) y = y + 1.0f < (float)g[3] ? y + 1.0f : 0.0f;
              }
            }
            else y = bounded(x, IN(4), IN(5));
            cell[k] = y;
          }
          ST(3) = x;
        }
        v = (float)r;
        dst[1] = (float)c;
        dst[3] = (float)k;
        if (op == DIREK_TOGGLES && g[3]) {
          if (g[0] & 16) {
            const float x = IN(4);
            if (!fresh && x != ST(4) && x == x) cell[k] = x;
            ST(4) = x;
          }
          const uint32_t s_ = gridIndex(cell[k], g[3]);
          cell[k] = (float)s_;
          dst[2] = cell[cells + s_];
          break;
        }
        dst[2] = op == DIREK_TRIGGERS ? b2f(pulse) : cell[k];
        break;
      }
      case DIREK_MIDI_BIND: case DIREK_MIDI_BINDC: {
        // MIDI-learn op een bedieningsbox: bij een nieuwe MIDI-waarde de doelcel (IN(7)) bijwerken. De eigen cel onthoudt de
        // laatst geziene waarde + 1; 0 = net gemaakt: dan alleen onthouden, zodat de box niet verspringt bij het laden.
        const int ch = chanOf(IN(0)), mode = (int)(IN(2) + 0.5f), src = mode & 7, act = (mode >> 3) & 3;
        const Chan& c = chan_[ch];
        float x = 0.0f, full = 127.0f;
        if (src == 0) {
          x = c.cc[ccOf(IN(1))];
        } else if (src == 2) {
          int sl = nrpnFind(nrpnKey(ch, nrpnOf(IN(1))), false);
          uint16_t val = sl < 0 ? 0 : nrpn_[sl].val;
          x = (float)val; full = 16383.0f;
        } else if (src == 1) {
          x = (float)(c.bend + 8192); full = 16383.0f;
        } else if (src == 3) {
          const int nt = ccOf(IN(1));
          x = b2f(c.held[nt >> 3] >> (nt & 7) & 1);       // 1 zolang de noot ingedrukt is
        } else if (src == 4) {
          x = c.nvel[ccOf(IN(1))];                     // velocity van deze noot (0 = los), + 128 om en om: elke aanslag is nieuw, ook een even harde
        } else if (src == 5) {
          x = c.press;
        } else if (src == 6) {
          x = c.pat[ccOf(IN(1))];
        } else {
          x = c.prog;
        }
        const float last = *dst;
        v = x + 1.0f;
        if (last == 0.0f || last == v) break;
        if (src == 4 && x > 127.0f) x -= 128.0f;                         // de velocity zonder het wisselbit
        float* const t = INP(7);
        if (act == 0) {                                                 // schalen naar lo..hi, met de kromme en de stapgrootte van de box
          const float lo = IN(3), hi = IN(4), cu = IN(5), sz = IN(6);
          float y = x / full;
          if (cu > 0.0f && cu != 1.0f) y = powf(y, cu);
          y = lo + y * (hi - lo);
          if (sz > 0.0f) {
            const float most = floorf(fabsf(hi - lo) / sz + 1e-4f), k = floorf(fabsf(y - lo) / sz + 0.5f);
            y = lo + (hi < lo ? -sz : sz) * (k < most ? k : most);
          }
          *t = y;
        }
        else if (act == 3) *t = x;                                      // ruwe waarde (getalbox zonder grenzen)
        else if (x > 0.0f && last <= 1.0f)                              // indrukken (van 0 naar meer)
          *t = act == 1 ? (*t + 1.0f < IN(4) ? *t + 1.0f : 0.0f) : *t + (op == DIREK_MIDI_BINDC ? 1.0f : 0.5f);   // toggle: de volgende van IN(4) standen / klikteller van een trigger
        else break;                                                     // loslaten
        if (op == DIREK_MIDI_BINDC && !((src == 3 || src == 4) && x == 0.0f)) *INP(8) = (float)((mode >> 5) + 2);   // een cel van een matrix: die is nu gekozen (loslaten van een noot kiest niets)
        break;
      }
      case DIREK_METER: { float a = fabsf(IN(0)), d = *dst * meterK_; v = a > d ? a : d; break; }   // piek met verval
      case DIREK_DELTA: { float x = IN(0); v = x - ST(0); ST(0) = x; break; }
      case DIREK_CHANGE: { float x = IN(0), o = ST(0); v = x > o ? 1.0f : (x < o ? -1.0f : 0.0f); ST(0) = x; break; }
      case DIREK_COUNTER: {
        // teller: telt inc op en geeft meteen de nieuwe stand; buiten min..max (max exclusief) loopt hij om. De toestand is de
        // afstand tot min, zodat hij bij 0 (begin, reset) op min staat. Zolang reset > 0: terug naar min.
        float lo = IN(1), r = IN(2) - lo, t = ST(0);
        if (IN(3) > 0.0f || !(r > 0.0f)) t = 0.0f;
        else {
          t += IN(0);
          if (!(t >= 0.0f && t < r)) { t = fmodf(t, r); if (t < 0.0f) t += r; if (!(t >= 0.0f && t < r)) t = 0.0f; }
        }
        ST(0) = t;
        v = lo + t;
        break;
      }
      case DIREK_SAH: { if (IN(0) != 0.0f) ST(0) = IN(1); v = ST(0); break; }
      // hoeveel ingangen/uitgangen de box heeft (n) weet alleen de editor: een ingang die er niet is leest 0, een uitgang die er
      // niet is leest niemand
      case DIREK_SELECTOR: { const uint32_t k = choice(IN(0)); v = k < 8 ? IN(1 + k) : 0.0f; break; }
      case DIREK_GATE: {
        const uint32_t k = choice(IN(0));
        const float x = IN(1);
        for (uint32_t j = 0; j < 8; j++) dst[j] = j == k ? x : 0.0f;
        v = dst[0];
        break;
      }
      case DIREK_POSDELTA: case DIREK_NEGDELTA: {
        float x = IN(0), d = x - ST(0), r = IN(2) - IN(1);
        ST(0) = x;
        if (r > 0.0f) { if (op == DIREK_POSDELTA ? d < 0.0f : d > 0.0f) d += (op == DIREK_POSDELTA ? r : -r); }
        v = d;
        break;
      }
      case DIREK_NOISE: {
        // 24-bit LCG in de toestandscel (exact in een float); de optelling hangt van de plek in het programma af, zodat twee noise-nodes
        // verschillen: extra = 0xC39EC3 + 2 x offset in de bytecode (decode())
        uint32_t x = (uint32_t)ST(0);
        x = (x * 0x43FD43FDu + (uint32_t)XU) & 0xFFFFFFu;
        ST(0) = (float)x;
        v = (float)x * (1.0f / 8388608.0f) - 1.0f;
        break;
      }
      case DIREK_BUFFER: v = (float)curBuf_[IMM[0]].size; break;
      case DIREK_WRITE: case DIREK_READ: {
        const uint8_t* q = IMM;                            // [id][modus]
        const BufDef& b = curBuf_[q[0]];
        const int64_t i = b.size ? placeOf(IN(0), b.size, q[1]) : -1;
        if (op == DIREK_READ) v = i >= 0 ? b.mem[i] : 0.0f;
        else { if (i >= 0) b.mem[i] = IN(1); v = (float)b.size; }
        break;
      }
      case DIREK_GRID_READ: {                                // read op een matrix. [modus][cellen][standen]: 0 = een regelaar, 1 = toggles
        const uint8_t* const g = IMM;                        // van 0 en 1, n = toggles met n waarden achter de cellen (de cel is de stand)
        const float* const cell = INP(1);
        const int64_t i = placeOf(IN(0), g[1], g[0]);
        v = i < 0 ? 0.0f : (g[2] > 1 ? cell[g[1] + gridIndex(cell[i], g[2])] : cell[i]);
        break;
      }
      case DIREK_GRID_WRITE: {
        // write op een matrix: alleen als index of waarde verandert, anders is die cel niet meer te bedienen. ST(0): 0 = net gemaakt,
        // -1 = tweede keer (dan alleen onthouden, zoals de matrix zelf), 1 = gewoon; ST(1) en ST(2) de vorige plek en waarde
        const uint8_t* const g = IMM;
        const float x = IN(1);
        const int64_t i = placeOf(IN(0), g[1], g[0]);
        v = (float)g[1];
        if (x != x) break;
        if (ST(0) > 0.0f && i >= 0 && ((float)i != ST(1) || x != ST(2))) {
          float* const cell = INP(2);
          float y = x;
          if (g[2]) {                                        // de dichtstbijzijnde stand
            y = 0.0f;
            float best = fabsf(x - (g[2] > 1 ? cell[g[1]] : 0.0f));
            for (uint32_t k = 1; k < (g[2] > 1 ? g[2] : 2u); k++) {
              const float d = fabsf(x - (g[2] > 1 ? cell[g[1] + k] : 1.0f));
              if (d < best) { best = d; y = (float)k; }
            }
          } else y = bounded(x, IN(3), IN(4));
          cell[i] = y;
        }
        ST(0) = ST(0) == 0.0f ? -1.0f : 1.0f; ST(1) = (float)i; ST(2) = x;
        break;
      }
      case DIREK_SAMPLERATE: v = sr_; break;
      case DIREK_BLOCKSIZE: v = (float)nom_; break;
      case DIREK_UPTIME: v = (float)((up0_ + (uint32_t)((float)s * up_)) & 0xFFFFFFu); break;
      case DIREK_TICKS2SAMPS: v = IN(0) * (float)tickSamps_; break;
      case DIREK_SAMPS2TICKS: v = IN(0) / (float)(tickSamps_ ? tickSamps_ : 1u); break;
      case DIREK_S2MS: v = IN(0) * (1000.0f * invSr_); break;
      case DIREK_MS2S: v = IN(0) * (sr_ * 0.001f); break;
      case DIREK_MS2HZ: case DIREK_HZ2MS: { float x = IN(0); v = x == 0.0f ? 0.0f : 1000.0f / x; break; }
      case DIREK_S2HZ: case DIREK_HZ2S: { float x = IN(0); v = x == 0.0f ? 0.0f : sr_ / x; break; }
      case DIREK_ACC: {
        float c = ST(0) + IN(0), lo = IN(1), hi = IN(2);
        if (c < lo) c = lo;
        if (c > hi) c = hi;
        c = finiteOr(c, ST(0));                            // NaN of oneindig (na de grenzen): blijft staan
        ST(0) = c;
        v = c;
        break;
      }
      case DIREK_LATCH: {
        bool cur = IN(1) > 0.0f;
        if (cur && ST(1) == 0.0f) ST(0) = IN(0);
        ST(1) = cur ? 1.0f : 0.0f;
        v = ST(0);
        break;
      }
      case DIREK_PHASOR: case DIREK_LFO: {
        // fase in cel 0, Kahan-correctie in cel 1: zonder correctie loopt een trage oscillator uit de maat
        float y = finiteOr(IN(0), 0.0f) * oscInv_ - ST(1);  // freq NaN of oneindig: stilstaan
        float ph = ST(0), t = ph + y;
        ST(1) = (t - ph) - y;
        t -= floorf(t);                                    // in [0, 1) verandert dit niets (alleen -0 wordt +0): zonder sprong, zie runFast
        ST(0) = t;
        if (op == DIREK_LFO) { v = t < 0.5f ? t * 2.0f : (1.0f - t) * 2.0f; break; }
        if (IN(2) > 0.0f) { ST(0) = 0.0f; ST(1) = 0.0f; t = 0.0f; }
        v = phaseShift(t, IN(1));
        break;
      }
      case DIREK_SIN: { float x = IN(0); x -= floorf(x); v = sinf(6.28318530718f * x); break; }
      case DIREK_MTOF: v = 440.0f * exp2f((IN(0) - 69.0f) * (1.0f / 12.0f)); break;
      case DIREK_ADC: { const float* src = in[EXTRA.u]; v = src ? src[s] : 0.0f; break; }
      case DIREK_DAC: { v = IN(0); float* o = out[EXTRA.u]; if (o) o[s] = v; break; }
      case DIREK_USB_IN: { const float* src = in[EXTRA.u]; v = src ? src[s] : 0.0f; break; }
      case DIREK_USB_OUT: { v = IN(0); float* o = out[EXTRA.u]; if (o) o[s] = v; break; }
      case DIREK_DIGITAL_IN: v = b2f(gpio_ && gpio_->digitalIn(IMM[0])); break;
      case DIREK_DIGITAL_OUT: v = IN(0); if (gpio_) gpio_->digitalOut(IMM[0], v > 0.0f); break;
      case DIREK_ANALOG_IN: v = gpio_ ? gpio_->analogIn(IMM[0]) : 0.0f; break;
      case DIREK_ANALOG_OUT: v = IN(0); if (gpio_) gpio_->analogOut(IMM[0], v > 0.0f ? (v < 1.0f ? v : 1.0f) : 0.0f); break;
      case DIREK_MIDI_CC: v = chan_[chanOf(IN(0))].cc[ccOf(IN(1))] * (1.0f / 127.0f); break;
      case DIREK_MIDI_NOTE:                                   // drie uitgangscellen: gate, pitch, vel: het notenbericht van deze tick, anders blijft alles staan
        v = *dst;
        if (noteNew_ && (noteMsg_[0] & 15) == chanOf(IN(0))) {
          v = b2f((noteMsg_[0] & 0xF0) == 0x90); dst[1] = noteMsg_[1]; dst[2] = noteMsg_[2] * (1.0f / 127.0f);
        }
        break;
      case DIREK_MIDI_KEYS: {                                 // ST(0): aantal ingedrukte toetsen, ST(1): laatste invoer + 1, ST(2..33): noot x 128 + vel, de laatste achteraan
        const int note = ccOf(IN(1)), vel = ccOf(IN(2) * 127.0f), on = IN(0) > 0.0f && vel > 0;
        const float in1 = (float)(((on << 14) | (note << 7) | vel) + 1);
        int cnt = !(ST(0) > 0.0f) ? 0 : ST(0) < 32.0f ? (int)ST(0) : 32;   // wat er ook in de cel staat (ook NaN): binnen de eigen cellen
        if (ST(1) != in1) {
          ST(1) = in1;
          int k = 0;
          for (int i = 0; i < cnt; i++) if (((int)ST(2 + i) >> 7) != note) { const float h = ST(2 + i); ST(2 + k) = h; k++; }   // deze toets eruit
          if (on) {
            if (k == 32) { for (int i = 1; i < 32; i++) { const float h = ST(2 + i); ST(1 + i) = h; } k = 31; }
            ST(2 + k) = (float)((note << 7) | vel); k++;
          }
          ST(0) = (float)k; cnt = k;
          if (cnt > 0) { const int top = (int)ST(1 + cnt); dst[1] = (float)(top >> 7); dst[2] = (float)(top & 127) * (1.0f / 127.0f); }
        }
        v = b2f(cnt > 0);
        break;
      }
      case DIREK_MIDI_BEND: v = chan_[chanOf(IN(0))].bend * (1.0f / 8192.0f); break;
      case DIREK_MIDI_IN:                                     // vier uitgangscellen: status, d1, d2, nieuw (validate controleert dst + 4)
        dst[1] = rawD1_[0]; dst[2] = rawD2_[0]; dst[3] = rawNew_[0];   // block-rate: het bericht van deze tick
        v = rawSt_[0];
        break;
      case DIREK_MIDI_CLOCK: {                                // vier uitgangscellen: clock (gedeeld), run, start, continue
        const float d = IN(0) + 0.5f;
        const uint32_t div = d >= 1.0f ? (d < 65535.0f ? (uint32_t)d : 65535u) : 1u;
        v = b2f(clkTick_ && clkLast_ % div < clkTick_);         // telt een van de clocks van deze tick als een veelvoud van div?
        dst[1] = b2f(clkRun_); dst[2] = b2f(clkTickStart_); dst[3] = b2f(clkTickCont_);
        break;
      }
      case DIREK_MIDI_CCOUT: {
        v = IN(0);
        float x = v * 127.0f + 0.5f;
        int val = x < 0.0f ? 0 : (x > 127.0f ? 127 : (int)x);
        const int ch = chanOf(IN(1)), cc = ccOf(IN(2));
        const float msg = (float)(((ch << 14) | (cc << 7) | val) + 1);
        if (ST(0) != msg) {                               // alleen als waarde, kanaal of nummer verandert (de cel onthoudt het laatste bericht + 1)
          ST(0) = msg;
          pushMidiOut((uint8_t)(0xB0 | ch), (uint8_t)cc, (uint8_t)val);
        }
        break;
      }
      case DIREK_MIDI_NRPN: {
        int sl = nrpnFind(nrpnKey(chanOf(IN(0)), nrpnOf(IN(1))), false);
        uint16_t val = sl < 0 ? 0 : nrpn_[sl].val;
        v = IN(2) <= 7.5f ? (sl < 0 ? 0.0f : nrpn_[sl].msb * (1.0f / 127.0f)) : (float)val * (1.0f / 16383.0f);
        break;
      }
      case DIREK_MIDI_NRPNOUT: {
        // vier CC's (99, 98, 6, 38; bij 7 bit zonder 38) en alleen als ze er allemaal in passen, met 16 plekken over
        // voor ccout/noteout; anders volgende sample opnieuw. Verstuurt als waarde, kanaal, nummer of
        // bits verandert: ST(0) = de laatst verstuurde waarde + 1 (+ 16384 bij 7 bit), ST(1) = kanaal en nummer daarvan
        v = IN(0);
        const bool lo = IN(3) <= 7.5f;
        const int full = lo ? 127 : 16383;
        float x = v * (float)full + 0.5f;
        int val = x < 0.0f ? 0 : (x > (float)full ? full : (int)x);
        const int ch = chanOf(IN(1)), num = nrpnOf(IN(2));
        const float m0 = (float)(val + 1 + (lo ? 16384 : 0)), m1 = (float)((ch << 14) | num);
        if ((ST(0) != m0 || ST(1) != m1) && midiOutFree() >= (lo ? 3 : 4) + 16) {
          const uint8_t st = (uint8_t)(0xB0 | ch);
          pushMidiOut(st, 99, (uint8_t)(num >> 7));
          pushMidiOut(st, 98, (uint8_t)(num & 127));
          if (lo) {
            pushMidiOut(st, 6, (uint8_t)val);
          } else {
            pushMidiOut(st, 6, (uint8_t)(val >> 7));
            pushMidiOut(st, 38, (uint8_t)(val & 127));
          }
          ST(0) = m0; ST(1) = m1;
        }
        break;
      }
      case DIREK_MIDI_SYSEXOUTBUF: {                          // [buffer-id][modus 0 flank, 1 steeds, 2 verandering]
        v = IN(0);
        const BufDef& b = curBuf_[IMM[0]];
        if (IMM[1] == 2) {                                 // verandering: eerste helft = bericht, tweede helft = laatst verstuurd;
          // alleen bij de laatste sample van het stuk (per blok vergelijken is genoeg voor MIDI, en de compiler zet de writes
          // ervoor in blokken); ST(0): 1 na de eerste keer (de eerste keer altijd versturen)
          if (s + 1 == runN_ && v > 0.0f) {
            const uint32_t n = b.size >> 1, sent = n < kSysexMax - 2 ? n : (uint32_t)(kSysexMax - 2);   // zoveel verstuurt en kopieert pushSysex
            bool diff = ST(0) == 0.0f;
            for (uint32_t k = 0; k < sent && !diff; k++) diff = (float)sysexByte(b.mem[k]) != b.mem[n + k];
            if (diff && pushSysex(b.mem, n, b.mem + n)) ST(0) = 1.0f;   // past het niet, dan het volgende blok opnieuw
          }
          break;
        }
        if (v > 0.0f && (IMM[1] || !(ST(0) > 0.0f))) ST(1) = 1.0f;   // ST(0): vorige gate; ST(1): 1 = nog te versturen
        ST(0) = v;
        if (ST(1) != 0.0f && pushSysex(b.mem, b.size)) ST(1) = 0.0f;
        break;
      }
      case DIREK_MIDI_NOTEOUT: {
        v = IN(1);
        bool gate = v > 0.0f;
        // letterlijk: gate kiest note-on of note-off, de rest zoals het binnenkomt; ST(0): het laatste bericht + 1 (0 = nog niets verstuurd)
        const int note = ccOf(IN(0)), ch = chanOf(IN(2)), vel = ccOf(IN(3) * 127.0f);
        const float msg = (float)((((int)gate << 18) | (ch << 14) | (note << 7) | vel) + 1);
        if (ST(0) != msg) { ST(0) = msg; pushMidiOut((uint8_t)((gate ? 0x90 : 0x80) | ch), (uint8_t)note, (uint8_t)vel); }
        break;
      }
      default:
#ifdef DIREK_DAISYSP
        if (isDsp(op)) {                                   // [op][dst][ingangen...][adres u24]: uitgangen in dst, dst+1, ...
          float x[DIREK_DSP_MAXIN];
          const uint8_t nin = DIREK_NIN[op];
          for (uint8_t k = 0; k < nin; k++) x[k] = IN(k);
          dsp::process(op, EXTRA.v, x, dst);
          v = *dst;
        }
#endif
        break;
    }
    // de uitgangscel: in een eiland elke sample; in een blok zet runGen hem na de lus (behalve bij typen die hun eigen cel lezen)
    if (!B || op == DIREK_METER || op == DIREK_MIDI_BIND || op == DIREK_MIDI_BINDC || op == DIREK_ZB_WR) *dst = v;
    if (B && DIREK_NOUT[op] > 1 && H->O)                    // de andere uitgangen in de tijdelijke buffer (uitgang k in ob + k * DIREK_BLOCK_MAX);
      for (uint8_t k = 1; k < DIREK_NOUT[op]; k++) H->O[k * DIREK_BLOCK_MAX + s] = dst[k];   // uitgang 0 schrijft runGen
    return v;
#undef INA
#undef IN
#undef INP
#undef ST
#undef EXTRA
#undef XU
#undef IMM
}

// Zuiver: geen toestand en geen bijwerking. Zonder tijdelijke uitgangsbuffer leest niemand zo'n instructie per sample (alleen de cel,
// na het blok): dan alleen de laatste sample uitrekenen.
static inline bool pureOp(uint8_t op) {
  if (DIREK_NSTATE[op]) return false;
  switch (op) {
    case DIREK_DIGITAL_IN: case DIREK_DIGITAL_OUT: case DIREK_ANALOG_IN: case DIREK_ANALOG_OUT:
    case DIREK_WRITE: case DIREK_DAC: case DIREK_USB_OUT: case DIREK_METER: case DIREK_MIDI_BIND: case DIREK_MIDI_BINDC: case DIREK_TMP_GET: case DIREK_TMP_PUT:
    case DIREK_ZB_RD: case DIREK_ZB_WR: case DIREK_DELAY_WR: case DIREK_MIDI_IN: case DIREK_MIDI_CLOCK: case DIREK_MIDI_NOTE: case DIREK_IF_HOLD: return false;
    default: return true;
  }
}

// De typen waar de berekening bijna niets is: daar loont een lus met vier samples per ronde (gemeten: + van 19 naar 13 cycli per sample)
static inline bool tinyOp(uint8_t op) {
  switch (op) {
    case DIREK_ADD: case DIREK_SUB: case DIREK_MUL: case DIREK_NEG: case DIREK_ABS: case DIREK_MIN: case DIREK_MAX: case DIREK_LT: case DIREK_GT:
    case DIREK_LE: case DIREK_GE: case DIREK_EQ: case DIREK_NE: case DIREK_NUM: case DIREK_Z: return true;
    default: return false;
  }
}

// Een goedkoop type met bekende ingangen (V: bit k = ingang k per sample): vier samples per ronde (de lus weegt daar het zwaarst;
// voor meer typen kost dat te veel geheugen voor te weinig winst). Alle ingangen vast: een keer rekenen.
template <uint8_t OP, int V>
#if defined(__GNUC__)
__attribute__((always_inline))
#endif
inline void Engine::runTiny(float* __restrict o, const DWord* w, uint32_t n, const float* const* in, float* const* out,
                               const Hoist* h) {
  if (V == 0) { const float r = step<true, 0>(OP, w, 0, in, out, h); for (uint32_t s = 0; s < n; s++) o[s] = r; return; }
  _Pragma("GCC unroll 4") for (uint32_t s = 0; s < n; s++) o[s] = step<true, V>(OP, w, s, in, out, h);
}

// Kleine typen (ook met toestand of meer ingangen) waar vier samples per ronde loont in de lus voor ingang 0 (gemeten, zie METINGEN.md)
static inline bool smallOp(uint8_t op) {
  switch (op) {
    case DIREK_LNOT: case DIREK_SEL: case DIREK_S2MS: case DIREK_MS2S: case DIREK_DELTA: case DIREK_SAH: return true;   // &&, || en latch werden trager
    default: return false;
  }
}

// Typen met een eigen blokkernel in runFast() (een ander blokalgoritme dan een lus over step())
static inline bool ownKernel(uint8_t op) {
  switch (op) {
    case DIREK_PHASOR: case DIREK_LFO: case DIREK_ZS: case DIREK_ZB_RD: case DIREK_ZB_WR: case DIREK_ADC: case DIREK_DAC: case DIREK_USB_IN: case DIREK_USB_OUT: case DIREK_DELAY_WR: case DIREK_IF_HOLD: return true;
    default: return false;
  }
}

// De blokkernel van elk type: alles wat het hele stuk gelijk is een keer klaarzetten (Hoist), dan de berekening van step() in een lus.
// Alles hieronder dat van OP afhangt rekent de compiler al uit (per type een eigen kopie), dus een type betaalt alleen voor wat het heeft.
template <uint8_t OP>
#if defined(__GNUC__)
__attribute__((always_inline))
#endif
inline void Engine::runGen(const DWord* w, uint32_t head, uint32_t n, const float* const* in, float* const* out) {
  if (ownKernel(OP)) { runFast(OP, w, n, in, out); return; }
  Hoist h;
  uint32_t vm = 0;                                       // bit k: ingang k per sample
  for (uint8_t k = 0; k < DIREK_NIN[OP] && k < 9; k++) {
    const uintptr_t u = w[3 + k].u;
    h.P[k] = (const float*)(u & ~(uintptr_t)1); h.M[k] = 0u - (uint32_t)(u & 1u); vm |= (uint32_t)(u & 1u) << k;
  }
  float scaled[2][OP == DIREK_SLIDE ? DIREK_BLOCK_MAX : 1];
  if (OP == DIREK_SLIDE && rate_ != 1.0f)                // lagere samplerate: up en down zijn in samples (alleen dan kost het iets)
    for (uint8_t k = 1; k <= 2; k++) {
      const uint32_t m = h.M[k] ? n : 1u;
      for (uint32_t s = 0; s < m; s++) scaled[k - 1][s] = h.P[k][s] * rate_;
      h.P[k] = scaled[k - 1];
    }
  float* const D = w[1].p;
  h.O = (head & kHasOb) ? w[2].p : nullptr;
  if (tinyOp(OP) && h.O) {                               // de goedkoopste typen (geen toestand, geen imm): meteen de goede lus
    switch (vm) {
      case 0: runTiny<OP, 0>(h.O, w, n, in, out, &h); break;
      case 1: runTiny<OP, 1>(h.O, w, n, in, out, &h); break;
      case 2: runTiny<OP, 2>(h.O, w, n, in, out, &h); break;
      default: runTiny<OP, 3>(h.O, w, n, in, out, &h); break;
    }
    *D = h.O[n - 1];
    return;
  }
  h.D = D;
  // de toestand in een lokale kopie (zo houdt de compiler hem in een register in plaats van elke sample in het geheugen); na de lus terug
  float st[34];                                          // (gen_header.py controleert dat geen type er meer heeft)
  float* const S = DIREK_NSTATE[OP] ? w[-1].p : nullptr;
  for (uint8_t k = 0; k < DIREK_NSTATE[OP] && k < 34; k++) st[k] = S[k];
  h.S = st;
  const bool extra = DIREK_ILEN[OP] > immAt(OP) || OP == DIREK_NOISE;
  if (extra) h.X = w[-2].u;
  if (extra && OP != DIREK_NOISE) for (uint8_t k = 0; k < 4 && k < DIREK_ILEN[OP] - immAt(OP); k++) h.I[k] = ((const uint8_t*)&w[-2])[k];
  // alleen de laatste sample: een zuiver type dat niemand per sample leest; een write op een vaste plek zonder tijdelijke
  // uitgangsbuffer (in een blok ziet niemand de tussenwaarden: de volgende instructie draait pas na alle samples); midi.sysexoutbuf
  // verandering (doet alleen iets bij de laatste sample)
  const bool last = !h.O && (pureOp(OP) || (OP == DIREK_WRITE && !(vm & 1u)) || (OP == DIREK_MIDI_SYSEXOUTBUF && h.I[1] == 2));
  float v;
  // slide met vaste tijden, en gewone getallen op de ingang en in de toestand: dan blijft zijn waarde dat ook (ze ligt ertussen), dus
  // geen controle per sample. Zonder sprongen in de lus: die maakten de snelheid afhankelijk van waar de code in het geheugen valt.
  if (OP == DIREK_SLIDE && h.O && !h.M[1] && !h.M[2] &&
      (!DIREK_GUARD || (isModest(st[0]) && isModest(*h.P[1]) && isModest(*h.P[2]) && (h.M[0] ? finiteAll(h.P[0], n, kModest) : isModest(*h.P[0]))))) {
    float* __restrict const o = h.O;
    const float* const x = h.P[0];
    const uint32_t dx = h.M[0] & 1u;
    const float up = *h.P[1], down = *h.P[2];
    float y = st[0];
    if (up > 1.0f && down > 1.0f) for (uint32_t s = 0; s < n; s++) { const float d = x[s * dx] - y; o[s] = y = y + d / (d > 0.0f ? up : down); }
    else for (uint32_t s = 0; s < n; s++) {
      const float a = x[s * dx], sl = a > y ? up : down;
      o[s] = y = sl <= 1.0f ? a : y + (a - y) / sl;
    }
    st[0] = v = y;
  }
  else {
  if (last) v = step<true>(OP, w, n - 1, in, out, &h);
  else if (h.O) {
    float* __restrict const o = h.O; v = 0.0f;
    // het gewone geval: het signaal op ingang 0, de rest vast (instellingen): de vaste ingangen een keer, geen masker per sample
    if (vm == 1 && smallOp(OP)) { _Pragma("GCC unroll 4") for (uint32_t s = 0; s < n; s++) o[s] = v = step<true, 1>(OP, w, s, in, out, &h); }
    else if (vm == 1) for (uint32_t s = 0; s < n; s++) o[s] = v = step<true, 1>(OP, w, s, in, out, &h);
    else for (uint32_t s = 0; s < n; s++) o[s] = v = step<true>(OP, w, s, in, out, &h);
  }
  else { v = 0.0f; for (uint32_t s = 0; s < n; s++) v = step<true>(OP, w, s, in, out, &h); }
  }
  for (uint8_t k = 0; k < DIREK_NSTATE[OP] && k < 34; k++) S[k] = st[k];
  *D = v;
}

// ---- eigen blokkernels -----------------------------------------------------------------------------------------------
// Alleen voor typen waar het blokalgoritme anders is dan een lus over step(): de phasor-vorm zonder sprong, z (een sample verschoven),
// blokvertraging, audio.in/out (de audiobuffers), delay in een lus en DaisySP (een aanroep per blok). Alle andere typen doet runGen.
namespace {
struct Src {
  const float* p;
  bool v;                                                // per sample (tijdelijke buffer) of vast (cel)
  explicit Src(uintptr_t u) : p((const float*)(u & ~(uintptr_t)1)), v((u & 1u) != 0) {}
  float last(uint32_t n) const { return p[v ? n - 1 : 0]; }
  void copyTo(float* d, uint32_t n) const {             // n samples naar d (vast: steeds dezelfde waarde)
    if (v) for (uint32_t s = 0; s < n; s++) d[s] = p[s]; else for (uint32_t s = 0; s < n; s++) d[s] = *p;
  }
};
}  // namespace

bool Engine::runFast(uint8_t op, const DWord* w, uint32_t n, const float* const* in, float* const* out) {
  switch (op) {
    case DIREK_PHASOR: case DIREK_LFO: {
      float* const o = w[2].p ? w[2].p : junk_;
      const Src f(w[3].u);
      float* const st = w[-1].p;
      float ph = st[0], c = st[1];
      const uint32_t df = f.v;
      float tmp[DIREK_BLOCK_MAX];
      const float* const fp = finiteIn(f.p, f.v ? n : 1, tmp);   // freq NaN of oneindig: 0, dus stilstaan
      const float isr = oscInv_;                          // blokdeel: een tick
      // een lus per vorm en de omslag zonder sprong: de phasor-lus heeft dan geen sprong per sample meer, zodat hij niet meer
      // afhangt van waar de code in het geheugen valt (met de sprongen was hij 30 % trager na een kleine wijziging elders in runFast)
      auto run = [&](auto shape) {
        for (uint32_t s = 0; s < n; s++) {
          float y = fp[s * df] * isr - c;
          float t = ph + y;
          c = (t - ph) - y;
          t -= floorf(t);
          ph = t;
          o[s] = shape(t);
        }
      };
      if (op == DIREK_PHASOR) {
        const Src sh(w[4].u), rs(w[5].u);
        if (sh.v || rs.v || *rs.p > 0.0f) {                // fase of reset per sample (of de reset staat aan)
          const uint32_t ds = sh.v, dr = rs.v;
          for (uint32_t s = 0; s < n; s++) {
            float y = fp[s * df] * isr - c;
            float t = ph + y;
            c = (t - ph) - y;
            t -= floorf(t);
            const float keep = rs.p[s * dr] > 0.0f ? 0.0f : 1.0f;
            ph = t * keep; c *= keep;
            o[s] = phaseShift(ph, sh.p[s * ds]);
          }
        }
        else if (*sh.p != 0.0f) { const float a = *sh.p; run([a](float t) { return phaseShift(t, a); }); }
        else run([](float t) { return t < 1.0f ? t : 0.0f; });   // het gewone geval houdt zijn eigen, snelle lus (afronding: zie phaseShift)
      }
      else run([](float t) { return t < 0.5f ? t * 2.0f : (1.0f - t) * 2.0f; });
      st[0] = ph; st[1] = c;
      *w[1].p = o[n - 1];
      return true;
    }
    case DIREK_ZS: {
      float* const o = w[2].p ? w[2].p : junk_;
      const Src a(w[3].u);
      float* const st = w[-1].p;
      float tmp[DIREK_BLOCK_MAX];
      const float* const p = finiteIn(a.p, a.v ? n : 1, tmp);
      if (a.v) { o[0] = st[0]; for (uint32_t s = 1; s < n; s++) o[s] = p[s - 1]; st[0] = p[n - 1]; }
      else { const float x = *p; o[0] = st[0]; for (uint32_t s = 1; s < n; s++) o[s] = x; st[0] = x; }
      *w[1].p = o[n - 1];
      return true;
    }
    case DIREK_ZB_RD: {                                     // zelfde als step(): n samples lezen, de teller n verder
      float* const o = w[2].p ? w[2].p : junk_;
      float* const st = (float*)w[-2].v;
      const uint32_t D = blk_ == 0 ? 1u : (blk_ < kZbRing ? blk_ : kZbRing);
      const uint32_t rp = zbAhead(st[1]);
      const uint32_t at = zbIdx(st[0]) + rp + kZbRing - D;
      for (uint32_t s = 0; s < n; s++) o[s] = st[2 + (at + s) % kZbRing];
      st[1] = (float)(rp + n);
      *w[1].p = o[n - 1];
      return true;
    }
    case DIREK_ZB_WR: {
      const Src a(w[3].u);
      float* const st = (float*)w[-2].v;
      const uint32_t wi = zbIdx(st[0]), rp = zbAhead(st[1]);
      float tmp[DIREK_BLOCK_MAX];
      const float* const p = finiteIn(a.p, a.v ? n : 1, tmp);
      for (uint32_t s = 0; s < n; s++) st[2 + (wi + s) % kZbRing] = p[a.v ? s : 0];
      st[0] = (float)((wi + n) % kZbRing);
      st[1] = (float)(rp >= n ? rp - n : 0);
      return true;
    }
    case DIREK_IF_HOLD: {                                   // if uit: de box is overgeslagen, zijn buffer krijgt zijn laatste waarde
      if (*w[3].p != 0.0f) return true;
      float* const o = w[2].p;
      const float v = *w[1].p;
      for (uint32_t s = 0; s < n; s++) o[s] = v;
      return true;
    }
    case DIREK_ADC: case DIREK_USB_IN: {
      float* const o = w[2].p;
      const float* src = in[w[-2].u];
      if (!o) { *w[1].p = src ? src[n - 1] : 0.0f; return true; }
      for (uint32_t s = 0; s < n; s++) o[s] = src ? src[s] : 0.0f;
      *w[1].p = o[n - 1];
      return true;
    }
    case DIREK_DAC: case DIREK_USB_OUT: {
      const Src a(w[3].u);
      float* const d = out[w[-2].u];
      float* const o = w[2].p;
      if (d) a.copyTo(d, n);
      if (o) a.copyTo(o, n);
      *w[1].p = a.last(n);
      return true;
    }
#ifdef DIREK_DAISYSP
    case DIREK_DELAY_WR: {                                  // delay in een lus: n samples de lijn in (delay.rd las ze al vooruit)
      const Src x(w[3].u), fb(w[4].u), y(w[5].u);
      dsp::delayWriteBlock(w[-2].v, x.p, x.v ? 1u : 0u, fb.p, fb.v ? 1u : 0u, y.p, y.v ? 1u : 0u, n);
      if (float* const o = w[2].p) y.copyTo(o, n);
      *w[1].p = y.last(n);
      return true;
    }
#endif
    default:
#ifdef DIREK_DAISYSP
      if (isDsp(op)) {                                   // DaisySP: een aanroep per blok (zie dsp::processBlock)
        const float* p[DIREK_DSP_MAXIN];
        uint32_t d[DIREK_DSP_MAXIN];
        for (uint8_t k = 0; k < DIREK_NIN[op]; k++) { const Src a(w[3 + k].u); p[k] = a.p; d[k] = a.v ? 1u : 0u; }
        dsp::processBlock(op, w[-2].v, p, d, w[1].p, w[2].p, n);
        return true;
      }
#endif
      return false;
  }
}

// Voert w..end uit over n samples. Een instructie zonder eilandbit rekent alle n samples achter elkaar (een keer kiezen, dan een
// lus); een reeks instructies met eilandbit draait samen sample voor sample (runIsland), zodat een draad naar een eerdere box in
// een lus de vorige sample leest, net als vroeger. curW_ (profiler) wijst steeds naar de kop van de instructie die draait: per blok
// is dat een keer, dus het kost niets meetbaars, en zo is er maar een uitvoerlus (minder code).
void Engine::runProg(const DWord* w, const DWord* const end, const float* const* in, float* const* out, uint32_t n) {
  if (n == 0) return;
  runN_ = n;
  while (w < end) {
    const uint32_t head = (uint32_t)w[0].u;
    if (head & kIsland) {                                // eiland: eerst het einde zoeken (een keer per stuk), dan per sample
      const DWord* e = w;
      while (e < end && (e[0].u & kIsland)) e += (e[0].u >> 22) & kStepMask;
      for (uint32_t s = 0; s < n; s++) runIsland(w, e, in, out, s);
      w = e;
      continue;
    }
    curW_ = w;                                           // profiler: deze instructie draait nu
#ifdef DIREK_PROFILE_EACH_INSTR
    for (uint32_t s = 0; s < n; s++) profileSample();    // alleen voor de tests: een steekproef per uitgevoerde instructie en sample
#endif
    const uint8_t op = (uint8_t)head;
    switch (op) {                                        // een keer kiezen per instructie
#define DIREK_RUN(o) case o: runGen<o>(w, head, n, in, out); break;
      DIREK_CORE_OPS(DIREK_RUN)
#undef DIREK_RUN
      case DIREK_IF_SKIP: if (*w[3].p == 0.0f) { w = (const DWord*)w[-2].v; continue; } break;   // if uit: naar het einde van de inhoud
      case DIREK_IDLE_SKIP: if (!evRun_) { w = (const DWord*)w[-2].v; continue; } break;       // geen MIDI en niets van de editor
      default: runFast(op, w, n, in, out); break;        // alle typen buiten de kern (DaisySP)
    }
    w += (head >> 22) & kStepMask;
  }
  curW_ = &restW_;
}

// Een eiland, een sample: alle instructies na elkaar (zoals de interpreter per sample van vroeger).
#if defined(__GNUC__)
__attribute__((noinline))
#endif
void Engine::runIsland(const DWord* w, const DWord* const end, const float* const* in, float* const* out, uint32_t s) {
  while (w < end) {
    curW_ = w;
#ifdef DIREK_PROFILE_EACH_INSTR
    profileSample();
#endif
    const uint32_t head = (uint32_t)w[0].u;
    const uint8_t op = (uint8_t)head;
    switch (op) {
#define DIREK_ONE(o) case o: step<false>(o, w, s, in, out); break;
      DIREK_CORE_OPS(DIREK_ONE)
#undef DIREK_ONE
      case DIREK_IF_SKIP: if (*w[3].p == 0.0f) { w = (const DWord*)w[-2].v; continue; } break;
      default: step<false>(op, w, s, in, out); break;
    }
    w += (head >> 22) & kStepMask;
  }
}

// Zet de (gevalideerde) bytecode van programma `slot` om naar DWords, zodat process() geen adressen meer hoeft uit te rekenen:
// [extra?][toestand?][kop: op | nummer << 8 | stap << 22 | ob << 30 | eiland << 31][dst][ob][ingang...]. Met extra staat er altijd een
// toestandsplek (eventueel leeg), zodat extra steeds op w[-2] en toestand op w[-1] staat. Een celadres wordt een float*, de bytes na de
// celadressen (imm, buffer-id) staan er zelf in (hooguit vier), en een DaisySP-object een pointer naar het object in de pool.
// validate() heeft al nageteld dat het in kDecWords past.
void Engine::decode(uint8_t slot) {
  const uint8_t* p = prog_[slot];
  DWord* w = dec_[slot];
  uint16_t n = 0;
  dctl_[slot] = 0;
  dfirst_[slot] = 0;
  uint16_t ni = 0;
  nctl_[slot] = 0;
  int prev = -1;                                         // kop van de vorige instructie
  DWord* skip = nullptr;                                 // de laatste if.skip en waar hij heen springt (pc): er is er altijd hooguit een open
  size_t skipTo = 0;
  // delay.rd/delay.wr: die niet samen in een eiland (een reeks eilandinstructies zonder blokinstructie ertussen) zitten, beperken
  // de stukgrootte (dlim_)
  uint8_t nlim = 0;
#ifdef DIREK_DAISYSP
  struct Rd { const void* obj; const float* t; uint16_t run; bool isl; };
  Rd rds[kMaxDlim];
  uint8_t nrd = 0;
  uint16_t run = 0;
#endif
  for (uint16_t pc = 0; pc < plen_[slot]; pc += DIREK_ILEN[p[pc]], ni++) {
    const uint8_t* q = p + pc;
    const uint8_t op = q[0];
    const uint8_t nst = DIREK_NSTATE[op], nin = DIREK_NIN[op];
    const bool extra = DIREK_ILEN[op] > immAt(op) || op == DIREK_NOISE;     // noise: de optelling van zijn LCG (hangt van pc af)
    const uint16_t h = (uint16_t)(n + (extra ? 2 : (nst ? 1 : 0)));   // de kop; past altijd (validate())
    const uint8_t ob = q[3], obuf = ob & DIREK_OB_NONE;
    DWord* d = w + h;
    if (extra) {
      // de eerste vier imm-bytes zelf, geen pointer: de bytecode staat in de SDRAM en daar moet de audio niet op wachten
      d[-2].u = 0;
      for (uint8_t k = 0; k < 4 && k < DIREK_ILEN[op] - immAt(op); k++) ((uint8_t*)&d[-2])[k] = q[immAt(op) + k];
#ifdef DIREK_DAISYSP
      if (isDsp(op) || op == DIREK_DELAY_WR) d[-2].v = word(rd24(q + immAt(op)));
#endif
    }
    // audio: de plek in in[] en out[] van process(); een kanaal dat dit bord niet heeft: de lege plek achteraan
    if (op == DIREK_ADC) d[-2].u = q[immAt(op)] < kAudioIn ? q[immAt(op)] : kAllIn;
    if (op == DIREK_DAC) d[-2].u = q[immAt(op)] < kAudioOut ? q[immAt(op)] : kAllOut;
    if (op == DIREK_USB_IN) d[-2].u = kAudioIn + q[immAt(op)];
    if (op == DIREK_USB_OUT) d[-2].u = kAudioOut + q[immAt(op)];
    if (op == DIREK_ZB_RD || op == DIREK_ZB_WR) d[-2].v = word(rd24(q + immAt(op)));
    if (op == DIREK_NOISE) d[-2].u = 0xC39EC3u + 2u * pc;
    if (skip && pc == skipTo) { skip[-2].v = d; skip = nullptr; }
    if (op == DIREK_IF_SKIP || op == DIREK_IDLE_SKIP) { skip = d; skipTo = (size_t)pc + DIREK_ILEN[op] + rd16(q + immAt(op)); }
    if (extra || nst) d[-1].p = nst ? m_ + rd16(q + 4) : nullptr;
    if (prev < 0) dfirst_[slot] = h;
    else w[prev].u |= (uintptr_t)(h - prev) << 22;
    if (pc == clen_[slot]) { dctl_[slot] = h; nctl_[slot] = ni; }
    d[0].u = (uintptr_t)op | ((uintptr_t)ni << 8) | ((ob & DIREK_OB_ISLAND) ? kIsland : 0u) | (obuf == DIREK_OB_NONE ? 0u : kHasOb);
    d[1].p = m_ + rd16(q + 1);
    d[2].p = obuf == DIREK_OB_NONE ? nullptr : tmp_[obuf];
    for (uint8_t i = 0; i < nin; i++) {
      const uint16_t ad = rd16(q + (nst ? 6 : 4) + 2 * i);
      if (ad < DIREK_MAX_CELLS) d[3 + i].p = m_ + ad;
      else d[3 + i].u = (uintptr_t)tmp_[ad - DIREK_TMP_ADDR] | 1u;     // tijdelijke buffer: bit 0 = per sample doortellen
    }
#ifdef DIREK_DAISYSP
    const bool isl = (ob & DIREK_OB_ISLAND) != 0;
    if (!isl) run++;
    if (op == DIREK_DSP_DELAY_RD) {
      if (nrd < kMaxDlim) rds[nrd++] = {d[-2].v, d[3].p, run, isl};
      else nlim = kDlimAll;
    } else if (op == DIREK_DELAY_WR && nlim != kDlimAll) {
      for (uint8_t k = 0; k < nrd; k++) {
        if (rds[k].obj != d[-2].v) continue;
        if (!(rds[k].isl && isl && rds[k].run == run)) {
          if (nlim < kMaxDlim) dlim_[slot][nlim++] = rds[k].t;
          else nlim = kDlimAll;
        }
        break;
      }
    }
#endif
    n = (uint16_t)(h + 3 + nin);
    prev = h;
  }
  if (skip) skip[-2].v = w + n;                          // springt naar het einde van het programma
  ndlim_[slot] = nlim;
  if (prev >= 0) w[prev].u |= (uintptr_t)(n - prev) << 22;
  if (clen_[slot] >= plen_[slot]) { dctl_[slot] = n; nctl_[slot] = ni; }
  dlen_[slot] = n;
  ninstr_[slot] = ni;
  profDirty_ = true;                                     // de instructies van het venster horen niet meer bij de nummers
}

}  // namespace direk
