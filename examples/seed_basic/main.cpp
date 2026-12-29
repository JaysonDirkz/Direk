// Voorbeeld: Engine in een libDaisy-project (Daisy Seed).
//   - audio: 2 ingangen/2 uitgangen van de codec naar graph-kanaal 0/1; kanalen 2..9 zijn voor jouw eigen hardware
//   - patchen: de node-editor op de PC praat via de USB-poort (CDC, de gewone Micro-USB van de Seed)
//   - MIDI: UART-MIDI (rx = D14, tx = D13 op de Seed) gaat door de graph; learn werkt vanuit de editor (toets L)
//   - pinnen: digital.in/out (D0..D30) en analog.in/out, behalve wat hier in gebruik is (D13 en D14 voor MIDI)
//   - bewaren: de graph blijft na uitzetten bewaard in de QSPI-flash
// Het werk rond de graph doen direk::Host en direk::FlashStore (core/Host.h, zonder libDaisy); hier staan alleen de
// aansluitingen op libDaisy.
//
// LET OP: dit voorbeeld is niet op echte hardware getest; de API-namen van libDaisy kunnen per versie verschillen. De
// bibliotheek zelf (core/) is onafhankelijk van libDaisy en wel op de PC getest. projects/seed_mch_node in de
// DaisyMultichannel-repository is de geteste firmware met dezelfde Host, FlashStore en DaisyMidiUart.
#include "daisy_seed.h"
#include "Engine.h"
#include "Host.h"
#include "DaisyAudioTime.h"  // platform/daisy: de hele audio-interrupt meten
#include "DaisyGpio.h"       // platform/daisy: digital.in/out en analog.in/out
#include "DaisyMidiUart.h"   // platform/daisy: UART-MIDI per audioblok
#include "DaisyUsbFlow.h"

using namespace daisy;

static DaisySeed hw;
static direk::DaisyMidiUart midi;
static direk::DaisyGpio gpio;
static direk::Engine graph;
static direk::Host host(graph);

// ---- USB-CDC ----------------------------------------------------------------------------------------------------------
static void UsbRx(uint8_t* buf, uint32_t* len) { host.rx(buf, *len); }   // interrupt: alleen in de ring van de Host

static bool UsbWrite(const uint8_t* data, size_t len, void*) {
  // libDaisy: TransmitInternal geeft Result::OK als de bytes in de verzendbuffer staan; anders is USB bezig -> de kern probeert opnieuw.
  return hw.usb_handle.TransmitInternal(const_cast<uint8_t*>(data), len) == UsbHandle::Result::OK;
}

// ---- opslaan in de QSPI-flash -----------------------------------------------------------------------------------------
struct Qspi : direk::Flash {
  bool read(uint32_t off, uint8_t* dst, uint32_t n) override {
    uint8_t* p = (uint8_t*)hw.qspi.GetData(off);
    dsy_dma_invalidate_cache_for_buffer(p, n);
    memcpy(dst, p, n);
    return true;
  }
  bool erase(uint32_t off) override { return hw.qspi.EraseSector(off) == QSPIHandle::Result::OK; }
  bool write(uint32_t off, const uint8_t* src, uint32_t n) override {
    return hw.qspi.Write(off, n, const_cast<uint8_t*>(src)) == QSPIHandle::Result::OK;
  }
};
static Qspi qspi;
static direk::FlashStore<4096> store(qspi, 0);     // QSPI-sectoren van 4 kB; de bootloader gebruikt de QSPI pas vanaf 256 kB

// ---- audio ---------------------------------------------------------------------------------------------------------------
static constexpr size_t kBlock = 48;
static float extraOut[direk::kAudioOut][kBlock];   // uitgangen 2..9: hier eindigen ze (sluit je eigen DAC/codec hier op aan)

static void AudioCallback(AudioHandle::InputBuffer in, AudioHandle::OutputBuffer out, size_t size) {
  const float* inp[direk::kAudioIn] = {in[0], in[1]};   // ingangen 2..9: nullptr = stilte (of jouw eigen ADC-buffers)
  float* outp[direk::kAudioOut];
  for (int c = 0; c < direk::kAudioOut; c++) outp[c] = extraOut[c];
  outp[0] = out[0];
  outp[1] = out[1];
  host.audio(inp, outp, size);                  // MIDI in, het blok (cpu-meting, overbelastingsmodi uit de editor), MIDI uit
}

static uint32_t Ticks() { return System::GetTick(); }

int main() {
  hw.Init();
  hw.SetAudioBlockSize(kBlock);

  graph.init(hw.AudioSampleRate());
  host.setWriter(UsbWrite);
  host.setRxHold(direk::daisyUsbHold);          // ring bijna vol: de pc laten wachten
  host.setClock(Ticks, System::GetTickFreq() / 1000000);
  midi.Init(UartHandler::Config::Peripheral::USART_1, seed::D13, seed::D14);   // tx, rx
  host.setMidi(&midi);
  gpio.reserve(13); gpio.reserve(14);           // de UART van MIDI
  graph.setGpio(&gpio);
  store.begin(graph);                           // de bewaarde patch terugladen (voor de audio start)

  hw.usb_handle.Init(UsbHandle::FS_INTERNAL);
  System::Delay(500);
  hw.usb_handle.SetReceiveCallback(UsbRx, UsbHandle::FS_INTERNAL);

  direk::DaisyAudioTime::begin(host, Ticks);    // cpu-meting met libDaisy's werk eromheen (alleen bij een app in het SRAM)
  hw.StartAudio(AudioCallback);

  for (;;) host.loop(System::GetNow());          // editor: feed, poll (waarden, dump, opslaan in stappen, statistieken)
}
