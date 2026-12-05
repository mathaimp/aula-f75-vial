#include "f75.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MHZ        24u /* 1T core: one cycle per clock */
#define US(n)      ((uint64_t)(n)*MHZ)
#define BYTE_TIME  920u /* one serial byte at ~260,870 baud */
#define NEVER      UINT64_MAX
#define MAX_REPORTS 4096

/* SFR addresses (src/sino51lib/sh68f90/sh68f90.h) */
enum {
    SP = 0x81, DPL = 0x82, DPH = 0x83, DPL1 = 0x84, DPH1 = 0x85, INSCON = 0x86, P5 = 0x88,
    P3 = 0xa0, FLASHCON = 0xa7, IEN0 = 0xa8, IEN1 = 0xa9, SBUF = 0xaa, P4 = 0xb0, PLLCON = 0xbc,
    P6 = 0xc0, T2CON = 0xc8, PSW = 0xd0, SCON = 0xd8, ACC = 0xe0, B = 0xf0, XPAGE = 0xf7, P7 = 0xf8,
};

static uint8_t  code[0x10000], xram[0x10000], iram[256], sfr[256];
static uint16_t pc;
static uint64_t now; /* cycles since reset */

static int     mode;
static uint8_t matrix[15]; /* per column, bit n: row n is closed */

/* Interrupts: priorities of the handlers being run, and the two timebases. */
static int      prio[8], depth;
static uint64_t timer2_at, pwm_at;

/* Serial port and radio module. */
static uint64_t tx_done_at, rx_at, frame_at;
static uint8_t  tx_frame[64], reply[16];
static int      tx_len, reply_len, reply_pos;

report_t f75_reports[MAX_REPORTS];
int      f75_report_count, f75_ignore_reports, f75_lose_reports, f75_frames, f75_overlaps, f75_bad_frames;
uint32_t f75_ack_us;

/* -------------------------------------------------------------------- board */

/* Rows pulled low by the keys closed on whichever column is driven low. */
static uint8_t rows_down(void)
{
    static const struct {
        uint8_t port, bit;
    } col[15] = {
        {P6, 0}, {P6, 1}, {P6, 2}, {P6, 3}, {P6, 4}, {P6, 5}, {P6, 6}, {P6, 7},
        {P5, 0}, {P5, 1}, {P5, 2}, {P5, 7}, {P4, 0}, {P4, 2}, {P4, 3},
    };
    uint8_t rows = 0;
    for (int c = 0; c < 15; c++) {
        if (!(sfr[col[c].port] >> col[c].bit & 1)) {
            rows |= matrix[c];
        }
    }
    return rows;
}

static uint8_t read_direct(uint8_t a)
{
    if (a < 0x80) {
        return iram[a];
    }
    switch (a) {
        case P7: /* rows 0-3; P7.4 low: 2.4 GHz; P7.7 high: not charging */
            return (uint8_t)((0xF0 | (~rows_down() & 0x0F)) & ~(mode == RF_24G ? 0x10 : 0));
        case P5: /* rows 4-5 on P5.3 and P5.4 */
            return (uint8_t)(0xFF & ~((rows_down() >> 4 & 3) << 3));
        case P4: /* P4.5 low: Bluetooth; P4.7 high: module ready */
            return (uint8_t)(0xFF & ~(mode == BLUETOOTH ? 0x20 : 0));
        case P3: /* P3.4 low: no USB power */
            return 0xEF;
        case PLLCON: /* PLL locked */
            return sfr[a] | 4;
        case PSW: { /* parity flag */
            uint8_t p = sfr[ACC];
            p ^= p >> 4;
            p ^= p >> 2;
            p ^= p >> 1;
            return (sfr[PSW] & 0xFE) | (p & 1);
        }
        default:
            return sfr[a];
    }
}

static void write_direct(uint8_t a, uint8_t v)
{
    if (a < 0x80) {
        iram[a] = v;
    } else if (a == SBUF) {
        if (tx_len == 0) {
            frame_at = now;
            f75_overlaps += reply_pos < reply_len;
        }
        if (tx_len < (int)sizeof tx_frame) {
            tx_frame[tx_len++] = v;
        }
        tx_done_at = now + BYTE_TIME;
    } else {
        sfr[a] = v;
    }
}

/* ------------------------------------------------------------- radio module */

static int frame_length(uint8_t cmd)
{
    return cmd == 0x02 ? 30 : cmd == 0x03 ? 13 : cmd == 0x09 ? 32 : 6;
}

