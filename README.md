# Vial for the AULA F75, on SMK

Open firmware for the **Epomaker × AULA F75** that speaks **[Vial](https://get.vial.today/)**: remap
it, set up tap-hold, tap dance, combos, key overrides and lighting from Vial or
[vial.rocks](https://vial.rocks) in a browser — on Linux, macOS and Windows — and move your layout to
and from any other Vial keyboard. No vendor software, no JSON to load: the keyboard serves its own
definition.

![The AULA F75 in Vial (vial.rocks)](docs/images/vial-keymap.png)

This is a downstream of **[SMK](https://github.com/karstx/smk)** (Small Mechanical Keyboard firmware,
for SinoWealth 8051 keyboards) and its AULA F75 port ([Thaolia](https://github.com/Thaolia/smk_aulaF75), continued in [Dozairu's fork](https://github.com/Dozairu/smk_aulaF75)): it adds
a Vial layer and a QMK-style key engine on top. All the groundwork is theirs — see [Credits](#credits).

## What it adds

- **Vial protocol 6** with VialRGB: the keyboard serves its compressed
  definition, unlock with Esc + Enter, keymap / layers / encoder / macros / matrix tester.
- **A QMK-style key engine** ([`src/smk/action.c`](src/smk/action.c), portable C, host-tested):
  layers (`MO TG TO DF TT LM OSL`), mod-tap / layer-tap with tapping term, permissive hold, hold on
  other key, retro tapping, quick tap; one-shot mods and layers; modded keycodes.
- **Tap dance** (8), **combos** (8), **key overrides** (4) — configured from Vial's tabs.
- **QMK settings**: tap-hold, combo term, one-shot keys, Grave Escape, Magic (NKRO, Caps/Ctrl,
  Alt/GUI, Ctrl/GUI swaps…).
- **Quantum keycodes**: `QK_BOOT`, `EE_CLR`, Caps Word, Repeat / Alt Repeat, Layer Lock, tri-layer,
  Grave Escape, Space Cadet, combo on/off, the RGB / RM lighting keys.
- **Lighting from Vial**: every Aula effect (single colour and rainbow), speed, brightness, colour.
- **Keep your setup across flashes** (`*_flash_keep`), or flash clean (`*_flash`).
- **Wireless fixes**: 2.4 GHz / Bluetooth reports use the stock frame layout and are resent until the
  radio module ACKs them — no dropped keys, even with several held.
- **Battery at a glance**: hold **Fn+B** and the number row (1–0) shows the charge as a bar (green
  above 50 %, orange to 50 %, red to 20 %); let go and it disappears.
- **Mode-switch feedback**: flipping the switch sweeps a colour across the board: red for wired,
  green for 2.4 GHz, blue for Bluetooth.
- Smaller things: a clearer charging / full / low-battery status LED, `-Drgb_default_off`, a
  media-first F-row (`-Dfn_row_media`), indicator toggle keys.

Everything about the Vial side — what works, settings, lighting names, storage, tools, known gaps:
[docs/vial.md](docs/vial.md). The keyboard port itself (wireless, RGB engine, encoder…):
[docs/keyboards/aula-f75.md](docs/keyboards/aula-f75.md).

## Getting started (AULA F75)

### ⚠️ Before you flash

***The code here is tested only on my own AULA F75; I am not liable for any damage done to your keyboard.***

Flashing replaces the keyboard's firmware. It is reversible, but only if you **back up the stock
firmware first** and keep the copy somewhere safe, outside this repository (it is close-sourced, and it is
your only copy). The script below does that in one command. The way back, and what to do if a flash
goes wrong, are in [Backup, going back to stock, recovery](#backup-going-back-to-stock-recovery).

**Don't:** unplug during a flash; flash a build made for another keyboard; flash on battery (use the
cable, switch on wired). This has been tested on one unit (classic F75); other hardware revisions may
differ. You do this at your own risk.

### Flash a release (no building)

You don't need Nix or a compiler. [`tools/flash.py`](tools/flash.py) (Python 3.9+, nothing to
install) downloads the latest release and the flasher, checks the image against `SHA256SUMS`, asks
before it writes anything, and flashes. Download that one file:

```sh
curl -LO https://raw.githubusercontent.com/mathaimp/aula-f75-vial/main/tools/flash.py
# or: wget https://raw.githubusercontent.com/mathaimp/aula-f75-vial/main/tools/flash.py
```

(Windows PowerShell: `curl.exe -LO https://raw.githubusercontent.com/mathaimp/aula-f75-vial/main/tools/flash.py`.)
Read it, then run it with the cable in and the mode switch on wired:

```sh
python3 flash.py --backup-only   # first time only, while the keyboard still has its STOCK firmware. DO NOT SKIP!
python3 flash.py                 # flash the latest release (settings reset to defaults)
python3 flash.py --keep          # ...or flash it and keep your keymap and settings, useful for reflashing.
python3 flash.py --dry-run       # download and check everything, touch no keyboard
```

> ### ⚠️ First, back up your stock firmware
>
> Flashing replaces your keyboard's firmware, and a bad flash can leave it unusable. **Run
> `python3 flash.py --backup-only` before anything else**, with the keyboard still on its stock
> firmware and the cable in. It saves the stock firmware to `./f75_backup/` (with checksums): copy
> that folder somewhere safe, because it is your only way back to stock.

On Linux add `sudo` unless you installed the [udev rule](#linux-permissions). Use `--full` for the
image with auto-type and radio diagnostics. Windows: `py flash.py ...`. It has been tested on Linux
only (up to the flashing step; run it with `--dry-run` first).

Then open Vial ([desktop](https://get.vial.today/) or [vial.rocks](https://vial.rocks) in a
Chromium-based browser). The keyboard shows up as "AULA F75".

A release that changes the storage layout can't keep your settings (the keyboard then starts from
defaults, like a clean flash): save your layout in Vial first (File → Save current layout).

### Backup, going back to stock, recovery

These use `sinowisp`, the flasher `flash.py` downloads for you (it keeps a copy in
`~/.aula-f75-vial/sinowisp-*/`; other builds on the
[sinowisp releases page](https://github.com/karstx/sinowisp/releases/latest)).

**Back up by hand** (what `flash.py --backup-only` does):

```sh
sudo sinowisp read -d aula-f75 -s full     --format bin f75_stock_full.bin
sudo sinowisp read -d aula-f75 -s firmware --format bin f75_stock_firmware.bin
sha256sum f75_stock_*.bin > SHA256SUMS
```

**Going back to stock** at any time. Write the **`firmware`** file (61,440 bytes), never the `full`
one: that includes the bootloader, which `sinowisp` can't write and refuses ("Length Mismatch"):

```sh
sudo sinowisp write -d aula-f75 --format bin --reboot true --force f75_stock_firmware.bin
```

**What `sinowisp` touches.** It writes the new firmware *through the keyboard's own factory
bootloader* (the last 4 KB of flash, `0xF000–0xFFFF`), which it ***should*** never touch. As long as
that bootloader can be reached, the keyboard can always be flashed again, including back to stock.

**If a flash goes wrong:**

| What you see | What to do |
|---|---|
| The keyboard works (types, shows up over USB) | Nothing special: flash again. `sinowisp` asks the running firmware to jump into the bootloader. |
| Flash interrupted / keyboard dead, but it shows up as `0603:1020` when plugged in | The bootloader is waiting (it stays there when the firmware is incomplete). Flash again. |
| Nothing at all over USB, ever (firmware hangs before USB starts) | Only hardware recovery: open the case and use the JTAG pads with [sinodude](https://github.com/karstx/sinodude) — verified on this board with an ESP32-S3; see [docs/keyboards/aula-f75.md](docs/keyboards/aula-f75.md) ("JTAG hardware recovery"). |

### Flash by hand (without the script)

1. **Back up the stock firmware** (above). Do this first; it is your way back.

2. **Download the firmware** from the [latest release](https://github.com/mathaimp/aula-f75-vial/releases/latest):
   `aula-f75-vial-<version>.hex` (recommended) and `SHA256SUMS`. The `-full.hex` image also has the
   Fn+Space auto-type mode and Fn+R radio diagnostics, with much less code space to spare. Check the
   download against `SHA256SUMS` (`sha256sum`, `shasum -a 256` or `certutil -hashfile <file> SHA256`).

3. **Flash.** Cable in, mode switch on wired, then (use the file name you downloaded; on Linux add
   `sudo` unless you set up the [udev rule](#linux-permissions)):

   ```sh
   sinowisp write -d aula-f75 --reboot true --force aula-f75-vial-v0.1.0.hex
   ```

   `--force` skips `sinowisp`'s firmware size check. This is a **clean flash**: keymap, macros, Vial
   settings and lighting go back to defaults.

   **Updating and keeping your settings:** [`utils/flash_keep.py`](utils/flash_keep.py) (needs Python 3)
   reads the current flash first and carries the saved-data sectors into the new image. If the read
   fails, nothing is written. Download it next to the `.hex` and run:

   ```sh
   python3 -I flash_keep.py --sinowisp ./sinowisp --device aula-f75 --keep 58368 60928 aula-f75-vial-v0.1.0.hex
   ```

4. **Open Vial** as above.

### Build from source

1. **Get the code and the tools.** The build environment comes from [Nix](https://nixos.org/) (with
   flakes enabled): `nix develop` gives SDCC, meson, `sinowisp` and the rest.

   ```sh
   git clone -b main https://github.com/mathaimp/aula-f75-vial.git
   cd aula-f75-vial
   nix develop
   ```

2. **Back up the stock firmware** — see [Backup](#backup-going-back-to-stock-recovery).

3. **Build.** `autotype` (Fn+Space anti-idle mode) and `rf_diag` (Fn+R radio diagnostics) are
   optional extras; leaving them out frees code space.

   ```sh
   meson setup build-vial -Dvia=enabled -Dvial=enabled --buildtype=release \
         -Dautotype=false -Drf_diag=false
   meson compile -C build-vial aula-f75_default_smk.hex
   ```

4. **Flash** over USB, cable in, switch on wired:

   ```sh
   meson compile -C build-vial aula-f75_default_flash        # clean: everything to defaults
   meson compile -C build-vial aula-f75_default_flash_keep   # keep your keymap and settings
   ```

   Without root this needs a udev rule (below); otherwise run the above with `sudo` — the commands
   are in [docs/vial.md](docs/vial.md).

5. **Open Vial** ([desktop](https://get.vial.today/) or [vial.rocks](https://vial.rocks) in a
   Chromium-based browser). The keyboard shows up as "AULA F75".

### Linux permissions

Vial needs read/write access to the keyboard's `hidraw` nodes, and `sinowisp` (the flasher) to its raw
USB device, in normal mode (`258a:010c`) and in bootloader mode (`0603:1020`). Without that you get
"permission denied". On most distributions, install the rules from
[`utils/70-aula-f75-vial.rules`](utils/70-aula-f75-vial.rules), then unplug and replug the keyboard:

```sh
sudo cp utils/70-aula-f75-vial.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
```

On NixOS:

```nix
services.udev.extraRules = ''
  KERNEL=="hidraw*", ATTRS{idVendor}=="258a", ATTRS{idProduct}=="010c", MODE="0660", GROUP="users"
  KERNEL=="hidraw*", ATTRS{idVendor}=="0603", ATTRS{idProduct}=="1020", MODE="0660", GROUP="users"
  SUBSYSTEM=="usb", ATTR{idVendor}=="258a", ATTR{idProduct}=="010c", MODE="0660", GROUP="users"
  SUBSYSTEM=="usb", ATTR{idVendor}=="0603", ATTR{idProduct}=="1020", MODE="0660", GROUP="users"
'';
```

**Wireless.** The mode switch selects wired / 2.4 GHz / Bluetooth. Bluetooth: Fn+1/2/3 picks a slot,
the same key again (or Fn+`) starts pairing; the PC sees "AULA-F75 5.0 KB".

## Programming tools

| Tool | Hardware | Interface | Notes |
| ---- | -------- | --------- | ----- |
| [sinowisp](https://github.com/karstx/sinowisp) | None, just USB | ISP | Writes the application through the board's ISP bootloader (stock or SMK's). Cannot write the bootloader region, so it can't recover a board whose bootloader is gone or unreachable. Used by the `*_flash` / `*_flash_keep` targets. |
| [sinodude](https://github.com/karstx/sinodude) + [sinodude-serial](https://github.com/karstx/sinodude/tree/main/firmware) | Arduino Nano (ATmega328P/PB), or an ESP32-S3 port | ICP / JTAG | Reads and writes the whole flash, including the bootloader: the hardware recovery path. Used by the `*_full_flash` targets. |
| [sinodude](https://github.com/karstx/sinodude) + SinoLink | SinoWealth SinoLink dongle | ICP | Same, through the vendor's dongle (`-Dicp_programmer=sinolink`). |
| ProWriter + SinoLink | SinoWealth SinoLink dongle | ICP | SinoWealth's own Windows tool; write `<board>_<layout>_full.hex`. |

SMK also ships [its own ISP bootloader](docs/bootloader.md) (hold **S + M + K** while plugging in to
reach ISP whatever the firmware does). It can only be installed over ICP/JTAG; the flow above keeps
the AULA factory bootloader instead.

## Development

```sh
meson setup build                                  # any board, default options
meson compile -C build nuphy-air60_default_smk.hex # <board>_<layout>_smk.hex
meson compile -C build nuphy-air60_default_flash   # write it with sinowisp
meson test -C build-vial                           # all tests; add `action` for just the key engine
```

- **Options** (`meson configure`): `via`, `vial`, `nkro`, `sleep`, `rgb_default_off`,
  `fn_row_media`, `autotype`, `rf_diag`, … — see [`meson.options`](meson.options).
- **Tests** ([`tests/`](tests)): `unit/` runs the key engine on the PC; `wireless/` runs the real AULA
  F75 image with a fake radio and checks what the PC would see; `sim/` and `bootloader/` run the real
  images in a simulator (patched uCsim, from the flake). `meson test` builds what
  they need. CI runs them on every push to `main`, and before a release.
- **[`tools/vial_probe.py`](tools/vial_probe.py)** checks the whole Vial protocol on a connected
  keyboard, read-only.
- **Debug console**: debug builds send their log as HID reports; `smk-console`
  ([tools/smk-console](tools/smk-console)) prints them:
  `cargo run --release --manifest-path tools/smk-console/Cargo.toml -- 258a:010c`.

More: [VIA](docs/via.md), [Vial](docs/vial.md), [ISP bootloader](docs/bootloader.md), platform notes
for the [SH68F90 / SH68F90A](docs/platforms/sh68f90.md), [SH68F881](docs/platforms/sh68f881.md) and
[SH68F89](docs/platforms/sh68f89.md).

## Credits

- **[SMK](https://github.com/karstx/smk)** by **Karolis Stasaitis ([karstx](https://github.com/karstx))**
  and contributors — the firmware this is built on: the SinoWealth 8051 platform, USB stack, ISP
  bootloader, build system and simulator tests, plus the
  [sinowisp](https://github.com/karstx/sinowisp) and [sinodude](https://github.com/karstx/sinodude)
  flashing tools. VIA / dynamic keymap support was started by aierm.
  [SMK on Discord](https://discord.gg/SZFBDBuxrK).
- **[smk_aulaF75](https://github.com/Thaolia/smk_aulaF75)** by **[Thaolia](https://github.com/Thaolia)**,
  continued in **[Dozairu](https://github.com/Dozairu)**'s
  [fork](https://github.com/Dozairu/smk_aulaF75) (with commits from james and others) — the AULA F75
  port, reverse-engineered from a stock firmware dump: wireless (2.4 GHz / Bluetooth), the RGB engine
  and effects, encoder, battery, indicators, VIA menus. This repository is forked from Dozairu's.
- **[Vial](https://get.vial.today/)** and **[QMK](https://qmk.fm/)** — the protocol, GUI and the key
  behaviours this firmware follows, so layouts stay portable.
