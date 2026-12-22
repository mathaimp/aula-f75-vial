{
  src,
  sinowisp,
}:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.hardware.aula-f75;
  pkgLib = import ./packages.nix {
    inherit pkgs src;
    sinowisp = sinowisp.packages.${pkgs.stdenv.hostPlatform.system}.default;
  };

  builtFirmware = pkgLib.mkFirmware {
    inherit (cfg.firmware)
      fnRowMedia
      rgbDefaultOff
      nkro
      sleep
      autotype
      rfDiag
      extraMesonFlags
      ;
  };

  # Strip nulls and empty attrsets recursively so omitted options remain untouched on the keyboard.
  cleanValue =
    v:
    if builtins.isAttrs v then
      let
        filtered = lib.filterAttrs (_: x: x != null) (builtins.mapAttrs (_: cleanValue) v);
      in
      if filtered == { } then null else filtered
    else
      v;

  settingsRaw = {
    vilFile = if cfg.settings.vilFile != null then toString cfg.settings.vilFile else null;
    inherit (cfg.settings)
      lighting
      indicators
      wireless
      qmkSettings
      keymap
      encoders
      tapDance
      combos
      keyOverrides
      ;
  };

  cleanedSettings =
    let
      c = cleanValue settingsRaw;
    in
    if c == null then { } else c;

  hasSettings = cfg.settings.enable && (cleanedSettings != { });

  generatedConfigFile = pkgs.writeText "aula-f75-config.json" (builtins.toJSON cleanedSettings);

  toolkit = pkgLib.mkToolkit {
    firmware = builtFirmware;
    backupDir = if cfg.backup.enable then cfg.backup.dir else null;
    inherit (cfg.backup) factoryFirmwarePath;
    configFile = if hasSettings then generatedConfigFile else null;
  };

  udevPkg = pkgLib.mkUdevRules {
    inherit (cfg.udev) group;
    autoApplyService = hasSettings && cfg.settings.autoApply;
  };

  applyCmd = "${toolkit.config}/bin/aula-f75-config apply --if-present --quiet ${generatedConfigFile}";

  hexColorType = lib.types.strMatching "#?[0-9a-fA-F]{6}";
  nonNegativeNumber = lib.types.addCheck lib.types.number (x: x >= 0);

  nullableBool = lib.mkOption {
    type = lib.types.nullOr lib.types.bool;
    default = null;
  };

  nullableByte = lib.mkOption {
    type = lib.types.nullOr (lib.types.ints.between 0 255);
    default = null;
  };

  nullableU16 = lib.mkOption {
    type = lib.types.nullOr (lib.types.ints.between 0 65535);
    default = null;
  };

  keycodeType = lib.types.either lib.types.str (lib.types.ints.between 0 65535);
  mod8Type = lib.types.either (lib.types.ints.between 0 255) (
    lib.types.either lib.types.str (lib.types.listOf lib.types.str)
  );