static void send_reply(const uint8_t *data, int len, uint32_t after_us)
{
    uint8_t sum = 0x55;
    for (int i = 0; i < len; i++) {
        reply[i] = data[i];
        sum -= data[i];
    }
    reply[len] = sum;
    reply_len  = len + 1;
    reply_pos  = 0;
    rx_at      = now + US(after_us) + BYTE_TIME;
}

static uint8_t pc_has[PAYLOAD]; /* the last report delivered */

static void module_receive(void)
{
    if (tx_len < 2 || tx_len < frame_length(tx_frame[1])) {
        return;
    }
    const uint8_t cmd = tx_frame[1];
    uint8_t       sum = 0x55;
    for (int i = 0; i < tx_len - 1; i++) {
        sum -= tx_frame[i];
    }
    if (tx_frame[0] != 0x01 || sum != tx_frame[tx_len - 1]) {
        f75_bad_frames++;
    } else if (cmd == 0x02 || cmd == 0x03) {
        f75_frames++;
        if (f75_ignore_reports > 0) {
            f75_ignore_reports--;
        } else {
            if (f75_lose_reports > 0) {
                f75_lose_reports--;
            } else if (cmd == 0x02 && memcmp(pc_has, &tx_frame[2], PAYLOAD) && f75_report_count < MAX_REPORTS) {
                memcpy(pc_has, &tx_frame[2], PAYLOAD);
                report_t *r = &f75_reports[f75_report_count++];
                r->ms       = (double)frame_at / US(1000);
                memcpy(r->payload, &tx_frame[2], PAYLOAD);
            }
            send_reply((const uint8_t[]){0x02, cmd, 0, 0, 0}, 5, f75_ack_us);
        }
    } else if (cmd == 0x06) { /* status: slot, 3 = connected, battery */
        send_reply((const uint8_t[]){0x02, 0x06, 0, 0, mode == BLUETOOTH, 3, 3, 0x70, 0}, 9, 500);
    }
    tx_len = 0;
}

/* ---------------------------------------------------------------------- CPU */

static void push(uint8_t v)
{
    iram[++sfr[SP]] = v;
}

static uint8_t pop(void)
{
    return iram[sfr[SP]--];
}

static void interrupt(uint16_t vector, int priority)
{
    push((uint8_t)pc);
    push((uint8_t)(pc >> 8));
    pc            = vector;
    prio[depth++] = priority;
    now += 8;
}

static void hardware(void)
{
    if (now >= tx_done_at) {
        tx_done_at = NEVER;
        sfr[SCON] |= 2; /* TI */
        module_receive();
    }
    if (reply_pos < reply_len && now >= rx_at && !(sfr[SCON] & 1)) {
        sfr[SBUF] = reply[reply_pos++];
        sfr[SCON] |= 1; /* RI */
        rx_at = now + BYTE_TIME;
    }
    if (now >= timer2_at) {
        timer2_at += US(200);
        sfr[T2CON] |= 0x80; /* TF2 */
        pwm_at = now + US(112);
    }
    if (!(sfr[IEN0] & 0x80)) {
        return;
    }
    const int running = depth ? prio[depth - 1] : -1;
    if ((sfr[SCON] & 3) && (sfr[IEN1] & 0x40) && running < 3) {
        interrupt(0x6B, 3); /* EUART0 */
    } else if (now >= pwm_at && (sfr[IEN1] & 0x02) && running < 2) {
        pwm_at = NEVER;
        interrupt(0x43, 2); /* PWM0 */
    } else if ((sfr[T2CON] & 0x80) && (sfr[IEN0] & 0x01) && running < 0) {
        interrupt(0x03, 0); /* Timer2 */
    }
}

/* Read-modify-write instructions use a port's latch, not its pins. */
static uint8_t latch(uint8_t a)
{
    return a < 0x80 ? iram[a] : sfr[a];
}

static uint8_t bit_byte(uint8_t bit)
{
    return bit < 0x80 ? 0x20 + (bit >> 3) : bit & 0xF8;
}

static bool get_bit(uint8_t bit)
{
    return read_direct(bit_byte(bit)) >> (bit & 7) & 1;
}

static void set_bit(uint8_t bit, bool v)
{
    const uint8_t a = bit_byte(bit), m = (uint8_t)(1u << (bit & 7));
    uint8_t      *p = a < 0x80 ? &iram[a] : &sfr[a];
    *p              = v ? *p | m : *p & ~m;
}

static uint16_t dptr(void)
{
    const int i = sfr[INSCON] & 1 ? DPL1 : DPL;
    return (uint16_t)(sfr[i] | sfr[i + 1] << 8);
}

