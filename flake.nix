{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
    utils.url = "github:numtide/flake-utils";
    sinowisp = {
      url = "github:karstx/sinowisp";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    sinodude = {
      url = "github:karstx/sinodude";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      utils,
      sinowisp,
      sinodude,
    }:
    let
      repoSrc = ./.;

      nixosModule = import ./nix/module.nix {
        src = repoSrc;
        inherit sinowisp;
      };
    in
    {
      overlays.default = final: _prev: {
        aula-f75 = import ./nix/packages.nix {
          pkgs = final;
          src = repoSrc;
          sinowisp = sinowisp.packages.${final.stdenv.hostPlatform.system}.default;
        };
      };

      nixosModules = {
        default = nixosModule;
        aula-f75 = nixosModule;
      };
    }
    // utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = import nixpkgs {
          inherit system;
        };

        # uCsim (the SDCC 8051 simulator) patched so the SH68F90's USB interrupt
        # (vector 7 @ 0x3B) is a real, registered interrupt source - stock uCsim
        # only knows the classic 8051 vectors. Lets us drive usb_interrupt_handler
        # in simulation with faithful vectoring/stack/nesting.
        ucsim-sh68f90 = pkgs.stdenv.mkDerivation {
          pname = "ucsim-sh68f90";
          inherit (pkgs.sdcc) version;

          src = pkgs.sdcc.src;

          # bison/flex are required; the SDCC tarball does not ship the generated
          # parser/lexer.
          nativeBuildInputs = with pkgs; [
            bison
            flex
          ];

          # Register the SH68F90 as a uCsim CPU variant (-t sh68f90).
          patches = [ ./tools/ucsim/sh68f90-register.patch ];

          postPatch = ''
            cp ${./tools/ucsim/sh68f90.cc}  sim/ucsim/src/sims/s51.src/sh68f90.cc
            cp ${./tools/ucsim/sh68f90cl.h} sim/ucsim/src/sims/s51.src/sh68f90cl.h
            flex -o sim/ucsim/src/core/cmd.src/cmdlex.cc \
                    sim/ucsim/src/core/cmd.src/cmdlex.l
          '';

          # Build only the mcs51 simulator (others, e.g. f8, fail to build and we
          # don't need them).
          configurePhase = ''
            runHook preConfigure
            cd sim/ucsim
            ./configure \
              --enable-avr-sim=no   --enable-f8-sim=no     --enable-i8048-sim=no \
              --enable-i8085-sim=no --enable-m6800-sim=no  --enable-m6809-sim=no \
              --enable-m68hc08-sim=no --enable-m68hc11-sim=no --enable-m68hc12-sim=no \
              --enable-mos6502-sim=no --enable-oisc-sim=no --enable-p1516-sim=no \
              --enable-pblaze-sim=no --enable-pdk-sim=no   --enable-rxk-sim=no \
              --enable-st7-sim=no   --enable-stm8-sim=no   --enable-tlcs-sim=no \
              --enable-xa-sim=no    --enable-z80-sim=no
            runHook postConfigure
          '';

          buildPhase = ''
            runHook preBuild
            make
            runHook postBuild
          '';

          # Install under a distinct name: nixpkgs' sdcc already ships a stock
          # `ucsim_51` (no USB patch), so a same-named binary would collide on PATH.
          installPhase = ''
            runHook preInstall
            mkdir -p $out/bin
            cp src/sims/s51.src/ucsim_51 $out/bin/ucsim-sh68f90
            runHook postInstall
          '';

          meta.description = "SDCC uCsim 8051 simulator patched with the SH68F90 USB interrupt source";
        };

        aulaPkgSet = import ./nix/packages.nix {
          inherit pkgs;
          src = repoSrc;
          sinowisp = sinowisp.packages."${system}".default;
        };

        aulaPackages = builtins.removeAttrs aulaPkgSet [
          "mkFirmware"
          "mkUdevRules"
          "mkToolkit"
        ];

        mkApp = pkg: bin: {
          type = "app";
          program = "${pkg}/bin/${bin}";
        };
      in
      {
        packages = aulaPackages // {
          inherit ucsim-sh68f90;
        };

        apps = {
          default = mkApp aulaPackages.flash "aula-f75-flash";
          flash = mkApp aulaPackages.flash "aula-f75-flash";
          backup = mkApp aulaPackages.backup "aula-f75-backup";
          restore = mkApp aulaPackages.restore "aula-f75-restore";
          status = mkApp aulaPackages.status "aula-f75-status";
          config = mkApp aulaPackages.config "aula-f75-config";
          cava = mkApp aulaPackages.cava "aula-f75-cava";
          vial-probe = mkApp aulaPackages.vial-probe "aula-f75-vial-probe";
          sinowisp = mkApp aulaPackages.sinowisp "sinowisp";
        };

        checks = {
          inherit (aulaPackages) firmware tools udev-rules;

          scripts-test = pkgs.runCommand "aula-f75-scripts-test" {
            nativeBuildInputs = [ pkgs.python3 ];
          } ''
            export PYTHONPATH=${./nix/scripts}
            python3 -m unittest discover -s ${./nix/tests} -v
            echo "Python scripts unit tests OK" > $out
          '';
        }
        // pkgs.lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux (
          let
            evalModule = nixpkgs.lib.nixosSystem {
              inherit system;
              modules = [
                nixosModule
                {
                  hardware.aula-f75 = {
                    enable = true;
                    installVial = true;
                    backup.factoryFirmwarePath = "/var/lib/aula-f75/backups/stock/f75_firmware.bin";
                    settings = {
                      autoApply = true;
                      lighting = {
                        effect = "solid";
                        color = "#ffffff";
                        brightness = 141;
                      };
                      indicators.batteryLight = false;
                      wireless.lightsOffIdle = "1m";
                    };
                    cava = {
                      enable = true;
                      theme = "cyber";
                      brightness = 1;
                      idleSecs = 2;
                      peaks = true;
                    };
                  };
                  fileSystems."/" = {
                    device = "nodev";
                    fsType = "tmpfs";
                  };
                  boot.loader.grub.enable = false;
                  system.stateVersion = "26.05";
                }
              ];
            };
          in
          {
            module-eval = pkgs.runCommand "aula-f75-module-eval" { } ''
              test -f ${evalModule.config.hardware.aula-f75.firmware.package}/aula-f75_default_smk.hex
              rules=${builtins.head evalModule.config.services.udev.packages}/lib/udev/rules.d/70-aula-f75-vial.rules
              grep -q '258a' "$rules"
              grep -q '0603' "$rules"
              grep -q 'ENV{ID_USB_INTERFACE_NUM}=="00"' "$rules"
              grep -q 'aula-f75-config-hotplug.service' "$rules"
              grep -q '"batteryLight":false' ${evalModule.config.hardware.aula-f75.settings.configFile}
              grep -q '"lightsOffIdle":"1m"' ${evalModule.config.hardware.aula-f75.settings.configFile}
              test "${toString evalModule.config.systemd.services.aula-f75-config.serviceConfig.RemainAfterExit}" = "1"
              test -n "${evalModule.config.systemd.services.aula-f75-config-hotplug.serviceConfig.ExecStart}"
              test -n "${evalModule.config.systemd.user.services.aula-f75-cava.serviceConfig.ExecStart}"
              echo "NixOS module evaluation OK" > $out
            '';
          }
        );

        devShells = {
          default = pkgs.mkShell {
            buildInputs = with pkgs; [
              sdcc
              meson
              ninja

              sinowisp.packages."${system}".default # flashing over USB ISP
              sinodude.packages."${system}".default # flashing over ICP (the *_boot_flash and *_full_flash targets)
              clang-tools # for clang-format

              ucsim-sh68f90 # patched 8051 simulator (USB vector 7 + SIE model)
              python3 # USB simulator test suite (tests/)

              # host-side smk-console (tools/smk-console)
              cargo
              rustc
              clippy
              rustfmt

              # useful supplementary tools
              binutils # for objcopy
              uhubctl
            ];
          };

          tools = pkgs.mkShell {
            packages = [
              aulaPackages.tools
              pkgs.sdcc
              pkgs.meson
              pkgs.ninja
              pkgs.python3
              pkgs.usbutils
            ];
          };
        };
      }
    );
}
