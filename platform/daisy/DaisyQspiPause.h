// De QSPI-flash van de Daisy (STM32H7) veilig wissen en schrijven; alleen een header. Zet dit om elke EraseSector() en Write():
//   direk::DaisyQspiPause p;
//
// Zolang dit bestaat is het geheugenvenster van de QSPI (0x90000000) dicht voor de processor. Uit voorzorg: die leest gewoon geheugen soms vast
// vooruit, ook na een sprong die hij niet neemt, en zolang de QSPI schrijft kan zo'n leesopdracht de bus laten vastlopen.
// Alleen in de hoofdlus, niet genest, en lees intussen niets uit de QSPI.
//
// Gebruik de laatste 4 kB van de QSPI niet: wie de laatste 64 bytes via het geheugenvenster leest, zet de processor vast tot een RESET
// (gemeten 2026-12-27; ST-foutenblad: "Memory-mapped read of last memory byte fails").
#pragma once
#include "daisy_seed.h"

namespace direk {

struct DaisyQspiPause {
  DaisyQspiPause() { window(false); }
  ~DaisyQspiPause() { window(true); }
  DaisyQspiPause(const DaisyQspiPause&) = delete;
  DaisyQspiPause& operator=(const DaisyQspiPause&) = delete;

 private:
  // MPU-gebied 15 (gaat voor alle andere) over 0x90000000, 256 MB: geen toegang, of uit
  static void window(bool open) {
    __DMB();
    MPU->RNR = 15;
    MPU->RASR = 0;
    if (!open) {
      MPU->RBAR = 0x90000000u;
      MPU->RASR = MPU_RASR_XN_Msk | MPU_RASR_S_Msk | (27u << MPU_RASR_SIZE_Pos) | MPU_RASR_ENABLE_Msk;
    }
    __DSB(); __ISB();
  }
};

}  // namespace direk
