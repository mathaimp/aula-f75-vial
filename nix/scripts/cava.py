#!/usr/bin/env python3
"""Real-time CAVA audio spectrum visualizer for the AULA F75 (Vial/SMK firmware).

Streams per-key RGB over fire-and-forget Raw HID 0xF0/0xF1 (100% XRAM, zero
flash wear). Automatically exits direct mode (0xF1) when audio is silent or on
Ctrl+C/SIGTERM. With --daemon, waits cleanly for USB hotplug/replug and
recovers gracefully if PipeWire or cava restarts.
"""

from __future__ import annotations

import argparse
import colorsys
import math
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable

from common import REPORT_SIZE, find_raw_hid, parse_hex_color

ROWS = 6
COLS = 15
NUM_LEDS = ROWS * COLS  # 90 (column-major: idx = col * 6 + row)
CMD_DIRECT_SET = 0xF0
CMD_DIRECT_EXIT = 0xF1


def find_cava() -> str:
    if found := shutil.which("cava"):
        return found
    sys.exit("error: 'cava' not found on PATH.")


def send_frame(fd: int, rgb: list[tuple[int, int, int]]) -> None:
    """Stream 90 LEDs in 10 fire-and-forget 32-byte 0xF0 packets."""
    for start in range(0, NUM_LEDS, 9):
        chunk = rgb[start : start + 9]
        payload = bytearray(REPORT_SIZE)
        payload[0] = CMD_DIRECT_SET
        payload[1] = start
        payload[2] = len(chunk)
        off = 3
        for r, g, b in chunk:
            payload[off] = r
            payload[off + 1] = g
            payload[off + 2] = b
            off += 3
        os.write(fd, b"\x00" + bytes(payload))


def send_exit(fd: int, *, ignore_errors: bool = False) -> None:
    """Exit direct RGB mode immediately and restore onboard lighting."""
    payload = bytearray(REPORT_SIZE)
    payload[0] = CMD_DIRECT_EXIT
    try:
        os.write(fd, b"\x00" + bytes(payload))
    except OSError:
        if not ignore_errors:
            raise


def lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def cell_color(
    col: int,
    row_from_bottom: int,
    theme: str,
    mono_rgb: tuple[int, int, int],
    phase: float,
) -> tuple[int, int, int]:
    y = row_from_bottom / (ROWS - 1)
    x = col / (COLS - 1)

    if theme == "mono":
        return mono_rgb
    if theme == "gradient":
        # 4-stop VU meter across the 6 rows: blue -> green (bottom half), yellow -> red (top half)
        if y < 0.5:
            return lerp_rgb((0, 140, 255), (0, 255, 110), y * 2.0)
        return lerp_rgb((255, 210, 0), (255, 25, 60), (y - 0.5) * 2.0)
    if theme == "fire":
        if y < 0.5:
            return lerp_rgb((180, 10, 0), (255, 110, 0), y * 2.0)
        return lerp_rgb((255, 110, 0), (255, 255, 160), (y - 0.5) * 2.0)
    if theme == "cyber":
        if y < 0.5:
            return lerp_rgb((90, 0, 255), (255, 0, 170), y * 2.0)
        return lerp_rgb((255, 0, 170), (0, 240, 255), (y - 0.5) * 2.0)
    if theme == "rainbow":
        r, g, b = colorsys.hsv_to_rgb((x * 0.85 + phase) % 1.0, 1.0, 1.0)
        return (int(r * 255), int(g * 255), int(b * 255))
    return (0, 200, 255)


def render_bars(
    bars: list[float],
    theme: str,
    mono_rgb: tuple[int, int, int],
    brightness: float,
    phase: float,
    peak_holds: list[float] | None = None,
) -> list[tuple[int, int, int]]:
    leds: list[tuple[int, int, int]] = [(0, 0, 0)] * NUM_LEDS

    for col in range(COLS):
        height = max(0.0, min(float(ROWS), bars[col] * ROWS))
        for r_bot in range(ROWS):
            row = (ROWS - 1) - r_bot
            # Skip (0, 14) which holds Caps/Status indicator LEDs, not a backlit key
            if row == 0 and col == 14:
                continue

            if height >= r_bot + 1.0:
                intensity = 1.0
            elif height > r_bot:
                frac = height - r_bot
                intensity = frac * frac
            else:
                intensity = 0.0

            if intensity > 0.0:
                cr, cg, cb = cell_color(col, r_bot, theme, mono_rgb, phase)
                scale = intensity * brightness
                leds[col * ROWS + row] = (
                    int(cr * scale),
                    int(cg * scale),
                    int(cb * scale),
                )

        if peak_holds is not None and peak_holds[col] > 0.15:
            p_bot = min(ROWS - 1, int(peak_holds[col] * ROWS))
            p_row = (ROWS - 1) - p_bot
            if not (p_row == 0 and col == 14) and p_bot >= int(height):
                v = int(200 * brightness)
                leds[col * ROWS + p_row] = (v, v, v)

    return leds


