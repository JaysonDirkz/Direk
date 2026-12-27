// Een alleen-lezen USB-schijfje op de Daisy (STM32H7, gewone libDaisy, de interne USB-poort); alleen een header. Bedoeld om de
// editor op de Daisy mee te geven: Daisy inpluggen, schijf DIREK openen, Direk.exe starten. DaisyUsb.h zet hem naast de seriele poort;
// dit is het schijfdeel daarvan (endpoint 3).
//
// De inhoud is een kant-en-klaar FAT-beeld in de QSPI-flash (tools/usb_image.py maakt het), los geflasht van de app.
// Laat de laatste 4 kB van de QSPI altijd vrij: wie de laatste 64 bytes via het geheugenvenster leest, zet de processor vast tot een RESET
// (gemeten 2026-12-27; ST-foutenblad: "Memory-mapped read of last memory byte fails").
//
// Elke keer dat je de QSPI wist of schrijft (het lezen gaat via hetzelfde geheugenvenster, dat dan even weg is):
//   direk::DaisyUsbDrive::Pause p;
//
// Alles loopt in de USB-interrupt, 512 bytes tegelijk. Leest de pc niet, dan kost het niets.
#pragma once
#include <stdint.h>
#include <string.h>

#include "daisy_seed.h"
#include "usbd_core.h"
#include "usbd_ctlreq.h"
#include "usbd_ioreq.h"

extern "C" {
extern USBD_HandleTypeDef hUsbDeviceFS;       // libDaisy, hid/usb.cpp
}

namespace direk {

class DaisyUsbDrive {
 public:
  static constexpr uint8_t kEp = 3, kDesc = 23;

  // `image`: het beeld in de QSPI (geheugenadres); `room`: zoveel bytes mag het zijn. False: er staat geen beeld.
  static bool find(const uint8_t* image, uint32_t room) {
    S& s = st();
    const uint32_t sectors = (uint32_t)image[19] | (uint32_t)image[20] << 8;
    const bool ok = image[510] == 0x55 && image[511] == 0xAA && !memcmp(image + 3, "DIREK   ", 8) && sectors && sectors <= room / kSector;
    if (ok) { s.image = image; s.sectors = sectors; }
    return ok;
  }

  struct IrqOff {
    const bool on = NVIC_GetEnableIRQ(OTG_FS_IRQn) != 0;
    IrqOff() { NVIC_DisableIRQ(OTG_FS_IRQn); __DSB(); __ISB(); }
    ~IrqOff() { if (on) NVIC_EnableIRQ(OTG_FS_IRQn); }
  };

  // Zolang dit bestaat leest de schijf niet uit de QSPI (de pc wacht dan even). Alleen in de hoofdlus, niet genest.
  // Uit voorzorg gaat het geheugenvenster van de QSPI ook dicht voor de processor zelf: die leest gewoon geheugen soms vast vooruit (ook na een
  // sprong die hij niet neemt, zoals hier in readNext), en zolang de QSPI schrijft kan zo'n leesopdracht de bus laten vastlopen.
  struct Pause {
    Pause() { st().paused = true; window(false); }
    ~Pause() {
      S& s = st();
      window(true);
      IrqOff off;
      s.paused = false;
      if (s.waiting) { s.waiting = false; readNext(); }
    }
  };

