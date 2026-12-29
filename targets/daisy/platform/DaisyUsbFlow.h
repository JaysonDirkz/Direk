// USB-ontvangst op de Daisy even stilzetten (STM32H7, gewone libDaisy, de interne USB-poort); alleen een header.
//
// libDaisy zet het endpoint al klaar voor het volgende pakket voordat het de ontvangstcallback aanroept, dus de pc wordt nooit
// afgeremd. Host::rx() vraagt daarom via deze functie om te wachten als zijn ring bijna vol is: het endpoint antwoordt dan NAK en
// de pc biedt het pakket later opnieuw aan. Er kunnen nog pakketten onderweg zijn in de FIFO van de USB-kern (512 bytes); Host
// houdt daar ruimte voor vrij.
//
// Gebruik:  host.setRxHold(direk::daisyUsbHold);
#pragma once
#include "daisy_seed.h"

namespace direk {

// EP1 OUT is het data-endpoint van libDaisy's CDC. De bits SNAK/CNAK zijn alleen-schrijven; de USB-interrupt schrijft hetzelfde
// register, dus die staat er even uit.
inline void daisyUsbHold(bool hold) {
  USB_OTG_OUTEndpointTypeDef* const ep =
      (USB_OTG_OUTEndpointTypeDef*)(USB_OTG_FS_PERIPH_BASE + USB_OTG_OUT_ENDPOINT_BASE + 1 * USB_OTG_EP_REG_SIZE);
  const bool on = NVIC_GetEnableIRQ(OTG_FS_IRQn) != 0;
  NVIC_DisableIRQ(OTG_FS_IRQn);
  __DSB(); __ISB();
  ep->DOEPCTL |= hold ? USB_OTG_DOEPCTL_SNAK : USB_OTG_DOEPCTL_CNAK;
  if (on) NVIC_EnableIRQ(OTG_FS_IRQn);
}

}  // namespace direk
