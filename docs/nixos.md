# Nix Flake & NixOS Module

This repository's [flake.nix](../flake.nix) exposes the compiled AULA F75 Vial firmware, flashing/backup/restore CLI tools, udev rules, an overlay, and a NixOS module (`nixosModules.default` / `nixosModules.aula-f75`).

## Quick start (without installing the module)

All CLI tools can be run directly with `nix run`:

```sh
# Read-only status: USB/HID devices, stock vs Vial mode, udev permissions, backups, built .hex SHA-256
nix run github:mathaimp/aula-f75-vial#status

# Back up the current firmware (full 64 KiB + 60 KiB firmware + SHA256SUMS + metadata)
nix run github:mathaimp/aula-f75-vial#backup

# Flash the flake-built Vial firmware (prompts to back up first if stock firmware is detected)
nix run github:mathaimp/aula-f75-vial

# Reflash while preserving your Vial keymap, macros, and settings
nix run github:mathaimp/aula-f75-vial -- --keep

# Restore a backed-up 61,440-byte stock f75_firmware.bin
nix run github:mathaimp/aula-f75-vial#restore

# Verify the live Vial protocol handshake against the built vial.json (read-only)
nix run github:mathaimp/aula-f75-vial#vial-probe

# Inspect or apply live Vial settings over Raw HID (read-only show, or flash-safe diff apply)
nix run github:mathaimp/aula-f75-vial#config -- show
nix run github:mathaimp/aula-f75-vial#config -- apply ./my-config.json

# Run the real-time CAVA audio spectrum RGB visualizer (RAM-only, zero flash wear)
nix run github:mathaimp/aula-f75-vial#cava -- --theme gradient --peaks

# Run sinowisp directly
nix run github:mathaimp/aula-f75-vial#sinowisp -- --help
```

*(Prefix with `sudo` or `doas` if the udev rules are not installed yet.)*

## NixOS Module

### Standard NixOS flake

```nix
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
    aula-f75 = {
      url = "github:mathaimp/aula-f75-vial";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { nixpkgs, aula-f75, ... }: {
    nixosConfigurations.my-host = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      modules = [
        aula-f75.nixosModules.default
        {
          hardware.aula-f75 = {
            enable = true;
            installVial = true;
            # Optional:
            # backup.factoryFirmwarePath = "/var/lib/aula-f75/backups/stock/f75_firmware.bin";
            # firmware.fnRowMedia = true;
            # firmware.rgbDefaultOff = true;
            # openrgb.enable = true;
          };
        }
      ];
    };
  };
}
```

### `den` / `flake-file` aspect example

```nix
{
  flake-file.inputs.aula-f75 = {
    url = "github:mathaimp/aula-f75-vial";
    inputs.nixpkgs.follows = "nixpkgs";
  };

  den.aspects.aula-f75.nixos =
    { inputs, ... }:
    {
      imports = [ inputs.aula-f75.nixosModules.default ];

      hardware.aula-f75 = {
        enable = true;
        installVial = true;
      };
    };
}
```

After switching your NixOS configuration, **unplug and replug the keyboard** so udev applies `70-aula-f75-vial.rules` (`MODE="0660", GROUP="users", TAG+="uaccess"`) to the USB and `hidraw` device nodes.

### Declarative keyboard settings (`hardware.aula-f75.settings`)

You can declaratively configure runtime keyboard settings (backlight/RGB, indicator LEDs, wireless idle/sleep timeouts, QMK settings, sparse keymap overrides, rotary encoder, tap dance, combos, key overrides, or a Vial-exported `.vil` file) right from NixOS. The module generates a JSON file in `/nix/store`, exports `AULA_F75_CONFIG_FILE`, and optionally runs `aula-f75-config apply --if-present --quiet` on boot/switch and whenever the keyboard is plugged in over USB.

`aula-f75-config apply` always reads the keyboard's live values first and only sends HID writes for fields that actually changed (0 flash writes when already up to date).

