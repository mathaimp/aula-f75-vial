#!/usr/bin/env python3
"""Back up the AULA F75 flash (full 64 KiB + 60 KiB firmware) with checksums and detection."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from common import FIRMWARE_SIZE, FULL_SIZE, default_backup_dir, sha256_file

EXPECTED_BOOTLOADER_MD5 = "3e0ebd0c440af5236d7ff8872343f85d"


def detect_firmware(full_bytes: bytes) -> dict:
    isp = full_bytes[0xF000:0x10000]
    boot_md5 = hashlib.md5(isp).hexdigest()
    has_vial = "vial:".encode("utf-16le") in full_bytes
    has_smk = "SMK".encode("utf-16le") in full_bytes
    has_by_tech = "BY Tech".encode("utf-16le") in full_bytes[:0xF000]
    has_aula_bt = b"AULA-F75" in full_bytes

    if has_vial:
        kind = "vial"
    elif has_smk:
        kind = "smk"
    elif has_by_tech and has_aula_bt:
        kind = "stock"
    else:
        kind = "unknown"

    return {
        "kind": kind,
        "bootloader_md5": boot_md5,
        "bootloader_matches_aula_f75": boot_md5 == EXPECTED_BOOTLOADER_MD5,
        "has_vial_serial": has_vial,
        "has_by_tech_stock_strings": has_by_tech,
        "has_aula_f75_bt_string": has_aula_bt,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--sinowisp",
        default=os.environ.get("AULA_F75_SINOWISP", "sinowisp"),
        help="path to sinowisp binary",
    )
    ap.add_argument(
        "--dir",
        type=Path,
        default=default_backup_dir(),
        help="parent directory for timestamped backups (default: %(default)s)",
    )
    ap.add_argument(
        "--label",
        help="override backup suffix label (default: auto-detected stock/vial/smk/unknown)",
    )
    ap.add_argument(
        "--no-symlink",
        action="store_true",
        help="do not create/update the 'stock' symlink when stock firmware is detected",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="print commands without touching the keyboard or filesystem",
    )
    args = ap.parse_args()

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")

    if args.dry_run:
        label = args.label or "auto"
        dest = args.dir / f"{ts}-{label}"
        print(f"Backup directory: {dest}")
        for section, name in (("full", "f75_full.bin"), ("firmware", "f75_firmware.bin")):
            print(
                f"$ {args.sinowisp} read -d aula-f75 -s {section} --format bin {dest / name}"
            )
            print("  (dry run: not executed)")
        return 0

    try:
        args.dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        sys.exit(f"error: could not create backup directory {args.dir}: {e}")

    with tempfile.TemporaryDirectory(prefix="aula-f75-backup-", dir=args.dir) as tmp:
        tmp_path = Path(tmp)
        full_bin = tmp_path / "f75_full.bin"
        fw_bin = tmp_path / "f75_firmware.bin"

        print("Reading keyboard flash (cable in, mode switch on wired)...", flush=True)
        for section, out_file in (("full", full_bin), ("firmware", fw_bin)):
            cmd = [
                str(args.sinowisp),
                "read",
                "-d",
                "aula-f75",
                "-s",
                section,
                "--format",
                "bin",
                str(out_file),
            ]
            print("$ " + " ".join(cmd), flush=True)
            rc = subprocess.run(cmd).returncode
            if rc != 0 or not out_file.is_file():
                print(
                    "\nBackup failed. Check that the keyboard is plugged in via USB "
                    "(switch set to wired) and udev rules are active (or run with doas/sudo).",
                    file=sys.stderr,
                )
                return rc or 1

        full_bytes = full_bin.read_bytes()
        fw_bytes = fw_bin.read_bytes()
        if len(full_bytes) != FULL_SIZE or len(fw_bytes) != FIRMWARE_SIZE:
            sys.exit(
                f"error: unexpected backup sizes: full={len(full_bytes)} (expected {FULL_SIZE}), "
                f"firmware={len(fw_bytes)} (expected {FIRMWARE_SIZE})"
            )

        info = detect_firmware(full_bytes)
        label = args.label or info["kind"]
        dest = args.dir / f"{ts}-{label}"
        suffix = 1
        while dest.exists() or dest.is_symlink():
            dest = args.dir / f"{ts}-{label}-{suffix}"
            suffix += 1

        full_sha = sha256_file(full_bin)
        fw_sha = sha256_file(fw_bin)
        sums = f"{full_sha}  f75_full.bin\n{fw_sha}  f75_firmware.bin\n"
        (tmp_path / "SHA256SUMS").write_text(sums)

        meta = {
            "timestamp": ts,
            "label": label,
            "full_size": len(full_bytes),
            "firmware_size": len(fw_bytes),
            "full_sha256": full_sha,
            "firmware_sha256": fw_sha,
            **info,
        }
        (tmp_path / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n")

        os.chmod(tmp_path, 0o755)
        os.rename(tmp_path, dest)

    print(f"\nBackup saved to: {dest}")
    print(f"  Detected firmware: {info['kind']}")
    print(
        f"  Bootloader MD5:    {info['bootloader_md5']} "
        f"({'matches AULA F75 factory bootloader' if info['bootloader_matches_aula_f75'] else 'UNEXPECTED bootloader'})"
    )

    stock_link = args.dir / "stock"
    if not args.no_symlink and info["kind"] == "stock":
        if stock_link.is_symlink():
            print(f"  Existing stock symlink kept: {stock_link} -> {os.readlink(stock_link)}")
        elif stock_link.exists():
            print(f"  Existing stock path kept: {stock_link}")
        else:
            stock_link.symlink_to(dest.name)
            print(f"  Linked stock backup: {stock_link} -> {dest.name}")
    elif info["kind"] != "stock":
        print(
            "  Note: this looks like non-stock firmware, so it was not linked as the 'stock' backup."
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
