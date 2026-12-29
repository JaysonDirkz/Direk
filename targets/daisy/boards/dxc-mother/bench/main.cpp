// Benchmark: per-sample-uitvoering (de echte Engine) tegenover een prototype van blokuitvoering.
// Meet met de cyclusteller (DWT), interrupts uit tijdens elke meting; print de resultaten elke 3 s over USB (seriele poort).
//   Engine:   graph.process(in, out, 48) met patches uit patches.h (gecompileerd door de echte compiler)
//   proto blok:  een mini-VM: switch per instructie, daarbinnen een lus over 48 samples
//   proto sample: dezelfde mini-VM, maar 48 keer met 1 sample (zoals nu: per sample alle instructies)
#include "daisy_seed.h"
#include "daisysp.h"
#include "Engine.h"
#include "patches.h"
#include <stdio.h>

// make C_DEFS=-DDIREK_PAD=n: n bytes opvulling in .text voor alle functies (die in .text.* staan), om te meten hoeveel de plek
// van de code in het geheugen uitmaakt
#ifdef DIREK_PAD
#define DIREK_STR2(x) #x
#define DIREK_STR(x) DIREK_STR2(x)
asm(".section .text\n.global ng_pad\nng_pad: .space " DIREK_STR(DIREK_PAD) "\n");
extern "C" char ng_pad[];                            // gebruikt in main(), anders gooit de linker (--gc-sections) hem weg
#endif

using namespace daisy;
using namespace daisysp;

static DaisySeed hw;
static direk::Engine graph;
static bool Discard(const uint8_t*, size_t, void*) { return true; }

// zoals BootCheck in ../main.cpp: 0x00 "DXC-BOOTLOADER" 0x00 (bootloader.py, make flash) -> naar de bootloader
static char cmd[16];
static int cmdLen = -1;
static void UsbRx(uint8_t* buf, uint32_t* len) {
  for (uint32_t i = 0; i < *len; i++) {
    uint8_t b = buf[i];
    if (b == 0) {
      if (cmdLen == 14 && !memcmp(cmd, "DXC-BOOTLOADER", 14))
        System::ResetToBootloader(System::BootloaderMode::DAISY_INFINITE_TIMEOUT);
      cmdLen = 0;
    } else if (cmdLen >= 0 && cmdLen < (int)sizeof cmd) {
      cmd[cmdLen++] = (char)b;
    } else {
      cmdLen = -1;
    }
  }
}

static constexpr int BS = 48, NCH = 10, RUNS = 200;
static float inBuf[NCH][BS], outBuf[NCH][BS];
static const float* inP[NCH];
static float* outP[NCH];

static inline uint32_t Cyc() { return DWT->CYCCNT; }

struct Meas { uint32_t min, avg; };

template <typename F>
static Meas Measure(F f) {
  uint32_t mn = 0xFFFFFFFFu; uint64_t sum = 0;
  for (int r = 0; r < RUNS + 10; r++) {
    __disable_irq();
    uint32_t t0 = Cyc();
    f();
    uint32_t t = Cyc() - t0;
    __enable_irq();
    if (r < 10) continue;                       // opwarmen (caches)
    if (t < mn) mn = t;
    sum += t;
  }
  return {mn, (uint32_t)(sum / RUNS)};
}

// ---- prototype: mini-VM ----------------------------------------------------------------------------------------------
enum : uint8_t { B_ADDK, B_PHASOR, B_LADDER, B_SLIDE, B_RAMP };
struct BIns { uint8_t op; float* d; const float* a; float k; float st[2]; LadderFilter* lad; float cache[5]; };

static constexpr int NMAX = 100;
static float bufs[NMAX + 1][BS];
static BIns prog[NMAX];
static LadderFilter ladders[24];
static constexpr float kInvSr = 1.0f / 48000.0f;

