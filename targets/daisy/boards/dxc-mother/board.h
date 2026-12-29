// GENERATED door tools/gen_board.py uit board.json - niet met de hand bewerken
#pragma once
#include <stdint.h>

#define DIREK_BOARD_ID "dxc-mother"
#define DIREK_NADC 10
#define DIREK_NDAC 10

namespace direk { namespace board {
static constexpr uint32_t kRates[] = {16000, 32000, 48000, 96000};
static constexpr uint16_t kBlockMin = 8, kBlockMax = 128;
static constexpr uint8_t kReserved[] = {5, 6, 11, 12, 24, 25, 26, 27, 28};       // pinnen die de firmware zelf gebruikt
// de hele beschrijving, voor de app (Engine::setBoard)
static constexpr char kJson[] = R"board({"id":"dxc-mother","name":"DXC Mother","module":"Daisy Seed","audio":{"in":[{"count":2,"coupling":"ac","label":"Seed"},{"count":8,"coupling":"dc","label":"Mother"}],"out":[{"count":2,"coupling":"ac","label":"Seed"},{"count":8,"coupling":"dc","label":"Mother"}],"rates":[16000,32000,48000,96000],"blocks":[8,128]},"reserved":{"MIDI":[5,6],"I2C naar de codecs":[11,12],"audio naar de codecs":[24,25,26,27,28]},"features":["midi","usb_audio","save","update"],"pins":{"legs":[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37],"analog_in":[15,16,17,18,19,20,21,22,23,24,25,28],"analog_out":[23,22]}})board";
} }
