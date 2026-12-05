#pragma once

/*
 * An AULA F75 on the PC: runs the real firmware image on an emulated SH68F90
 * (cycle counts included), with the key matrix on its pins and a fake BK3632
 * radio module on its serial port. The tests press keys and look at what the
 * module receives.
 */

#include <stdbool.h>
#include <stdint.h>

enum { WIRED, RF_24G, BLUETOOTH }; /* the mode switch */

/* Loads the image and boots it in the given mode, until the link is up. */
void f75_boot(const char *hex_path, int mode);

void f75_run_us(uint32_t us);
void f75_run_ms(uint32_t ms);
double f75_now_ms(void);

/* Opens or closes a switch. Positions are the matrix row and column. */
void f75_key(uint8_t row, uint8_t col, bool down);

/* ------------------------------------------------------------ radio module */

#define PAYLOAD 27 /* a keyboard report, without header, command and checksum */

typedef struct {
    double  ms; /* when its first byte was sent */
    uint8_t payload[PAYLOAD];
} report_t;

/* Keyboard reports that reached the PC, oldest first. One that repeats the last
 * changes nothing there and is left out. */
extern report_t f75_reports[];
extern int      f75_report_count;
void            f75_reports_clear(void);

extern int      f75_ignore_reports; /* the next N reports get no ACK and are not delivered */
extern int      f75_frames;         /* report frames sent, repeats included */
extern int      f75_lose_reports;   /* the next N reports get their ACK but are not delivered */
extern uint32_t f75_ack_us;         /* time from a report to its ACK */
extern int      f75_overlaps;       /* frames sent while the module still owed a reply */
extern int      f75_bad_frames;     /* wrong header, length or checksum */

/*
 * The keys a report tells the PC are down, decoded the way the 2.4 GHz dongle's
 * HID descriptors lay them out: mods, five keys, a vendor byte, then a bitmap.
 * Sets keys[usage] to 1 (key slot) or 2 (bitmap), and returns how many are down.
 */
int f75_decode(const report_t *r, uint8_t keys[256]);