```nix
hardware.aula-f75 = {
  enable = true;
  installVial = true;

  settings = {
    autoApply = true; # apply on boot/switch and on USB plug-in
    # vilFile = ./my-vial-layout.vil; # optional base Vial layout applied before overrides below

    lighting = {
      effect = "solid"; # off, direct, solid, gaming, vertical_wave, horizontal_wave,
                        # shimmer, vertical_rainbow, key_wave, radial, rain, reactive,
                        # ripple, lake, twinkle, snake
      rainbow = false;
      color = "#ff8800"; # hex #RRGGBB (or set hue / saturation 0..255 directly)
      brightness = 141;  # 0..255 (10 stock levels)
      speed = 127;       # 0..255 (5 stock levels)
    };

    indicators = {
      connectionFlashes = true; # Esc/F1 wireless status flashes
      capsLockLight = true;     # Caps Lock LED
      batteryLight = false;     # charging breathing & low-battery LED
    };

    wireless = {
      lightsOffIdle = "1m"; # never | 30s | 1m | 5m
      sleepIdle = "10m";    # 2m | 10m | 30m | never
      knobWake = true;      # turning the knob wakes from wireless sleep
    };

    qmkSettings = {
      tappingTerm = 200;
      permissiveHold = true;
      magic.nkro = true;
    };

    # Sparse per-layer overrides ("row,col" -> QMK/Vial keycode or integer)
    keymap."0" = {
      "3,0" = "LCTL_T(KC_ESC)";
    };

    encoders."0" = {
      ccw = "KC_VOLD";
      cw = "KC_VOLU";
    };
  };
};
```

## Module options

All options live under `hardware.aula-f75`:

