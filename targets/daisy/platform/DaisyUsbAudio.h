// USB-audio op de interne USB-poort van de Daisy (STM32H7): 8 kanalen van 16 bits, verdeeld over in en uit, op de samplerate van de
// patch (tot 48 kHz). Alleen een header. DaisyUsb.h zet hem naast de seriele poort; dit is het audiodeel daarvan: de
// endpoints (nummer 4), de klok en de kant van de audio-callback. Het rekenwerk staat in UsbAudioParts.h. Afgeleid van
// daisy::UsbAudio (libDaisy-branch TDM_multichannel_audio), waar de keuzes mee gemeten zijn.
//
// - Geen terugkoppeling of omrekenen: PLL3 (de klok van alle codecs) wordt gelijkgezet met de computer, dus er gaan precies evenveel
//   samples in als uit. Zonder USB-audio blijft PLL3 zoals libDaisy hem zette.
// - Luistert of neemt de computer niet op, dan kost die richting niets.
// - De USB-interrupt mag de audio onderbreken; elke ring heeft een schrijver en een lezer.
// - Vertraging: ongeveer 1 ms plus een blok naar de patch, 1 ms plus anderhalf blok terug, en wat Windows erbij doet.
#pragma once
#include "daisy_seed.h"
#include "usbd_core.h"
#include "usbd_ctlreq.h"
#include "usbd_ioreq.h"
#include "DaisyMemory.h"
#include "UsbAudioParts.h"

extern "C" {
extern USBD_HandleTypeDef hUsbDeviceFS;       // libDaisy, hid/usb.cpp
extern PCD_HandleTypeDef hpcd_USB_OTG_FS;     // libDaisy, usbd/usbd_conf.c
}

namespace direk {

class DaisyUsbAudio {
 public:
  static constexpr uint32_t kBlockMax = 128, kMaxRate = 48000;
  static constexpr uint8_t kEp = 4;

  // ---- audio-callback ----
  // Voor het blok: in[0..7] en out[0..7] naar buffers voor de kanalen die er zijn; de rest nullptr. Daarna end().
  static void begin(const float** in, float** out, size_t n) {
    S& s = st();
    for (uint32_t c = 0; c < kUsbAudioCh; c++) { in[c] = nullptr; out[c] = nullptr; }
    if (!s.on || n > kBlockMax) return;
    const uint32_t mask = __get_PRIMASK();       // de twee horen bij elkaar: de USB-interrupt leest ze
    __disable_irq();
    s.frames = s.frames + n; s.stamp = DWT->CYCCNT;
    if (s.frac == kNoFrac) trim(kFrac);          // eerste blok na het instellen, zie pll()
    __set_PRIMASK(mask);
    if (!s.playing) s.in.drop();
    else if (s.in.ready(n)) {
      float* d[kUsbAudioCh];
      for (uint32_t c = 0; c < s.nIn; c++) in[c] = d[c] = mem().buf[c];
      s.in.get(d, n);
    }
    for (uint32_t c = 0; c < s.nOut; c++) out[c] = mem().buf[s.nIn + c];
  }
  static void end(size_t n) {
    S& s = st();
    if (!s.on || !s.recording || n > kBlockMax) return;
    const float* o[kUsbAudioCh];
    for (uint32_t c = 0; c < s.nOut; c++) o[c] = mem().buf[s.nIn + c];
    s.out.put(o, n);
  }

