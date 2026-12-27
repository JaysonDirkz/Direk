// De volledige duur van de audio-interrupt voor direk::Host op een Daisy (STM32H7, gewone libDaisy); alleen een header.
//
// libDaisy zet rond de audio-callback de samples om (int <-> float, alle kanalen). Dat kan Host zelf niet meten, maar het kost
// wel tijd: ~38 us per blok van 48 met 10 in en 10 uit. Zonder deze meting lijkt een patch die net te zwaar is nog te passen:
// Host slaat dan geen blok over en de hoofdlus (de editor) krijgt geen tijd meer.
//
// begin() zet een klokje om de DMA-interrupts van de SAI's (DMA1 stream 0, 1, 3 en 4), in de vectortabel. Dat kan alleen als
// die in het RAM staat (APP_TYPE = BOOT_SRAM). Draait de app uit flash, dan geeft begin() false en verandert er niets: Host
// meet dan alleen zijn eigen callback.
//
// Gebruik, na host.setClock() en voor StartAudio():
//   direk::DaisyAudioTime::begin(host, Ticks);     // dezelfde teller als bij setClock()
#pragma once
#include <stdint.h>

#include "daisy_seed.h"
#include "Host.h"

namespace direk {

class DaisyAudioTime {
 public:
  static bool begin(Host& host, uint32_t (*ticks)()) {
    S& s = st();
    if (s.host) return true;                                       // al aangesloten (niet twee keer omwikkelen)
    const daisy::System::MemoryRegion r = daisy::System::GetProgramMemoryRegion();
    if (!ticks || r != daisy::System::MemoryRegion::SRAM_D1) return false;
    s.host = &host; s.ticks = ticks;
    static const IRQn_Type irq[4] = {DMA1_Stream0_IRQn, DMA1_Stream1_IRQn, DMA1_Stream3_IRQn, DMA1_Stream4_IRQn};
    static const Handler timed[4] = {run<0>, run<1>, run<2>, run<3>};
    for (int k = 0; k < 4; k++) s.orig[k] = (Handler)NVIC_GetVector(irq[k]);
    for (int k = 0; k < 4; k++) NVIC_SetVector(irq[k], (uint32_t)timed[k]);
    SCB_CleanDCache();                                             // de processor leest vectoren buiten de datacache om
    __DSB();
    return true;
  }

 private:
  typedef void (*Handler)();
  struct S { Host* host; uint32_t (*ticks)(); Handler orig[4]; };
  static S& st() { static S s = {}; return s; }
  template <int K> static void run() {
    S& s = st();
    const uint32_t t0 = s.ticks();
    s.orig[K]();
    s.host->audioIrq(s.ticks() - t0);
  }
};

}  // namespace direk
