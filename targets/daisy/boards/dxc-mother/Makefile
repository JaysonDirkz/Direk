# Project Name
TARGET = main

# Library Locations: libDaisy (de fork met het DXC Mother-board) en DaisySP naast de Direk-repository, anders de submodules in third_party/
DIREK_DIR = ../../../..
LIBDAISY_DIR ?= $(DIREK_DIR)/$(if $(wildcard $(DIREK_DIR)/../libDaisy/src/daisy_dxc_mother.h),../libDaisy,third_party/libDaisy-dxc)
DAISYSP_DIR ?= $(DIREK_DIR)/$(if $(wildcard $(DIREK_DIR)/../DaisySP/Source/daisysp.h),../DaisySP,third_party/DaisySP)

# Sources
CPP_SOURCES = \
	main.cpp \
	$(DIREK_DIR)/core/Engine.cpp

# buffers (nodes buffer/read/write) staan in de SDRAM: 4 MB past niet in het interne RAM
# (libDaisy's core Makefile leest alleen C_DEFS, niet C_DEFS)
C_DEFS += -DDIREK_POOL_SDRAM
# voorbereid programma in het DTCM: anders past het SRAM niet
C_DEFS += -DDIREK_DTCM

# kanalen en pinnen van dit bord: board.h (uit board.json)
C_DEFS += -DDIREK_BOARD
C_INCLUDES += -I.

# Add header search path
C_INCLUDES += -I$(DIREK_DIR)/core
C_INCLUDES += -I$(DIREK_DIR)/platform/daisy
# DaisyUsb.h bouwt voort op de seriele poort van libDaisy; die map staat niet in libDaisy's eigen lijst
C_INCLUDES += -I$(LIBDAISY_DIR)/Middlewares/Patched/ST/STM32_USB_Device_Library/Class/CDC/Inc

# DaisySP-nodes (osc, svf, adsr, drums, effecten, ...): bouw eerst DaisySP (make in DAISYSP_DIR).
# Zet USE_DAISYSP = 0 voor een firmware zonder DaisySP; de editor weigert die nodes dan.
USE_DAISYSP ?= 1
ifeq ($(USE_DAISYSP),1)
CPP_SOURCES += $(DIREK_DIR)/core/EngineDaisySP.cpp
C_DEFS += -DDIREK_DAISYSP
endif

# Met de DaisySP-nodes past de code niet meer in de interne flash (128 kB). De app draait daarom via de
# Daisy-bootloader uit het SRAM: eenmalig `make program-boot`, daarna `make program-dfu`.
# Linkerscript uit Direk: libDaisy's STM32H750IB_sram.lds, maar met .bss in het SRAM in plaats van het DTCM.
APP_TYPE = BOOT_SRAM
LDSCRIPT = $(DIREK_DIR)/core/STM32H750IB_sram_bss.lds
# De bootloader wacht 2 s op DFU (de standaard): dan kun je altijd met RESET binnenkomen, ook als de app vastloopt (bijv. een patch die
# de hoofdlus stillegt, zodat BootCheck() nooit draait). Sneller opstarten kan met
# `make program-boot BOOT_BIN=$(LIBDAISY_DIR)/core/dsy_bootloader_v6_4-intdfu-10ms.bin`, maar dan is `make flash` de enige weg naar binnen.
BOOT_BIN = $(LIBDAISY_DIR)/core/dsy_bootloader_v6_4-intdfu-2000ms.bin

# Core location, and generic Makefile.
SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile

# Flashen zonder tijdsdruk: bootloader.py zet een draaiende app in de bootloader (zonder tijdslimiet), daarna wacht dfu-util (-w)
# tot de bootloader verschijnt en flasht. Lukt bootloader.py niet (oude firmware, editor open), druk dan zelf op RESET.
# Python voor bootloader.py: de py-launcher van Windows als die er is (in Git Bash is `python` soms de alias naar de
# Microsoft Store: dan faalt bootloader.py stil en wacht dfu-util eindeloos), anders python. Overschrijven: make flash PYTHON=...
PYTHON ?= $(if $(wildcard C:/Windows/py.exe),py -3,python)
flash: all
	-$(PYTHON) bootloader.py
	dfu-util -w -a 0 -s $(FLASH_ADDRESS):leave -D $(BUILD_DIR)/$(TARGET_BIN) -d ,0483:$(USBPID)
.PHONY: flash
