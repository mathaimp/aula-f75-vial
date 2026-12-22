"""Shared helpers and hardware constants for AULA F75 host tools."""

from __future__ import annotations

import contextlib
import fcntl
import glob
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Iterator

VID = "258a"
PID = "010c"
BOOT_VID = "0603"
BOOT_PID = "1020"
DONGLE_VID = "3554"
DONGLE_PID = "fa09"

HID_ID_NORMAL = "0000258A:0000010C"
HID_ID_BOOT = "00000603:00001020"
RAW_HID_USAGE_PREFIX = b"\x06\x60\xff"

REPORT_SIZE = 32
FULL_SIZE = 65536
FIRMWARE_SIZE = 61440


def default_backup_dir() -> Path:
    if env_dir := os.environ.get("AULA_F75_BACKUP_DIR"):
        return Path(env_dir)
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "aula-f75" / "backups"


def backup_candidates() -> list[Path]:
    """Return ordered candidate paths for a backed-up 61,440-byte f75_firmware.bin."""
    paths: list[Path] = []
    seen: set[Path] = set()

    def add(p: Path) -> None:
        if p not in seen:
            seen.add(p)
            paths.append(p)

    if env_fw := os.environ.get("AULA_F75_FACTORY_FIRMWARE"):
        add(Path(env_fw))
    if env_dir := os.environ.get("AULA_F75_BACKUP_DIR"):
        add(Path(env_dir) / "stock" / "f75_firmware.bin")
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    add(base / "aula-f75" / "backups" / "stock" / "f75_firmware.bin")
    add(Path("f75_backup") / "f75_firmware.bin")
    return paths


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_hex_color(color: str) -> tuple[int, int, int]:
    s = color.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"invalid hex color {color!r}; expected #RRGGBB")
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError as exc:
        raise ValueError(f"invalid hex color {color!r}; expected #RRGGBB") from exc


def find_raw_hid() -> str | None:
    """Locate the AULA F75 Vial/VIA Raw HID (0xFF60) /dev/hidrawN node."""
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent = Path(node) / "device" / "uevent"
        desc_path = Path(node) / "device" / "report_descriptor"
        try:
            if HID_ID_NORMAL not in uevent.read_text():
                continue
            if desc_path.read_bytes()[:3] == RAW_HID_USAGE_PREFIX:
                return "/dev/" + os.path.basename(node)
        except OSError:
            continue
    return None


@contextlib.contextmanager
def hid_lock() -> Iterator[None]:
    """Serialize Vial Raw HID request/response sessions across processes."""
    lock_candidates = [
        Path("/run/lock/aula-f75-hid.lock"),
        Path(tempfile.gettempdir()) / "aula-f75-hid.lock",
    ]
    fd: int | None = None
    for lock_path in lock_candidates:
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o666)
            break
        except OSError:
            continue
    if fd is None:
        yield
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