// off/cnt: een stuk van het blok (cnt = 48: blok; cnt = 1: per sample)
static void __attribute__((noinline)) RunVM(BIns* p, int n, int off, int cnt) {
  for (BIns* const e = p + n; p < e; p++) {
    const float* a = p->a + off;
    float* d = p->d + off;
    switch (p->op) {
      case B_ADDK: { const float k = p->k; for (int s = 0; s < cnt; s++) d[s] = a[s] + k; break; }
      case B_PHASOR: {
        float ph = p->st[0], c = p->st[1];
        for (int s = 0; s < cnt; s++) {
          float y = a[s] * kInvSr - c, t = ph + y;
          c = (t - ph) - y;
          if (t >= 1.0f || t < 0.0f) t -= floorf(t);
          ph = t; d[s] = t;
        }
        p->st[0] = ph; p->st[1] = c;
        break;
      }
      case B_SLIDE: {                           // zoals DIREK_SLIDE: y += (x - y) / sl, doel een keer per stuk
        const float x = p->k + a[0], sl = 48.0f;
        float y = p->st[0];
        for (int s = 0; s < cnt; s++) { if (x == y) y = x; else y += (x - y) / sl; d[s] = y; }
        p->st[0] = y;
        break;
      }
      case B_RAMP: {                            // lineair van de vorige naar de nieuwe waarde over het stuk: y += stap
        const float x = p->k + a[0];
        float y = p->st[0];
        const float stp = (x - y) * (1.0f / (float)cnt);
        for (int s = 0; s < cnt; s++) { y += stp; d[s] = y; }
        p->st[0] = x;
        break;
      }
      case B_LADDER: {
        LadderFilter& o = *p->lad;
        // zoals WLadder: setters alleen bij verandering, maar een keer per stuk in plaats van per sample
        const float in1 = 5000.0f, in2 = 0.2f;
        if (p->cache[0] != in1) { p->cache[0] = in1; o.SetFreq(in1); }
        if (p->cache[1] != in2) { p->cache[1] = in2; o.SetRes(in2); }
        for (int s = 0; s < cnt; s++) d[s] = o.Process(a[s]);
        break;
      }
    }
  }
}

static int BuildVM(uint8_t op, int n) {
  for (int i = 0; i < n; i++) {
    BIns& b = prog[i];
    b = BIns{};
    b.op = op; b.a = bufs[i]; b.d = bufs[i + 1]; b.k = 0.001f;
    b.cache[0] = b.cache[1] = -1.0f;
    if (op == B_LADDER) { ladders[i].Init(48000.0f); b.lad = &ladders[i]; }
  }
  for (int s = 0; s < BS; s++) bufs[0][s] = (op == B_PHASOR) ? 440.0f : 0.1f * (float)(s % 7);
  return n;
}

// ---- resultaten ----------------------------------------------------------------------------------------------------
struct Row { const char* name; uint32_t ninstr; Meas m; };
static Row rows[160];
static char names[160][40];
static float probe[160];
static int nrows = 0;

static void Add(const char* name, uint32_t ninstr, Meas m) { rows[nrows++] = {name, ninstr, m}; }

