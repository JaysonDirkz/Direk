// Direk firmware-update: de editor stuurt nieuwe firmware over de gewone verbinding, en de MCU zet hem zelf in de flash. Zonder libDaisy of
// HAL; alleen een header. Voor een MCU die zijn programma uit het RAM draait en bij het opstarten uit de flash laadt (een Daisy met APP_TYPE
// BOOT_SRAM): dan mag het programma zijn eigen flash wissen terwijl de audio doorloopt.
//
//   static const direk::FirmwareId id = {DIREK_FIRMWARE_MAGIC, 1, "mijn-bord"};      // versie: verhogen bij elke uitgave
//   static uint8_t DSY_SDRAM_BSS ram[480 * 1024];
//   static uint8_t DSY_SDRAM_BSS sector[4096];
//   static direk::Updater<> updater(flash, id, ram, sizeof ram, sector, 0x40000, 0x40000, herstart);
//   main: updater.begin(graph);   hoofdlus: updater.loop(ms);
//
// Eerst komt het hele beeld in `ram`; pas als de lengte, de CRC32 en het bord kloppen gaat het naar de flash. Daar wordt de eerste sector als eerste
// gewist en als laatste geschreven: valt de stroom weg, dan staat er geen half programma dat toch lijkt te kunnen starten, en is
// de bootloader de weg terug.
//
// De berichten (UPDATE, eerste byte = soort) staan los van protocol_version en mogen niet veranderen: een editor moet ook
// firmware met een ander protocol kunnen bijwerken. Zie README.md, "Firmware bijwerken".
#pragma once
#include "Host.h"

namespace direk {

#define DIREK_FIRMWARE_MAGIC "DIREK-FWID1"

// Staat precies een keer in elk firmwarebeeld; tools/build_web.py leest hem daar ook uit.
struct FirmwareId {
  char magic[12];
  uint32_t version;
  char board[16];                          // met een nul erachter
};
static_assert(sizeof(FirmwareId) == 32, "de editor leest dit uit het beeld");

template <uint32_t kSector = 4096>
class Updater {
 public:
  enum Kind : uint8_t { kInfo = 0, kBegin = 1, kData = 2, kCommit = 3, kRead = 4, kProgress = 5, kDone = 6 };
  enum Status : uint8_t { kOk = 0, kTooBig = 1, kBadCrc = 2, kWrongBoard = 3, kIncomplete = 4, kFlashError = 5 };
  static constexpr uint32_t kReadMax = 128;

  // buf: kSector bytes voor deze Updater alleen; alleen de hoofdlus gebruikt ze.
  // app: waar het programma in de flash begint. patches: zoveel bytes vanaf 0 mag de editor lezen (de bewaarde patches; na een
  // nieuwe protocolversie laadt de firmware die niet meer, maar de editor haalt de patch er dan nog uit).
  Updater(Flash& f, const FirmwareId& id, uint8_t* ram, uint32_t cap, uint8_t* buf, uint32_t app, uint32_t patches, void (*restart)())
      : f_(f), id_(id), ram_(ram), cap_(cap), buf_(buf), app_(app), patches_(patches), restart_(restart) {}

  void begin(Engine& g) { g_ = &g; g.setUpdater(messageFn, this); }

  // Elke ronde van de hoofdlus: een antwoord versturen, of hooguit een sector wissen of schrijven.
  void loop(uint32_t now) {
    if (!g_) return;
    if (nout_ && g_->sendUpdate(out_, nout_)) nout_ = 0;
    if (state_ == kDoneWait) {                                         // het laatste bericht nog weg laten komen
      if (!waiting_) { waiting_ = true; t0_ = now; }
      if ((uint32_t)(now - t0_) >= 300) { state_ = kIdle; waiting_ = false; restart_(); }
      return;
    }
    if (state_ != kWriting) return;                                    // (ook doorgaan als niemand de berichten nog leest)
    const int r = step();
    if (r < 0) { state_ = kFilled; reply2(kDone, kFlashError); }        // het beeld staat nog in ram: COMMIT mag opnieuw
    else if (r > 0) { state_ = kDoneWait; reply2(kDone, kOk); }
  }
  bool writing() const { return state_ == kWriting || state_ == kDoneWait; }

 private:
  enum State : uint8_t { kIdle, kFilling, kFilled, kWriting, kDoneWait };

