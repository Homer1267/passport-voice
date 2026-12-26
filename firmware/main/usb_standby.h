#pragma once

#include <stdbool.h>

// Keep ESP32-C3 USB Serial/JTAG powered while an active host holds the bus,
// with a short grace window for SOF gaps. Unplugging releases the locks so
// battery standby can return to automatic light sleep.
void usb_standby_init(void);

// Returns true when the USB Serial/JTAG host connection is currently attached.
bool usb_standby_is_attached(void);
