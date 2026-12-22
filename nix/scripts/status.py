#!/usr/bin/env python3
"""Read-only status check for the AULA F75 USB device, udev permissions, firmware, and backups."""

from __future__ import annotations

import glob
import os
import sys
from pathlib import Path

from common import (
    BOOT_PID,
    BOOT_VID,
    DONGLE_PID,
    DONGLE_VID,
    HID_ID_BOOT,
    HID_ID_NORMAL,
    PID,
    RAW_HID_USAGE_PREFIX,
    VID,
    default_backup_dir,
)

TARGETS = {
    (VID, PID): "AULA F75 (normal mode)",
    (BOOT_VID, BOOT_PID): "SinoWealth ISP Bootloader",
    (DONGLE_VID, DONGLE_PID): "AULA 2.4 GHz Wireless Receiver",
}


def read_text(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def main() -> int:
    print("=== Connected AULA F75 USB devices ===")
    found = False
    usb_root = Path("/sys/bus/usb/devices")
    if usb_root.is_dir():
        for dev_dir in sorted(usb_root.iterdir()):
            vid = read_text(dev_dir / "idVendor").lower()
            pid = read_text(dev_dir / "idProduct").lower()
            if (vid, pid) not in TARGETS:
                continue
            found = True
            mfr = read_text(dev_dir / "manufacturer")
            prod = read_text(dev_dir / "product")
            serial = read_text(dev_dir / "serial")
            busnum = read_text(dev_dir / "busnum")
            devnum = read_text(dev_dir / "devnum")
            usb_node = (
                Path(f"/dev/bus/usb/{int(busnum):03d}/{int(devnum):03d}")
                if busnum.isdigit() and devnum.isdigit()
                else None
            )

            state = TARGETS[(vid, pid)]
            if (vid, pid) == (VID, PID):
                if "vial:" in serial:
                    state = "AULA F75 running Vial firmware"
                elif mfr == "BY Tech":
                    state = "AULA F75 running stock factory firmware"
                else:
                    state = f"AULA F75 ({mfr or 'unknown'} / {prod or 'unknown'})"

            print(f"  {dev_dir.name}: {vid}:{pid} — {state}")
            print(f"    manufacturer={mfr!r} product={prod!r} serial={serial!r}")
            if usb_node and usb_node.exists() and (vid, pid) in ((VID, PID), (BOOT_VID, BOOT_PID)):
                rw = os.access(usb_node, os.R_OK | os.W_OK)
                print(
                    f"    usb node: {usb_node} ({'r/w OK' if rw else 'NO r/w access — check udev rules'})"
                )

    if not found:
        print("  None found. Plug in the USB cable and set the switch to wired.")

    print(f"\n=== HID raw nodes ({VID}:{PID} / {BOOT_VID}:{BOOT_PID}) ===")
    hid_found = False
    for uevent in sorted(glob.glob("/sys/class/hidraw/hidraw*/device/uevent")):
        txt = read_text(Path(uevent))
        if HID_ID_NORMAL in txt or HID_ID_BOOT in txt:
            hid_found = True
            name = Path(uevent).parent.parent.name
            dev = Path("/dev") / name
            rw = os.access(dev, os.R_OK | os.W_OK)
            desc_path = Path(uevent).parent / "report_descriptor"
            is_vial_iface = False
            try:
                is_vial_iface = desc_path.read_bytes()[:3] == RAW_HID_USAGE_PREFIX
            except OSError:
                pass
            tag = " [Vial Raw HID 0xFF60]" if is_vial_iface else ""
            print(f"  {dev}: {'r/w OK' if rw else 'NO r/w access'}{tag}")
    if not hid_found:
        print("  None found.")

    print("\n=== Built Nix firmware & declarative config ===")
    fw_dir = os.environ.get("AULA_F75_FIRMWARE_DIR")
    if fw_dir and Path(fw_dir).is_dir():
        fw_path = Path(fw_dir)
        print(f"  Firmware: {fw_path / 'aula-f75_default_smk.hex'}")
        sums = read_text(fw_path / "SHA256SUMS")
        if sums:
            print(f"  SHA256:   {sums.split()[0]}")
        mem = read_text(fw_path / "aula-f75_default_smk.mem")
        for line in mem.splitlines():
            if any(k in line for k in ("EXTERNAL RAM", "ROM/EPROM/FLASH", "Stack starts at")):
                print(f"  {line.strip()}")
    else:
        print("  (AULA_F75_FIRMWARE_DIR not set)")

    if cfg_file := os.environ.get("AULA_F75_CONFIG_FILE"):
        p = Path(cfg_file)
        print(f"  Config:   {p} ({'OK' if p.is_file() else 'MISSING'})")

    print("\n=== Firmware backups ===")
    checked: list[Path] = []
    if env_fw := os.environ.get("AULA_F75_FACTORY_FIRMWARE"):
        p = Path(env_fw)
        print(f"  Configured factoryFirmwarePath: {p} ({'OK' if p.is_file() else 'MISSING'})")

    def add_dir(d: Path) -> None:
        if d not in checked:
            checked.append(d)

    add_dir(default_backup_dir())
    xdg = os.environ.get("XDG_DATA_HOME")
    add_dir((Path(xdg) if xdg else Path.home() / ".local" / "share") / "aula-f75" / "backups")
    local_dir = Path("f75_backup")
    if local_dir.is_dir():
        add_dir(local_dir)

    any_backup = False
    for d in checked:
        if not d.is_dir():
            continue
        if (d / "f75_firmware.bin").is_file():
            any_backup = True
            print(f"  {d}/f75_firmware.bin ({(d / 'f75_firmware.bin').stat().st_size} B)")
            continue
        entries = sorted(d.iterdir())
        if entries:
            any_backup = True
            print(f"  Directory: {d}")
            for e in entries:
                if e.is_symlink():
                    print(f"    {e.name} -> {os.readlink(e)}")
                elif e.is_dir():
                    fw = e / "f75_firmware.bin"
                    status = f"{fw.stat().st_size} B" if fw.is_file() else "incomplete"
                    print(f"    {e.name}/ ({status})")
    if not any_backup:
        print("  No backups found yet. Run: aula-f75-backup")

    return 0


if __name__ == "__main__":
    sys.exit(main())