int main() {
#ifdef DIREK_PAD
  __asm__ volatile("" ::"r"(ng_pad));
#endif
  hw.Init(true);                                     // 480 MHz, zoals de gewone firmware
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  DWT->LAR = 0xC5ACCE55;
  DWT->CYCCNT = 0;
  DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
  for (int c = 0; c < NCH; c++) {
    for (int s = 0; s < BS; s++) inBuf[c][s] = 0.1f * (float)(s % 7);
    inP[c] = inBuf[c]; outP[c] = outBuf[c];
  }

  Add("leeg (process zonder programma)", 0, Measure([] { graph.process(inP, outP, BS); }));
  Add("leeg bs1 (48 x process van 1)", 0, Measure([] { for (int o = 0; o < BS; o++) graph.process(inP, outP, 1); }));
  Add("leeg once (1 x process van 1)", 0, Measure([] { graph.process(inP, outP, 1); }));
  // de echte Engine met elke patch
  for (const BenchPatch& bp : kPatches) {
    graph.init(48000.0f);
    graph.setWriter(Discard);
    graph.feed(bp.data, bp.len);
    for (int i = 0; i < 4; i++) graph.poll(System::GetNow());
    // --krate: knobs elk blok op een nieuwe waarde (een nagebootste c-rate-lfo); once: een process() van 1 sample per blok
    // (wat een c-rate-box per blok kost)
    static const BenchPatch* cp; cp = &bp;
    if (bp.nknob || bp.once || bp.pulse) {
      snprintf(names[nrows], sizeof names[0], "%s", bp.name);
      Add(names[nrows], bp.ninstr, Measure([] {
        static float kv = 0.0f;
        const float prev = kv;
        kv += 0.001f; if (kv > 1.0f) kv -= 1.0f;
        // pairs (ramp): knobs om en om nieuwe waarde en die van het vorige blok
        // pulse (--seq): de knob is een metro, de eerste helft van elke periode (in blokken) 1
        static uint32_t blk = 0;
        const float gate = cp->pulse && (blk++ % cp->pulse) < cp->pulse / 2u ? 1.0f : 0.0f;
        for (int k = 0; k < cp->nknob; k++)
          graph.setCell(cp->knobs[k], cp->pulse ? gate : (cp->pairs && (k & 1)) ? prev : kv);
        graph.process(inP, outP, cp->once ? 1 : BS);
      }));
      if (bp.probe >= 0) probe[nrows - 1] = graph.cell(bp.probe);
      continue;
    }
    // blokgrootte 48, 4 en 1: zelfde 48 samples, in stukken van bs per process()-aanroep
    for (int bs : kSizes) {
      static int cur; cur = bs;
      snprintf(names[nrows], sizeof names[0], "%s bs%d", bp.name, bs);
      Add(names[nrows], bp.ninstr, Measure([] { for (int o = 0; o < BS; o += cur) graph.process(inP, outP, cur); }));
    }
  }
  // prototype: blok tegenover per sample, met dezelfde VM
  struct { const char* blk; const char* smp; uint8_t op; int n; } vm[] = {
    {"proto add100 blok", "proto add100 sample", B_ADDK, 100},
    {"proto phasor100 blok", "proto phasor100 sample", B_PHASOR, 100},
    {"proto ladder24 blok", "proto ladder24 sample", B_LADDER, 24},
    {"proto slide100 blok", "proto slide100 sample", B_SLIDE, 100},
    {"proto ramp100 blok", "proto ramp100 sample", B_RAMP, 100},
  };
  for (auto& v : vm) {
    static int n; n = BuildVM(v.op, v.n);
    Add(v.blk, n, Measure([] { RunVM(prog, n, 0, BS); }));
    Add(v.smp, n, Measure([] { for (int s = 0; s < BS; s++) RunVM(prog, n, s, 1); }));
  }

  hw.StartLog(false);
  System::Delay(500);
  hw.usb_handle.SetReceiveCallback(UsbRx, UsbHandle::FS_INTERNAL);
  for (;;) {
    System::Delay(3000);
    hw.PrintLine("BENCH begin (cycli per blok van %d samples, 480 MHz; budget %d)", BS, 480000000 / 48000 * BS);
    for (int i = 0; i < nrows; i++) {
      const Row& r = rows[i];
      uint32_t per = r.ninstr ? (uint32_t)((uint64_t)r.m.min * 100 / ((uint64_t)r.ninstr * BS)) : 0;
      hw.PrintLine("BENCH %s | instr %lu | min %lu | gem %lu | per instr-sample x100 %lu | cpu%% x10 %lu | probe x1000 %ld", r.name,
                   (unsigned long)r.ninstr, (unsigned long)r.m.min, (unsigned long)r.m.avg, (unsigned long)per,
                   (unsigned long)((uint64_t)r.m.min * 1000 / (480000000 / 48000 * BS)), (long)(probe[i] * 1000.0f));
      System::Delay(10);                             // anders raakt de USB-log regels kwijt
    }
    hw.PrintLine("BENCH einde");
  }
}
