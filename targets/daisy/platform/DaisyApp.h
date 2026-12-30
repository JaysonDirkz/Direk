// Een hele Direk-firmware voor een Daisy (STM32H7, app in het SRAM): audio met de keuzes uit de editor, USB met USB-audio, MIDI, pinnen, de patch
// bewaren, en nieuwe firmware uit de app. Alleen een header; neem hem op in main.cpp. Een bord met niets bijzonders is dan:
//
//   static daisy::DaisySeed hw;
//   static const direk::FirmwareId kFirmware = {DIREK_FIRMWARE_MAGIC, 1, DIREK_BOARD_ID};
//   static direk::DaisyApp app(hw, kFirmware);
//   int main() {
//     hw.Init(true);                                                          // 480 MHz
//     app.midi(daisy::UartHandler::Config::Peripheral::USART_1, daisy::seed::D13, daisy::seed::D14);   // tx, rx
//     app.run();
//   }
//
// Kanalen, samplerates, blokken en bezette pinnen komen uit board.h (board.json). Heeft het bord eigen codecs of werk in de hoofdlus, maak dan een klasse
// van DaisyApp en vul changeAudio(), startAudio() en loop() in: zie boards/dxc-mother. Er kan maar een DaisyApp zijn.
// Iets heel anders nodig? De losse stukken (DaisyFirmware.h, DaisyUsb.h, ...) en core/Host.h werken ook zonder deze klasse.
#pragma once
#include "daisy_seed.h"
#include "Engine.h"
#include "Host.h"
#include "Update.h"
#include "DaisyAudioTime.h"
#include "DaisyFirmware.h"
#include "DaisyGpio.h"
#include "DaisyMemory.h"
#include "DaisyMidiUart.h"
#include "DaisyUsb.h"
#include "DaisyUsbFlow.h"

namespace direk {

class DaisyApp {
 public:
  // Hiermee begint een lege Daisy; daarna telt wat er bij de patch bewaard is.
  static constexpr uint32_t kSampleRate = 48000;
  static constexpr uint16_t kBlock = 48;

  DaisyApp(daisy::DaisySeed& seed, const FirmwareId& id)
      : seed_(seed), host_(graph_, hostBuffers()), qspi_(seed.qspi), store_(qspi_, 0, sectors()),
        updater_(qspi_, id, firmwareRam(), kAppMax, sectors() + 4096, kAppAt, kAppAt, [] { NVIC_SystemReset(); }) { self() = this; }

  // Voor run(), na Init() van het bord. hello: bytes die meteen de MIDI-uitgang op gaan.
  bool midi(daisy::UartHandler::Config::Peripheral uart, daisy::Pin tx, daisy::Pin rx, const uint8_t* hello = nullptr, size_t n = 0) {
    host_.setMidi(&midi_);
    if (!midi_.Init(uart, tx, rx)) return false;
    if (n) { midi_.write(hello, n); midi_.flush(); }
    return true;
  }

  // maxRate: hogere samplerates uit board.json niet aanbieden, voor een uitvoering van het bord die minder kan (0 = alles)
  [[noreturn]] void run(uint32_t maxRate = 0) {
    graph_.init((float)kSampleRate);
    host_.setWriter(usbWrite);
    host_.setRxHold(daisyUsbHold);               // ring bijna vol: de pc laten wachten
    host_.setClock(ticks, daisy::System::GetTickFreq() / 1000000);
    profiler_.begin(graph_);
    uint8_t rates = 0;                           // (ze staan in board.json van laag naar hoog)
    for (uint32_t r : board::kRates) if (!maxRate || r <= maxRate) rates++;
    host_.setAudioModes([](uint32_t rate, uint16_t block) { self()->start(rate, block); }, board::kRates, rates, board::kBlockMin, board::kBlockMax, kSampleRate, kBlock);
    host_.setUsbAudio(DaisyUsb::kAudio);
    for (uint8_t p : board::kReserved) gpio_.reserve(p);
    graph_.setGpio(&gpio_);                      // voor store_.begin: de bewaarde patch stelt zijn pinnen meteen in
    graph_.setBoard(board::kJson, sizeof board::kJson - 1);
    store_.begin(graph_);                        // de bewaarde patch, voor de audio start
    updater_.begin(graph_);
    uint32_t rate = kSampleRate;
    uint16_t block = kBlock;
    graph_.takeAudio(&rate, &block);             // de keuze die bij die patch hoort

    DaisyAudioTime::begin(host_, ticks);         // cpu-meting over de hele audio-interrupt, ook libDaisy's omzetting
    start(rate, block);                          // eerst de audio: die hoeft niet op USB te wachten
    DaisyUsb::begin();                           // seriele poort voor de editor, en de USB-audio van de patch
    daisy::System::Delay(500);
    seed_.usb_handle.SetReceiveCallback(usbRx, daisy::UsbHandle::FS_INTERNAL);
    daisyIrqPriorities();                        // nog eens: de USB-init zet OTG_FS zelf

    for (bool led = false;;) {
      const uint32_t now = daisy::System::GetNow();
      host_.loop(now);                           // editor: feed, poll (waarden, dump, opslaan, statistieken)
      updater_.loop(now);                        // nieuwe firmware ontvangen en in de flash zetten
      DaisyUsb::loop(now);                       // na een andere USB-audio: opnieuw aanmelden
      loop(now);
      if (led != (now / 500 & 1)) seed_.SetLed(led = !led);      // hartslag: 1 Hz
    }
  }

