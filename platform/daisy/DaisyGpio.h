// De pinnen van een Daisy Seed voor digital.in/out en analog.in/out: een direk::GpioPort op libDaisy (GPIO, AdcHandle, DacHandle).
// Alleen een header; de kern van Direk gebruikt dit bestand niet.
//
//   digitaal     D0..D30, met of zonder pull-up/pull-down; lezen en zetten is een registeractie
//   analoog in   A0..A11 (= D15..D25 en D28), 0..3,3 V: de ADC loopt door via DMA, analogIn() leest alleen de laatste meting
//   analoog uit  0 = DAC OUT 1 (D23/A8), 1 = DAC OUT 2 (D22/A7), 12 bit, 0..3,3 V
//
// Gebruik (voor store.begin(), zodat de bewaarde patch zijn pinnen krijgt):
//   static direk::DaisyGpio gpio;
//   gpio.reserve(13); gpio.reserve(14);        // pinnen die de firmware zelf gebruikt (hier de UART van MIDI)
//   graph.setGpio(&gpio);
// Gebruikt je firmware de ADC of de DAC van de chip zelf, reserveer dan alle pinnen daarvan (15..25 en 28). Eigenaars: setup() draait in de
// hoofdlus, de rest in de audio-interrupt. setup() laat bij een andere set analoge ingangen de ADC opnieuw kalibreren (een paar ms); zolang
// houdt analogIn() de vorige waarde.
// LET OP: nog niet op echte hardware getest.
#pragma once
#include <stdint.h>
#include <string.h>

#include "daisy_seed.h"
#include "Engine.h"

namespace direk {

class DaisyGpio : public GpioPort {
 public:
  void reserve(uint8_t pin) { if (pin < DIREK_NGPIO) free_ &= ~(1u << pin); }

  uint32_t digitalPins() override { return free_; }
  uint16_t analogIns() override {
    uint16_t m = 0;
    for (uint8_t k = 0; k < DIREK_NAIN; k++) if (free_ >> ainPin(k) & 1u) m |= (uint16_t)(1u << k);
    return m;
  }
  uint8_t analogOuts() override { return (uint8_t)((free_ >> 23 & 1u) | (free_ >> 22 & 1u) << 1); }