  // ---- voor DaisyUsb.h: alles hieronder ----
  // Een klaargezet pakket van verzend-endpoint n weggooien. Moet voor het sluiten: de HAL van ST sluit een endpoint ook als het nog aan staat en
  // zet dan zijn buffernummer op 0. Zo houdt het pakket de buffer van endpoint 0 bezet, en kan de Daisy zich niet meer aanmelden.
  static void cancelIn(uint8_t n) {
    USB_OTG_INEndpointTypeDef* const ep = (USB_OTG_INEndpointTypeDef*)(USB_OTG_FS_PERIPH_BASE + USB_OTG_IN_ENDPOINT_BASE + n * USB_OTG_EP_REG_SIZE);
    if (ep->DIEPCTL & USB_OTG_DIEPCTL_EPENA) {
      ep->DIEPCTL |= USB_OTG_DIEPCTL_SNAK;
      for (int i = 0; i < 2000 && !(ep->DIEPINT & USB_OTG_DIEPINT_INEPNE); i++) {}
      ep->DIEPCTL |= USB_OTG_DIEPCTL_EPDIS | USB_OTG_DIEPCTL_SNAK;
      for (int i = 0; i < 2000 && !(ep->DIEPINT & USB_OTG_DIEPINT_EPDISD); i++) {}
      ep->DIEPINT = USB_OTG_DIEPINT_EPDISD | USB_OTG_DIEPINT_INEPNE;
    }
    USB_FlushTxFifo(USB_OTG_FS, n);
  }

  // Met de audio en de USB-interrupt stil: deze indeling (0, 0 = uit), samplerate en blokgrootte. fresh: USB is losgekoppeld; anders
  // verandert alleen de blokgrootte en gaan de stromen door.
  static void configure(uint32_t in, uint32_t out, uint32_t rate, uint32_t block, bool fresh) {
    S& s = st();
    s.on = false;
    s.nIn = in; s.nOut = out; s.rate = rate; s.block = block;
    if (fresh) s.playing = s.recording = false;
    if (fresh) memset(&mem(), 0, sizeof(Buf));
    else memset(mem().buf, 0, sizeof mem().buf);
    s.clk = UsbClock();
    s.clk.fpm = rate / 1000;
    s.in.reset(mem().ring, in, s.clk.fpm + block + 16);
    // terug naar de computer schrijft de patch pas als het blok gerekend is, en dat duurt soms een heel blok
    s.out.reset(mem().ring + UsbRing::kFrames * in, out, s.clk.fpm + block * 3 / 2 + 16);
    pll(in || out);
    s.on = in || out;
  }
  static bool on() { return st().on; }
  static uint32_t desc(uint8_t* d, uint8_t itf, uint8_t str, uint8_t* n) {
    S& s = st();
    s.itf = itf;
    const uint32_t len = usbAudioDesc(d, itf, kEp, str, s.nIn, s.nOut, s.rate, n);
    s.nItf = *n;
    return len;
  }
  static bool mine(const USBD_SetupReqTypedef* r) {
    const S& s = st();
    const uint8_t who = r->bmRequest & 0x1F, k = LOBYTE(r->wIndex);
    if (!s.on) return false;
    return (who == USB_REQ_RECIPIENT_INTERFACE && k >= s.itf && k < s.itf + s.nItf) || (who == USB_REQ_RECIPIENT_ENDPOINT && (k & 0xF) == kEp);
  }
  static uint8_t setup(USBD_HandleTypeDef* d, USBD_SetupReqTypedef* r) {
    S& s = st();
    static uint8_t reply[4] __attribute__((aligned(4)));
    const uint8_t itf = LOBYTE(r->wIndex), alt = LOBYTE(r->wValue);
    const uint8_t inItf = s.nIn ? s.itf + 1 : 0, outItf = s.nOut ? s.itf + (s.nIn ? 2 : 1) : 0;
    if ((r->bmRequest & USB_REQ_TYPE_MASK) == USB_REQ_TYPE_STANDARD) {
      reply[0] = reply[1] = 0;
      switch (r->bRequest) {
        case USB_REQ_GET_STATUS: USBD_CtlSendData(d, reply, 2); return USBD_OK;
        case USB_REQ_CLEAR_FEATURE: return USBD_OK;
        case USB_REQ_GET_INTERFACE:
          reply[0] = itf == inItf ? s.playing : itf == outItf ? s.recording : 0;
          USBD_CtlSendData(d, reply, 1);
          return USBD_OK;
        case USB_REQ_SET_INTERFACE:
          if (alt > 1 || (itf == s.itf && alt)) break;
          if (itf == inItf) play(d, alt);
          else if (itf == outItf) record(d, alt);
          return USBD_OK;
        default: break;
      }
    }
    USBD_CtlError(d, r);                         // er valt niets in te stellen (geen volume, een samplerate)
    return USBD_FAIL;
  }
  static void close(USBD_HandleTypeDef* d) { play(d, 0); record(d, 0); }
  static void dataIn(USBD_HandleTypeDef* d) { if (st().recording) send(d); }
  static void dataOut(USBD_HandleTypeDef* d) {
    S& s = st();
    if (!s.playing) return;
    s.in.put(mem().inPkt, USBD_LL_GetRxDataSize(d, kEp) / (2 * s.nIn));
    USBD_LL_PrepareReceive(d, kEp, (uint8_t*)mem().inPkt, packet(s.nIn));
  }
  static void missed(USBD_HandleTypeDef* d) {    // het klaarstaande pakket is ingetrokken: opnieuw klaarzetten, anders blijft het stil
    if (st().playing) USBD_LL_PrepareReceive(d, kEp, (uint8_t*)mem().inPkt, packet(st().nIn));
  }
  static void sof(USBD_HandleTypeDef* d) {       // elke ms
    S& s = st();
    if (!s.on) return;
    const uint32_t now = DWT->CYCCNT, fn = (dev()->DSTS & USB_OTG_DSTS_FNSOF) >> USB_OTG_DSTS_FNSOF_Pos;
    float frac = (float)(now - s.stamp) * (float)s.rate / (float)SystemCoreClock;   // waar in het lopende blok
    if (frac > (float)s.block) frac = (float)s.block;
    const float ppm = s.clk.step(fn & 0x7FF, s.frames, frac, now - s.lastSof > SystemCoreClock / 250);
    s.lastSof = now;
    trim(kFrac + (int32_t)(ppm / kPpmPerStep + (ppm < 0 ? -0.5f : 0.5f)));
    // Haalt de computer een klaargezet pakket niet op, dan blijft het in de USB-kern vastzitten: na 2 ms weggooien en opnieuw
    if (s.recording && ++s.idle >= 2) { cancelIn(kEp); send(d); }
  }

