#include "sleep.h"

#ifndef SLEEP_ENABLE
typedef int sleep_disabled_placeholder_t;
#else

#    include "indicators.h"
#    include "settings.h"
#    include "tick.h"
#    include "power.h"
#    include "usb.h"
#    include "user_sleep.h"
#    ifdef RF_ENABLED
#        include "rf_controller.h"
#        include "keyboard.h"
#        include "delay.h"
#    endif

#    include <stdbool.h>
#    include <stdint.h>

#    define SLEEP_PERIOD          4200u // frames of 6.4 ms: ~27 s
#    define SLEEP_PERIODS_DEFAULT 5u    // ~2 min 15 s

// `inactivity` is owned by sleep_note_frame(); the main loop only ever reads it
// indirectly via `sleep_requested`. Activity reaches the tick through the
// single-byte `activity_seen` flag, so there is no read-modify-write race on the
// 16-bit counter across contexts.
static volatile uint16_t inactivity;
static volatile uint8_t  activity_seen;
static volatile uint8_t  sleep_requested;
static volatile uint8_t  sleep_periods; // timeout in SLEEP_PERIODs, 0 = never
static volatile uint8_t  idle_periods;

void sleep_init(void)
{
    inactivity      = 0;
    activity_seen   = 0;
    sleep_requested = 0;
    idle_periods    = 0;
    sleep_periods   = SLEEP_PERIODS_DEFAULT;
}

void sleep_set_periods(uint8_t periods)
{
    sleep_periods = periods;
    sleep_note_activity();
}

void sleep_note_frame(bool frame_completed)
{
    if (!frame_completed) {
        return;
    }

    if (activity_seen) {
        activity_seen   = 0;
        inactivity      = 0;
        idle_periods    = 0;
        sleep_requested = 0;
        return;
    }

    if (sleep_requested) {
        return;
    }

    if (++inactivity >= SLEEP_PERIOD) {
        inactivity = 0;
        if (idle_periods != 0xFF) {
            idle_periods++;
        }
        if (sleep_periods != 0 && idle_periods >= sleep_periods) {
            sleep_requested = 1;
        }
    }
}

uint8_t sleep_idle_periods(void)
{
    return idle_periods;
}

void sleep_note_activity(void)
{
    activity_seen = 1;
}

static bool sleep_due(user_sleep_mode_t mode)
{
    switch (mode) {
        case USER_SLEEP_RF:
            return sleep_requested;
        case USER_SLEEP_USB:
            return usb_suspended;
        default:
            return false;
    }
}

#    ifdef RF_ENABLED
#        define RF_RESYNC_TRIES 10

static void rf_resync_after_wake(void)
{
    static uint8_t tries;

    for (tries = RF_RESYNC_TRIES; tries > 0; tries--) {
        rf_wake_nudge();
        delay_ms(10);
        if (rf_update_keyboard_state(&keyboard_state) && keyboard_state.connected) {
            return;
        }
        delay_ms(10);
    }
}
#    endif

void sleep_task(void)
{
    const user_sleep_mode_t mode = user_sleep_supported(); // tracks the conn slider live

    if (!sleep_due(mode)) {
        if (mode != USER_SLEEP_RF) {
            sleep_note_activity();
        }
        user_sleep_cancel();
        return;
    }

    // The board may need a moment before the display stops - see user_sleep.h.
    if (!user_sleep_ready()) {
        return;
    }

    sleep_requested = 0;

    const powerdown_mode_t powerdown = (mode == USER_SLEEP_USB) ? POWERDOWN_KEEP_USB_ALIVE : POWERDOWN_RELEASE_USB;

#    ifdef RF_ENABLED
    if (powerdown == POWERDOWN_RELEASE_USB) {
        rf_wake();
    }
#    endif

    settings_flush();
    tick_pause();
    indicators_pwm_disable();

    user_sleep_prepare(); // parks the board's hardware and arms the wake source
    power_enter_powerdown(powerdown);
    user_sleep_wake();

    indicators_pwm_enable();
    tick_resume();

#    ifdef RF_ENABLED
    if (powerdown == POWERDOWN_RELEASE_USB) {
        rf_resync_after_wake();
    }
#    endif

    sleep_note_activity();
}

#endif // SLEEP_ENABLE
