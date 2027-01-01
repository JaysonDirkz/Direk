// Direk op een Daisy Seed met het DXC Mother-board (10 in, 10 uit, UART-MIDI, USB-audio). Hier staat alleen wat bij deze hardware hoort: de codecs
// (libDaisy-fork, daisy_dxc_mother.h) en de MIDI-pinnen. De rest doet ../../platform/DaisyApp.h.
// Kanalen, samplerates, blokken en bezette pinnen staan in board.json (tools/gen_board.py maakt er board.h van). 192 kHz kan niet: de DAC van
// het DXC Mother-board neemt dan maar 4 kanalen per datalijn aan, en alle 8 zitten op een lijn.
#include "daisy_dxc_mother.h"
#include "DaisyApp.h"

using namespace daisy;

static DaisyDxcMother hw;
// Verhoog de versie bij elke firmware die je uitgeeft: de app biedt alleen een hogere aan. Het bord moet gelijk blijven.
static const direk::FirmwareId kFirmware = {DIREK_FIRMWARE_MAGIC, 11, DIREK_BOARD_ID};

// Audiokanaal 0..1 = codec van de Seed, 2..9 = DXC Mother
struct App : direk::DaisyApp {
  App() : DaisyApp(hw.seed, kFirmware) {}
  void changeAudio(SaiHandle::Config::SampleRate rate, uint16_t block) override { hw.ChangeAudio(rate, block); }   // zet ook de codecs om
  void startAudio(AudioHandle::AudioCallback cb) override { hw.StartAudio(cb); }
  void loop(uint32_t now) override {
    if (hw.PollCodecs(now)) direk::daisyIrqPriorities();     // codecs aansluiten als de synth aan is, loslaten als hij uit gaat
  }
};
static App app;

int main() {
  hw.Init(true);                                 // 480 MHz
  static const uint8_t hello[] = {0xF0, 'D', 'X', 'C', 'i', 'n', 'i', 't', 0xF7};
  app.midi(UartHandler::Config::Peripheral::UART_5, seed::D6, seed::D5, hello, sizeof hello);   // tx, rx
  app.run();
}