static void set_dptr(uint16_t v)
{
    const int i = sfr[INSCON] & 1 ? DPL1 : DPL;
    sfr[i]      = (uint8_t)v;
    sfr[i + 1]  = (uint8_t)(v >> 8);
}

static bool carry(void)
{
    return sfr[PSW] >> 7;
}

static void set_carry(bool c)
{
    sfr[PSW] = (uint8_t)((sfr[PSW] & 0x7F) | c << 7);
}

static void set_flags(bool c, bool half, bool overflow)
{
    sfr[PSW] = (uint8_t)((sfr[PSW] & ~0xC4) | c << 7 | half << 6 | overflow << 2);
}

static void add(uint8_t v, bool c)
{
    const uint8_t a = sfr[ACC];
    const int     r = a + v + c;
    set_flags(r > 0xFF, (a & 15) + (v & 15) + c > 15, (~(a ^ v) & (a ^ r)) >> 7 & 1);
    sfr[ACC] = (uint8_t)r;
}

static void subtract(uint8_t v)
{
    const uint8_t a = sfr[ACC];
    const bool    c = carry();
    const int     r = a - v - c;
    set_flags(r < 0, (a & 15) - (v & 15) - c < 0, ((a ^ v) & (a ^ r)) >> 7 & 1);
    sfr[ACC] = (uint8_t)r;
}

static uint8_t fetch(void)
{
    return code[pc++];
}

static uint16_t fetch16(void)
{
    const uint8_t hi = fetch();
    return (uint16_t)(hi << 8 | fetch());
}

/* Relative branch; returns its cycle count. */
static int branch(bool taken, int cycles, int cycles_taken)
{
    const int8_t d = (int8_t)fetch();
    if (taken) {
        pc = (uint16_t)(pc + d);
    }
    return taken ? cycles_taken : cycles;
}

static int compare_branch(uint8_t a, uint8_t b)
{
    set_carry(a < b);
    return branch(a != b, 4, 6);
}

/* Opcodes ending in 6-F work on @R0/@R1 or R0-R7. */
static int step_register(uint8_t op)
{
    const bool    reg = op & 8;
    const int     c   = reg ? 1 : 2;
    uint8_t      *r   = &iram[(sfr[PSW] & 0x18) + (reg ? op & 7 : op & 1)];
    uint8_t      *a   = &sfr[ACC];
    uint8_t       t;
    if (!reg) {
        r = &iram[*r];
    }
    switch (op >> 4) {
        case 0x0: (*r)++; return c + 1;
        case 0x1: (*r)--; return c + 1;
        case 0x2: add(*r, 0); return c;
        case 0x3: add(*r, carry()); return c;
        case 0x4: *a |= *r; return c;
        case 0x5: *a &= *r; return c;
        case 0x6: *a ^= *r; return c;
        case 0x7: *r = fetch(); return 2;
        case 0x8: write_direct(fetch(), *r); return c + 1;
        case 0x9: subtract(*r); return c;
        case 0xA: *r = read_direct(fetch()); return 3;
        case 0xB: t = fetch(); return compare_branch(*r, t);
        case 0xC: t = *a; *a = *r; *r = t; return c + 2;
        case 0xD:
            if (reg) {
                (*r)--;
                return branch(*r != 0, 3, 5);
            }
            t  = *r;
            *r = (t & 0xF0) | (*a & 0x0F);
            *a = (*a & 0xF0) | (t & 0x0F);
            return 4;
        case 0xE: *a = *r; return c;
        default: *r = *a; return 2;
    }
}

