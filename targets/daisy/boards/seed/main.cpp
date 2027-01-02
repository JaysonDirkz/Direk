// Direk op een losse Daisy Seed (2 in, 2 uit, UART-MIDI, USB-audio), met de gewone libDaisy. Ook het voorbeeld voor een eigen bord: kopieer deze map, en
// zet in board.json wat jouw hardware heeft (zie BORDEN.md). Alles wat elke Daisy hetzelfde doet staat in ../../platform/DaisyApp.h.
#include "DaisyApp.h"

using namespace daisy;

static DaisySeed hw;
// Verhoog de versie bij elke firmware die je uitgeeft: de app biedt alleen een hogere aan. Het bord moet gelijk blijven.
static const direk::FirmwareId kFirmware = {DIREK_FIRMWARE_MAGIC, 12, DIREK_BOARD_ID};
static direk::DaisyApp app(hw, kFirmware);

int main() {
  hw.Init(true);                                 // 480 MHz
  app.midi(UartHandler::Config::Peripheral::USART_1, seed::D13, seed::D14);   // tx, rx
  // De codec van de Seed 1.1 (WM8731) kan met de klok van libDaisy geen 96 kHz. 192 kHz kan alleen de Seed3.
  app.run(hw.CheckBoardVersion() == DaisySeed::BoardVersion::DAISY_SEED_1_1 ? 48000 : 0);
}