| Option | Type | Default | Description |
|---|---|---|---|
| `enable` | `bool` | `false` | Enable the AULA F75 module. |
| `udev.enable` | `bool` | `true` | Install `/lib/udev/rules.d/70-aula-f75-vial.rules` for normal (`258a:010c`) and ISP bootloader (`0603:1020`) modes. |
| `udev.group` | `string` | `"users"` | Group granted `0660` access on `hidraw`/`usb` nodes (in addition to `TAG+="uaccess"`) and write access to `backup.dir`. |
| `backup.enable` | `bool` | `true` | Create `backup.dir` via `systemd-tmpfiles` (`0775 root <udev.group>`) and export `AULA_F75_BACKUP_DIR`. |
| `backup.dir` | `string` | `"/var/lib/aula-f75/backups"` | Persistent directory where `aula-f75-backup` saves timestamped dumps and checksums. |
| `backup.factoryFirmwarePath` | `null \| path \| string` | `null` | Default 61,440-byte `f75_firmware.bin` used by `aula-f75-restore` and `aula-f75-flash`'s backup check. |
| `firmware.fnRowMedia` | `bool` | `false` | Build default keymap with media/brightness on the plain F-row and F1–F12 behind `Fn`. |
| `firmware.rgbDefaultOff` | `bool` | `false` | Boot with RGB effects off after a clean flash or factory reset. |
| `firmware.nkro` | `bool` | `true` | Enable N-Key Rollover (NKRO). |
| `firmware.sleep` | `bool` | `true` | Enable inactivity Power-Down sleep mode. |
| `firmware.autotype` | `bool` | `false` | Enable `Fn+Space` anti-idle macro (disabled by default; does not fit in standard Vial builds). |
| `firmware.rfDiag` | `bool` | `false` | Enable `Fn+R` wireless diagnostic LED overlay. |
| `firmware.extraMesonFlags` | `list of string` | `[]` | Extra flags appended to `meson` when compiling the firmware. |
| `firmware.package` | `package` (read-only) | *(computed)* | The compiled firmware derivation containing `aula-f75_default_smk.hex`, `.mem`, `.map`, `vial.json`, `SHA256SUMS`, and `openrgb-snippet.json`. |
| `settings.enable` | `bool` | `true` | Generate `aula-f75-config.json` when any `settings.*` field is set and export `AULA_F75_CONFIG_FILE`. |
| `settings.autoApply` | `bool` | `false` | Run `aula-f75-config apply --if-present --quiet` via systemd on boot/switch and USB plug-in. |
| `settings.configFile` | `null \| package` (read-only) | *(computed)* | Generated JSON file in `/nix/store`. |
| `settings.vilFile` | `null \| path \| string` | `null` | Optional Vial-exported `.vil` layout file applied before explicit overrides. |
| `settings.lighting.*` | attrset | `{}` | `effect`, `rainbow`, `color` (`#RRGGBB`), `hue`, `saturation`, `brightness`, `speed`. |
| `settings.indicators.*` | attrset | `{}` | `connectionFlashes`, `capsLockLight`, `batteryLight`. |
| `settings.wireless.*` | attrset | `{}` | `lightsOffIdle` (`never`/`30s`/`1m`/`5m`), `sleepIdle` (`2m`/`10m`/`30m`/`never`), `knobWake`. |
| `settings.qmkSettings.*` | attrset | `{}` | `tappingTerm`, `quickTapTerm`, `tappingToggle`, `permissiveHold`, `holdOnOtherKeyPress`, `retroTapping`, `comboTerm`, `oneShotTimeout`, `oneShotTapToggle`, `graveEscape.*`, `magic.*`. |
| `settings.keymap` | `attrsOf (attrsOf keycode)` | `{}` | Sparse per-layer `"row,col"` keycode overrides (supports QMK/Vial names like `MO(1)`, `LT(1, KC_SPC)`, `LCTL_T(KC_ESC)`, `BAT_SHOW`, etc.). |
| `settings.encoders` | `attrsOf { ccw, cw }` | `{}` | Per-layer rotary encoder CCW/CW keycodes. |
| `settings.tapDance` | `attrsOf { ... }` | `{}` | Tap dance entries `"0"`..`"7"`. |
| `settings.combos` | `attrsOf { keys, output }` | `{}` | Combo entries `"0"`..`"7"`. |
| `settings.keyOverrides` | `attrsOf { ... }` | `{}` | Key override entries `"0"`..`"3"`. |
| `installTools` | `bool` | `true` | Add `aula-f75-flash`, `aula-f75-backup`, `aula-f75-restore`, `aula-f75-status`, `aula-f75-config`, `aula-f75-cava`, `aula-f75-vial-probe`, and `sinowisp` to `environment.systemPackages`. |
| `installVial` | `bool` | `false` | Install the Vial desktop GUI (`pkgs.vial`). |
| `openrgb.enable` | `bool` | `false` | Enable `services.hardware.openrgb` and install `pkgs.openrgb`. |
| `cava.enable` | `bool` | `false` | Enable the `aula-f75-cava` systemd user service (auto-connects over USB, streams per-key RGB while audio plays, restores onboard lighting on silence; 100% RAM-only, zero flash wear). |
| `cava.theme` | `enum` | `"gradient"` | Palette: `gradient`, `rainbow`, `fire`, `cyber`, or `mono`. |
| `cava.color` | `string` | `"#00ffaa"` | Hex `#RRGGBB` color when `cava.theme = "mono"`. |
| `cava.brightness` | `number` (`0.05..1.0`) | `0.85` | Visualizer brightness (`0.05..1.0`). |
| `cava.fps` | `int` (`1..120`) | `35` | Animation frame rate (`1..120`). |
| `cava.sensitivity` | `int` (`> 0`) | `100` | CAVA sensitivity percentage. |
| `cava.noiseReduction` | `int` (`0..100`) | `65` | CAVA smoothing (`0..100`). |
| `cava.threshold` | `int` (`0..255`) | `4` | Silence threshold (`0..255`). |
| `cava.idleSecs` | `number` (`>= 0`) | `1.5` | Seconds of silence before sending `0xF1` to restore onboard lighting. |
| `cava.peaks` | `bool` | `false` | Draw falling white peak-hold dots above bars. |
| `cava.extraArgs` | `list of string` | `[]` | Extra CLI flags passed to `aula-f75-cava`. |

## Installed CLI tools

When `installTools = true` (the default), the following commands are on your `PATH`:

