// Wat elke Direk-firmware op een Daisy (STM32H7) hetzelfde doet; alleen een header. Zie boards/seed/main.cpp en boards/dxc-mother/main.cpp.
//   DaisyFlash           de QSPI-flash voor direk::FlashStore en direk::Updater
//   daisyUsbCommands     naar de bootloader of herstarten, op verzoek van `make flash`
//   DaisyProfiler        'cpu per box' in de editor
//   daisyIrqPriorities   USB boven de audio
//   daisySampleRate      een samplerate in Hz zoals libDaisy hem noemt
#pragma once
#include <string.h>

#include "daisy_seed.h"
#include "Host.h"
#include "DaisyQspiPause.h"

namespace direk {

// Draait de app uit het SRAM (BOOT_SRAM), dan legt wissen of schrijven niets stil: audio en MIDI lopen door.
struct DaisyFlash : Flash {
  explicit constexpr DaisyFlash(daisy::QSPIHandle& q) : qspi(q) {}
  bool read(uint32_t off, uint8_t* dst, uint32_t n) override {
    uint8_t* p = (uint8_t*)qspi.GetData(off);
    dsy_dma_invalidate_cache_for_buffer(p, n);    // na schrijven staat er misschien nog oud in de cache
    memcpy(dst, p, n);
    return true;
  }
  bool erase(uint32_t off) override { DaisyQspiPause p; return qspi.EraseSector(off) == daisy::QSPIHandle::Result::OK; }
  bool write(uint32_t off, const uint8_t* src, uint32_t n) override {
    DaisyQspiPause p;
    return qspi.Write(off, n, const_cast<uint8_t*>(src)) == daisy::QSPIHandle::Result::OK;
  }
  daisy::QSPIHandle& qspi;
};

// Eigen USB-commando's (los van Direk): 0x00 "DXC-..." 0x00 is geen geldig COBS-frame (de 'D' belooft 67 bytes zonder nul),
// dus de editor stuurt het nooit; de graph krijgt de bytes ook en weigert het frame.
//   "DXC-BOOTLOADER"  (bootloader.py, `make flash`): naar de bootloader, zonder tijdslimiet tot er geflasht is
//   "DXC-RESET"       (boottest.py): herstarten, net als de RESET-knop
// Roep dit aan in de USB-interrupt en niet in de hoofdlus: een patch die de cpu opeet legt de hoofdlus stil, maar die interrupt gaat boven de
// audio (daisyIrqPriorities), dus `make flash` werkt dan nog steeds.
inline void daisyUsbCommands(const uint8_t* buf, uint32_t n) {
  static char cmd[16];
  static int len = -1;                           // tekens sinds de laatste 0x00; -1 = geen kandidaat (te lang)
  for (uint32_t i = 0; i < n; i++) {
    const uint8_t b = buf[i];
    if (b == 0) {
      if (len == 14 && !memcmp(cmd, "DXC-BOOTLOADER", 14))
        daisy::System::ResetToBootloader(daisy::System::BootloaderMode::DAISY_INFINITE_TIMEOUT);
      if (len == 9 && !memcmp(cmd, "DXC-RESET", 9)) NVIC_SystemReset();
      len = 0;
    } else if (len >= 0 && len < (int)sizeof cmd) {
      cmd[len++] = (char)b;
    } else {
      len = -1;
    }
  }
}

// TIM5 neemt ~20000 keer per seconde een steekproef van de instructie die nu draait; 19997 Hz is geen veelvoud van de
// bloksnelheid (1 kHz). TIM5 (prioriteit 0) gaat boven de audio-DMA (1) en loopt alleen zolang de editor hem aanzet.
class DaisyProfiler {
 public:
  void begin(Engine& graph) {
    using daisy::TimerHandle;
    self() = this;
    TimerHandle::Config tc;
    tc.periph     = TimerHandle::Config::Peripheral::TIM_5;
    tc.dir        = TimerHandle::Config::CounterDir::UP;
    tc.enable_irq = true;
    // de periode meteen bij Init: met auto-reload-preload gaat een latere SetPeriod pas in na de eerste overloop (~18 s)
    tc.period     = daisy::System::GetPClk1Freq() * 2 / 19997 - 1;   // TIM5 tikt op 2x PCLK1
    tim_.Init(tc);
    HAL_NVIC_SetPriority(TIM5_IRQn, 0, 0);
    tim_.SetCallback([](void* g) { static_cast<Engine*>(g)->profileSample(); }, &graph);
    graph.setProfiler([](bool on) { if (on) self()->tim_.Start(); else self()->tim_.Stop(); });
  }

 private:
  static DaisyProfiler*& self() { static DaisyProfiler* p = nullptr; return p; }
  daisy::TimerHandle tim_;
};

// Interruptprioriteiten (0 = hoogst). libDaisy zet de audio-DMA en USB allebei op 0; bij gelijke prioriteit wint de audio-DMA
// (lager nummer). Bij overbelasting kwam USB dan nooit meer aan de beurt, en bij het opstarten stoorde de audio het aanmelden
// bij de PC (~1 op 3 keer foutcode 10 in Windows). Nu USB 0, de audio-DMA 1: de USB-interrupt kopieert maar een paar bytes.
// Voor elke StartAudio() (het omzetten van de audio zet ze terug) en na DaisyUsb::begin() (dat zet OTG_FS zelf).
inline void daisyIrqPriorities() {
  const IRQn_Type audioDma[] = {DMA1_Stream0_IRQn, DMA1_Stream1_IRQn, DMA1_Stream3_IRQn, DMA1_Stream4_IRQn};  // SAI1/SAI2 A/B
  for (IRQn_Type irq : audioDma) HAL_NVIC_SetPriority(irq, 1, 0);
  HAL_NVIC_SetPriority(OTG_FS_IRQn, 0, 0);
}

inline daisy::SaiHandle::Config::SampleRate daisySampleRate(uint32_t rate) {
  using SR = daisy::SaiHandle::Config::SampleRate;
  return rate == 16000 ? SR::SAI_16KHZ : rate == 32000 ? SR::SAI_32KHZ : rate == 96000 ? SR::SAI_96KHZ : SR::SAI_48KHZ;
}

}  // namespace direk