 protected:
  // ---- wat een bord anders kan doen ----
  // Met de audio stil: samplerate en blokgrootte van alle codecs
  virtual void changeAudio(daisy::SaiHandle::Config::SampleRate rate, uint16_t block) {
    seed_.SetAudioSampleRate(rate);
    seed_.SetAudioBlockSize(block);
  }
  virtual void startAudio(daisy::AudioHandle::AudioCallback cb) { seed_.StartAudio(cb); }
  // Elke ronde van de hoofdlus. Begint het bord hier de audio opnieuw, dan daarna daisyIrqPriorities()
  virtual void loop(uint32_t now) { (void)now; }

 private:
  // QSPI: vanaf 0 twee vakken voor de patch, vanaf 256 kB het programma (daar zoekt de bootloader het)
  static constexpr uint32_t kAppAt = 256 * 1024, kAppMax = 480 * 1024;     // de app draait uit het SRAM en kan niet groter zijn
  static_assert(2 * FlashStore<4096>::kSlot <= kAppAt, "de vakken passen voor de app in de QSPI");

  static DaisyApp*& self() { static DaisyApp* p = nullptr; return p; }
  static uint8_t* firmwareRam() { static uint8_t DSY_SDRAM_BSS ram[kAppMax]; return ram; }
  static HostBuffers& hostBuffers() { static HostBuffers DIREK_D2_BSS b; return b; }
  static uint8_t* sectors() { static uint8_t DSY_SDRAM_BSS buf[2 * 4096]; return buf; }     // een voor de patch, een voor nieuwe firmware
  static uint32_t ticks() { return daisy::System::GetTick(); }

  static void usbRx(uint8_t* buf, uint32_t* len) {                // interrupt
    daisyUsbCommands(buf, *len);                                  // `make flash`
    self()->host_.rx(buf, *len);
  }
  static bool usbWrite(const uint8_t* data, size_t len, void*) {  // false: USB is bezig, de graph probeert het later opnieuw
    return DaisyUsb::write(self()->seed_.usb_handle, data, len);
  }

  // De kanalen van het bord, en daarna de 8 van USB-audio
  static void audio(daisy::AudioHandle::InputBuffer in, daisy::AudioHandle::OutputBuffer out, size_t size) {
    const float* i[kAllIn];
    float* o[kAllOut];
    for (int c = 0; c < kAudioIn; c++) i[c] = in[c];
    for (int c = 0; c < kAudioOut; c++) o[c] = out[c];
    DaisyUsbAudio::begin(i + kAudioIn, o + kAudioOut, size);
    self()->host_.audio(i, o, size);             // MIDI in, het blok (overbelastingsmodi, cpu-meting), MIDI uit
    DaisyUsbAudio::end(size);
  }

  // Audio (opnieuw) starten: bij het opstarten, en als de editor een andere samplerate, blokgrootte of USB-audio kiest
  void start(uint32_t rate, uint16_t block) {
    seed_.StopAudio();
    DaisyUsb::setAudio(graph_.usbIn(), graph_.usbOut(), rate, block);   // zet ook de klok van de codecs, dus eerst stil
    changeAudio(daisySampleRate(rate), block);
    host_.setAudio(rate, block);
    daisyIrqPriorities();                        // voor de audio start; het omzetten zet ze terug
    startAudio(audio);
  }

  daisy::DaisySeed& seed_;
  Engine graph_;
  Host host_;
  DaisyMidiUart midi_;
  DaisyGpio gpio_;
  DaisyProfiler profiler_;                       // 'cpu per box' in de editor
  DaisyFlash qspi_;
  FlashStore<4096> store_;
  Updater<4096> updater_;
};

}  // namespace direk
