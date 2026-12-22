#!/usr/bin/env python3
"""Safely restore an AULA F75 firmware backup (61,440-byte f75_firmware.bin)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from common import FIRMWARE_SIZE, FULL_SIZE, backup_candidates, sha256_file


def verify_sha256sums(fw_path: Path) -> None:
    sums_path = fw_path.parent / "SHA256SUMS"
    if not sums_path.is_file():
        return
    expected = None
    for line in sums_path.read_text().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*").removeprefix("./") == fw_path.name:
            expected = parts[0].lower()
            break
    if expected is None:
        return
    actual = sha256_file(fw_path)
    if actual != expected:
        sys.exit(
            f"error: SHA-256 mismatch for {fw_path} against {sums_path}\n"
            f"  expected: {expected}\n"
            f"  actual:   {actual}\n"
            "Refusing to flash a corrupted backup."
        )
    print(f"Checksum OK ({actual[:16]}...) verified against {sums_path}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "firmware_bin",
        nargs="?",
        type=Path,
        help="path to 61,440-byte f75_firmware.bin (auto-detected if omitted)",
    )
    ap.add_argument(
        "--sinowisp",
        default=os.environ.get("AULA_F75_SINOWISP", "sinowisp"),
        help="path to sinowisp binary",
    )
    ap.add_argument("--dry-run", action="store_true", help="validate and print command without flashing")
    ap.add_argument("--yes", "-y", action="store_true", help="skip confirmation prompt")
    args = ap.parse_args()

    target = args.firmware_bin
    if target is None:
        candidates = backup_candidates()
        for cand in candidates:
            if cand.is_file():
                target = cand
                break
        if target is None:
            searched = "\n  - ".join(str(p) for p in candidates)
            sys.exit(
                "error: no backup firmware file specified or found automatically.\n"
                f"Searched:\n  - {searched}\n"
                "Pass a path explicitly: aula-f75-restore /path/to/f75_firmware.bin"
            )

    if not target.is_file():
        sys.exit(f"error: file not found: {target}")

    size = target.stat().st_size
    if size == FULL_SIZE:
        sys.exit(
            f"error: {target} is {FULL_SIZE} bytes (full flash including bootloader).\n"
            f"sinowisp refuses full images; pass the {FIRMWARE_SIZE}-byte f75_firmware.bin instead."
        )
    if size != FIRMWARE_SIZE:
        sys.exit(
            f"error: {target} is {size} bytes; expected exactly {FIRMWARE_SIZE} bytes."
        )

    verify_sha256sums(target)

    cmd = [
        str(args.sinowisp),
        "write",
        "-d",
        "aula-f75",
        "--format",
        "bin",
        "--reboot",
        "true",
        "--force",
        str(target),
    ]

    if args.dry_run:
        print(f"\nWould restore firmware from: {target}")
        print("$ " + " ".join(cmd), flush=True)
        print("  (dry run: not executed)")
        return 0

    print(f"\nAbout to restore firmware from: {target}")
    print("Cable in, mode switch on wired. Do NOT unplug during flashing.")
    if not args.yes:
        try:
            ans = input("Restore this firmware now? [y/N] ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            print("Cancelled; nothing was written.")
            return 1

    print("$ " + " ".join(cmd), flush=True)
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
