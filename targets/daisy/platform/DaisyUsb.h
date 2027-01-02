// De interne USB-poort van de Daisy (STM32H7) als meer apparaten tegelijk; alleen een header:
//   - de seriele poort van libDaisy, voor de editor
//   - een geluidskaart met 8 kanalen, als de patch dat vraagt (DaisyUsbAudio.h)
// Zonder geluidskaart meldt de Daisy zich precies zoals altijd.
//
//   begin():   direk::DaisyUsb::begin();                                       in plaats van usb_handle.Init(UsbHandle::FS_INTERNAL)
//   sturen:    direk::DaisyUsb::write(usb_handle, data, len);                    in plaats van usb_handle.TransmitInternal
//   hoofdlus:  direk::DaisyUsb::loop(ms);
//   USB-audio, met de audio stil (ook voor begin()):  direk::DaisyUsb::setAudio(in, uit, samplerate, blok);
//   en in de audio-callback DaisyUsbAudio::begin() en end().
//
// Verandert setAudio() iets, dan koppelt de Daisy zich los en meldt hij zich een halve seconde later opnieuw aan: ook de seriele poort is
// dan even weg.
//
// USB-audio heeft interfaces met een nummer tot 4; de gewone libDaisy laat er niet zoveel toe (USBD_MAX_NUM_INTERFACES in
// src/usbd/usbd_conf.h, moet minstens 4 zijn). UsbInterfaces.c in deze map lost dat op zonder libDaisy te wijzigen. kAudio zegt of het kan;
// zo niet, dan werkt de rest gewoon.
//
// In de Makefile: C_INCLUDES += -I$(LIBDAISY_DIR)/Middlewares/Patched/ST/STM32_USB_Device_Library/Class/CDC/Inc (libDaisy v9)
#pragma once
#include "daisy_seed.h"
#include "usbd_core.h"
#include "usbd_desc.h"
#include "usbd_cdc.h"
#include "usbd_cdc_if.h"
#include "DaisyUsbAudio.h"

namespace direk {

class DaisyUsb {
 public:
#ifdef DIREK_USB_INTERFACES
  static constexpr bool kAudio = true;           // met UsbInterfaces.c
#else
  static constexpr bool kAudio = USBD_MAX_NUM_INTERFACES >= 4;
#endif

  static bool begin() {
    S& s = st();
    s.cls = USBD_CDC;                            // de klasse van libDaisy's seriele poort, met de rest ernaast
    s.cls.Init = init; s.cls.DeInit = deinit; s.cls.Setup = setup; s.cls.DataIn = dataIn; s.cls.DataOut = dataOut; s.cls.SOF = sof;
    s.cls.IsoOUTIncomplete = missed;
    s.cls.GetFSConfigDescriptor = config;
#if defined(USBD_SUPPORT_USER_STRING) && (USBD_SUPPORT_USER_STRING == 1U)
    s.cls.GetUsrStrDescriptor = noString;        // USBD_CDC heeft er geen: de ST-kern zou door een nullptr springen
#endif
    s.desc = FS_Desc;
    s.desc.GetDeviceDescriptor = device; s.desc.GetSerialStrDescriptor = serial; s.desc.GetInterfaceStrDescriptor = name;
    if (USBD_Init(&hUsbDeviceFS, &s.desc, DEVICE_FS) != USBD_OK || USBD_RegisterClass(&hUsbDeviceFS, &s.cls) != USBD_OK
        || USBD_CDC_RegisterInterface(&hUsbDeviceFS, &USBD_Interface_fops_FS) != USBD_OK) return false;
    // Het geheugen van de USB-kern (1024 woorden) verdelen: ontvangst, EP0, serieel, de stuurlijn daarvan, niets, audio (een pakket van
    // 768 bytes is 192 woorden)
    HAL_PCDEx_SetRxFiFo(&hpcd_USB_OTG_FS, 0x140);
    static const uint16_t tx[] = {0x20, 0x80, 0x10, 0x10, 0x100};
    for (uint8_t k = 0; k < 5; k++) HAL_PCDEx_SetTxFiFo(&hpcd_USB_OTG_FS, k, tx[k]);
    s.running = true;
    followHost();
    start();
    HAL_PWREx_EnableUSBVoltageDetector();
    return true;
  }

