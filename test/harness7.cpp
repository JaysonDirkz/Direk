// PC-testharnas rond de Daisy-bibliotheek (Engine). Leest regels van stdin:
//   F <hex>          voer bytes in (seriele ontvangst)
//   ADC <ch> <v..>   zet het ingangssignaal van kanaal ch (patroon van hooguit 480 samples, herhaalt zich over het blok)
//   UIN <ch> <v..>   idem voor kanaal ch van USB-audio;  USBDECL 1/0   USB-audio kan (host.setUsbAudio) of niet: dan ook OUT 10..17, voor
//                    de kanalen van de gekozen indeling (host.loop print "USB <in> <uit>" bij een andere)
//   RUN <n>          draai n samples (alle 10 ingangen/uitgangen); print OUT <ch> <v..> voor elk kanaal
//   MIDI <s> <d1> <d2>   midiIn;  MIDIRAW <hex>   ruwe stroom;  MOUT   haal alle uitgaande MIDI op ("MO s d1 d2")
//   POLL <ms>        poll(ms);  SER <0|1>  verzendbuffer vol (0) of vrij (1)
//   GPIODECL <digitaal> <analoog in> <analoog uit>   pinnen beschikbaar (bitmaskers); print bij elke setup "GPIO <31 cijfers> <in> <uit>"
//   PIN <n> <0|1>    stand van digitale ingang n;  AIN <n> <v>   analoge ingang;  PINS   print wat er naar de uitgangen ging: "PO <pin> <0|1>", "AO <n> <v>"
//   SAVE             bewaar het laatste SAVE-beeld in het "flash"-geheugen is automatisch (saver)
//   PROFILER 1/0     profiler beschikbaar (setProfiler) of niet; de kern meldt het aan/uitzetten van de timer als "TIMER 1/0"
//   PTICK <n>        n steekproeven buiten process() (de timer-interrupt). Gebouwd met DIREK_PROFILE_EACH_INSTR: elke uitgevoerde
//                    instructie geeft ook een steekproef, zodat de tellingen vastliggen
//   OVLDECL 1/0      overbelastingsmodi bekend (setOverloadModes) of niet;  OVLMODE   print "OVLMODE <n>" (overloadMode())
//   REBOOT           nieuwe Engine, deserialize uit het opgeslagen beeld ("BOOT 1/0")
//   V                print "VAL <cellen>" en "PLEN <n>" (afsluiter)
// direk::Host en direk::FlashStore (Host.h):
//   SPAN <n>         RUN rekent voortaan voor de tijd van n samples (process() met span; 0 = gewoon)
//   HRUN <n> <us>    host.audio over n samples, het blok "kost" us microseconden (nepklok); uitgangen beginnen op 777 (= niet
//                    aangeraakt); print OUT-regels en "HP <hex>" (wat er naar de MIDI-poort ging, ook leeg)
//   AUDDECL 1/0      samplerates 16/32/48/96 kHz en blokken 8..128 instelbaar (host.setAudioModes) of niet; host.loop print dan
//                    "AUDIO <rate> <blok>" als er iets anders gekozen is, en zet het om (host.setAudio)
//   HCLOCK 0/1       klok uit/aan (setClock);  HMIN <hex>  bytes in de ontvangst van de MIDI-poort;  HROOM <n>  ruimte in de zendbuffer
//   HIRQ <us>        host.audioIrq: de audio-interrupt duurde in totaal us (na HRUN)
//   HWRITER          host.setWriter (berichten verzamelen);  HHOLD 0/1   setRxHold uit/aan (print dan "HOLD 0/1")
//   HRX <hex>        host.rx (editorbytes);  HLOOP <ms>   host.loop
//   FSBEGIN <base>   FlashStore (sectoren van 256 bytes, 128 kB nepflash) aansluiten en laden: "FSB 0/1"
//   FSSTAT           "FSSTAT <wissen> <schrijven>" sinds de vorige FSSTAT;  FSPOKE <off> <v>  een byte in de nepflash zetten
//   FSSLOT           "FSSLOT <vak> <volgnummer>";  FSPEEK <off>  "FSPEEK <v>";  FSREBOOT <base>  nieuwe graph + host, FlashStore laden ("BOOT 0/1")
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <new>
#include "Engine.h"
#include "Host.h"
#include "Update.h"

