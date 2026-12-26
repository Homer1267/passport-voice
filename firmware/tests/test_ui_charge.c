#include <assert.h>
#include <stdio.h>

#include "ui_charge.h"

int main(void)
{
    ui_charge_detector_t d;
    ui_charge_detector_init(&d);

    // 1. Battery discharge baseline does not trigger charging.
    assert(!ui_charge_detector_update(&d, 70, 3850, false));
    assert(!d.charging && !d.full);
    assert(!ui_charge_detector_update(&d, 70, 3840, false));
    assert(!d.charging);

    // 2. USB attach immediately flags charging; unplug clears immediately even on tiny -5mV drop.
    assert(ui_charge_detector_update(&d, 70, 3845, true));
    assert(d.charging && !d.full);
    assert(!ui_charge_detector_update(&d, 100, 4205, true));
    assert(d.charging && d.full);
    assert(ui_charge_detector_update(&d, 100, 4200, false));
    assert(!d.charging && !d.full);

    // 3. Post-recording IR rebound (+40mV spike, +24mV over 2 polls, +1% SOC jitter) stays false.
    ui_charge_detector_init(&d);
    assert(!ui_charge_detector_update(&d, 90, 4020, false));
    assert(!ui_charge_detector_update(&d, 90, 4060, false));
    assert(!d.charging);
    // Reset baseline and check 2-step +24mV rebound + 1% SOC jitter
    assert(!ui_charge_detector_update(&d, 90, 4050, false));
    assert(!ui_charge_detector_update(&d, 90, 4062, false));
    assert(!ui_charge_detector_update(&d, 91, 4074, false));
    assert(!d.charging);

    // 4. Booting at resting full battery (99% / 4190mV) without USB does NOT claim charging.
    ui_charge_detector_init(&d);
    assert(!ui_charge_detector_update(&d, 99, 4190, false));
    assert(!d.charging && !d.full);

    // 5. Dumb 5V wall charger sustained rise (+60mV over 3 polls) enters charging, flat stops it.
    ui_charge_detector_init(&d);
    assert(!ui_charge_detector_update(&d, 50, 3700, false));
    assert(!ui_charge_detector_update(&d, 50, 3720, false));
    assert(!ui_charge_detector_update(&d, 50, 3740, false));
    assert(ui_charge_detector_update(&d, 50, 3760, false));
    assert(d.charging && !d.full);
    // Flat readings (no more rise, SOC < 100) exit charging after 3 polls.
    assert(!ui_charge_detector_update(&d, 50, 3760, false));
    assert(!ui_charge_detector_update(&d, 50, 3760, false));
    assert(ui_charge_detector_update(&d, 50, 3760, false));
    assert(!d.charging);

    // 6. Dumb 5V charger via +2% SOC increase detects charging; -20mV drop exits immediately.
    ui_charge_detector_init(&d);
    assert(!ui_charge_detector_update(&d, 40, 3720, false));
    assert(!ui_charge_detector_update(&d, 41, 3725, false));
    assert(ui_charge_detector_update(&d, 42, 3730, false));
    assert(d.charging);
    assert(ui_charge_detector_update(&d, 42, 3705, false));
    assert(!d.charging);

    puts("UI charge detector tests: PASS");
    return 0;
}
