// GENERATED door tools/gen_board.py uit board.json - niet met de hand bewerken
#pragma once
#include <stdint.h>

#define DIREK_BOARD_ID "seed"
#define DIREK_NADC 2
#define DIREK_NDAC 2

namespace direk { namespace board {
static constexpr uint32_t kRates[] = {48000};
static constexpr uint16_t kBlockMin = 48, kBlockMax = 48;
static constexpr uint8_t kReserved[] = {13, 14};       // pinnen die de firmware zelf gebruikt
// de hele beschrijving, voor de app (Engine::setBoard)
static constexpr char kJson[] = R"board({"id":"seed","name":"Daisy Seed","module":"Daisy Seed","audio":{"in":[{"count":2,"coupling":"ac","label":"Seed"}],"out":[{"count":2,"coupling":"ac","label":"Seed"}],"rates":[48000],"blocks":[48,48]},"reserved":{"MIDI":[13,14]},"features":["midi","save"],"pins":{"legs":[1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,22,23,24,25,26,27,28,29,30,31,32,33,34,35,36,37],"analog_in":[15,16,17,18,19,20,21,22,23,24,25,28],"analog_out":[23,22]}})board";
} }
