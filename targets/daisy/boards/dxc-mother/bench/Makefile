# Benchmark-firmware (per sample tegenover blok), zie main.cpp. Bouw: make; flashen: make flash (de editor moet dicht zijn).
# Daarna weer de gewone firmware: make flash in ../
TARGET = bench

DIREK_DIR = ../../../../..
LIBDAISY_DIR ?= $(DIREK_DIR)/third_party/libDaisy-dxc
DAISYSP_DIR ?= $(DIREK_DIR)/third_party/DaisySP

CPP_SOURCES = \
	main.cpp \
	$(DIREK_DIR)/core/Engine.cpp \
	$(DIREK_DIR)/core/EngineDaisySP.cpp

C_DEFS += -DDIREK_POOL_SDRAM -DDIREK_DAISYSP -DDIREK_DTCM
# make PAD=n: n bytes opvulling voor alle code (zie DIREK_PAD in main.cpp)
ifdef PAD
C_DEFS += -DDIREK_PAD=$(PAD)
endif

C_INCLUDES += -I$(DIREK_DIR)/core -I$(DIREK_DIR)/targets/daisy/platform

APP_TYPE = BOOT_SRAM
LDSCRIPT = $(DIREK_DIR)/targets/daisy/platform/STM32H750IB_sram_bss.lds

SYSTEM_FILES_DIR = $(LIBDAISY_DIR)/core
include $(SYSTEM_FILES_DIR)/Makefile
# make ALIGN="-falign-loops=8 ...": extra uitlijning (om te meten); na de include, want daar wordt CPPFLAGS gezet
CPPFLAGS += $(ALIGN)
include $(DIREK_DIR)/targets/daisy/platform/flash.mk
