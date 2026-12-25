# Voorbeeld-Makefile voor libDaisy. Zet LIBDAISY_DIR op je libDaisy-map (bijv. via een git-submodule).
TARGET = ng_basic
CPP_SOURCES = main.cpp ../../core/Engine.cpp
C_INCLUDES += -I../../core
C_INCLUDES += -I../../platform/daisy
# het grote stuk van de geheugenpool (buffers en grote DaisySP-objecten: de SDRAM op 4 MB na) staat in de SDRAM
# (libDaisy's core Makefile leest alleen C_DEFS, niet CPP_DEFS). Andere grootte: C_DEFS += -DDIREK_POOL_BIG_BYTES=... of -DDIREK_SDRAM_RESERVE=...
C_DEFS += -DDIREK_POOL_SDRAM
# het voorbereide programma en de profiler in het DTCM (scheelt SRAM); de stack staat daar ook: houd ruimte over
C_DEFS += -DDIREK_DTCM

LIBDAISY_DIR ?= ../../../../libDaisy

# DaisySP-nodes (osc, svf, adsr, drums, effecten, ...): bouw eerst DaisySP (make in DAISYSP_DIR; master, niet de tag v1.0.0).
# Zet USE_DAISYSP = 0 voor een firmware zonder DaisySP; de editor weigert die nodes dan.
USE_DAISYSP ?= 1
DAISYSP_DIR ?= ../../../../DaisySP
ifeq ($(USE_DAISYSP),1)
CPP_SOURCES += ../../core/EngineDaisySP.cpp
C_DEFS += -DDIREK_DAISYSP
C_INCLUDES += -I$(DAISYSP_DIR)/Source
LIBDIR += -L$(DAISYSP_DIR)/build
LIBS += -ldaisysp
# met DaisySP past de code niet in de interne flash (128 kB): via de Daisy-bootloader uit het SRAM draaien
# (eenmalig make program-boot, daarna make program-dfu), met .bss in het SRAM (zie het linkerscript)
APP_TYPE = BOOT_SRAM
LDSCRIPT = ../../core/STM32H750IB_sram_bss.lds
endif

SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile
