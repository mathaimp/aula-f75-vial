/*
 * What the PC sees when keys are pressed on wireless, with the real firmware
 * image running on an emulated F75 (f75.c).
 *
 *   test_wireless <firmware.hex>
 */

#include "f75.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *hex, *test;
static int         failures;

#define CHECK(cond, ...)                                        \
    do {                                                        \
        if (!(cond)) {                                          \
            printf("FAIL %s (line %d): ", test, __LINE__);      \
            printf(__VA_ARGS__);                                \
            printf("\n");                                       \
            failures++;                                         \
            return;                                             \
        }                                                       \
    } while (0)

typedef struct {
    uint8_t row, col, usage;
} matrix_key_t;

/* Default keymap positions: a platformer's controls, then a few letters. */
static const matrix_key_t keys[] = {
    {4, 1, 0x1D}, /* Z */     {4, 2, 0x1B},  /* X */    {4, 3, 0x06},  /* C */
    {5, 12, 0x50}, /* Left */ {4, 13, 0x52}, /* Up */   {5, 14, 0x4F}, /* Right */
    {3, 1, 0x04}, /* A */     {3, 2, 0x16},  /* S */    {2, 1, 0x14},  /* Q */
};
enum { Z, X, C, LEFT, UP, RIGHT, A, S, Q, KEYS };

static void press(int k)
{
    f75_key(keys[k].row, keys[k].col, true);
}

static void release(int k)
{
    f75_key(keys[k].row, keys[k].col, false);
}

static const report_t *last_report(void)
{
    return &f75_reports[f75_report_count - 1];
}

/* ----------------------------------------------------------------- reports */

/* The fifth held key used to land in a byte the dongle ignores. */
static void held_keys_all_arrive(void)
{
    uint8_t down[256];
    for (int n = 1; n <= 6; n++) {
        press(n - 1);
        f75_run_ms(30);
        CHECK(f75_report_count == n, "%d keys pressed, %d reports", n, f75_report_count);
        CHECK(f75_decode(last_report(), down) == n, "the PC does not see %d keys", n);
        for (int k = 0; k < n; k++) {
            CHECK(down[keys[k].usage], "key %d of %d is missing", k + 1, n);
        }
    }
}

/* To the PC the key slots and the bitmap are two keyboards: a held key that
 * moves between them is released and pressed again. */
static void held_keys_never_move(void)
{
    bool    held[KEYS] = {false};
    uint8_t before[256] = {0}, after[256];
    int     count = 0, seen = 0;

    srand(1);
    for (int i = 0; i < 600; i++) {
        const int k = rand() % KEYS;
        if (!held[k] && count == 6) {
            continue;
        }
        held[k] = !held[k];
        count += held[k] ? 1 : -1;
        held[k] ? press(k) : release(k);
        f75_run_ms(25);

        for (; seen < f75_report_count; seen++) {
            f75_decode(&f75_reports[seen], after);
            for (int u = 0; u < 256; u++) {
                CHECK(!before[u] || !after[u] || before[u] == after[u], "held key %02x moved", u);
            }
            memcpy(before, after, sizeof before);
        }
        for (int j = 0; j < KEYS; j++) {
            CHECK(!!before[keys[j].usage] == held[j], "step %d: key %d should be %s", i, j, held[j] ? "down" : "up");
        }
    }
}

/* Grab the wall (Z), jump (C), let go of Z: in that order. */
static void quick_presses_keep_their_order(void)
{
    uint8_t down[256];
    press(Z);
    f75_run_ms(50);
    press(C);
    f75_run_ms(4);
    release(Z);
    f75_run_ms(50);
    CHECK(f75_report_count == 3, "expected 3 reports, got %d", f75_report_count);
    f75_decode(&f75_reports[1], down);
    CHECK(down[0x1D] && down[0x06], "the jump must arrive while Z is still held");
    f75_decode(&f75_reports[2], down);
    CHECK(!down[0x1D] && down[0x06], "then Z is released");
}

static void lost_reports_are_sent_again(void)
{
    uint8_t down[256];
    f75_ignore_reports = 1;
    press(LEFT);
    f75_run_ms(60);
    CHECK(f75_report_count == 1, "the lost report was not sent again");
    f75_decode(last_report(), down);
    CHECK(down[0x50], "Left is missing");

    f75_ignore_reports = 1;
    release(LEFT);
    f75_run_ms(60);
    CHECK(f75_report_count == 2 && f75_decode(last_report(), down) == 0, "Left is stuck");
}

/* Confirmed by the module but lost on the way to the PC: repeated once idle. */
static void confirmed_but_lost_reports_are_repeated(void)
{
    uint8_t down[256];
    f75_lose_reports = 1;
    press(LEFT);
    f75_run_ms(60);
    CHECK(f75_report_count == 1 && f75_decode(last_report(), down) == 1, "Left is missing");

    f75_lose_reports = 1;
    release(LEFT);
    f75_run_ms(60);
    CHECK(f75_report_count == 2 && f75_decode(last_report(), down) == 0, "Left is stuck");
}