  static void setAudio(uint32_t in, uint32_t out, uint32_t rate, uint32_t block) {
    S& s = st();
    if (!kAudio || rate > DaisyUsbAudio::kMaxRate) in = out = 0;                 // op 96 kHz past het niet
    const bool other = in != s.in || out != s.out || ((in || out) && rate != s.rate);
    if (other && s.running && !s.away) {
      IrqOff off;
      USBD_Stop(&hUsbDeviceFS);
      hUsbDeviceFS.dev_state = USBD_STATE_DEFAULT;                                // write() wacht tot hij weer is aangemeld
      s.away = true; s.since = daisy::System::GetNow();
    }
    s.in = in; s.out = out; s.rate = rate;
    // blijft de indeling gelijk (alleen een andere blokgrootte), dan loopt USB door: even niet storen
    IrqOff off;
    DaisyUsbAudio::configure(in, out, rate, block, other);
  }

  static void loop(uint32_t now) {
    S& s = st();
    if (!s.away || now - s.since < 500) return;   // lang genoeg weg dat de computer het merkt
    s.away = false;
    start();
  }

  // Naar de editor; false: nog bezig of niet aangemeld, probeer het later opnieuw
  static bool write(daisy::UsbHandle& usb, const uint8_t* data, size_t len) {
    IrqOff off;                                  // de USB-interrupt stuurt ook en wijzigt dezelfde registers
    if (hUsbDeviceFS.dev_state != USBD_STATE_CONFIGURED || !hUsbDeviceFS.pClassData) return false;
    return usb.TransmitInternal(const_cast<uint8_t*>(data), len) == daisy::UsbHandle::Result::OK;
  }

 private:
  // USB loopt op de interne oscillator HSI48. Die wijkt per chip af (gemeten: 0,49% te snel), en USB staat 0,25% toe: dan raken pakketten
  // beschadigd. Gewone gegevens gaan opnieuw, USB-audio is ze kwijt. De CRS van de chip stelt hem bij op het ms-signaal van de computer; is dat
  // er niet, dan blijft de laatste stand staan.
  static void followHost() {
    __HAL_RCC_CRS_CLK_ENABLE();
    RCC_CRSInitTypeDef c = {};
    c.Prescaler = RCC_CRS_SYNC_DIV1;
    c.Source = RCC_CRS_SYNC_SOURCE_USB2;                                         // OTG_FS, de USB-connector van de Seed
    c.Polarity = RCC_CRS_SYNC_POLARITY_RISING;
    c.ReloadValue = __HAL_RCC_CRS_RELOADVALUE_CALCULATE(48000000, 1000);
    c.ErrorLimitValue = RCC_CRS_ERRORLIMIT_DEFAULT;
    c.HSI48CalibrationValue = RCC_CRS_HSI48CALIBRATION_DEFAULT;
    HAL_RCCEx_CRSConfig(&c);
  }
  struct IrqOff {
    const bool on = NVIC_GetEnableIRQ(OTG_FS_IRQn) != 0;
    IrqOff() { NVIC_DisableIRQ(OTG_FS_IRQn); __DSB(); __ISB(); }
    ~IrqOff() { if (on) NVIC_EnableIRQ(OTG_FS_IRQn); }
  };
  struct S {
    USBD_ClassTypeDef cls; USBD_DescriptorsTypeDef desc;
    bool running, away;
    uint32_t in, out, rate, since;
    uint8_t cfg[9 + 8 + 58 + kUsbAudioDesc] __attribute__((aligned(4)));
    uint8_t dev[USB_LEN_DEV_DESC] __attribute__((aligned(4)));
    uint8_t ser[2 + 2 * 17] __attribute__((aligned(4)));
  };
  static S& st() { static S s = {}; return s; }

  static void start() {
    // het SOF-signaal (elke ms) alleen als er audio is
    hpcd_USB_OTG_FS.Init.Sof_enable = DaisyUsbAudio::on() ? ENABLE : DISABLE;
    if (DaisyUsbAudio::on()) USB_OTG_FS->GINTMSK |= USB_OTG_GINTMSK_SOFM;
    else USB_OTG_FS->GINTMSK &= ~USB_OTG_GINTMSK_SOFM;
    USBD_Start(&hUsbDeviceFS);
  }

