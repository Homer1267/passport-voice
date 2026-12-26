#pragma once

#include "esp_err.h"
#include <stdbool.h>

// Starts the Passport Voice BLE peripheral and its NimBLE host task.
esp_err_t vokie_ble_start(void);

// Returns true only after the host subscribed to Control and Audio.
bool vokie_ble_ready(void);

// Reports battery percentage/voltage and charging status to the connected host.
// Backward compatible: older hosts simply ignore unknown control types.
void vokie_ble_report_battery(int soc, int mv, bool charging, bool usb);