  static void messageFn(void* u, const uint8_t* p, size_t n) { ((Updater*)u)->message(p, n); }
  static uint32_t get(const uint8_t* p) { return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
  static void put(uint8_t* p, uint32_t v) { for (int k = 0; k < 4; k++) p[k] = (uint8_t)(v >> (8 * k)); }
  void reply2(uint8_t kind, uint8_t status) { out_[0] = kind; out_[1] = status; nout_ = 2; }

  // Een antwoord dat nog niet weg was vervalt: de editor vraagt steeds een ding tegelijk, en bij DATA en de voortgang telt alleen het laatste.
  void message(const uint8_t* p, size_t n) {
    if (!n) return;
    if (p[0] == kInfo) {
      out_[0] = kInfo;
      put(out_ + 1, id_.version); put(out_ + 5, cap_); put(out_ + 9, patches_);
      nout_ = 13;
      for (const char* s = id_.board; *s && s < id_.board + sizeof id_.board; s++) out_[nout_++] = (uint8_t)*s;
    } else if (writing()) {
      return;                                                         // bezig: hij meldt zelf hoe ver hij is
    } else if (p[0] == kBegin && n == 9) {
      size_ = get(p + 1); crc_ = get(p + 5); have_ = 0;
      const bool fits = size_ >= sizeof(FirmwareId) && size_ <= cap_;
      state_ = fits ? kFilling : kIdle;
      reply2(kBegin, fits ? kOk : kTooBig);
    } else if (p[0] == kData && n > 5) {
      const uint32_t off = get(p + 1), len = (uint32_t)n - 5;
      if (state_ == kFilling && off == have_ && len <= size_ - have_) {   // iets gemist: niet bewaren, wel zeggen waar we zijn
        memcpy(ram_ + off, p + 5, len);
        have_ += len;
        if (have_ == size_) state_ = kFilled;
      }
      out_[0] = kData; put(out_ + 1, have_); nout_ = 5;
    } else if (p[0] == kCommit) {
      uint8_t s = kOk;
      if (state_ != kFilled) s = kIncomplete;
      else if (FlashStore<kSector>::crc32(ram_, size_) != crc_) s = kBadCrc;
      else if (!ours()) s = kWrongBoard;
      if (s == kOk) { state_ = kWriting; idx_ = 0; tries_ = 0; phase_ = kEraseFirst; }
      reply2(kCommit, s);
    } else if (p[0] == kRead && n == 6) {
      const uint32_t off = get(p + 1), len = p[5];
      out_[0] = kRead; put(out_ + 1, off); nout_ = 5;
      if (len <= kReadMax && off <= patches_ && len <= patches_ - off && f_.read(off, out_ + 5, len)) nout_ += len;
    }
  }

  bool ours() const {                      // dezelfde kop, met hetzelfde bord
    for (uint32_t i = 0; i + sizeof(FirmwareId) <= size_; i += 4)
      if (!memcmp(ram_ + i, id_.magic, sizeof id_.magic) && !strncmp((const char*)ram_ + i + 16, id_.board, sizeof id_.board)) return true;
    return false;
  }

  enum Phase : uint8_t { kEraseFirst, kCompare, kWrite };
  // Volgorde: sector 0 wissen, dan 1, 2, ... en sector 0 als laatste. Een sector die al goed is blijft staan. Na het schrijven wordt hij nagelezen.
  int step() {
    const uint32_t total = (size_ + kSector - 1) / kSector;
    if (phase_ == kEraseFirst) {
      if (!f_.erase(app_)) return -1;
      phase_ = kCompare;
      return 0;
    }
    if (idx_ >= total) return 1;
    const uint32_t sec = idx_ + 1 < total ? idx_ + 1 : 0, at = sec * kSector, len = size_ - at < kSector ? size_ - at : kSector;
    if (phase_ == kWrite) {
      memcpy(buf_, ram_ + at, len);
      memset(buf_ + len, 0xFF, kSector - len);
      if (!f_.write(app_ + at, buf_, kSector)) return -1;
      phase_ = kCompare;
      return 0;
    }
    if (!f_.read(app_ + at, buf_, kSector)) return -1;
    if (!memcmp(buf_, ram_ + at, len)) {
      idx_++; tries_ = 0;
      out_[0] = kProgress; put(out_ + 1, idx_); put(out_ + 5, total); nout_ = 9;
      return idx_ < total ? 0 : 1;
    }
    if (++tries_ > 3) return -1;
    if ((sec || tries_ > 1) && !f_.erase(app_ + at)) return -1;         // (sector 0 is al leeg)
    phase_ = kWrite;
    return 0;
  }

  Flash& f_;
  const FirmwareId& id_;
  uint8_t* ram_;
  const uint32_t cap_;
  uint8_t* buf_;
  const uint32_t app_, patches_;
  void (*restart_)();
  Engine* g_ = nullptr;
  State state_ = kIdle;
  Phase phase_ = kEraseFirst;
  bool waiting_ = false;
  uint8_t tries_ = 0;
  uint32_t size_ = 0, crc_ = 0, have_ = 0, idx_ = 0, t0_ = 0;
  uint8_t out_[5 + kReadMax];
  size_t nout_ = 0;
};

}  // namespace direk
