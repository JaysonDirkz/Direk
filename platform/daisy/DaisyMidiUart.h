// UART-MIDI voor direk::Host op een Daisy (STM32H7, libDaisy): een direk::MidiPort, zodat MIDI per audioblok loopt.
// Alleen de gewone libDaisy (UartHandler) en de UART-registers; alleen een header.
//
//   ontvangen: DMA in een cirkelbuffer; bij een stilte op de lijn (of een halfvolle buffer) zet libDaisy's callback de bytes in
//              een ring. read() (de audio-callback) haalt ze eruit. Een ontvangstfout (framing/ruis/overrun, bijv. een kabel in-
//              of uitpluggen) zet de DMA-ontvangst in libDaisy stil. Blijft die een paar ms stil (libDaisy herstart hem niet zelf),
//              dan start read() hem opnieuw, met de UART- en DMA-interrupt even uit: zo loopt dat nooit door een afbreken of
//              herstart van libDaisy zelf heen.
//   verzenden: write() zet bytes in een ring, flush() schuift ze zonder wachten in de 16-byte FIFO van de UART. MIDI haalt
//              ~3 bytes per ms, dus een keer per blok (1 ms) houdt de lijn vol. Zo wacht de audio-callback nooit.
// Eigenaars: de UART-interrupt schrijft de ontvangstring; read/room/write/flush horen allemaal in een context (de audio-callback;
// voor de audio start mag het ook in main, bijv. een opstartbericht).
//
// Gebruik:
//   static direk::DaisyMidiUart midiPort;
//   midiPort.Init(UartHandler::Config::Peripheral::UART_5, seed::D6, seed::D5);   // tx, rx
//   host.setMidi(&midiPort);
// Er kan maar een DaisyMidiUart zijn (een DMA-buffer). de kern van Direk gebruikt dit bestand niet: alleen voor Daisy-firmware.
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "daisy_seed.h"
#include "Host.h"

namespace direk {

class DaisyMidiUart : public MidiPort {
 public:
  bool Init(daisy::UartHandler::Config::Peripheral periph, daisy::Pin tx, daisy::Pin rx) {
    daisy::UartHandler::Config c;
    c.periph = periph;
    c.pin_config.tx = tx;
    c.pin_config.rx = rx;
    c.mode = daisy::UartHandler::Config::Mode::TX_RX;
    c.baudrate = 31250;
    if (uart_.Init(c) != daisy::UartHandler::Result::OK) return false;
    static USART_TypeDef* const regs[] = {USART1, USART2, USART3, UART4, UART5, USART6, UART7, UART8, LPUART1};
    static const IRQn_Type irqs[] = {USART1_IRQn, USART2_IRQn, USART3_IRQn, UART4_IRQn, UART5_IRQn, USART6_IRQn, UART7_IRQn,
                                     UART8_IRQn, LPUART1_IRQn};
    r_ = regs[(int)periph];
    irq_ = irqs[(int)periph];
    return listen();
  }

  size_t read(uint8_t* buf, size_t cap) override {
    // ontvangst stil (na een ontvangstfout)? libDaisy's DMA-stroom voor UART-ontvangst is DMA1_Stream5
    const bool dead = r_ && (!(r_->CR3 & USART_CR3_DMAR) || !(r_->CR1 & USART_CR1_FIFOEN) || !(DMA1_Stream5->CR & DMA_SxCR_EN));
    deadRun_ = dead ? deadRun_ + 1 : 0;
    if (deadRun_ >= 3) {                                      // 3 keer op rij (3 blokken): libDaisy is er zelf niet mee bezig
      NVIC_DisableIRQ(irq_);
      NVIC_DisableIRQ(DMA1_Stream5_IRQn);
      uart_.DmaListenStop();
      listen();
      NVIC_EnableIRQ(DMA1_Stream5_IRQn);
      NVIC_EnableIRQ(irq_);
      deadRun_ = 0;
      restarts++;
    }
    size_t n = 0;
    while (n < cap && rxR_ != rxW_) { buf[n++] = rx_[rxR_]; rxR_ = (uint16_t)((rxR_ + 1) % kRing); }
    return n;
  }
  size_t room() override { return kRing - 1 - (size_t)((txW_ - txR_ + kRing) % kRing); }
  void write(const uint8_t* buf, size_t n) override {
    for (size_t i = 0; i < n; i++) { tx_[txW_] = buf[i]; txW_ = (uint16_t)((txW_ + 1) % kRing); }
  }
  void flush() override {
    if (!r_) return;
    while ((r_->ISR & USART_ISR_TXE_TXFNF) && txR_ != txW_) { r_->TDR = tx_[txR_]; txR_ = (uint16_t)((txR_ + 1) % kRing); }
  }

  volatile uint32_t restarts = 0;     // zo vaak is de ontvangst na een fout opnieuw gestart
  volatile uint32_t dropped = 0;      // ontvangen bytes die niet meer in de ring pasten

 private:
  static constexpr uint16_t kRing = 1024;

  bool listen() {
    // FIFO aan (16 bytes per richting): mag alleen veranderen als de UART uit staat (UE = 0)
    r_->CR1 &= ~USART_CR1_UE;
    r_->CR1 |= USART_CR1_FIFOEN;
    r_->CR1 |= USART_CR1_UE;
    return uart_.DmaListenStart(dmaBuf(), kDma, OnRx, this) == daisy::UartHandler::Result::OK;
  }
  static uint8_t* dmaBuf() {
    static uint8_t DMA_BUFFER_MEM_SECTION buf[kDma];   // DMA-buffers niet in het DTCM; deze sectie is niet gecachet
    return buf;
  }
  static void OnRx(uint8_t* data, size_t n, void* self, daisy::UartHandler::Result res) {
    if (res != daisy::UartHandler::Result::OK) return;
    DaisyMidiUart* p = static_cast<DaisyMidiUart*>(self);
    for (size_t i = 0; i < n; i++) {
      const uint16_t w = p->rxW_, nw = (uint16_t)((w + 1) % kRing);
      if (nw == p->rxR_) { p->dropped = p->dropped + (uint32_t)(n - i); return; }
      p->rx_[w] = data[i];
      p->rxW_ = nw;
    }
  }
  static constexpr size_t kDma = 256;

  daisy::UartHandler uart_;
  USART_TypeDef* r_ = nullptr;
  IRQn_Type irq_ = UART5_IRQn;
  uint8_t deadRun_ = 0;
  uint8_t rx_[kRing], tx_[kRing];
  volatile uint16_t rxW_ = 0, rxR_ = 0;
  uint16_t txW_ = 0, txR_ = 0;
};

}  // namespace direk