def make_cava_config(fps: int, sensitivity: int, noise_reduction: int) -> str:
    return f"""[general]
framerate = {fps}
bars = {COLS}
autosens = 1
sensitivity = {sensitivity}
lower_cutoff_freq = 40
higher_cutoff_freq = 12000

[output]
method = raw
raw_target = /dev/stdout
data_format = binary
bit_format = 8bit
channels = mono

[smoothing]
monstercat = 1
waves = 0
noise_reduction = {noise_reduction}
"""


def sleep_interruptible(seconds: float, is_running: Callable[[], bool]) -> None:
    deadline = time.monotonic() + seconds
    while is_running():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.2, remaining))


def read_frame_poll(
    stdout_fd: int,
    hid_fd: int,
    buf: bytearray,
    is_running: Callable[[], bool],
) -> tuple[bytes | None, str | None]:
    """Read one COLS-byte frame from cava while watching hid_fd for unplug and signals."""
    poller = select.poll()
    poller.register(stdout_fd, select.POLLIN | select.POLLHUP | select.POLLERR)
    poller.register(hid_fd, select.POLLHUP | select.POLLERR)

    while len(buf) < COLS:
        if not is_running():
            return None, "stopped"
        events = poller.poll(250)
        for ev_fd, mask in events:
            if ev_fd == hid_fd and (mask & (select.POLLHUP | select.POLLERR)):
                return None, "disconnected"
            if ev_fd == stdout_fd:
                if mask & (select.POLLIN | select.POLLHUP):
                    chunk = os.read(stdout_fd, COLS - len(buf))
                    if not chunk:
                        return None, "cava_exited"
                    buf.extend(chunk)
                elif mask & select.POLLERR:
                    return None, "cava_exited"

    frame = bytes(buf[:COLS])
    del buf[:COLS]
    return frame, None