 private:
  struct S {
    volatile bool on, playing, recording;        // playing: de computer speelt af; recording: hij neemt op
    uint8_t itf, nItf;
    uint32_t nIn, nOut, rate, block;
    UsbRing in, out;
    UsbClock clk;
    volatile uint32_t frames, stamp;             // van de audio: frames tot en met dit blok, en wanneer dat begon
    uint32_t lastSof, idle, frac;
    uint32_t pllN, pllFrac;                      // zoals libDaisy ze zette
    bool pllOurs;
  };
  static S& st() { static S s = {}; return s; }
  // Het grote deel, in RAM_D2: begint met willekeurige inhoud, configure() wist het
  struct Buf {
    int16_t inPkt[48 * kUsbAudioCh + 2] __attribute__((aligned(4)));
    int16_t outPkt[48 * kUsbAudioCh] __attribute__((aligned(4)));
    int16_t ring[UsbRing::kFrames * kUsbAudioCh];
    float buf[kUsbAudioCh][kBlockMax];
  };
  static Buf& mem() { static Buf DIREK_D2_BSS b; return b; }
  static uint32_t packet(uint32_t ch) { return st().rate / 1000 * ch * 2; }

  static void play(USBD_HandleTypeDef* d, uint8_t alt) {
    S& s = st();
    if (s.playing) { s.playing = false; USBD_LL_FlushEP(d, kEp); USBD_LL_CloseEP(d, kEp); d->ep_out[kEp].is_used = 0; }
    if (!alt) return;
    USBD_LL_OpenEP(d, kEp, USBD_EP_TYPE_ISOC, packet(s.nIn)); d->ep_out[kEp].is_used = 1;
    s.playing = true;
    USBD_LL_PrepareReceive(d, kEp, (uint8_t*)mem().inPkt, packet(s.nIn));
  }
  static void record(USBD_HandleTypeDef* d, uint8_t alt) {
    S& s = st();
    const uint8_t ep = 0x80 | kEp;
    if (s.recording) { s.recording = false; cancelIn(kEp); USBD_LL_CloseEP(d, ep); d->ep_in[kEp].is_used = 0; }
    if (!alt) return;
    USBD_LL_OpenEP(d, ep, USBD_EP_TYPE_ISOC, packet(s.nOut)); d->ep_in[kEp].is_used = 1;
    USBD_LL_FlushEP(d, ep);
    s.out.drop();
    s.recording = true;
    send(d);
  }
  static void send(USBD_HandleTypeDef* d) {
    S& s = st();
    const uint32_t n = s.rate / 1000;
    if (s.out.ready(n)) s.out.get(mem().outPkt, n);
    else memset(mem().outPkt, 0, packet(s.nOut));
    USBD_LL_Transmit(d, 0x80 | kEp, (uint8_t*)mem().outPkt, packet(s.nOut));
    s.idle = 0;
  }