/* Runs one instruction; returns its cycles (SH68F90 timings). */
static int step(void)
{
    const uint8_t op = fetch();
    uint8_t      *a = &sfr[ACC], *b = &sfr[B], t, d;
    uint16_t      w;

    if ((op & 0x0F) >= 6) {
        return step_register(op);
    }
    if ((op & 0x0F) == 1) { /* AJMP / ACALL */
        d = fetch();
        if (op & 0x10) {
            push((uint8_t)pc);
            push((uint8_t)(pc >> 8));
        }
        pc = (uint16_t)((pc & 0xF800) | (op >> 5) << 8 | d);
        return op & 0x10 ? 7 : 4;
    }
    switch (op) {
        case 0x00: return 1;
        case 0x02: pc = fetch16(); return 5;
        case 0x12:
            w = fetch16();
            push((uint8_t)pc);
            push((uint8_t)(pc >> 8));
            pc = w;
            return 7;
        case 0x22:
        case 0x32:
            w  = (uint16_t)(pop() << 8);
            pc = w | pop();
            depth -= op == 0x32;
            return 8;

        case 0x03: *a = (uint8_t)(*a >> 1 | *a << 7); return 1;
        case 0x13: t = *a & 1; *a = (uint8_t)(*a >> 1 | carry() << 7); set_carry(t); return 1;
        case 0x23: *a = (uint8_t)(*a << 1 | *a >> 7); return 1;
        case 0x33: t = *a >> 7; *a = (uint8_t)(*a << 1 | carry()); set_carry(t); return 1;
        case 0x04: (*a)++; return 1;
        case 0x14: (*a)--; return 1;
        case 0x05: d = fetch(); write_direct(d, latch(d) + 1); return 3;
        case 0x15: d = fetch(); write_direct(d, latch(d) - 1); return 3;
        case 0x24: add(fetch(), 0); return 2;
        case 0x25: add(read_direct(fetch()), 0); return 2;
        case 0x34: add(fetch(), carry()); return 2;
        case 0x35: add(read_direct(fetch()), carry()); return 2;
        case 0x94: subtract(fetch()); return 2;
        case 0x95: subtract(read_direct(fetch())); return 2;

        case 0x10: d = fetch(); t = get_bit(d); if (t) set_bit(d, 0); return branch(t, 4, 6);
        case 0x20: return t = get_bit(fetch()), branch(t, 4, 6);
        case 0x30: return t = get_bit(fetch()), branch(!t, 4, 6);
        case 0x40: return branch(carry(), 2, 4);
        case 0x50: return branch(!carry(), 2, 4);
        case 0x60: return branch(*a == 0, 3, 5);
        case 0x70: return branch(*a != 0, 3, 5);
        case 0x80: return branch(true, 4, 4);
        case 0xB4: t = fetch(); return compare_branch(*a, t);
        case 0xB5: t = read_direct(fetch()); return compare_branch(*a, t);
        case 0xD5: d = fetch(); t = latch(d) - 1; write_direct(d, t); return branch(t != 0, 4, 6);
        case 0x73: pc = (uint16_t)(dptr() + *a); return 6;

        case 0x42: d = fetch(); write_direct(d, latch(d) | *a); return 3;
        case 0x43: d = fetch(); write_direct(d, latch(d) | fetch()); return 3;
        case 0x44: *a |= fetch(); return 2;
        case 0x45: *a |= read_direct(fetch()); return 2;
        case 0x52: d = fetch(); write_direct(d, latch(d) & *a); return 3;
        case 0x53: d = fetch(); write_direct(d, latch(d) & fetch()); return 3;
        case 0x54: *a &= fetch(); return 2;
        case 0x55: *a &= read_direct(fetch()); return 2;
        case 0x62: d = fetch(); write_direct(d, latch(d) ^ *a); return 3;
        case 0x63: d = fetch(); write_direct(d, latch(d) ^ fetch()); return 3;
        case 0x64: *a ^= fetch(); return 2;
        case 0x65: *a ^= read_direct(fetch()); return 2;

        case 0x72: t = get_bit(fetch()); set_carry(carry() || t); return 2;
        case 0xA0: t = get_bit(fetch()); set_carry(carry() || !t); return 2;
        case 0x82: t = get_bit(fetch()); set_carry(carry() && t); return 2;
        case 0xB0: t = get_bit(fetch()); set_carry(carry() && !t); return 2;
        case 0xA2: set_carry(get_bit(fetch())); return 2;
        case 0x92: set_bit(fetch(), carry()); return 3;
        case 0xB2: d = fetch(); set_bit(d, !(latch(bit_byte(d)) >> (d & 7) & 1)); return 3;
        case 0xC2: set_bit(fetch(), 0); return 3;
        case 0xD2: set_bit(fetch(), 1); return 3;
        case 0xB3: set_carry(!carry()); return 1;
        case 0xC3: set_carry(0); return 1;
        case 0xD3: set_carry(1); return 1;

        case 0x74: *a = fetch(); return 2;
        case 0x75: d = fetch(); write_direct(d, fetch()); return 3;
        case 0x85: t = read_direct(fetch()); write_direct(fetch(), t); return 3;
        case 0xE5: *a = read_direct(fetch()); return 2;
        case 0xF5: write_direct(fetch(), *a); return 2;
        case 0xC0: push(read_direct(fetch())); return 5;
        case 0xD0: d = fetch(); write_direct(d, pop()); return 4;
        case 0xC5: d = fetch(); t = read_direct(d); write_direct(d, *a); *a = t; return 4;
        case 0xC4: *a = (uint8_t)(*a >> 4 | *a << 4); return 4;
        case 0xE4: *a = 0; return 1;
        case 0xF4: *a = ~*a; return 1;

        case 0x90: set_dptr(fetch16()); return 3;
        case 0xA3: set_dptr(dptr() + 1); return 4;
        case 0x83: *a = code[(uint16_t)(pc + *a)]; return 8;
        case 0x93: /* FLASHCON bit 0 selects the (blank) EEPROM block */
            *a = sfr[FLASHCON] & 1 ? 0xFF : code[(uint16_t)(dptr() + *a)];
            return 7;
        case 0xE0: *a = xram[dptr()]; return 6;
        case 0xF0: xram[dptr()] = *a; return 5;
        case 0xE2:
        case 0xE3: *a = xram[sfr[XPAGE] << 8 | iram[(sfr[PSW] & 0x18) + (op & 1)]]; return 5;
        case 0xF2:
        case 0xF3: xram[sfr[XPAGE] << 8 | iram[(sfr[PSW] & 0x18) + (op & 1)]] = *a; return 4;

        case 0x84:
            set_flags(0, sfr[PSW] >> 6 & 1, *b == 0);
            if (*b != 0) {
                t  = *a % *b;
                *a = *a / *b;
                *b = t;
            }
            return 11;
        case 0xA4:
            w  = (uint16_t)(*a * *b);
            *a = (uint8_t)w;
            *b = (uint8_t)(w >> 8);
            set_flags(0, sfr[PSW] >> 6 & 1, *b != 0);
            return 11;
        case 0xD4:
            w = *a;
            if ((w & 15) > 9 || sfr[PSW] & 0x40) w += 6;
            if (w > 0x9F || carry()) w += 0x60;
            set_carry(carry() || w > 0xFF);
            *a = (uint8_t)w;
            return 1;
    }
    fprintf(stderr, "emulator: unknown opcode %02x at %04x\n", op, pc - 1);
    exit(1);
}

