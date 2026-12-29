# Benchmark-firmware (per sample tegenover blok), zie main.cpp. Bouw: make; flashen: make flash (de editor moet dicht zijn).
# Daarna weer de gewone firmware: make flash in ../
TARGET = bench

DIREK_DIR = ../../../../..
LIBDAISY_DIR ?= $(DIREK_DIR)/$(if $(wildcard $(DIREK_DIR)/../libDaisy/src/daisy_dxc_mother.h),../libDaisy,third_party/libDaisy-dxc)
DAISYSP_DIR ?= $(DIREK_DIR)/$(if $(wildcard $(DIREK_DIR)/../DaisySP/Source/daisysp.h),../DaisySP,third_party/DaisySP)

CPP_SOURCES = \
	main.cpp \
	$(DIREK_DIR)/core/Engine.cpp \
	$(DIREK_DIR)/core/EngineDaisySP.cpp

C_DEFS += -DDIREK_POOL_SDRAM -DDIREK_DAISYSP -DDIREK_DTCM
# make PAD=n: n bytes opvulling voor alle code (zie DIREK_PAD in main.cpp)
ifdef PAD
C_DEFS += -DDIREK_PAD=$(PAD)
endif

C_INCLUDES += -I$(DIREK_DIR)/core

APP_TYPE = BOOT_SRAM
LDSCRIPT = $(DIREK_DIR)/core/STM32H750IB_sram_bss.lds

SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile
# make ALIGN="-falign-loops=8 ...": extra uitlijning (om te meten); na de include, want daar wordt CPPFLAGS gezet
CPPFLAGS += $(ALIGN)

# Python voor bootloader.py: de py-launcher van Windows als die er is (in Git Bash is `python` soms de alias naar de
# Microsoft Store: dan faalt bootloader.py stil en wacht dfu-util eindeloos), anders python. Overschrijven: make flash PYTHON=...
PYTHON ?= $(if $(wildcard C:/Windows/py.exe),py -3,python)
flash: all
	-$(PYTHON) ../bootloader.py
	dfu-util -w -a 0 -s $(FLASH_ADDRESS):leave -D $(BUILD_DIR)/$(TARGET_BIN) -d ,0483:$(USBPID)
.PHONY: flash
