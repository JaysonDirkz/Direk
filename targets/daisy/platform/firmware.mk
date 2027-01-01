# De Makefile van elk Direk-bord op een Daisy, op wat eigen is aan het bord na. In de map van het bord (met main.cpp en board.h):
#   DIREK_DIR = pad/naar/Direk
#   include $(DIREK_DIR)/targets/daisy/platform/firmware.mk
# Daarvoor mag je zetten: LIBDAISY_DIR, DAISYSP_DIR, USE_DAISYSP, CPP_SOURCES, C_DEFS, C_INCLUDES.
#   make libs            eerst, en na het bijwerken van een van de twee: libDaisy en DaisySP
#   make                 bouwen
#   make program-boot    een keer per Daisy: de bootloader (DFU: BOOT vasthouden, RESET)
#   make flash           daarna: de app, over USB
TARGET ?= main
DIREK_DAISY = $(DIREK_DIR)/targets/daisy/platform

# standaard de vaste versies in third_party/ (submodules). DaisySP: master, niet de tag v1.0.0
LIBDAISY_DIR ?= $(DIREK_DIR)/third_party/libDaisy
DAISYSP_DIR ?= $(DIREK_DIR)/third_party/DaisySP

CPP_SOURCES += main.cpp $(DIREK_DIR)/core/Engine.cpp
C_INCLUDES += -I. -I$(DIREK_DIR)/core -I$(DIREK_DAISY)
# kanalen en pinnen van het bord: board.h (tools/gen_board.py maakt hem uit board.json)
C_DEFS += -DDIREK_BOARD
# het grote stuk van de geheugenpool (buffers en grote DaisySP-objecten: de SDRAM op 4 MB na) staat in de SDRAM
# (libDaisy's core Makefile leest alleen C_DEFS, niet CPP_DEFS). Andere grootte: C_DEFS += -DDIREK_POOL_BIG_BYTES=... of -DDIREK_SDRAM_RESERVE=...
C_DEFS += -DDIREK_POOL_SDRAM
# het voorbereide programma in het DTCM (anders past het SRAM niet); de stack staat daar ook: houd ruimte over
C_DEFS += -DDIREK_DTCM

# USB-audio: DaisyUsb.h bouwt voort op de seriele poort van libDaisy (die map staat niet in libDaisy's eigen lijst), en UsbInterfaces.c laat er genoeg
# interfaces voor toe
C_INCLUDES += -I$(LIBDAISY_DIR)/Middlewares/Patched/ST/STM32_USB_Device_Library/Class/CDC/Inc
C_DEFS += -DDIREK_USB_INTERFACES
C_SOURCES += $(DIREK_DAISY)/UsbInterfaces.c

# DaisySP-nodes (osc, svf, adsr, drums, effecten, ...). USE_DAISYSP = 0: zonder; de editor weigert die nodes dan.
USE_DAISYSP ?= 1
ifeq ($(USE_DAISYSP),1)
CPP_SOURCES += $(DIREK_DIR)/core/EngineDaisySP.cpp
C_DEFS += -DDIREK_DAISYSP
endif

# De app draait via de Daisy-bootloader uit het SRAM: hij past niet in de interne flash (128 kB), en kan zo zichzelf bijwerken (core/Update.h).
# Linkerscript: libDaisy's STM32H750IB_sram.lds, maar met .bss in het SRAM in plaats van het DTCM.
APP_TYPE = BOOT_SRAM
LDSCRIPT = $(DIREK_DAISY)/STM32H750IB_sram_bss.lds
# De bootloader wacht 2 s op DFU: dan kun je altijd met RESET binnenkomen, ook als de app vastloopt. Sneller opstarten kan met
# `make program-boot BOOT_BIN=$(LIBDAISY_DIR)/core/dsy_bootloader_v6_4-intdfu-10ms.bin`, maar dan is `make flash` de enige weg naar binnen.
BOOT_BIN = $(LIBDAISY_DIR)/core/dsy_bootloader_v6_4-intdfu-2000ms.bin

SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile
include $(DIREK_DAISY)/flash.mk

# libDaisy zelf kiest -O3; -O2 scheelt 14 kB SRAM (de code draait daar). Eerst schoon: make ziet niet dat alleen de optie anders is.
# Alleen audio.cpp blijft -O3: die zet elk blok de samples van alle kanalen om, en gcc rolt de lus over de kanalen pas bij -O3 uit.
# De regel met cmp vergelijkt wat er in de library zit met die -O3-bouw: in firmware 10 klopte het pad niet en zat ongemerkt de -O2-versie erin.
AUDIO_O = build/src/hid/audio.o
.PHONY: libs
libs:
	$(MAKE) -C $(LIBDAISY_DIR) clean
	$(MAKE) -C $(LIBDAISY_DIR) OPT=-O3 $(AUDIO_O)
	cp $(LIBDAISY_DIR)/$(AUDIO_O) $(LIBDAISY_DIR)/build/audio-O3.o
	$(MAKE) -C $(LIBDAISY_DIR) OPT=-O2
	cd $(LIBDAISY_DIR)/build && $(CC:gcc=ar) x libdaisy.a audio.o && cmp audio.o audio-O3.o
	$(MAKE) -C $(DAISYSP_DIR)