/* ---------------------------------------------------------------- interface */

static void load_hex(const char *path)
{
    FILE *f = fopen(path, "r");
    char  line[600];
    if (!f) {
        perror(path);
        exit(1);
    }
    memset(code, 0xFF, sizeof code);
    while (fgets(line, sizeof line, f)) {
        unsigned len, addr, type, byte;
        if (sscanf(line, ":%2x%4x%2x", &len, &addr, &type) == 3 && type == 0) {
            for (unsigned i = 0; i < len && sscanf(line + 9 + 2 * i, "%2x", &byte) == 1; i++) {
                code[addr + i] = (uint8_t)byte;
            }
        }
    }
    fclose(f);
}

void f75_boot(const char *hex_path, int boot_mode)
{
    load_hex(hex_path);
    memset(xram, 0, sizeof xram);
    memset(iram, 0, sizeof iram);
    memset(sfr, 0, sizeof sfr);
    memset(matrix, 0, sizeof matrix);
    sfr[SP] = 7;
    sfr[P4] = sfr[P5] = sfr[P6] = 0xFF;
    mode    = boot_mode;
    pc      = 0;
    now     = 0;
    depth = tx_len = reply_len = reply_pos = 0;
    timer2_at  = US(200);
    tx_done_at = pwm_at = NEVER;
    f75_ack_us          = 1000;
    f75_ignore_reports  = 0;
    f75_lose_reports    = 0;
    memset(pc_has, 0, sizeof pc_has);
    f75_run_ms(2000);
    f75_overlaps = f75_bad_frames = 0;
    f75_reports_clear();
}

void f75_run_us(uint32_t us)
{
    const uint64_t end = now + US(us);
    while (now < end) {
        hardware();
        now += (uint64_t)step();
    }
}

void f75_run_ms(uint32_t ms)
{
    f75_run_us(ms * 1000u);
}

double f75_now_ms(void)
{
    return (double)now / US(1000);
}

void f75_key(uint8_t row, uint8_t col, bool down)
{
    const uint8_t bit = (uint8_t)(1u << row);
    matrix[col]       = down ? matrix[col] | bit : matrix[col] & ~bit;
}

void f75_reports_clear(void)
{
    f75_report_count = f75_frames = 0;
}

int f75_decode(const report_t *r, uint8_t keys[256])
{
    int n = 0;
    memset(keys, 0, 256);
    for (int i = 1; i <= 5; i++) {
        if (r->payload[i]) {
            keys[r->payload[i]] = 1;
        }
    }
    for (int u = 0; u < 160; u++) {
        if (r->payload[7 + u / 8] >> (u % 8) & 1) {
            keys[u] |= 2;
        }
    }
    for (int u = 0; u < 256; u++) {
        n += keys[u] != 0;
    }
    return n;
}