static bool serOk = true;
static std::vector<uint8_t> flash;
static float sr = 48000.f;
static float adc[direk::kAllIn][480];
static int adcLen[direk::kAllIn];

struct FakeGpio : direk::GpioPort {
  unsigned d = 0, ai = 0, ao = 0;
  bool in[DIREK_NGPIO] = {};
  float ain[DIREK_NAIN] = {}, aout[DIREK_NAOUT] = {-1.f, -1.f};
  int out[DIREK_NGPIO];
  FakeGpio() { for (int& o : out) o = -1; }
  uint32_t digitalPins() override { return d; }
  uint16_t analogIns() override { return (uint16_t)ai; }
  uint8_t analogOuts() override { return (uint8_t)ao; }
  void setup(const direk::GpioUse& u) override {
    printf("GPIO ");
    for (uint8_t m : u.digital) printf("%d", m);
    printf(" %d %d\n", u.ain, u.aout);
  }
  bool digitalIn(uint8_t p) override { return in[p]; }
  void digitalOut(uint8_t p, bool h) override { out[p] = h; }
  float analogIn(uint8_t c) override { return ain[c]; }
  void analogOut(uint8_t c, float v) override { aout[c] = v; }
};
static FakeGpio gpio;
static bool wr(const uint8_t* d, size_t n, void*) {
  if (!serOk) return false;
  printf("TX ");
  for (size_t i = 0; i < n; i++) printf("%02x", d[i]);
  printf("\n");
  return true;
}
static void fakeTimer(bool on) { printf("TIMER %d\n", on ? 1 : 0); }
static bool sv(const uint8_t* d, size_t n, void*) { flash.assign(d, d + n); printf("FLASH %zu\n", n); return true; }

// ---- Host/FlashStore ----
static constexpr int IN = direk::kAllIn, OUT = direk::kAllOut;
static bool usb = false;
static int span = 0;
static uint32_t hcost = 0, hclock = 0;
static uint32_t fakeTicks() { hclock += hcost; return hclock; }     // t0 en t1: het verschil is hcost
struct FakePort : direk::MidiPort {
  std::vector<uint8_t> in, sent;
  size_t roomLeft = 1 << 20;
  size_t read(uint8_t* b, size_t cap) override {
    size_t n = in.size() < cap ? in.size() : cap;
    memcpy(b, in.data(), n); in.erase(in.begin(), in.begin() + n); return n;
  }
  size_t room() override { return roomLeft; }
  void write(const uint8_t* b, size_t n) override { sent.insert(sent.end(), b, b + n); roomLeft -= n; }
};
static FakePort port;
static void fakeHold(bool on) { printf("HOLD %d\n", on ? 1 : 0); }
struct FakeFlash : direk::Flash {
  uint8_t m[131072];
  int erases = 0, writes = 0, good = 1 << 30;                        // good: zoveel keer schrijven lukt nog, daarna blijft er rommel staan
  FakeFlash() { memset(m, 0xFF, sizeof m); }
  bool read(uint32_t off, uint8_t* d, uint32_t n) override { if (off + n > sizeof m) return false; memcpy(d, m + off, n); return true; }
  bool erase(uint32_t off) override { if (off % 256 || off >= sizeof m) return false; memset(m + off, 0xFF, 256); erases++; return true; }
  bool write(uint32_t off, const uint8_t* s, uint32_t n) override {
    if (off + n > sizeof m) return false;
    for (uint32_t i = 0; i < n; i++) m[off + i] &= good > 0 ? s[i] : s[i] & 0x55;             // flash: schrijven kan alleen bits wissen
    writes++; good--; return true;
  }
};
static direk::HostBuffers hostbufs;
static direk::Host* hostp = nullptr;
static const uint32_t kRates[] = {16000, 32000, 48000, 96000};
static direk::Engine* gp = nullptr;
static void setAudio(uint32_t r, uint16_t b) {
  if (gp->usbAudio()) printf("USB %d %d\n", gp->usbIn(), gp->usbOut());
  printf("AUDIO %u %u\n", (unsigned)r, (unsigned)b); hostp->setAudio(r, b); }