  // ---- voor DaisyUsb.h ----
  static void desc(uint8_t* d, uint8_t itf) {
    st().itf = itf;
    const uint8_t b[kDesc] = {9, USB_DESC_TYPE_INTERFACE, itf, 0, 2, 0x08, 0x06, 0x50, 0,                // SCSI, bulk-only
                              7, USB_DESC_TYPE_ENDPOINT, kIn, 0x02, kPacket, 0, 0,
                              7, USB_DESC_TYPE_ENDPOINT, kOut, 0x02, kPacket, 0, 0};
    memcpy(d, b, kDesc);
  }
  static void open(USBD_HandleTypeDef* d) {
    USBD_LL_OpenEP(d, kIn, USBD_EP_TYPE_BULK, kPacket); d->ep_in[kEp].is_used = 1;
    USBD_LL_OpenEP(d, kOut, USBD_EP_TYPE_BULK, kPacket); d->ep_out[kEp].is_used = 1;
    listen();
  }
  static void close(USBD_HandleTypeDef* d) {
    USBD_LL_CloseEP(d, kIn); d->ep_in[kEp].is_used = 0;
    USBD_LL_CloseEP(d, kOut); d->ep_out[kEp].is_used = 0;
    st().waiting = false; st().state = kCommand;
  }
  static bool mine(const USBD_SetupReqTypedef* r) {
    return (r->bmRequest & 0x1F) == USB_REQ_RECIPIENT_INTERFACE && LOBYTE(r->wIndex) == st().itf
           && (r->bmRequest & USB_REQ_TYPE_MASK) == USB_REQ_TYPE_CLASS;
  }
  static uint8_t setup(USBD_HandleTypeDef* d, USBD_SetupReqTypedef* r) {
    static uint8_t lun = 0;
    if (r->bRequest == 0xFE && r->wLength) { USBD_CtlSendData(d, &lun, 1); return USBD_OK; }           // Get Max LUN
    if (r->bRequest == 0xFF) {                                                                         // Reset
      USBD_LL_FlushEP(d, kIn);
      st().waiting = false;
      listen();
      return USBD_OK;
    }
    USBD_CtlError(d, r);
    return USBD_FAIL;
  }
  static void dataIn() {
    S& s = st();
    if (s.state == kRead && s.left) readNext();
    else if (s.state == kRead || s.state == kData) status(true);
    else if (s.state == kFailed) status(false);
    else if (s.state == kStatus) listen();
  }
  static void dataOut(USBD_HandleTypeDef* d) { if (st().state == kCommand) command(USBD_LL_GetRxDataSize(d, kEp)); }

 private:
  static constexpr uint32_t kSector = 512;
  static constexpr uint8_t kIn = 0x80 | kEp, kOut = kEp, kPacket = 64;
  enum State : uint8_t { kCommand, kData, kRead, kFailed, kStatus };
  struct S {
    const uint8_t* image; uint32_t sectors;
    uint8_t itf;
    volatile bool paused, waiting;
    State state;
    uint8_t cbw[kPacket] __attribute__((aligned(4)));
    uint8_t csw[16] __attribute__((aligned(4)));
    uint8_t buf[kSector] __attribute__((aligned(4)));
    uint32_t asked, left, at;                  // bytes die de pc verwacht (telt af), sectoren te gaan, volgende sector
    uint8_t key, asc;                          // waarom het vorige commando mislukte (REQUEST SENSE)
  };
  static S& st() { static S s = {}; return s; }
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
  static USBD_HandleTypeDef* dev() { return &hUsbDeviceFS; }

  // ---- bulk-only: commando, gegevens, uitslag ----
  static void listen() { st().state = kCommand; USBD_LL_PrepareReceive(dev(), kOut, st().cbw, kPacket); }
  static void status(bool ok) {
    S& s = st();
    memcpy(s.csw, "USBS", 4); memcpy(s.csw + 4, s.cbw + 4, 4);
    memcpy(s.csw + 8, &s.asked, 4);            // wat de pc verwachtte en niet kreeg
    s.csw[12] = ok ? 0 : 1;
    s.state = kStatus;
    USBD_LL_Transmit(dev(), kIn, s.csw, 13);
  }
  // Een antwoord uit s.buf (korter dan gevraagd mag)
  static void reply(uint32_t n) {
    S& s = st();
    if (n > s.asked) n = s.asked;
    s.asked -= n;
    if (!n) { status(true); return; }
    s.state = kData;
    USBD_LL_Transmit(dev(), kIn, s.buf, (uint16_t)n);
  }
  static void fail(uint8_t key, uint8_t asc) {
    S& s = st();
    s.key = key; s.asc = asc;
    if (s.asked && (s.cbw[12] & 0x80)) {                                  // de pc wil iets lezen: een leeg pakket, dan de uitslag
      s.state = kFailed;
      USBD_LL_Transmit(dev(), kIn, nullptr, 0);
      return;
    }
    if (s.asked) USBD_LL_StallEP(dev(), kOut);                            // hij wil iets sturen: niet aannemen
    status(false);
  }
  static void readNext() {
    S& s = st();
    if (s.paused) { s.waiting = true; return; }
    memcpy(s.buf, s.image + s.at * kSector, kSector);
    s.at++; s.left--; s.asked -= kSector;
    USBD_LL_Transmit(dev(), kIn, s.buf, kSector);
  }
  static void be32(uint8_t* p, uint32_t v) { p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v; }