- **`aula-f75-cava`**: Real-time 15-band CAVA audio visualizer over fire-and-forget `0xF0`/`0xF1` Raw HID (`--theme`, `--color`, `--brightness`, `--fps`, `--peaks`, `--daemon`, `--demo`).
- **`aula-f75-config`**: Read, export, and declaratively apply runtime settings over Vial Raw HID (`show [--json] [--keymap]`, `export <file.json>`, `apply [config.json] [--dry-run] [--if-present] [--quiet]`).
- **`aula-f75-status`**: Read-only check of connected AULA F75 USB devices (`258a:010c`, `0603:1020`, `3554:fa09`), running firmware flavor (stock `BY Tech` vs Vial `vial:f64c2b3c`), `hidraw`/USB permissions, built `.hex` SHA-256 and memory usage, declarative config path, and detected backups.
- **`aula-f75-backup`**: Reads both `f75_full.bin` (65,536 B) and `f75_firmware.bin` (61,440 B) into a timestamped subdirectory (`<backupDir>/<YYYYMMDD-HHMMSS>-<stock|vial|smk>/`), computes `SHA256SUMS` and `metadata.json`, and checks the factory bootloader MD5 (`3e0ebd0c440af5236d7ff8872343f85d`).
- **`aula-f75-flash`**: Flashes the Nix-built `firmware.package` by default (no runtime GitHub downloads).
  - `--keep`: preserve Vial keymap, macros, and settings across reflashes.
  - `--release`: download and verify the latest GitHub Release `.hex` instead of using the Nix-built image.
  - `--hex <file>`: flash a custom `.hex` image.
  - `--dry-run`: print commands without touching the keyboard.
  - `--skip-backup-check`: skip the stock-firmware backup prompt.
- **`aula-f75-restore [path/to/f75_firmware.bin]`**: Verifies exact size (`61,440` B, rejecting 65,536 B full dumps) and `SHA256SUMS` (if present), prompts for confirmation, and flashes back to stock.
- **`aula-f75-vial-probe`**: Runs `tools/vial_probe.py` against the live keyboard and compares its compressed definition with the built `vial.json` (pass `--no-compare` to skip the file comparison).
- **`sinowisp`**: The underlying SinoWealth USB ISP flasher.

## Stock firmware backup & restore workflow

The factory firmware is closed-source and should **not** be committed to a public git repository.

1. **Before flashing for the first time** (cable in, mode switch on wired):
   ```sh
   aula-f75-backup
   ```
   When stock firmware is detected, `aula-f75-backup` creates `<backupDir>/stock -> <timestamp>-stock`. Later backups of Vial firmware are saved in their own timestamped directories without overwriting the `stock` symlink.
2. **Migrating an existing `./f75_backup` directory** into the module's default backup directory:
   ```sh
   sudo mkdir -p /var/lib/aula-f75/backups/stock
   sudo cp f75_backup/* /var/lib/aula-f75/backups/stock/
   ```
   Then `aula-f75-status` and `aula-f75-restore` will discover it automatically (or point `hardware.aula-f75.backup.factoryFirmwarePath` to it explicitly).
3. **Flashing with safety check**: If `aula-f75-flash` detects the keyboard is still running stock `BY Tech` firmware and no stock backup exists yet, it prompts to run `aula-f75-backup` first.
4. **Restoring stock firmware** at any time:
   ```sh
   aula-f75-restore
   ```

> **Note on `factoryFirmwarePath`:** Passing a string path (e.g. `"/var/lib/aula-f75/backups/stock/f75_firmware.bin"`) reads the file from disk without copying it into `/nix/store`. Passing a Nix path (`./f75_firmware.bin`) copies it into the world-readable `/nix/store` — only do that in a private configuration.

## OpenRGB setup

If you set `hardware.aula-f75.openrgb.enable = true`, add the snippet from `share/aula-f75/firmware/openrgb-snippet.json` (also in [docs/vial.md](vial.md#openrgb)) to `~/.config/OpenRGB/OpenRGB.json`:

```json
"QMKVialRGBDevices": {
  "devices": [
    { "name": "AULA F75", "usb_vid": "258A", "usb_pid": "010C" }
  ]
}
```

## Other flake outputs

- **`packages.<system>`**: `default` (`flash`), `firmware`, `flash`, `backup`, `restore`, `status`, `config`, `cava`, `vial-probe`, `tools`, `udev-rules`, `sinowisp`, `ucsim-sh68f90`.
- **`overlays.default`**: Exposes `pkgs.aula-f75` (including `mkFirmware`, `mkUdevRules`, and `mkToolkit` builders).
- **`devShells.<system>.tools`**: Lightweight shell with the compiled toolkit, `sdcc`, `meson`, `ninja`, `python3`, and `usbutils` (without building `ucsim-sh68f90`).
- **`devShells.<system>.default`**: Full upstream firmware development shell including `ucsim-sh68f90` and `sinodude`.
- **`checks.<system>`**: Validates firmware build + unit tests, Python script unit tests (`scripts-test`), shell scripts (`shellcheck`), udev rules, and NixOS module evaluation (`nix flake check`).
