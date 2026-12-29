# make flash, voor elk bord (include na libDaisy's core/Makefile, met DIREK_DIR).
# Flashen zonder tijdsdruk: bootloader.py zet een draaiende app in de bootloader (zonder tijdslimiet), daarna wacht dfu-util (-w)
# tot de bootloader verschijnt en flasht. Lukt bootloader.py niet (oude firmware, editor open), druk dan zelf op RESET.
# Sluit een Daisy tegelijk aan: bootloader.py zet ze anders allemaal in de bootloader.
# Python voor bootloader.py: de py-launcher van Windows als die er is (in Git Bash is `python` soms de alias naar de
# Microsoft Store: dan faalt bootloader.py stil en wacht dfu-util eindeloos), anders python. Overschrijven: make flash PYTHON=...
PYTHON ?= $(if $(wildcard C:/Windows/py.exe),py -3,python)
flash: all
	-$(PYTHON) $(DIREK_DIR)/targets/daisy/platform/bootloader.py
	dfu-util -w -a 0 -s $(FLASH_ADDRESS):leave -D $(BUILD_DIR)/$(TARGET_BIN) -d ,0483:$(USBPID)
.PHONY: flash