def run_session(
    hid_path: str,
    cava_bin: str,
    cfg_path: str,
    args: argparse.Namespace,
    mono_rgb: tuple[int, int, int],
    brightness: float,
    is_running: Callable[[], bool],
) -> str:
    """Stream cava to hid_path until stopped, unplugged, or cava exits.

    Returns one of: "stopped", "disconnected", "cava_exited".
    """
    fd = os.open(hid_path, os.O_WRONLY)
    proc = None
    reason = "stopped"
    try:
        proc = subprocess.Popen(
            [cava_bin, "-p", cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL if args.quiet else None,
        )
        if not args.quiet:
            print(
                f"CAVA -> AULA F75 ({hid_path}) | theme={args.theme} fps={args.fps} "
                f"brightness={brightness:.2f}",
                flush=True,
            )

        active = False
        last_sound = 0.0
        phase = 0.0
        peaks = [0.0] * COLS if args.peaks else None
        read_buf = bytearray()

        assert proc.stdout is not None
        stdout_fd = proc.stdout.fileno()

        while is_running():
            raw, stop_reason = read_frame_poll(stdout_fd, fd, read_buf, is_running)
            if stop_reason is not None or raw is None:
                reason = stop_reason or "stopped"
                if reason == "disconnected" and not args.quiet:
                    print("Keyboard disconnected over USB.", flush=True)
                break

            now = time.monotonic()
            max_val = max(raw)

            if max_val > args.threshold:
                last_sound = now
                if not active:
                    active = True
                    if not args.quiet:
                        print("Audio detected — streaming RGB...", flush=True)

            if active:
                if now - last_sound >= args.idle_secs:
                    try:
                        send_exit(fd)
                    except OSError:
                        reason = "disconnected"
                        if not args.quiet:
                            print("Keyboard disconnected over USB.", flush=True)
                        break
                    active = False
                    if peaks is not None:
                        peaks = [0.0] * COLS
                    if not args.quiet:
                        print("Silence — restored onboard lighting.", flush=True)
                    continue

                bars = [b / 255.0 for b in raw]
                if peaks is not None:
                    for i, v in enumerate(bars):
                        if v >= peaks[i]:
                            peaks[i] = v
                        else:
                            peaks[i] = max(0.0, peaks[i] - 1.2 / args.fps)

                phase = (phase + 0.004) % 1.0
                leds = render_bars(bars, args.theme, mono_rgb, brightness, phase, peaks)
                try:
                    send_frame(fd, leds)
                except OSError:
                    reason = "disconnected"
                    if not args.quiet:
                        print("Keyboard disconnected over USB.", flush=True)
                    break
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        if reason != "disconnected":
            send_exit(fd, ignore_errors=True)
        try:
            os.close(fd)
        except OSError:
            pass

    return reason


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--theme",
        choices=("gradient", "rainbow", "fire", "cyber", "mono"),
        default="gradient",
        help="color palette (default: gradient)",
    )
    ap.add_argument("--color", default="#00ffaa", help="hex color for --theme mono (default: #00ffaa)")
    ap.add_argument("--brightness", type=float, default=0.85, help="global brightness 0.05..1.0 (default: 0.85)")
    ap.add_argument("--fps", type=int, default=35, help="frame rate 1..120 (default: 35)")
    ap.add_argument("--sensitivity", type=int, default=100, help="cava sensitivity percentage (default: 100)")
    ap.add_argument("--noise-reduction", type=int, default=65, help="cava smoothing 0..100 (default: 65)")
    ap.add_argument("--threshold", type=int, default=4, help="silence threshold 0..255 (default: 4)")
    ap.add_argument(
        "--idle-secs",
        type=float,
        default=1.5,
        help="seconds of silence before restoring onboard lighting (default: 1.5)",
    )
    ap.add_argument("--peaks", action="store_true", help="draw falling white peak-hold dots")
    ap.add_argument("--daemon", action="store_true", help="wait for keyboard over USB and auto-reconnect on hotplug")
    ap.add_argument("--quiet", action="store_true", help="reduce log output")
    ap.add_argument("--demo", action="store_true", help="run a 4-second synthetic wave test without audio")
    args = ap.parse_args()

    if args.fps < 1 or args.fps > 120:
        ap.error("--fps must be between 1 and 120")
    if args.noise_reduction < 0 or args.noise_reduction > 100:
        ap.error("--noise-reduction must be between 0 and 100")
    if args.threshold < 0 or args.threshold > 255:
        ap.error("--threshold must be between 0 and 255")
    if args.idle_secs < 0:
        ap.error("--idle-secs must be non-negative")

    try:
        mono_rgb = parse_hex_color(args.color)
    except ValueError as exc:
        ap.error(str(exc))

    brightness = max(0.05, min(1.0, args.brightness))

    running = True

    def handle_sig(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    if args.demo:
        hid_path = find_raw_hid()
        if hid_path is None:
            sys.exit("error: AULA F75 Vial Raw HID interface (258a:010c, 0xFF60) not found.")
        fd = os.open(hid_path, os.O_WRONLY)
        print(f"Running 4s synthetic wave demo on {hid_path} (theme={args.theme})...", flush=True)
        try:
            t0 = time.monotonic()
            while running and (time.monotonic() - t0) < 4.0:
                dt = time.monotonic() - t0
                bars = [0.5 + 0.5 * math.sin(dt * 4.5 - c * 0.45) for c in range(COLS)]
                send_frame(fd, render_bars(bars, args.theme, mono_rgb, brightness, dt * 0.15))
                sleep_interruptible(1.0 / args.fps, lambda: running)
        finally:
            send_exit(fd, ignore_errors=True)
            os.close(fd)
        print("Done (onboard lighting restored).")
        return 0

    cava_bin = find_cava()
    cfg_text = make_cava_config(args.fps, args.sensitivity, args.noise_reduction)
    with tempfile.NamedTemporaryFile("w", prefix="aula-cava-", suffix=".conf", delete=False) as tf:
        tf.write(cfg_text)
        cfg_path = tf.name

    connected_once = False
    try:
        waited_msg = False
        while running:
            hid_path = find_raw_hid()
            if hid_path is None:
                if not args.daemon:
                    sys.exit(
                        "error: AULA F75 Vial Raw HID interface (258a:010c, 0xFF60) not found. "
                        "Plug in USB cable (or use --daemon to wait)."
                    )
                if not waited_msg and not args.quiet:
                    print("Waiting for AULA F75 over USB...", flush=True)
                    waited_msg = True
                sleep_interruptible(2.0, lambda: running)
                continue

            waited_msg = False
            try:
                connected_once = True
                reason = run_session(
                    hid_path,
                    cava_bin,
                    cfg_path,
                    args,
                    mono_rgb,
                    brightness,
                    lambda: running,
                )
            except PermissionError:
                if not args.daemon:
                    sys.exit(f"error: permission denied opening {hid_path} — check udev rules.")
                sleep_interruptible(2.0, lambda: running)
                continue
            except OSError:
                if not args.daemon:
                    return 1
                sleep_interruptible(2.0, lambda: running)
                continue

            if not args.daemon:
                break
            if not running:
                break
            if reason == "cava_exited":
                if not args.quiet:
                    print("cava exited unexpectedly — retrying in 2s...", file=sys.stderr, flush=True)
                sleep_interruptible(2.0, lambda: running)
            elif reason == "disconnected":
                sleep_interruptible(1.0, lambda: running)
    finally:
        try:
            os.unlink(cfg_path)
        except OSError:
            pass
        if connected_once and not args.quiet and not running:
            print("Stopped (onboard lighting restored).", flush=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
