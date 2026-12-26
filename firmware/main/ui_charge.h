#pragma once

#include <stdbool.h>

// Dual-signal charging detector for AI Passport hardware without a STAT/VBUS pin.
// Signal 1: USB Serial/JTAG bus attach (instant for PC / data-capable hub).
// Signal 2: CW2017 cell voltage jump / sustained rise / float voltage
//           (works with dumb 5V wall chargers and power banks).
typedef struct {
    bool charging;
    bool full;
    bool usb_attached;
    int last_mv;
    int last_soc;
    int rise_streak;
    int fall_streak;
    int trend_anchor_mv;
    bool initialized;
} ui_charge_detector_t;

static inline void ui_charge_detector_init(ui_charge_detector_t *d)
{
    d->charging = false;
    d->full = false;
    d->usb_attached = false;
    d->last_mv = -1;
    d->last_soc = -1;
    d->rise_streak = 0;
    d->fall_streak = 0;
    d->trend_anchor_mv = -1;
    d->initialized = false;
}

// Returns true when `charging` transitions (used to wake the screen briefly on plug-in).
static inline bool ui_charge_detector_update(ui_charge_detector_t *d, int soc, int mv,
                                             bool usb_attached)
{
    const bool prev_charging = d->charging;
    const bool valid_mv = (mv >= 2500 && mv <= 4900);
    const bool valid_soc = (soc >= 0 && soc <= 100);
    const bool is_full = (valid_soc && soc >= 100) || (valid_mv && mv >= 4200);

    d->usb_attached = usb_attached;

    if (usb_attached) {
        d->charging = true;
        d->full = is_full;
        d->rise_streak = 0;
        d->fall_streak = 0;
        if (valid_mv) {
            d->last_mv = mv;
            d->trend_anchor_mv = mv;
        }
        if (valid_soc) d->last_soc = soc;
        d->initialized = true;
        return d->charging != prev_charging;
    }

    if (!d->initialized) {
        d->initialized = true;
        if (valid_mv) {
            d->last_mv = mv;
            d->trend_anchor_mv = mv;
        }
        if (valid_soc) d->last_soc = soc;
        // Booting already near float voltage with high SOC indicates plugged power.
        if (valid_mv && mv >= 4180 && (!valid_soc || soc >= 98)) {
            d->charging = true;
            d->full = is_full;
        }
        return d->charging != prev_charging;
    }

    if (valid_mv && d->last_mv > 0) {
        const int delta = mv - d->last_mv;
        if (delta > 0) {
            if (d->rise_streak == 0) d->trend_anchor_mv = d->last_mv;
            d->rise_streak += 1;
            d->fall_streak = 0;
        } else if (delta < 0) {
            if (d->fall_streak == 0) d->trend_anchor_mv = d->last_mv;
            d->fall_streak += 1;
            d->rise_streak = 0;
        }

        if (!d->charging) {
            const bool jump_up = (delta >= 45);
            const bool steady_rise = (d->rise_streak >= 2 && d->trend_anchor_mv > 0 &&
                                      mv - d->trend_anchor_mv >= 20);
            const bool soc_up = (valid_soc && d->last_soc >= 0 && soc > d->last_soc);
            const bool float_high = (mv >= 4180 && (!valid_soc || soc >= 98));
            if (jump_up || steady_rise || soc_up || float_high) {
                d->charging = true;
            }
        } else {
            const bool drop_down = (-delta >= 35);
            const bool steady_fall = (d->fall_streak >= 3 && d->trend_anchor_mv > 0 &&
                                      d->trend_anchor_mv - mv >= 15);
            const bool soc_down = (valid_soc && d->last_soc >= 0 && soc < d->last_soc);
            if (drop_down || steady_fall || soc_down) {
                d->charging = false;
            }
        }
        d->last_mv = mv;
    } else if (valid_mv) {
        d->last_mv = mv;
        d->trend_anchor_mv = mv;
    } else if (valid_soc && d->last_soc >= 0) {
        if (!d->charging && soc > d->last_soc) d->charging = true;
        else if (d->charging && soc < d->last_soc) d->charging = false;
    }

    if (valid_soc) d->last_soc = soc;
    d->full = d->charging && is_full;
    return d->charging != prev_charging;
}
