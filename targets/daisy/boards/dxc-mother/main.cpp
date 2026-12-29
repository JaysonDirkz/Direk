// Direk op een Daisy Seed met het DXC Mother-board (10 in, 10 uit, UART-MIDI, QSPI).
// Het werk rond de graph (audio met overbelastingsmodi, MIDI per blok, editorverkeer, opslaan) doen direk::Host en direk::FlashStore
// uit Direk (core/Host.h). Hier staat alleen wat bij deze hardware hoort: board, MIDI-UART, USB, QSPI, timers,
// interruptprioriteiten, de eigen USB-commando's en de LED.
#include "daisy_dxc_mother.h"
#include "Engine.h"
#include "Host.h"
#include "Update.h"
#include "DaisyAudioTime.h"
#include "DaisyGpio.h"
#include "DaisyMidiUart.h"
#include "DaisyQspiPause.h"
#include "DaisyUsbFlow.h"
#include "DaisyUsb.h"

using namespace daisy;

// Samplerate en blokgrootte kiest de editor (bewaard met de patch); hiermee begint een lege Daisy. 192 kHz kan niet: de DAC van
// het DXC Mother-board neemt dan maar 4 kanalen per datalijn aan, en alle 8 zitten op een lijn.
static constexpr uint32_t kRates[] = {16000, 32000, 48000, 96000};
static constexpr uint16_t kBlockMin = 8, kBlockMax = 128, kBlock = 48;
static constexpr uint32_t kSampleRate = 48000;

static DaisyDxcMother hw;
static direk::Engine graph;
static direk::Host host(graph);

// ---- MIDI: UART5 (TX = D6, RX = D5), per audioblok via host.audio (Direk platform/daisy/DaisyMidiUart.h) -----------------
static direk::DaisyMidiUart midiPort;

// ---- GPIO: digital.in/out en analog.in/out op de pinnen die het DXC Mother-board vrij laat --------------------------------
static direk::DaisyGpio gpio;
static constexpr uint8_t kOwnPins[] = {5, 6,                  // MIDI (UART5)
                                       11, 12,                // I2C naar de codecs
                                       24, 25, 26, 27, 28};   // SAI2 naar de codecs

// ---- QSPI-flash voor de patch ----------------------------------------------------------------------------------------
// De code draait uit het SRAM (BOOT_SRAM), dus wissen/schrijven legt niets stil: audio en MIDI lopen door.
// Twee vakken van 60 kB vanaf offset 0 (FlashStore: bestand tegen stroomuitval); de bootloader gebruikt de QSPI pas vanaf 256 kB.
struct Qspi : direk::Flash {
  bool read(uint32_t off, uint8_t* dst, uint32_t n) override {
    uint8_t* p = (uint8_t*)hw.seed.qspi.GetData(off);
    dsy_dma_invalidate_cache_for_buffer(p, n);    // na schrijven staat er misschien nog oud in de cache
    memcpy(dst, p, n);
    return true;
  }
  bool erase(uint32_t off) override { direk::DaisyQspiPause p; return hw.seed.qspi.EraseSector(off) == QSPIHandle::Result::OK; }
  bool write(uint32_t off, const uint8_t* src, uint32_t n) override {
    direk::DaisyQspiPause p;
    return hw.seed.qspi.Write(off, n, const_cast<uint8_t*>(src)) == QSPIHandle::Result::OK;
  }
};
static Qspi qspi;
static direk::FlashStore<4096> store(qspi, 0);
static_assert(2 * direk::FlashStore<4096>::kSlot <= 256 * 1024, "de vakken passen voor de app in de QSPI");

// ---- firmware-update uit de editor (Direk core/Update.h) ---------------------------------------------------------------
// Verhoog de versie bij elke firmware die je uitgeeft: de editor biedt alleen een hogere aan. Het bord moet gelijk blijven.
static const direk::FirmwareId kFirmware = {DIREK_FIRMWARE_MAGIC, 4, "dxc-mother"};
static uint8_t DSY_SDRAM_BSS firmwareRam[480 * 1024];       // de app draait uit het SRAM en kan niet groter zijn
static direk::Updater<4096> updater(qspi, kFirmware, firmwareRam, sizeof firmwareRam, 256 * 1024, 256 * 1024, [] { NVIC_SystemReset(); });