  void setup(const GpioUse& use) override {
    const GpioUse old = use_;
    // eerst loslaten: een pin kan van soort wisselen (digitaal, analoog)
    for (uint8_t p = 0; p < DIREK_NGPIO; p++)
      if (old.digital[p] && old.digital[p] != use.digital[p]) { mode_[p] = GpioUse::kFree; release(p); }
    if (old.ain != use.ain) {
      adcOn_ = false;                                     // analogIn() houdt nu de vorige waarde
      barrier();
      if (old.ain) hw_.Stop();
      for (uint8_t k = 0; k < DIREK_NAIN; k++) if ((old.ain & ~use.ain) >> k & 1u) { release(ainPin(k)); last_[k] = 0.0f; }
    }
    for (uint8_t k = 0; k < DIREK_NAOUT; k++)
      if ((old.aout & ~use.aout) >> k & 1u) {
        dacOn_ &= (uint8_t)~(1u << k);
        barrier();
        CLEAR_BIT(DAC1->CR, k ? DAC_CR_EN2 : DAC_CR_EN1);
        release(k ? 22 : 23);
      }
    for (uint8_t p = 0; p < DIREK_NGPIO; p++) {
      const uint8_t m = use.digital[p];
      if (!m || m == old.digital[p]) continue;
      using daisy::GPIO;
      if (m == GpioUse::kOut) gpio_[p].Init(pin(p), GPIO::Mode::OUTPUT);
      else gpio_[p].Init(pin(p), GPIO::Mode::INPUT, m == GpioUse::kInUp ? GPIO::Pull::PULLUP : m == GpioUse::kInDown ? GPIO::Pull::PULLDOWN : GPIO::Pull::NOPULL);
      barrier();
      mode_[p] = m;
    }
    if (old.ain != use.ain && use.ain) {
      daisy::AdcChannelConfig cfg[DIREK_NAIN];
      uint8_t n = 0;
      for (uint8_t k = 0; k < DIREK_NAIN; k++) n = (uint8_t)(n + (use.ain >> k & 1u));
      // Lang genoeg meten dat de DMA niet te vaak onderbreekt (na elke ronde), kort genoeg voor een ronde per ms.
      const auto speed = n <= 3 ? daisy::AdcChannelConfig::SPEED_387CYCLES_5 : daisy::AdcChannelConfig::SPEED_64CYCLES_5;
      n = 0;
      for (uint8_t k = 0; k < DIREK_NAIN; k++) if (use.ain >> k & 1u) { cfg[n].InitSingle(pin(ainPin(k)), speed); slot_[k] = n++; }
      hw_.Init(cfg, n);
      hw_.Start();
      daisy::System::Delay(1);                            // de eerste ronde
      barrier();
      adcOn_ = true;
    }
    if (use.aout & ~old.aout) {
      for (uint8_t k = 0; k < DIREK_NAOUT; k++) if (use.aout >> k & 1u) gpio_[k ? 22 : 23].Init(pin(k ? 22 : 23), daisy::GPIO::Mode::ANALOG);
      daisy::DacHandle::Config c;
      c.target_samplerate = 0;
      c.chn = use.aout == 3 ? daisy::DacHandle::Channel::BOTH : use.aout == 2 ? daisy::DacHandle::Channel::TWO : daisy::DacHandle::Channel::ONE;
      c.mode = daisy::DacHandle::Mode::POLLING;
      c.bitdepth = daisy::DacHandle::BitDepth::BITS_12;
      c.buff_state = daisy::DacHandle::BufferState::ENABLED;
      const uint8_t was = dacOn_;
      dacOn_ = 0;
      barrier();
      dac_.Init(c);
      barrier();
      dacOn_ = (uint8_t)(was | use.aout);
    }
    use_ = use;
  }

  bool digitalIn(uint8_t p) override { return mode_[p] != GpioUse::kFree && gpio_[p].Read(); }
  void digitalOut(uint8_t p, bool high) override { if (mode_[p] == GpioUse::kOut) gpio_[p].Write(high); }
  float analogIn(uint8_t k) override {
    if (adcOn_ && (use_.ain >> k & 1u)) last_[k] = hw_.GetFloat(slot_[k]);
    return last_[k];
  }
  void analogOut(uint8_t k, float v) override {
    if (dacOn_ >> k & 1u) dac_.WriteValue(k ? daisy::DacHandle::Channel::TWO : daisy::DacHandle::Channel::ONE, (uint16_t)(v * 4095.0f + 0.5f));
  }

 private:
  static void barrier() { __DMB(); }
  static uint8_t ainPin(uint8_t k) { return k < 11 ? (uint8_t)(15 + k) : 28; }
  static daisy::Pin pin(uint8_t p) {
    using namespace daisy::seed;
    static constexpr daisy::Pin all[DIREK_NGPIO] = {D0, D1, D2, D3, D4, D5, D6, D7, D8, D9, D10, D11, D12, D13, D14, D15,
                                                    D16, D17, D18, D19, D20, D21, D22, D23, D24, D25, D26, D27, D28, D29, D30};
    return all[p];
  }
  void release(uint8_t p) { gpio_[p].Init(pin(p), daisy::GPIO::Mode::ANALOG); }   // los: geen uitgang, geen pull, geen ingangsbuffer

  daisy::GPIO gpio_[DIREK_NGPIO];
  daisy::AdcHandle hw_;
  daisy::DacHandle dac_;
  GpioUse use_ = {};
  uint32_t free_ = (1u << DIREK_NGPIO) - 1u;
  volatile uint8_t mode_[DIREK_NGPIO] = {};
  volatile bool adcOn_ = false;
  volatile uint8_t dacOn_ = 0;
  uint8_t slot_[DIREK_NAIN] = {};
  float last_[DIREK_NAIN] = {};
};

}  // namespace direk
