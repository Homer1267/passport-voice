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

    // 2. USB attach immediately flags charging and reports transition.
    assert(ui_charge_detector_update(&d, 70, 3845, true));
    assert(d.charging && !d.full);
    // Repeated USB poll does not re-trigger transition.
    assert(!ui_charge_detector_update(&d, 100, 4205, true));
    assert(d.charging && d.full);
    // Unplugging drops voltage and clears charging.
    assert(ui_charge_detector_update(&d, 99, 4120, false));
    assert(!d.charging && !d.full);

    // 3. Dumb 5V wall charger voltage jump (+50 mV) triggers charging.
    ui_charge_detector_init(&d);
    assert(!ui_charge_detector_update(&d, 50, 3750, false));
    assert(ui_charge_detector_update(&d, 50, 3805, false));
    assert(d.charging && !d.full);
    // Pulling charger causes voltage drop >= 35 mV -> exits charging.
    assert(ui_charge_detector_update(&d, 50, 3760, false));
    assert(!d.charging);

    // 4. Sustained gradual rise (>=2 steps and >=20 mV) detects charging.
    ui_charge_detector_init(&d);
    assert(!ui_charge_detector_update(&d, 40, 3700, false));
    assert(!ui_charge_detector_update(&d, 40, 3712, false));
    assert(ui_charge_detector_update(&d, 40, 3724, false));
    assert(d.charging);
    // Sustained 3-step fall exits charging.
    assert(!ui_charge_detector_update(&d, 40, 3718, false));
    assert(!ui_charge_detector_update(&d, 40, 3712, false));
    assert(ui_charge_detector_update(&d, 40, 3706, false));
    assert(!d.charging);

    // 5. Booting near float voltage detects charging & full immediately.
    ui_charge_detector_init(&d);
    assert(ui_charge_detector_update(&d, 100, 4200, false));
    assert(d.charging && d.full);

    puts("UI charge detector tests: PASS");
    return 0;
}