// ---- USB-CDC naar de editor --------------------------------------------------------------------------------------------
// Eigen commando's (los van Direk): 0x00 "DXC-..." 0x00 is geen geldig COBS-frame (de 'D' belooft 67 bytes zonder nul),
// dus de editor stuurt het nooit; de graph krijgt de bytes ook en weigert het frame.
//   "DXC-BOOTLOADER"  (bootloader.py, `make flash`): naar de bootloader, zonder tijdslimiet tot er geflasht is
//   "DXC-RESET"       (boottest.py): herstarten, net als de RESET-knop
static void BootCheck(uint8_t b) {
  static char cmd[16];
  static int len = -1;                           // tekens sinds de laatste 0x00; -1 = geen kandidaat (te lang)
  if (b == 0) {
    if (len == 14 && !memcmp(cmd, "DXC-BOOTLOADER", 14))
      System::ResetToBootloader(System::BootloaderMode::DAISY_INFINITE_TIMEOUT);
    if (len == 9 && !memcmp(cmd, "DXC-RESET", 9)) NVIC_SystemReset();
    len = 0;
  } else if (len >= 0 && len < (int)sizeof cmd) {
    cmd[len++] = (char)b;
  } else {
    len = -1;
  }
}

// USB-interrupt. BootCheck staat hier en niet in de hoofdlus: een patch die de cpu opeet legt de hoofdlus stil, maar deze
// interrupt gaat boven de audio (IrqPriorities), dus `make flash` werkt dan nog steeds.
static void UsbRx(uint8_t* buf, uint32_t* len) {
  for (uint32_t i = 0; i < *len; i++) BootCheck(buf[i]);
  host.rx(buf, *len);
}

static bool UsbWrite(const uint8_t* data, size_t len, void*) {
  // OK als de bytes in de verzendbuffer staan; anders is USB bezig en probeert de graph het later opnieuw
  return direk::DaisyUsb::write(hw.seed.usb_handle, data, len);
}

// ---- profiler ('cpu per box' in de editor) -----------------------------------------------------------------------------
// TIM5 neemt ~20000 keer per seconde een steekproef van de instructie die nu draait; 19997 Hz is geen veelvoud van de
// bloksnelheid (1 kHz). TIM5 (prioriteit 0) gaat boven de audio-DMA (1) en loopt alleen zolang de editor hem aanzet.
static TimerHandle profTim;
static void ProfInit() {
  TimerHandle::Config tc;
  tc.periph     = TimerHandle::Config::Peripheral::TIM_5;
  tc.dir        = TimerHandle::Config::CounterDir::UP;
  tc.enable_irq = true;
  // de periode meteen bij Init: met auto-reload-preload gaat een latere SetPeriod pas in na de eerste overloop (~18 s)
  tc.period     = System::GetPClk1Freq() * 2 / 19997 - 1;   // TIM5 tikt op 2x PCLK1
  profTim.Init(tc);
  HAL_NVIC_SetPriority(TIM5_IRQn, 0, 0);
  profTim.SetCallback([](void*) { graph.profileSample(); });
  graph.setProfiler([](bool on) { if (on) profTim.Start(); else profTim.Stop(); });
}

// Interruptprioriteiten (0 = hoogst). libDaisy zet de audio-DMA en USB allebei op 0; bij gelijke prioriteit wint de audio-DMA
// (lager nummer). Bij overbelasting kwam USB dan nooit meer aan de beurt, en bij het opstarten stoorde de audio het aanmelden
// bij de PC (~1 op 3 keer foutcode 10 in Windows). Nu USB 0, de audio-DMA 1: de USB-interrupt kopieert maar een paar bytes.
static void IrqPriorities() {
  const IRQn_Type audioDma[] = {DMA1_Stream0_IRQn, DMA1_Stream1_IRQn, DMA1_Stream3_IRQn, DMA1_Stream4_IRQn};  // SAI1/SAI2 A/B
  for (IRQn_Type irq : audioDma) HAL_NVIC_SetPriority(irq, 1, 0);
  HAL_NVIC_SetPriority(OTG_FS_IRQn, 0, 0);
}

