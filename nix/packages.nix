{
  pkgs,
  src,
  sinowisp,
}:
let
  inherit (pkgs) lib;

  # Filter source tree for firmware builds so edits to docs/, nix/, or README.md
  # do not invalidate the SDCC firmware derivation.
  firmwareSrc =
    if builtins.isPath src then
      lib.fileset.toSource {
        root = src;
        fileset = lib.fileset.unions [
          (src + "/meson.build")
          (src + "/meson.options")
          (src + "/src")
          (src + "/utils")
          (src + "/tests/unit")
          (src + "/tests/wireless")
        ];
      }
    else
      src;

  mkFirmware =
    {
      fnRowMedia ? false,
      rgbDefaultOff ? false,
      nkro ? true,
      sleep ? true,
      autotype ? false,
      rfDiag ? false,
      extraMesonFlags ? [ ],
    }:
    pkgs.stdenv.mkDerivation {
      pname = "aula-f75-vial-firmware";
      version = "0.1.7";
      src = firmwareSrc;

      nativeBuildInputs = [
        pkgs.sdcc
        pkgs.meson
        pkgs.ninja
        pkgs.python3
        pkgs.binutils
        sinowisp
      ];

      mesonFlags = [
        "-Dvia=enabled"
        "-Dvial=enabled"
        "--buildtype=release"
        "-Dfn_row_media=${if fnRowMedia then "true" else "false"}"
        "-Drgb_default_off=${if rgbDefaultOff then "true" else "false"}"
        "-Dnkro=${if nkro then "enabled" else "disabled"}"
        "-Dsleep=${if sleep then "enabled" else "disabled"}"
        "-Dautotype=${if autotype then "true" else "false"}"
        "-Drf_diag=${if rfDiag then "true" else "false"}"
      ]
      ++ extraMesonFlags;

      buildPhase = ''
        runHook preBuild
        ninja aula-f75_default_smk.hex
        runHook postBuild
      '';

      doCheck = true;
      checkPhase = ''
        runHook preCheck
        meson test action --print-errorlogs
        runHook postCheck
      '';

      installPhase = ''
        runHook preInstall
        mkdir -p $out
        cp aula-f75_default_smk.hex $out/
        for f in aula-f75_default_smk.mem aula-f75_default_smk.map; do
          [ -f "$f" ] && cp "$f" $out/
        done
        cp ${firmwareSrc}/src/keyboards/aula-f75/vial.json $out/vial.json
        (cd $out && sha256sum aula-f75_default_smk.hex > SHA256SUMS)
        cat > $out/openrgb-snippet.json <<'EOF'
        {
          "QMKVialRGBDevices": {
            "devices": [
              { "name": "AULA F75", "usb_vid": "258A", "usb_pid": "010C" }
            ]
          }
        }
        EOF
        runHook postInstall
      '';

      meta = {
        description = "Open-source Vial firmware (SMK) for the Epomaker x AULA F75 (SH68F90A)";
        homepage = "https://github.com/mathaimp/aula-f75-vial";
        license = lib.licenses.gpl3Plus;
      };
    };

  mkUdevRules =
    {
      group ? "users",
      autoApplyService ? false,
    }:
    pkgs.writeTextFile {
      name = "aula-f75-udev-rules";
      destination = "/lib/udev/rules.d/70-aula-f75-vial.rules";
      text = ''
        # AULA F75 (normal mode: Vial / WebHID / OpenRGB / sinowisp)
        KERNEL=="hidraw*", ATTRS{idVendor}=="258a", ATTRS{idProduct}=="010c", MODE="0660", GROUP="${group}", TAG+="uaccess"
        SUBSYSTEM=="usb", ATTR{idVendor}=="258a", ATTR{idProduct}=="010c", MODE="0660", GROUP="${group}", TAG+="uaccess"

        # AULA F75 (SinoWealth ISP bootloader mode: sinowisp)
        KERNEL=="hidraw*", ATTRS{idVendor}=="0603", ATTRS{idProduct}=="1020", MODE="0660", GROUP="${group}", TAG+="uaccess"
        SUBSYSTEM=="usb", ATTR{idVendor}=="0603", ATTR{idProduct}=="1020", MODE="0660", GROUP="${group}", TAG+="uaccess"
      ''
      + lib.optionalString autoApplyService ''

        # Auto-apply declarative Vial settings when the Vial Raw HID interface (interface 00) appears.
        # Use ENV{ID_USB_INTERFACE_NUM} (set by 60-* usb_id rules) because udev cannot match ATTRS{}
        # from both the USB interface parent and the USB device parent in the same rule.
        ACTION=="add", SUBSYSTEM=="hidraw", ATTRS{idVendor}=="258a", ATTRS{idProduct}=="010c", ENV{ID_USB_INTERFACE_NUM}=="00", TAG+="systemd", ENV{SYSTEMD_WANTS}+="aula-f75-config-hotplug.service"
      '';
    };

  mkToolkit =
    {
      firmware ? mkFirmware { },
      backupDir ? null,
      factoryFirmwarePath ? null,
      configFile ? null,
    }:
    let
      envPrefix = ''
        export AULA_F75_SINOWISP=${lib.escapeShellArg "${sinowisp}/bin/sinowisp"}
        export AULA_F75_FIRMWARE_DIR=${lib.escapeShellArg "${firmware}"}
        ${lib.optionalString (backupDir != null) ''
          if [ -z "''${AULA_F75_BACKUP_DIR:-}" ]; then
            export AULA_F75_BACKUP_DIR=${lib.escapeShellArg backupDir}
          fi
        ''}
        ${lib.optionalString (factoryFirmwarePath != null) ''
          if [ -z "''${AULA_F75_FACTORY_FIRMWARE:-}" ]; then
            export AULA_F75_FACTORY_FIRMWARE=${lib.escapeShellArg (toString factoryFirmwarePath)}
          fi
        ''}
        ${lib.optionalString (configFile != null) ''
          if [ -z "''${AULA_F75_CONFIG_FILE:-}" ]; then
            export AULA_F75_CONFIG_FILE=${lib.escapeShellArg (toString configFile)}
          fi
        ''}
      '';

      mkPythonTool =
        {
          name,
          script,
          extraInputs ? [ ],
          withEnv ? true,
        }:
        pkgs.writeShellApplication {
          inherit name;
          runtimeInputs = [ pkgs.python3 ] ++ extraInputs;
          text = ''
            ${lib.optionalString withEnv envPrefix}
            export PYTHONPATH=${lib.escapeShellArg "${./scripts}"}''${PYTHONPATH:+:$PYTHONPATH}
            exec python3 ${./scripts}/${script} "$@"
          '';
        };

      config = mkPythonTool {
        name = "aula-f75-config";
        script = "config.py";
      };

      cava = mkPythonTool {
        name = "aula-f75-cava";
        script = "cava.py";
        extraInputs = [ pkgs.cava ];
        withEnv = false;
      };

      backup = mkPythonTool {
        name = "aula-f75-backup";
        script = "backup.py";
        extraInputs = [ sinowisp ];
      };

      restore = mkPythonTool {
        name = "aula-f75-restore";
        script = "restore.py";
        extraInputs = [ sinowisp ];
      };

      status = mkPythonTool {
        name = "aula-f75-status";
        script = "status.py";
      };

      vial-probe = pkgs.writeShellApplication {
        name = "aula-f75-vial-probe";
        runtimeInputs = [ pkgs.python3 ];
        text = ''
          if [ "$#" -eq 0 ]; then
            exec python3 ${src + "/tools/vial_probe.py"} ${firmware}/vial.json
          elif [ "$1" = "--no-compare" ]; then
            shift
            exec python3 ${src + "/tools/vial_probe.py"} "$@"
          else
            exec python3 ${src + "/tools/vial_probe.py"} "$@"
          fi
        '';
      };

      flash = pkgs.writeShellApplication {
        name = "aula-f75-flash";
        runtimeInputs = [
          pkgs.python3
          sinowisp
          backup
        ];
        text = ''
          ${envPrefix}
          use_release=false
          custom_hex=false
          skip_backup_check=false
          dry_run=false
          keep_mode=false
          backup_only=false
          args=()

          for arg in "$@"; do
            case "$arg" in
              --release)
                use_release=true
                ;;
              --version|--version=*)
                use_release=true
                args+=("$arg")
                ;;
              --skip-backup-check)
                skip_backup_check=true
                ;;
              -h|--help|-y|--yes)
                skip_backup_check=true
                args+=("$arg")
                ;;
              --backup-only)
                backup_only=true
                ;;
              --hex|--hex=*)
                custom_hex=true
                args+=("$arg")
                ;;
              --dry-run)
                dry_run=true
                args+=("$arg")
                ;;
              --keep)
                keep_mode=true
                args+=("$arg")
                ;;
              *)
                args+=("$arg")
                ;;
            esac
          done

          if [ "$backup_only" = true ]; then
            if [ "$dry_run" = true ]; then
              exec aula-f75-backup --dry-run
            fi
            exec aula-f75-backup
          fi

          # Safety guard: if board is still on stock factory firmware and no stock backup exists,
          # offer to back it up before flashing.
          if [ "$dry_run" = false ] && [ "$keep_mode" = false ] && [ "$skip_backup_check" = false ]; then
            is_stock=false
            for dev in /sys/bus/usb/devices/*; do
              [ -f "$dev/idVendor" ] || continue
              if [ "$(cat "$dev/idVendor" 2>/dev/null)" = "258a" ] \
                 && [ "$(cat "$dev/idProduct" 2>/dev/null)" = "010c" ] \
                 && [ "$(cat "$dev/manufacturer" 2>/dev/null)" = "BY Tech" ]; then
                is_stock=true
                break
              fi
            done

            if [ "$is_stock" = true ]; then
              has_backup=false
              bdir="''${AULA_F75_BACKUP_DIR:-''${XDG_DATA_HOME:-$HOME/.local/share}/aula-f75/backups}"
              if [ -n "''${AULA_F75_FACTORY_FIRMWARE:-}" ] && [ -f "$AULA_F75_FACTORY_FIRMWARE" ]; then
                has_backup=true
              elif [ -f "$bdir/stock/f75_firmware.bin" ] || [ -f "./f75_backup/f75_firmware.bin" ]; then
                has_backup=true
              fi

              if [ "$has_backup" = false ]; then
                echo "Detected stock factory firmware (BY Tech) and no stock backup found yet."
                read -r -p "Back up the stock firmware first? [Y/n] " reply || reply=""
                case "$reply" in
                  ""|y|Y|yes|YES)
                    aula-f75-backup
                    ;;
                  *)
                    echo "Continuing without backup (pass --skip-backup-check to silence this prompt)."
                    ;;
                esac
              fi
            fi
          fi

          if [ "$use_release" = true ] || [ "$custom_hex" = true ]; then
            exec python3 ${src + "/tools/flash.py"} \
              --sinowisp ${sinowisp}/bin/sinowisp \
              "''${args[@]}"
          else
            exec python3 ${src + "/tools/flash.py"} \
              --sinowisp ${sinowisp}/bin/sinowisp \
              --hex ${firmware}/aula-f75_default_smk.hex \
              "''${args[@]}"
          fi
        '';
      };

      tools = pkgs.symlinkJoin {
        name = "aula-f75-tools";
        paths = [
          flash
          backup
          restore
          status
          config
          cava
          vial-probe
          sinowisp
        ];
        postBuild = ''
          mkdir -p $out/share/aula-f75
          ln -s ${firmware} $out/share/aula-f75/firmware
        '';
      };
    in
    {
      inherit
        firmware
        flash
        backup
        restore
        status
        config
        cava
        vial-probe
        tools
        sinowisp
        ;
    };

  defaultToolkit = mkToolkit { };
in
defaultToolkit
// {
  default = defaultToolkit.flash;
  udev-rules = mkUdevRules { };
  inherit mkFirmware mkUdevRules mkToolkit;
}