/* A status probe sent before a report's ACK made the module lose the report. */
static void one_exchange_at_a_time(void)
{
    f75_ack_us = 6000;
    for (int i = 0; i < 400; i++) {
        (i & 1) ? release(i / 2 % KEYS) : press(i / 2 % KEYS);
        f75_run_us(9000 + (uint32_t)(i * 977 % 9000));
    }
    CHECK(f75_report_count > 300, "only %d reports", f75_report_count);
    CHECK(f75_overlaps == 0, "%d frames sent before the module had answered", f75_overlaps);
    CHECK(f75_bad_frames == 0, "%d malformed frames", f75_bad_frames);
}

/* Repeats are for idle moments: while typing they would hold up the next key. */
static void no_repeats_while_typing(void)
{
    f75_ack_us = 1500;
    for (int i = 0; i < 200; i++) {
        (i & 1) ? release(i / 2 % KEYS) : press(i / 2 % KEYS);
        f75_run_us(10000 + (uint32_t)(i * 37 % 400));
    }
    CHECK(f75_report_count >= 199, "only %d reports", f75_report_count);
    CHECK(f75_frames == f75_report_count, "%d frames for %d reports", f75_frames, f75_report_count);
}

/* ------------------------------------------------------------ key scanning */

static void a_quick_tap_is_not_missed(void)
{
    uint8_t down[256];
    press(X);
    f75_run_ms(4); /* a full scan takes 3 ms */
    release(X);
    f75_run_ms(60);
    CHECK(f75_report_count == 2, "expected press and release, got %d reports", f75_report_count);
    CHECK(f75_decode(&f75_reports[0], down) == 1 && down[0x1B], "X was not pressed");
    CHECK(f75_decode(&f75_reports[1], down) == 0, "X was not released");
}

/* Contacts chatter for up to ~5 ms. Shifted against the scan so that every
 * phase of it is covered. */
static void bounce_is_one_press_and_one_release(void)
{
    for (int phase = 0; phase < 15; phase++) {
        f75_reports_clear();
        f75_run_us(200);

        for (int i = 0; i < 3; i++) {
            press(A);
            f75_run_us(700);
            release(A);
            f75_run_us(900);
        }
        press(A);
        f75_run_ms(60);
        CHECK(f75_report_count == 1, "press: %d reports instead of 1", f75_report_count);

        release(A);
        f75_run_us(4500);
        press(A);
        f75_run_us(3100); /* long enough for a scan to see it */
        release(A);
        f75_run_ms(60);
        CHECK(f75_report_count == 2, "release: %d reports instead of 1", f75_report_count - 1);
    }
}

static void a_release_takes_6_ms_to_accept(void)
{
    for (int phase = 0; phase < 15; phase++) {
        press(A);
        f75_run_ms(60);
        f75_run_us(200);
        f75_reports_clear();
        const double t = f75_now_ms();
        release(A);
        f75_run_ms(60);
        CHECK(f75_report_count == 1, "%d reports for one release", f75_report_count);
        const double wait = f75_reports[0].ms - t;
        CHECK(wait >= 6.0 && wait < 14.0, "release sent after %.1f ms", wait);
    }
}

/* -------------------------------------------------------------------- main */

int main(int argc, char **argv)
{
    static const struct {
        const char *name;
        void (*run)(void);
        int mode;
    } tests[] = {
        {"held keys all arrive (2.4 GHz)", held_keys_all_arrive, RF_24G},
        {"held keys all arrive (Bluetooth)", held_keys_all_arrive, BLUETOOTH},
        {"held keys never move", held_keys_never_move, RF_24G},
        {"quick presses keep their order", quick_presses_keep_their_order, RF_24G},
        {"lost reports are sent again (2.4 GHz)", lost_reports_are_sent_again, RF_24G},
        {"lost reports are sent again (Bluetooth)", lost_reports_are_sent_again, BLUETOOTH},
        {"confirmed but lost reports are repeated (2.4 GHz)", confirmed_but_lost_reports_are_repeated, RF_24G},
        {"confirmed but lost reports are repeated (Bluetooth)", confirmed_but_lost_reports_are_repeated, BLUETOOTH},
        {"no repeats while typing", no_repeats_while_typing, RF_24G},
        {"one exchange at a time", one_exchange_at_a_time, RF_24G},
        {"a quick tap is not missed", a_quick_tap_is_not_missed, RF_24G},
        {"bounce is one press and one release", bounce_is_one_press_and_one_release, RF_24G},
        {"a release takes 6 ms to accept", a_release_takes_6_ms_to_accept, RF_24G},
    };
    if (argc != 2) {
        fprintf(stderr, "usage: %s <firmware.hex>\n", argv[0]);
        return 2;
    }
    hex = argv[1];
    for (unsigned i = 0; i < sizeof tests / sizeof tests[0]; i++) {
        const int before = failures;
        test             = tests[i].name;
        f75_boot(hex, tests[i].mode);
        tests[i].run();
        if (failures == before) {
            printf("ok   %s\n", test);
        }
    }
    return failures != 0;
}