// ---- audio: kanaal 0..1 = codec van de Seed, 2..9 = DXC Mother, daarna de 8 kanalen van USB-audio ------------------------
static void AudioCallback(AudioHandle::InputBuffer in, AudioHandle::OutputBuffer out, size_t size) {
  const float* i[direk::kAllIn];
  float* o[direk::kAllOut];
  for (int c = 0; c < direk::kAudioIn; c++) i[c] = in[c];
  for (int c = 0; c < direk::kAudioOut; c++) o[c] = out[c];
  direk::DaisyUsbAudio::begin(i + direk::kAudioIn, o + direk::kAudioOut, size);
  host.audio(i, o, size);                        // MIDI in, het blok (overbelastingsmodi, cpu-meting), MIDI uit
  direk::DaisyUsbAudio::end(size);
}

// Audio (opnieuw) starten met deze samplerate en blokgrootte, en de USB-audio van de patch: bij het opstarten en als de editor iets anders kiest.
static void StartAudio(uint32_t rate, uint16_t block) {
  using SR = SaiHandle::Config::SampleRate;
  const SR sr = rate == 16000 ? SR::SAI_16KHZ : rate == 32000 ? SR::SAI_32KHZ : rate == 96000 ? SR::SAI_96KHZ : SR::SAI_48KHZ;
  hw.seed.StopAudio();
  direk::DaisyUsb::setAudio(graph.usbIn(), graph.usbOut(), rate, block);   // zet ook de klok van de codecs, dus eerst stil
  hw.ChangeAudio(sr, block);                     // zet de codecs om
  host.setAudio(rate, block);
  IrqPriorities();                               // voor de audio start; het omzetten zet ze terug
  hw.StartAudio(AudioCallback);
}

static uint32_t Ticks() { return System::GetTick(); }

static void Heartbeat(uint32_t now) {                  // hartslag: 1 Hz
  static uint32_t t0 = 0;
  static bool on = false;
  if (now - t0 > 500) { t0 = now; hw.seed.SetLed(on = !on); }
}

int main(void) {
  hw.Init(true);                                 // 480 MHz

  if (midiPort.Init(UartHandler::Config::Peripheral::UART_5, seed::D6, seed::D5)) {
    const uint8_t hello[] = {0xF0, 'D', 'X', 'C', 'i', 'n', 'i', 't', 0xF7};   // voor de audio start: daarna alleen host.audio
    midiPort.write(hello, sizeof hello);
    midiPort.flush();
  }

  graph.init((float)kSampleRate);
  host.setWriter(UsbWrite);
  host.setRxHold(direk::daisyUsbHold);          // ring bijna vol: de pc laten wachten
  host.setClock(Ticks, System::GetTickFreq() / 1000000);
  host.setMidi(&midiPort);
  ProfInit();
  host.setAudioModes(StartAudio, kRates, sizeof kRates / sizeof kRates[0], kBlockMin, kBlockMax, kSampleRate, kBlock);
  host.setUsbAudio(direk::DaisyUsb::kAudio);
  for (uint8_t p : kOwnPins) gpio.reserve(p);
  graph.setGpio(&gpio);                          // voor store.begin: de bewaarde patch stelt zijn pinnen meteen in
  store.begin(graph);                            // de bewaarde patch, voor de audio start
  updater.begin(graph);
  uint32_t rate = kSampleRate;
  uint16_t block = kBlock;
  graph.takeAudio(&rate, &block);                // de keuze die bij die patch hoort

  direk::DaisyAudioTime::begin(host, Ticks);     // cpu-meting over de hele audio-interrupt, ook libDaisy's omzetting
  StartAudio(rate, block);                       // eerst de audio: die hoeft niet op USB te wachten

  direk::DaisyUsb::begin();                      // seriele poort voor de editor, en de USB-audio van de patch
  System::Delay(500);
  hw.seed.usb_handle.SetReceiveCallback(UsbRx, UsbHandle::FS_INTERNAL);
  IrqPriorities();                               // nog eens: de USB-init zet OTG_FS zelf

  for (;;) {
    const uint32_t now = System::GetNow();
    host.loop(now);                              // editor: feed, poll (waarden, dump, opslaan, statistieken)
    updater.loop(now);                           // nieuwe firmware ontvangen en in de flash zetten
    direk::DaisyUsb::loop(now);                  // na een andere USB-audio: opnieuw aanmelden
    if (hw.PollCodecs(now)) IrqPriorities();     // codecs aansluiten als de synth aan is, loslaten als hij uit gaat
    Heartbeat(now);
  }
}