  // ---- descriptors ----
  static uint8_t* device(USBD_SpeedTypeDef speed, uint16_t* len) {
    S& s = st();
    memcpy(s.dev, FS_Desc.GetDeviceDescriptor(speed, len), sizeof s.dev);
    if (DaisyUsbAudio::on()) { s.dev[4] = 0xEF; s.dev[5] = 0x02; s.dev[6] = 0x01; }   // samengesteld, functies met een Interface Association
    return s.dev;
  }
  // Elke samenstelling krijgt een eigen serienummer: Windows onthoudt per nummer welke drivers en welk geluidsformaat erbij horen.
  // Met geluidskaart komt erachter: het aantal kanalen in en uit, en de samplerate als die geen 48 kHz is. De eerste 12 tekens zijn van de chip.
  static uint8_t* serial(USBD_SpeedTypeDef speed, uint16_t* len) {
    S& s = st();
    const uint8_t* d = FS_Desc.GetSerialStrDescriptor(speed, len);
    uint16_t n = *len <= 2 + 2 * 12 ? *len : (uint16_t)(2 + 2 * 12);
    memcpy(s.ser, d, n);
    auto add = [&](char c) { s.ser[n] = (uint8_t)c; s.ser[n + 1] = 0; n = (uint16_t)(n + 2); };
    if (DaisyUsbAudio::on()) {
      add((char)('0' + s.in)); add((char)('0' + s.out));
      if (s.rate != 48000) add(s.rate == 32000 ? 'B' : 'A');
    }
    s.ser[0] = (uint8_t)n; *len = n;
    return s.ser;
  }
  static uint8_t* name(USBD_SpeedTypeDef, uint16_t* len) {               // zo heet de geluidskaart in Windows
    static uint8_t buf[2 + 2 * 5] __attribute__((aligned(4))) = {12, USB_DESC_TYPE_STRING, 'D', 0, 'i', 0, 'r', 0, 'e', 0, 'k', 0};
    *len = sizeof buf;
    return buf;
  }
  static uint8_t* noString(USBD_HandleTypeDef* d, uint8_t, uint16_t* len) {
    USBD_LL_StallEP(d, 0x80); USBD_LL_StallEP(d, 0x00);
    *len = 0;
    return nullptr;
  }
  static uint8_t* config(uint16_t* len) {
    S& s = st();
    uint8_t* const cdc = USBD_CDC.GetFSConfigDescriptor(len);            // kop (9) en de twee interfaces van de seriele poort (58)
    if (!DaisyUsbAudio::on()) return cdc;
    static const uint8_t iad[8] = {8, 0x0B, 0, 2, 0x02, 0x02, 0x01, 0};
    memcpy(s.cfg, cdc, 9); memcpy(s.cfg + 9, iad, 8); memcpy(s.cfg + 17, cdc + 9, 58);
    uint8_t k = 0;
    const uint16_t n = (uint16_t)(75 + DaisyUsbAudio::desc(s.cfg + 75, 2, USBD_IDX_INTERFACE_STR, &k));
    s.cfg[2] = (uint8_t)n; s.cfg[3] = (uint8_t)(n >> 8); s.cfg[4] = (uint8_t)(2 + k);
    *len = n;
    return s.cfg;
  }

  // ---- klasse: elk onderdeel zijn eigen interfaces en endpoints; wat overblijft is van de seriele poort ----
  static uint8_t init(USBD_HandleTypeDef* d, uint8_t idx) {
    return USBD_CDC.Init(d, idx);
  }
  // Ook als de computer weggaat terwijl er nog pakketten klaarstaan: een andere verdeling, of de kabel eruit terwijl de Daisy stroom houdt
  static uint8_t deinit(USBD_HandleTypeDef* d, uint8_t idx) {
    for (uint8_t ep = 1; ep <= DaisyUsbAudio::kEp; ep++) DaisyUsbAudio::cancelIn(ep);
    DaisyUsbAudio::close(d);
    return USBD_CDC.DeInit(d, idx);
  }
  static uint8_t setup(USBD_HandleTypeDef* d, USBD_SetupReqTypedef* r) {
    if (DaisyUsbAudio::mine(r)) return DaisyUsbAudio::setup(d, r);
    return USBD_CDC.Setup(d, r);
  }
  static uint8_t dataIn(USBD_HandleTypeDef* d, uint8_t ep) {
    if (ep == DaisyUsbAudio::kEp) { DaisyUsbAudio::dataIn(d); return USBD_OK; }
    return USBD_CDC.DataIn(d, ep);
  }
  static uint8_t dataOut(USBD_HandleTypeDef* d, uint8_t ep) {
    if (ep == DaisyUsbAudio::kEp) { DaisyUsbAudio::dataOut(d); return USBD_OK; }
    return USBD_CDC.DataOut(d, ep);
  }
  // Een ms zonder audiopakket van de computer: de HAL van libDaisy v9 zet het endpoint dan uit (de oudere niet, die roept dit niet aan)
  static uint8_t missed(USBD_HandleTypeDef* d, uint8_t ep) { if (ep == DaisyUsbAudio::kEp) DaisyUsbAudio::missed(d); return USBD_OK; }
  static uint8_t sof(USBD_HandleTypeDef* d) { DaisyUsbAudio::sof(d); return USBD_OK; }
};

}  // namespace direk
