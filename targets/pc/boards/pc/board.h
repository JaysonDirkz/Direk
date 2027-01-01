// GENERATED door tools/gen_board.py uit board.json - niet met de hand bewerken
#pragma once
#include <stdint.h>

#define DIREK_BOARD_ID "pc"
#define DIREK_NADC 2
#define DIREK_NDAC 2

namespace direk { namespace board {
static constexpr uint32_t kRates[] = {48000};
static constexpr uint16_t kBlockMin = 8, kBlockMax = 128;
// geen pinnen in gebruik door de firmware
// de hele beschrijving, voor de app (Engine::setBoard)
static constexpr char kJson[] = R"board({"id":"pc","name":"Deze computer","audio":{"in":[{"count":2,"coupling":"ac","label":"Microfoon"}],"out":[{"count":2,"coupling":"ac","label":"Luidspreker"}],"rates":[48000],"blocks":[8,128]},"features":[],"reserved":{}})board";
} }
