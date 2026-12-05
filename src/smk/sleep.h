#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef SLEEP_ENABLE

void sleep_init(void);

void sleep_note_frame(bool frame_completed);

void sleep_note_activity(void);

// Inactivity before sleeping on wireless, in units of ~27 s. 0 = never.
void sleep_set_periods(uint8_t periods);

// Time since the last activity, same units. Stays 0 on USB.
uint8_t sleep_idle_periods(void);

void sleep_task(void);

#else

#    define sleep_init()           ((void)0)
#    define sleep_note_frame(done) ((void)(done))
#    define sleep_note_activity()  ((void)0)
#    define sleep_set_periods(n)   ((void)(n))
#    define sleep_idle_periods()   ((uint8_t)0)
#    define sleep_task()           ((void)0)

#endif
