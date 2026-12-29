// USB-audio met de gewone libDaisy: die laat interfaces met een nummer boven 1 niet toe (USBD_MAX_NUM_INTERFACES in src/usbd/usbd_conf.h), en de
// geluidskaart heeft er tot 4. Dat getal telt maar in een bestand van ST's USB-bibliotheek. Dit is datzelfde bestand met een hoger getal; de linker
// neemt het in plaats van dat uit libdaisy.a. libDaisy zelf blijft zoals hij is.
//
// In de Makefile, samen (het eerste vertelt DaisyUsb.h dat het kan):
//   C_DEFS += -DDIREK_USB_INTERFACES
//   C_SOURCES += pad/naar/targets/daisy/platform/UsbInterfaces.c
#include "usbd_conf.h"
#undef USBD_MAX_NUM_INTERFACES
#define USBD_MAX_NUM_INTERFACES 6U
#include "../Src/usbd_ctlreq.c"         // naast de map Core/Inc uit het include-pad