static FakeFlash fflash;
static direk::FlashStore<256>* store = nullptr;
// Firmware-update: het programma vanaf 0x8000 in de nepflash, hooguit 8 kB; lezen mag overal (dan kan de test nakijken wat er staat)
static const direk::FirmwareId fwid = {DIREK_FIRMWARE_MAGIC, 7, "proefbord"};
static uint8_t fwram[8192], fssector[256], fwsector[256];
static direk::Updater<256>* updater = nullptr;
static std::vector<uint8_t> unhex(const char* rest) {
  static char hex[8000]; std::vector<uint8_t> b;
  if (sscanf(rest, "%7999s", hex) == 1)
    for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) { unsigned v; sscanf(hex + i, "%2x", &v); b.push_back((uint8_t)v); }
  return b;
}

int main() {
  direk::Engine* g = new direk::Engine();
  g->init(sr); g->setWriter(wr); g->setSaver(sv); g->setProfiler(fakeTimer); g->setOverloadModes(true);
  g->cellsDivMs = 0xFFFF;
  direk::Host* host = new direk::Host(*g, hostbufs);
  host->setClock(fakeTicks, 1); host->setMidi(&port);
  char line[8192];
  while (fgets(line, sizeof line, stdin)) {
    char cmd[16] = {0};
    int off = 0;
    if (sscanf(line, "%15s%n", cmd, &off) < 1) continue;
    const char* rest = line + off;
    if (!strcmp(cmd, "F")) {
      static char hex[8000];
      if (sscanf(rest, "%7999s", hex) == 1) {
        std::vector<uint8_t> b;
        for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) { unsigned v; sscanf(hex + i, "%2x", &v); b.push_back((uint8_t)v); }
        g->feed(b.data(), b.size());
      }
    } else if (!strcmp(cmd, "ADC") || !strcmp(cmd, "UIN")) {
      int ch, n = 0, k;
      if (sscanf(rest, "%d%n", &ch, &k) == 1) {
        if (cmd[0] == 'U') ch += direk::kAudioIn;
        rest += k;
        float v;
        while (n < 480 && sscanf(rest, "%f%n", &v, &k) == 1) { adc[ch][n++] = v; rest += k; }
        adcLen[ch] = n;
      }
    } else if (!strcmp(cmd, "RUN")) {
      int n = 1; sscanf(rest, "%d", &n);
      std::vector<std::vector<float>> in(IN, std::vector<float>(n, 0.f)), out(OUT, std::vector<float>(n, 0.f));
      const float* ip[IN]; float* op[OUT];
      for (int c = 0; c < IN; c++) {
        for (int i = 0; i < n; i++) in[c][i] = adcLen[c] ? adc[c][i % adcLen[c]] : 0.f;
        ip[c] = in[c].data();
        if (c >= direk::kAudioIn + g->usbIn()) ip[c] = nullptr;
      }
      for (int c = 0; c < OUT; c++) op[c] = c < direk::kAudioOut + g->usbOut() ? out[c].data() : nullptr;
      g->process(ip, op, n, span);
      for (int c = 0; c < (g->usbAudio() ? OUT : direk::kAudioOut); c++) {
        if (!op[c]) { printf("OUT %d\n", c); continue; }
        printf("OUT %d", c);
        for (int i = 0; i < n; i++) printf(" %.9g", out[c][i]);
        printf("\n");
      }
    } else if (!strcmp(cmd, "MIDI")) { int s, a, b; if (sscanf(rest, "%d %d %d", &s, &a, &b) == 3) g->midiIn((uint8_t)s, (uint8_t)a, (uint8_t)b); }
    else if (!strcmp(cmd, "SPAN")) sscanf(rest, "%d", &span);
    else if (!strcmp(cmd, "AUDDECL")) {
      int v; if (sscanf(rest, "%d", &v) == 1) { hostp = host; gp = g; host->setAudioModes(setAudio, kRates, v ? 4 : 0, 8, 128, 48000, 48); }
    }
    else if (!strcmp(cmd, "USBDECL")) { int v; if (sscanf(rest, "%d", &v) == 1) { usb = v != 0; host->setUsbAudio(usb); } }
    else if (!strcmp(cmd, "GPIODECL")) { if (sscanf(rest, "%u %u %u", &gpio.d, &gpio.ai, &gpio.ao) == 3) g->setGpio(&gpio); }
    else if (!strcmp(cmd, "BOARD")) { static std::string text; text.assign(rest + 1, strcspn(rest + 1, "\r\n")); g->setBoard(text.data(), text.size()); }
    else if (!strcmp(cmd, "PIN")) { int p, v; if (sscanf(rest, "%d %d", &p, &v) == 2) gpio.in[p] = v != 0; }
    else if (!strcmp(cmd, "AIN")) { int c; float v; if (sscanf(rest, "%d %f", &c, &v) == 2) gpio.ain[c] = v; }
    else if (!strcmp(cmd, "PINS")) {
      for (int p = 0; p < DIREK_NGPIO; p++) if (gpio.out[p] >= 0) printf("PO %d %d\n", p, gpio.out[p]);
      for (int c = 0; c < DIREK_NAOUT; c++) if (gpio.aout[c] >= 0) printf("AO %d %.9g\n", c, gpio.aout[c]);
    }
    else if (!strcmp(cmd, "MIDIRAW")) {
      static char hex[8000]; std::vector<uint8_t> b;
      if (sscanf(rest, "%7999s", hex) == 1) {
        for (size_t i = 0; hex[i] && hex[i + 1]; i += 2) { unsigned v; sscanf(hex + i, "%2x", &v); b.push_back((uint8_t)v); }
        g->midiIn(b.data(), b.size());
      }
    } else if (!strcmp(cmd, "MOUT")) { uint8_t m[3]; while (g->midiOut(m)) printf("MO %d %d %d\n", m[0], m[1], m[2]); }
    else if (!strcmp(cmd, "SXOUT")) {                      // sysex-uitgang: een regel per bericht, bytes in hex
      uint8_t m[direk::Engine::kSysexMax]; size_t n;
      while ((n = g->sysexOut(m, sizeof m)) > 0) { printf("SX "); for (size_t k = 0; k < n; k++) printf("%02x", m[k]); printf("\n"); }
    }
    else if (!strcmp(cmd, "POLL")) { unsigned ms; if (sscanf(rest, "%u", &ms) == 1) g->poll(ms); }
    else if (!strcmp(cmd, "SER")) { int v; if (sscanf(rest, "%d", &v) == 1) serOk = v != 0; }
    else if (!strcmp(cmd, "DIV")) { int v; if (sscanf(rest, "%d", &v) == 1) g->cellsDivMs = (uint16_t)v; }
    else if (!strcmp(cmd, "PROFILER")) { int v; if (sscanf(rest, "%d", &v) == 1) g->setProfiler(v ? fakeTimer : nullptr); }
    else if (!strcmp(cmd, "OVLDECL")) { int v; if (sscanf(rest, "%d", &v) == 1) g->setOverloadModes(v != 0); }
    else if (!strcmp(cmd, "OVLMODE")) { printf("OVLMODE %d\n", g->overloadMode()); }
    else if (!strcmp(cmd, "PTICK")) { int v; if (sscanf(rest, "%d", &v) == 1) while (v-- > 0) g->profileSample(); }
    else if (!strcmp(cmd, "LEARNING")) { printf("LEARNING %d\n", g->learning() ? 1 : 0); }
    else if (!strcmp(cmd, "REBOOT")) {
      delete host; delete g; g = new direk::Engine();
      g->init(sr); g->setWriter(wr); g->setSaver(sv); g->setProfiler(fakeTimer); g->setOverloadModes(true); g->cellsDivMs = 0xFFFF;
      host = new direk::Host(*g, hostbufs); host->setClock(fakeTicks, 1); host->setMidi(&port);
      hostp = host; gp = g; host->setAudioModes(setAudio, kRates, 4, 8, 128, 48000, 48); host->setUsbAudio(usb);
      printf("BOOT %d\n", (!flash.empty() && g->deserialize(flash.data(), flash.size())) ? 1 : 0);
    } else if (!strcmp(cmd, "HRUN")) {
      int n = 1; unsigned us = 0; sscanf(rest, "%d %u", &n, &us);
      hcost = us;
      std::vector<std::vector<float>> in(IN, std::vector<float>(n, 0.f)), out(OUT, std::vector<float>(n, 777.f));
      const float* ip[IN]; float* op[OUT];
      for (int c = 0; c < IN; c++) {
        for (int i = 0; i < n; i++) in[c][i] = adcLen[c] ? adc[c][i % adcLen[c]] : 0.f;
        ip[c] = in[c].data();
        if (c >= direk::kAudioIn + g->usbIn()) ip[c] = nullptr;
      }
      for (int c = 0; c < OUT; c++) op[c] = c < direk::kAudioOut + g->usbOut() ? out[c].data() : nullptr;
      port.sent.clear();
      host->audio(ip, op, n);
      for (int c = 0; c < (g->usbAudio() ? OUT : direk::kAudioOut); c++) {
        if (!op[c]) { printf("OUT %d\n", c); continue; }
        printf("OUT %d", c);
        for (int i = 0; i < n; i++) printf(" %.9g", out[c][i]);
        printf("\n");
      }
      printf("HP "); for (uint8_t b : port.sent) printf("%02x", b); printf("\n");
    } else if (!strcmp(cmd, "HCLOCK")) { int v; if (sscanf(rest, "%d", &v) == 1) host->setClock(v ? fakeTicks : nullptr, 1); }
    else if (!strcmp(cmd, "HMIN")) { auto b = unhex(rest); port.in.insert(port.in.end(), b.begin(), b.end()); }
    else if (!strcmp(cmd, "HIRQ")) { unsigned v; if (sscanf(rest, "%u", &v) == 1) host->audioIrq(v); }
    else if (!strcmp(cmd, "HWRITER")) host->setWriter(wr);
    else if (!strcmp(cmd, "HHOLD")) { int v; if (sscanf(rest, "%d", &v) == 1) host->setRxHold(v ? fakeHold : nullptr); }
    else if (!strcmp(cmd, "HROOM")) { unsigned v; if (sscanf(rest, "%u", &v) == 1) port.roomLeft = v; }
    else if (!strcmp(cmd, "HRX")) { auto b = unhex(rest); host->rx(b.data(), b.size()); }
    else if (!strcmp(cmd, "HLOOP")) { unsigned ms; if (sscanf(rest, "%u", &ms) == 1) host->loop(ms); }
    else if (!strcmp(cmd, "FSBEGIN") || !strcmp(cmd, "FSREBOOT")) {
      unsigned base = 0; sscanf(rest, "%u", &base);
      const bool reboot = !strcmp(cmd, "FSREBOOT");
      if (reboot) {
        delete host; delete g; g = new direk::Engine();
        g->init(sr); g->setWriter(wr); g->setProfiler(fakeTimer); g->cellsDivMs = 0xFFFF;
        host = new direk::Host(*g, hostbufs); host->setClock(fakeTicks, 1); host->setMidi(&port);
      }
      delete store; store = new direk::FlashStore<256>(fflash, base, fssector);
      printf(reboot ? "BOOT %d\n" : "FSB %d\n", store->begin(*g) ? 1 : 0);
    } else if (!strcmp(cmd, "FSSTAT")) { printf("FSSTAT %d %d\n", fflash.erases, fflash.writes); fflash.erases = fflash.writes = 0; }
    else if (!strcmp(cmd, "UPBEGIN")) {
      delete updater; updater = new direk::Updater<256>(fflash, fwid, fwram, sizeof fwram, fwsector, 0x8000, sizeof fflash.m, [] { printf("RESTART\n"); });
      updater->begin(*g);
    } else if (!strcmp(cmd, "UPLOOP")) { unsigned ms, n = 1; if (sscanf(rest, "%u %u", &ms, &n) >= 1) while (n--) updater->loop(ms); }
    else if (!strcmp(cmd, "FSGOOD")) sscanf(rest, "%d", &fflash.good);
    else if (!strcmp(cmd, "FSPOKE")) { unsigned o, v; if (sscanf(rest, "%u %u", &o, &v) == 2) fflash.m[o] = (uint8_t)v; }
    else if (!strcmp(cmd, "FSSLOT")) { printf("FSSLOT %d %u\n", store ? store->slot() : -9, store ? (unsigned)store->seq() : 0u); }
    else if (!strcmp(cmd, "FSPEEK")) { unsigned o; if (sscanf(rest, "%u", &o) == 1) printf("FSPEEK %d\n", fflash.m[o]); }
    else if (!strcmp(cmd, "CORRUPT")) { if (!flash.empty()) flash[flash.size() / 2] ^= 0x55; }
    else if (!strcmp(cmd, "V")) {
      printf("VAL");
      for (int i = 0; i < DIREK_MAX_CELLS; i++) printf(" %.9g", g->cell(i));
      printf("\nPLEN %d\n", g->progLen());
    }
    fflush(stdout);
  }
  return 0;
}
