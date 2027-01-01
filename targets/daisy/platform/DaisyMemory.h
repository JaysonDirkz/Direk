// Plek voor buffers op een Daisy (STM32H7), naast DSY_SDRAM_BSS en DSY_DTCM_BSS van libDaisy; alleen een header.
//
//   static uint8_t DIREK_D2_BSS buf[4096];
//
// RAM_D2 (256 kB op de chip) gaat wel via de datacache maar is iets trager dan het SRAM, waar de code staat en dat dus krap is. Goed voor buffers van USB
// en dergelijke, niet voor wat de patch elke sample leest. Het wordt bij het opstarten NIET gewist, ook een beginwaarde komt er niet in: alleen voor bytes
// die je eerst schrijft. Niet voor DMA (daarvoor is DMA_BUFFER_MEM_SECTION, zonder cache). Vraagt STM32H750IB_sram_bss.lds uit deze map.
#pragma once
#define DIREK_D2_BSS __attribute__((section(".ram_d2_bss")))