  static USB_OTG_DeviceTypeDef* dev() { return (USB_OTG_DeviceTypeDef*)(USB_OTG_FS_PERIPH_BASE + USB_OTG_DEVICE_BASE); }
  // ---- PLL3: 16 MHz / 6 x (N + FRACN / 8192) / 16 = 49,152 MHz (libDaisy: N = 295, dus 48014 Hz) ----
  static constexpr uint32_t kN = 294;
  static constexpr int32_t kFrac = 7471;
  static constexpr uint32_t kNoFrac = 0xFFFFFFFF;   // de breuk staat uit
  static constexpr float kPpmPerStep = 1e6f / (8192.0f * 294.912f);
  static void trim(int32_t f) {
    S& s = st();
    f = f < 0 ? 0 : f > 8191 ? 8191 : f;
    if ((uint32_t)f == s.frac) return;
    s.frac = (uint32_t)f;
    RCC->PLLCFGR &= ~RCC_PLLCFGR_PLL3FRACEN;
    RCC->PLL3FRACR = s.frac << RCC_PLL3FRACR_FRACN3_Pos;
    RCC->PLLCFGR |= RCC_PLLCFGR_PLL3FRACEN;
  }
  // N wisselt alleen met de PLL uit, dus met de audio stil. Hierna stelt libDaisy de SAI's in, en de HAL van ST kiest hun deler op de frequentie van
  // PLL3. Die rekent hij fout uit als de breuk aan staat (HAL_RCCEx_GetPLL3ClockFreq telt het bit FRACEN als 256): 48 kHz werd 32 kHz. Dus
  // blijft de breuk uit tot het eerste audioblok.
  static void pll(bool ours) {
    S& s = st();
    if (ours) { RCC->PLLCFGR &= ~RCC_PLLCFGR_PLL3FRACEN; s.frac = kNoFrac; }
    if (ours == s.pllOurs) return;
    if (ours) {
      s.pllN = RCC->PLL3DIVR & RCC_PLL3DIVR_N3; s.pllFrac = RCC->PLL3FRACR >> RCC_PLL3FRACR_FRACN3_Pos;
      CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
      DWT->LAR = 0xC5ACCE55; DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    }
    RCC->CR &= ~RCC_CR_PLL3ON;
    while (RCC->CR & RCC_CR_PLL3RDY) {}
    RCC->PLL3DIVR = (RCC->PLL3DIVR & ~RCC_PLL3DIVR_N3) | (ours ? (kN - 1) << RCC_PLL3DIVR_N3_Pos : s.pllN);
    if (!ours) { s.frac = kNoFrac; trim((int32_t)s.pllFrac); }
    RCC->CR |= RCC_CR_PLL3ON;
    while (!(RCC->CR & RCC_CR_PLL3RDY)) {}
    s.pllOurs = ours;
  }
};

}  // namespace direk