  static void command(uint32_t len) {
    S& s = st();
    const uint8_t* c = s.cbw + 15;
    if (len != 31 || memcmp(s.cbw, "USBC", 4)) {                         // geen commando: vastzetten tot de pc een Reset stuurt
      USBD_LL_StallEP(dev(), kIn); USBD_LL_StallEP(dev(), kOut);
      return;
    }
    memcpy(&s.asked, s.cbw + 8, 4);
    const uint8_t op = c[0], key = s.key, asc = s.asc;
    s.key = s.asc = 0;
    memset(s.buf, 0, 64);
    switch (op) {
      case 0x00: case 0x1B: case 0x1E: case 0x2F: case 0x35:              // TEST UNIT READY, START STOP, PREVENT, VERIFY, SYNC
        if (s.asked) fail(5, 0x24); else status(true);
        break;
      case 0x03:                                                         // REQUEST SENSE
        s.buf[0] = 0x70; s.buf[2] = key; s.buf[7] = 10; s.buf[12] = asc;
        reply(c[4] < 18 ? c[4] : 18);
        break;
      case 0x12:                                                         // INQUIRY
        if (c[1] & 1) {
          if (c[2] == 0x00) { s.buf[3] = 1; reply(5); }                  // alleen de lijst van pagina's zelf
          else fail(5, 0x24);
          break;
        }
        s.buf[1] = 0x80; s.buf[2] = 4; s.buf[3] = 2; s.buf[4] = 31;       // verwisselbaar
        memcpy(s.buf + 8, "Direk   Editor          1.0 ", 28);
        reply(c[4] < 36 ? c[4] : 36);
        break;
      case 0x1A: s.buf[0] = 3; s.buf[2] = 0x80; reply(4); break;           // MODE SENSE: alleen-lezen
      case 0x5A: s.buf[1] = 6; s.buf[3] = 0x80; reply(8); break;
      case 0x23:                                                         // READ FORMAT CAPACITIES
        s.buf[3] = 8; be32(s.buf + 4, s.sectors); s.buf[8] = 2; s.buf[10] = kSector >> 8;
        reply(12);
        break;
      case 0x25: be32(s.buf, s.sectors - 1); be32(s.buf + 4, kSector); reply(8); break;   // READ CAPACITY
      case 0x28: {                                                       // READ(10)
        const uint32_t at = (uint32_t)c[2] << 24 | (uint32_t)c[3] << 16 | (uint32_t)c[4] << 8 | c[5], n = (uint32_t)c[7] << 8 | c[8];
        if (at > s.sectors || n > s.sectors - at) { fail(5, 0x21); break; }
        if (s.asked != n * kSector || (n && !(s.cbw[12] & 0x80))) { fail(5, 0x24); break; }
        if (!n) { status(true); break; }
        s.at = at; s.left = n; s.state = kRead;
        readNext();
        break;
      }
      case 0x2A: fail(7, 0x27); break;                                    // WRITE: alleen-lezen
      default: fail(5, 0x20); break;
    }
  }
};

}  // namespace direk