in
{
  options.hardware.aula-f75 = {
    enable = lib.mkEnableOption "AULA F75 Vial firmware build, udev rules, and backup/flashing tools";

    udev = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Install udev rules granting access to the AULA F75 in normal (258a:010c) and ISP bootloader (0603:1020) modes.";
      };

      group = lib.mkOption {
        type = lib.types.str;
        default = "users";
        description = "System group granted 0660 access to the AULA F75 USB and hidraw device nodes (in addition to TAG+=\"uaccess\").";
      };
    };

    backup = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Create a persistent backup directory for stock/existing firmware dumps via systemd-tmpfiles.";
      };

      dir = lib.mkOption {
        type = lib.types.str;
        default = "/var/lib/aula-f75/backups";
        description = "Directory where aula-f75-backup stores timestamped firmware dumps and SHA256SUMS.";
      };

      factoryFirmwarePath = lib.mkOption {
        type = lib.types.nullOr (lib.types.either lib.types.path lib.types.str);
        default = null;
        example = "/var/lib/aula-f75/backups/stock/f75_firmware.bin";
        description = ''
          Optional path to a backed-up 61,440-byte stock f75_firmware.bin used as the
          default source for aula-f75-restore and recognized by aula-f75-flash's safety check.
          Use a string path on disk (or a Nix path in a private repo only, since the factory
          firmware is closed-source).
        '';
      };
    };

    firmware = {
      fnRowMedia = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Put media/brightness keys on the plain F-row and F1..F12 behind Fn in the compiled firmware defaults.";
      };

      rgbDefaultOff = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Boot with RGB effects off after a clean flash or factory reset.";
      };

      nkro = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Enable N-Key Rollover (NKRO) support in the compiled firmware.";
      };

      sleep = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Enable inactivity Power-Down sleep mode in the compiled firmware.";
      };

      autotype = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Enable Fn+Space anti-idle autotype (does not fit in Vial builds by default).";
      };

      rfDiag = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Enable Fn+R radio diagnostic LED overlay.";
      };

      extraMesonFlags = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Extra flags passed to meson when compiling the AULA F75 Vial firmware.";
      };

      package = lib.mkOption {
        type = lib.types.package;
        readOnly = true;
        default = builtFirmware;
        description = "The compiled AULA F75 Vial firmware derivation (.hex, .mem, .map, vial.json, SHA256SUMS).";
      };
    };

    settings = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Generate a declarative JSON config from hardware.aula-f75.settings and point AULA_F75_CONFIG_FILE at it.";
      };

      autoApply = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Automatically apply hardware.aula-f75.settings via systemd on boot/switch and whenever the keyboard is plugged in over USB (diffs first so unchanged fields cause zero flash writes).";
      };

      configFile = lib.mkOption {
        type = lib.types.nullOr lib.types.package;
        readOnly = true;
        default = if hasSettings then generatedConfigFile else null;
        description = "The generated aula-f75-config.json file in the Nix store (null if no settings are specified).";
      };

      vilFile = lib.mkOption {
        type = lib.types.nullOr (lib.types.either lib.types.path lib.types.str);
        default = null;
        description = "Optional Vial-exported .vil JSON file applied before any explicit overrides below.";
      };

      lighting = {
        effect = lib.mkOption {
          type = lib.types.nullOr (
            lib.types.either (lib.types.enum [
              "off"
              "direct"
              "solid"
              "gaming"
              "vertical_wave"
              "horizontal_wave"
              "shimmer"
              "vertical_rainbow"
              "key_wave"
              "radial"
              "rain"
              "reactive"
              "ripple"
              "lake"
              "twinkle"
              "snake"
            ]) (lib.types.ints.between 0 65535)
          );
          default = null;
          description = "Backlight effect name (or raw VialRGB effect ID).";
        };

        rainbow = nullableBool // {
          description = "Use the rainbow variant of the selected effect (false = single color). Defaults to false when color/hue/saturation is set.";
        };

        color = lib.mkOption {
          type = lib.types.nullOr hexColorType;
          default = null;
          example = "#ff8800";
          description = "Hex color (#RRGGBB) converted to VialRGB hue and saturation.";
        };

        hue = nullableByte // {
          description = "VialRGB hue (0..255). Overrides hue derived from color.";
        };

        saturation = nullableByte // {
          description = "VialRGB saturation (0..255; 0 = white). Overrides saturation derived from color.";
        };

        brightness = nullableByte // {
          description = "Backlight brightness (0..255, mapped onto the 10 stock levels).";
        };

        speed = nullableByte // {
          description = "Effect animation speed (0..255, mapped onto the 5 stock levels).";
        };
      };

      indicators = {
        connectionFlashes = nullableBool // {
          description = "Enable the Esc/F1 wireless connection status flashes.";
        };

        capsLockLight = nullableBool // {
          description = "Enable the Caps Lock indicator LED.";
        };

        batteryLight = nullableBool // {
          description = "Enable the charging breathing and low-battery indicator LED.";
        };
      };

      wireless = {
        lightsOffIdle = lib.mkOption {
          type = lib.types.nullOr (
            lib.types.enum [
              "never"
              "30s"
              "1m"
              "5m"
            ]
          );
          default = null;
          description = "Turn backlight off after idle time in wireless mode.";
        };

        sleepIdle = lib.mkOption {
          type = lib.types.nullOr (
            lib.types.enum [
              "2m"
              "10m"
              "30m"
              "never"
            ]
          );
          default = null;
          description = "Enter deep sleep after idle time in wireless mode.";
        };

        knobWake = nullableBool // {
          description = "Whether turning the rotary knob wakes the keyboard from wireless sleep.";
        };
      };

      qmkSettings = {
        tappingTerm = nullableU16 // {
          description = "Tap-hold tapping term in milliseconds (default: 200).";
        };
        quickTapTerm = nullableU16 // {
          description = "Quick tap term in milliseconds (default: 200).";
        };
        tappingToggle = nullableByte // {
          description = "Number of taps to toggle a TT() layer (default: 5).";
        };
        permissiveHold = nullableBool // {
          description = "Enable QMK permissive hold.";
        };
        holdOnOtherKeyPress = nullableBool // {
          description = "Enable QMK hold on other key press.";
        };
        retroTapping = nullableBool // {
          description = "Enable QMK retro tapping.";
        };
        comboTerm = nullableU16 // {
          description = "Combo window in milliseconds (default: 50).";
        };
        oneShotTimeout = nullableU16 // {
          description = "One-shot key timeout in milliseconds (default: 5000, 0 = never).";
        };
        oneShotTapToggle = nullableByte // {
          description = "Taps required to lock a one-shot modifier (default: 0 = off).";
        };
        graveEscape = {
          alt = nullableBool;
          ctrl = nullableBool;
          gui = nullableBool;
          shift = nullableBool;
        };
        magic = {
          nkro = nullableBool;
          swapCapsLCtrl = nullableBool;
          capsAsCtrl = nullableBool;
          swapLAltLGui = nullableBool;
          swapRAltRGui = nullableBool;
          noGui = nullableBool;
          swapGrvEsc = nullableBool;
          swapBslsBspc = nullableBool;
          swapLCtlLGui = nullableBool;
          swapRCtlRGui = nullableBool;
        };
      };

      keymap = lib.mkOption {
        type = lib.types.attrsOf (lib.types.attrsOf keycodeType);
        default = { };
        example = {
          "0" = {
            "3,0" = "LCTL_T(KC_ESC)";
          };
        };
        description = "Sparse per-layer key overrides mapped by \"row,col\" -> QMK/Vial keycode name or integer.";
      };

      encoders = lib.mkOption {
        type = lib.types.attrsOf (
          lib.types.submodule {
            options = {
              ccw = lib.mkOption {
                type = lib.types.nullOr keycodeType;
                default = null;
              };
              cw = lib.mkOption {
                type = lib.types.nullOr keycodeType;
                default = null;
              };
            };
          }
        );
        default = { };
        example = {
          "0" = {
            ccw = "KC_VOLD";
            cw = "KC_VOLU";
          };
        };
        description = "Per-layer rotary encoder CCW/CW keycode assignments.";
      };

      tapDance = lib.mkOption {
        type = lib.types.attrsOf (
          lib.types.submodule {
            options = {
              onTap = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
              onHold = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
              onDoubleTap = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
              onTapHold = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
              tappingTerm = lib.mkOption {
                type = lib.types.ints.between 0 65535;
                default = 200;
              };
            };
          }
        );
        default = { };
        description = "Tap dance entries indexed \"0\"..\"7\".";
      };

      combos = lib.mkOption {
        type = lib.types.attrsOf (
          lib.types.submodule {
            options = {
              keys = lib.mkOption {
                type = lib.types.listOf keycodeType;
                default = [ ];
              };
              output = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
            };
          }
        );
        default = { };
        description = "Combo entries indexed \"0\"..\"7\" (up to 4 input keys each).";
      };

      keyOverrides = lib.mkOption {
        type = lib.types.attrsOf (
          lib.types.submodule {
            options = {
              trigger = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
              replacement = lib.mkOption {
                type = keycodeType;
                default = "KC_NO";
              };
              layers = lib.mkOption {
                type = lib.types.ints.between 0 65535;
                default = 65535;
              };
              triggerMods = lib.mkOption {
                type = mod8Type;
                default = 0;
              };
              negativeMods = lib.mkOption {
                type = mod8Type;
                default = 0;
              };
              suppressedMods = lib.mkOption {
                type = mod8Type;
                default = 0;
              };
              options = lib.mkOption {
                type = lib.types.ints.between 0 127;
                default = 7;
              };
              enabled = lib.mkOption {
                type = lib.types.bool;
                default = true;
              };
            };
          }
        );
        default = { };
        description = "Key override entries indexed \"0\"..\"3\".";
      };
    };

    installTools = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Install aula-f75-flash, aula-f75-backup, aula-f75-restore, aula-f75-status, aula-f75-config, aula-f75-cava, aula-f75-vial-probe, and sinowisp into systemPackages.";
    };

    installVial = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Install the Vial desktop GUI application (pkgs.vial).";
    };

    openrgb = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Enable OpenRGB service and install OpenRGB for per-key RGB control over VialRGB.";
      };
    };

    cava = {
      enable = lib.mkEnableOption "AULA F75 CAVA audio spectrum RGB visualizer (systemd user service, RAM-only 0xF0/0xF1 with zero flash wear)";

      theme = lib.mkOption {
        type = lib.types.enum [
          "gradient"
          "rainbow"
          "fire"
          "cyber"
          "mono"
        ];
        default = "gradient";
        description = "Color palette for the CAVA spectrum visualizer.";
      };

      color = lib.mkOption {
        type = hexColorType;
        default = "#00ffaa";
        description = "Hex color (#RRGGBB) used when cava.theme = \"mono\".";
      };

      brightness = lib.mkOption {
        type = lib.types.numbers.between 0.05 1.0;
        default = 0.85;
        description = "Visualizer brightness (0.05..1.0).";
      };

      fps = lib.mkOption {
        type = lib.types.ints.between 1 120;
        default = 35;
        description = "Visualizer frame rate (1..120).";
      };

      sensitivity = lib.mkOption {
        type = lib.types.ints.positive;
        default = 100;
        description = "CAVA sensitivity percentage.";
      };

      noiseReduction = lib.mkOption {
        type = lib.types.ints.between 0 100;
        default = 65;
        description = "CAVA smoothing / noise reduction (0..100).";
      };

      threshold = lib.mkOption {
        type = lib.types.ints.between 0 255;
        default = 4;
        description = "Silence threshold (0..255).";
      };

      idleSecs = lib.mkOption {
        type = nonNegativeNumber;
        default = 1.5;
        description = "Seconds of silence before exiting direct mode (0xF1) and restoring onboard lighting.";
      };

      peaks = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = "Render falling white peak-hold dots above each bar.";
      };

      extraArgs = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "Additional command-line flags passed to aula-f75-cava.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    warnings = lib.optional (hasSettings && cfg.settings.autoApply && !cfg.udev.enable)
      "hardware.aula-f75.settings.autoApply is enabled while hardware.aula-f75.udev.enable is false; USB hotplug auto-apply will not fire without the udev rule.";

    services.udev.packages = lib.mkIf cfg.udev.enable [ udevPkg ];

    systemd.tmpfiles.rules = lib.mkIf cfg.backup.enable [
      "d ${cfg.backup.dir} 0775 root ${cfg.udev.group} -"
    ];

    environment.variables =
      lib.optionalAttrs cfg.backup.enable {
        AULA_F75_BACKUP_DIR = cfg.backup.dir;
      }
      // lib.optionalAttrs (cfg.backup.factoryFirmwarePath != null) {
        AULA_F75_FACTORY_FIRMWARE = toString cfg.backup.factoryFirmwarePath;
      }
      // lib.optionalAttrs hasSettings {
        AULA_F75_CONFIG_FILE = toString generatedConfigFile;
      };

    environment.systemPackages =
      lib.optional cfg.installTools toolkit.tools
      ++ lib.optional (!cfg.installTools && cfg.cava.enable) toolkit.cava
      ++ lib.optional cfg.installVial pkgs.vial
      ++ lib.optional cfg.openrgb.enable pkgs.openrgb;

    services.hardware.openrgb.enable = lib.mkIf cfg.openrgb.enable true;

    # Boot & nixos-rebuild switch unit: RemainAfterExit=true ensures switch-to-configuration
    # restarts this service whenever generatedConfigFile changes.
    systemd.services.aula-f75-config = lib.mkIf (hasSettings && cfg.settings.autoApply) {
      description = "Apply declarative Vial settings to AULA F75 (boot/switch)";
      wantedBy = [ "multi-user.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = applyCmd;
      };
    };

    # USB hotplug unit: RemainAfterExit=false so udev SYSTEMD_WANTS re-runs on every replug.
    # Both units serialize Raw HID access via flock inside aula-f75-config.
    systemd.services.aula-f75-config-hotplug = lib.mkIf (hasSettings && cfg.settings.autoApply) {
      description = "Apply declarative Vial settings to AULA F75 (USB hotplug)";
      after = [ "aula-f75-config.service" ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = applyCmd;
      };
    };

    systemd.user.services.aula-f75-cava = lib.mkIf cfg.cava.enable {
      description = "AULA F75 CAVA audio spectrum RGB visualizer";
      wantedBy = [ "default.target" ];
      after = [
        "pipewire.service"
        "pipewire-pulse.service"
      ];
      serviceConfig = {
        ExecStart = lib.escapeShellArgs (
          [
            "${toolkit.cava}/bin/aula-f75-cava"
            "--daemon"
            "--quiet"
            "--theme"
            cfg.cava.theme
            "--color"
            cfg.cava.color
            "--brightness"
            (toString cfg.cava.brightness)
            "--fps"
            (toString cfg.cava.fps)
            "--sensitivity"
            (toString cfg.cava.sensitivity)
            "--noise-reduction"
            (toString cfg.cava.noiseReduction)
            "--threshold"
            (toString cfg.cava.threshold)
            "--idle-secs"
            (toString cfg.cava.idleSecs)
          ]
          ++ lib.optional cfg.cava.peaks "--peaks"
          ++ cfg.cava.extraArgs
        );
        Restart = "on-failure";
        RestartSec = 5;
      };
    };
  };
}
