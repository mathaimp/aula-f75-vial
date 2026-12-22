#!/usr/bin/env python3
"""Read, export, and declaratively apply AULA F75 Vial settings over Raw HID.

Flash-wear safe: reads current values from the keyboard first and only sends
HID SET packets for fields that actually changed.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import os
import re
import select
import struct
import sys
from pathlib import Path

from common import REPORT_SIZE, find_raw_hid, hid_lock, parse_hex_color

MATRIX_ROWS = 6
MATRIX_COLS = 15

# VIA protocol IDs (src/smk/via.c)
VIA_GET_KEYBOARD_VALUE = 0x02
VIA_SET_KEYBOARD_VALUE = 0x03
VIA_GET_KEYCODE = 0x04
VIA_SET_KEYCODE = 0x05
VIA_CUSTOM_SET_VALUE = 0x07
VIA_CUSTOM_GET_VALUE = 0x08
VIA_CUSTOM_SAVE = 0x09
VIA_GET_LAYER_COUNT = 0x11
VIA_GET_KEYMAP_BUFFER = 0x12
VIA_SET_KEYMAP_BUFFER = 0x13
VIA_UNHANDLED = 0xFF

VIA_KB_LAYOUT_OPTIONS = 0x02

# Vial protocol IDs (src/smk/vial.c)
VIAL_PREFIX = 0xFE
VIAL_GET_KEYBOARD_ID = 0x00
VIAL_GET_ENCODER = 0x03
VIAL_SET_ENCODER = 0x04
VIAL_GET_UNLOCK_STATUS = 0x05
VIAL_QMK_SETTINGS_GET = 0x0A
VIAL_QMK_SETTINGS_SET = 0x0B
VIAL_DYNAMIC_ENTRY_OP = 0x0D

DYN_TD_GET = 0x01
DYN_TD_SET = 0x02
DYN_COMBO_GET = 0x03
DYN_COMBO_SET = 0x04
DYN_KO_GET = 0x05
DYN_KO_SET = 0x06

# VialRGB IDs (src/smk/vialrgb.h)
VIALRGB_GET_MODE = 0x41
VIALRGB_SET_MODE = 0x41

QK_BOOT = 0x7C00
QK_KB_BASE = 0x7E00
QK_USER_BASE = 0x7E40

# Effect name -> (single_color_id, rainbow_id) matching src/keyboards/aula-f75/aula_vialrgb.c
EFFECTS: dict[str, tuple[int, int]] = {
    "off": (0, 0),
    "direct": (1, 1),
    "solid": (2, 13),
    "gaming": (3, 22),
    "vertical_wave": (4, 15),
    "horizontal_wave": (5, 14),
    "shimmer": (6, 26),
    "vertical_rainbow": (7, 16),
    "key_wave": (10, 28),
    "radial": (12, 17),
    "rain": (30, 24),
    "reactive": (31, 32),
    "ripple": (41, 39),
    "lake": (42, 40),
    "twinkle": (43, 25),
    "snake": (44, 23),
}

EFFECT_ID_TO_INFO: dict[int, tuple[str, bool]] = {}
for _name, (_single, _rb) in EFFECTS.items():
    EFFECT_ID_TO_INFO[_single] = (_name, False)
    if _rb != _single:
        EFFECT_ID_TO_INFO[_rb] = (_name, True)

LIGHTS_OFF_IDLE_MAP = {"never": 0, "30s": 1, "1m": 2, "5m": 3}
LIGHTS_OFF_IDLE_REV = {v: k for k, v in LIGHTS_OFF_IDLE_MAP.items()}

SLEEP_IDLE_MAP = {"2m": 0, "10m": 1, "30m": 2, "never": 3}
SLEEP_IDLE_REV = {v: k for k, v in SLEEP_IDLE_MAP.items()}

# QMK settings (src/smk/vial.c & action.h)
QSID_GRAVE_ESC = 1
QSID_COMBO_TERM = 2
QSID_OSK_TAP_TOGGLE = 5
QSID_OSK_TIMEOUT = 6
QSID_TAPPING_TERM = 7
QSID_TAPPING_TOGGLE = 20
QSID_MAGIC = 21
QSID_PERMISSIVE_HOLD = 22
QSID_HOLD_ON_OTHER_KEY_PRESS = 23
QSID_RETRO_TAPPING = 24
QSID_QUICK_TAP_TERM = 25

QSID_WIDTHS = {
    QSID_GRAVE_ESC: 1,
    QSID_COMBO_TERM: 2,
    QSID_OSK_TAP_TOGGLE: 1,
    QSID_OSK_TIMEOUT: 2,
    QSID_TAPPING_TERM: 2,
    QSID_TAPPING_TOGGLE: 1,
    QSID_MAGIC: 2,
    QSID_PERMISSIVE_HOLD: 1,
    QSID_HOLD_ON_OTHER_KEY_PRESS: 1,
    QSID_RETRO_TAPPING: 1,
    QSID_QUICK_TAP_TERM: 2,
}

GESC_BITS = {"alt": 0x01, "ctrl": 0x02, "gui": 0x04, "shift": 0x08}
MAGIC_BITS = {
    "swapCapsLCtrl": 0x0001,
    "capsAsCtrl": 0x0002,
    "swapLAltLGui": 0x0004,
    "swapRAltRGui": 0x0008,
    "noGui": 0x0010,
    "swapGrvEsc": 0x0020,
    "swapBslsBspc": 0x0040,
    "nkro": 0x0080,
    "swapLCtlLGui": 0x0100,
    "swapRCtlRGui": 0x0200,
}

MOD_BITS_8 = {
    "LCTL": 0x01, "LSFT": 0x02, "LALT": 0x04, "LGUI": 0x08,
    "RCTL": 0x10, "RSFT": 0x20, "RALT": 0x40, "RGUI": 0x80,
    "MOD_LCTL": 0x01, "MOD_LSFT": 0x02, "MOD_LALT": 0x04, "MOD_LGUI": 0x08,
    "MOD_RCTL": 0x10, "MOD_RSFT": 0x20, "MOD_RALT": 0x40, "MOD_RGUI": 0x80,
}

# 5-bit QMK mod encoding for QK_MODS / QK_MOD_TAP / QK_LAYER_MOD / QK_ONE_SHOT_MOD
MOD5 = {
    "LCTL": 0x01, "LSFT": 0x02, "LALT": 0x04, "LGUI": 0x08,
    "RCTL": 0x11, "RSFT": 0x12, "RALT": 0x14, "RGUI": 0x18,
    "MOD_LCTL": 0x01, "MOD_LSFT": 0x02, "MOD_LALT": 0x04, "MOD_LGUI": 0x08,
    "MOD_RCTL": 0x11, "MOD_RSFT": 0x12, "MOD_RALT": 0x14, "MOD_RGUI": 0x18,
    "MOD_MEH": 0x07, "MOD_HYPR": 0x0F, "MEH": 0x07, "HYPR": 0x0F,
}

AULA_CUSTOM_NAMES = [
    "FX_NEXT", "FX_PREV", "BRI_UP", "BRI_DN", "SPD_UP", "SPD_DN",
    "CLR_NEXT", "DIR_TOG", "LNK_BT1", "LNK_BT2", "LNK_BT3", "RF_PAIR",
    "RF_DIAG", "MACRO_TG", "BAT_SHOW", "WIN_LOCK", "WASD_SWAP", "OS_WIN",
    "OS_ANDROID", "OS_MAC", "OS_IOS", "FACTORY_RST", "IND_STATUS",
    "IND_CAPS", "IND_CHARGE",
]

# Basic + common QMK + Vial legacy (.vil) + AULA F75 custom keycodes (src/smk/keycodes.h & kbdef.h).
# First key per numeric value becomes the canonical name in CODE_TO_NAME.
KEYCODES: dict[str, int] = {
    "KC_NO": 0x0000, "XXXXXXX": 0x0000,
    "KC_TRNS": 0x0001, "KC_TRANSPARENT": 0x0001, "_______": 0x0001,
    "KC_A": 0x0004, "KC_B": 0x0005, "KC_C": 0x0006, "KC_D": 0x0007,
    "KC_E": 0x0008, "KC_F": 0x0009, "KC_G": 0x000A, "KC_H": 0x000B,
    "KC_I": 0x000C, "KC_J": 0x000D, "KC_K": 0x000E, "KC_L": 0x000F,
    "KC_M": 0x0010, "KC_N": 0x0011, "KC_O": 0x0012, "KC_P": 0x0013,
    "KC_Q": 0x0014, "KC_R": 0x0015, "KC_S": 0x0016, "KC_T": 0x0017,
    "KC_U": 0x0018, "KC_V": 0x0019, "KC_W": 0x001A, "KC_X": 0x001B,
    "KC_Y": 0x001C, "KC_Z": 0x001D,
    "KC_1": 0x001E, "KC_2": 0x001F, "KC_3": 0x0020, "KC_4": 0x0021,
    "KC_5": 0x0022, "KC_6": 0x0023, "KC_7": 0x0024, "KC_8": 0x0025,
    "KC_9": 0x0026, "KC_0": 0x0027,
    "KC_ENT": 0x0028, "KC_ENTER": 0x0028,
    "KC_ESC": 0x0029, "KC_ESCAPE": 0x0029,
    "KC_BSPC": 0x002A, "KC_BACKSPACE": 0x002A, "KC_BSPACE": 0x002A,
    "KC_TAB": 0x002B,
    "KC_SPC": 0x002C, "KC_SPACE": 0x002C,
    "KC_MINS": 0x002D, "KC_MINUS": 0x002D,
    "KC_EQL": 0x002E, "KC_EQUAL": 0x002E,
    "KC_LBRC": 0x002F, "KC_LEFT_BRACKET": 0x002F, "KC_LBRACKET": 0x002F,
    "KC_RBRC": 0x0030, "KC_RIGHT_BRACKET": 0x0030, "KC_RBRACKET": 0x0030,
    "KC_BSLS": 0x0031, "KC_BACKSLASH": 0x0031, "KC_BSLASH": 0x0031,
    "KC_NUHS": 0x0032, "KC_NONUS_HASH": 0x0032,
    "KC_SCLN": 0x0033, "KC_SEMICOLON": 0x0033, "KC_SCOLON": 0x0033,
    "KC_QUOT": 0x0034, "KC_QUOTE": 0x0034,
    "KC_GRV": 0x0035, "KC_GRAVE": 0x0035, "KC_GESC": 0x7C16,
    "KC_COMM": 0x0036, "KC_COMMA": 0x0036,
    "KC_DOT": 0x0037,
    "KC_SLSH": 0x0038, "KC_SLASH": 0x0038,
    "KC_CAPS": 0x0039, "KC_CAPS_LOCK": 0x0039, "KC_CAPSLOCK": 0x0039,
    **{f"KC_F{i}": 0x0039 + i for i in range(1, 13)},
    **{f"KC_F{i}": 0x0068 + (i - 13) for i in range(13, 25)},
    "KC_PSCR": 0x0046, "KC_PRINT_SCREEN": 0x0046, "KC_PSCREEN": 0x0046,
    "KC_SCRL": 0x0047, "KC_SCROLL_LOCK": 0x0047, "KC_SCROLLLOCK": 0x0047, "KC_SLCK": 0x0047,
    "KC_PAUS": 0x0048, "KC_PAUSE": 0x0048, "KC_BRK": 0x0048,
    "KC_INS": 0x0049, "KC_INSERT": 0x0049,
    "KC_HOME": 0x004A,
    "KC_PGUP": 0x004B, "KC_PAGE_UP": 0x004B,
    "KC_DEL": 0x004C, "KC_DELETE": 0x004C,
    "KC_END": 0x004D,
    "KC_PGDN": 0x004E, "KC_PAGE_DOWN": 0x004E, "KC_PGDOWN": 0x004E,
    "KC_RGHT": 0x004F, "KC_RIGHT": 0x004F,
    "KC_LEFT": 0x0050,
    "KC_DOWN": 0x0051,
    "KC_UP": 0x0052,
    "KC_NUM": 0x0053, "KC_NUM_LOCK": 0x0053, "KC_NUMLOCK": 0x0053, "KC_NLCK": 0x0053,
    "KC_PSLS": 0x0054, "KC_KP_SLASH": 0x0054,
    "KC_PAST": 0x0055, "KC_KP_ASTERISK": 0x0055,
    "KC_PMNS": 0x0056, "KC_KP_MINUS": 0x0056,
    "KC_PPLS": 0x0057, "KC_KP_PLUS": 0x0057,
    "KC_PENT": 0x0058, "KC_KP_ENTER": 0x0058,
    "KC_P1": 0x0059, "KC_KP_1": 0x0059,
    "KC_P2": 0x005A, "KC_KP_2": 0x005A,
    "KC_P3": 0x005B, "KC_KP_3": 0x005B,
    "KC_P4": 0x005C, "KC_KP_4": 0x005C,
    "KC_P5": 0x005D, "KC_KP_5": 0x005D,
    "KC_P6": 0x005E, "KC_KP_6": 0x005E,
    "KC_P7": 0x005F, "KC_KP_7": 0x005F,
    "KC_P8": 0x0060, "KC_KP_8": 0x0060,
    "KC_P9": 0x0061, "KC_KP_9": 0x0061,
    "KC_P0": 0x0062, "KC_KP_0": 0x0062,
    "KC_PDOT": 0x0063, "KC_KP_DOT": 0x0063,
    "KC_NUBS": 0x0064, "KC_NONUS_BACKSLASH": 0x0064, "KC_NONUS_BSLASH": 0x0064,
    "KC_APP": 0x0065, "KC_APPLICATION": 0x0065,
    "KC_PEQL": 0x0067, "KC_KP_EQUAL": 0x0067,
    "KC_PCMM": 0x0085, "KC_KP_COMMA": 0x0085,
    **{f"KC_INT{i}": 0x0086 + i for i in range(1, 10)},
    "KC_RO": 0x0087, "KC_KANA": 0x0088, "KC_JYEN": 0x0089, "KC_HENK": 0x008A, "KC_MHEN": 0x008B,
    **{f"KC_LNG{i}": 0x008F + i for i in range(1, 10)},
    **{f"KC_LANG{i}": 0x008F + i for i in range(1, 10)},
    "KC_PWR": 0x00A5, "KC_SYSTEM_POWER": 0x00A5,
    "KC_SLEP": 0x00A6, "KC_SYSTEM_SLEEP": 0x00A6,
    "KC_WAKE": 0x00A7, "KC_SYSTEM_WAKE": 0x00A7,
    "KC_MUTE": 0x00A8, "KC_AUDIO_MUTE": 0x00A8,
    "KC_VOLU": 0x00A9, "KC_AUDIO_VOL_UP": 0x00A9,
    "KC_VOLD": 0x00AA, "KC_AUDIO_VOL_DOWN": 0x00AA,
    "KC_MNXT": 0x00AB, "KC_MEDIA_NEXT_TRACK": 0x00AB,
    "KC_MPRV": 0x00AC, "KC_MEDIA_PREV_TRACK": 0x00AC,
    "KC_MSTP": 0x00AD, "KC_MEDIA_STOP": 0x00AD,
    "KC_MPLY": 0x00AE, "KC_MEDIA_PLAY_PAUSE": 0x00AE,
    "KC_MSEL": 0x00AF, "KC_MEDIA_SELECT": 0x00AF,
    "KC_EJCT": 0x00B0, "KC_MEDIA_EJECT": 0x00B0,
    "KC_MAIL": 0x00B1,
    "KC_CALC": 0x00B2, "KC_CALCULATOR": 0x00B2,
    "KC_MYCM": 0x00B3, "KC_MY_COMPUTER": 0x00B3,
    "KC_WSCH": 0x00B4, "KC_WWW_SEARCH": 0x00B4,
    "KC_WHOM": 0x00B5, "KC_WWW_HOME": 0x00B5,
    "KC_WBAK": 0x00B6, "KC_WWW_BACK": 0x00B6,
    "KC_WFWD": 0x00B7, "KC_WWW_FORWARD": 0x00B7,
    "KC_WSTP": 0x00B8, "KC_WWW_STOP": 0x00B8,
    "KC_WREF": 0x00B9, "KC_WWW_REFRESH": 0x00B9,
    "KC_WFAV": 0x00BA, "KC_WWW_FAVORITES": 0x00BA,
    "KC_MFFD": 0x00BB, "KC_MEDIA_FAST_FORWARD": 0x00BB,
    "KC_MRWD": 0x00BC, "KC_MEDIA_REWIND": 0x00BC,
    "KC_BRIU": 0x00BD, "KC_BRIGHTNESS_UP": 0x00BD,
    "KC_BRID": 0x00BE, "KC_BRIGHTNESS_DOWN": 0x00BE,
    # Mouse keys
    "KC_MS_U": 0x00CD, "KC_MS_UP": 0x00CD,
    "KC_MS_D": 0x00CE, "KC_MS_DOWN": 0x00CE,
    "KC_MS_L": 0x00CF, "KC_MS_LEFT": 0x00CF,
    "KC_MS_R": 0x00D0, "KC_MS_RIGHT": 0x00D0,
    **{f"KC_BTN{i}": 0x00D0 + i for i in range(1, 9)},
    **{f"KC_MS_BTN{i}": 0x00D0 + i for i in range(1, 9)},
    "KC_WH_U": 0x00D9, "KC_MS_WH_UP": 0x00D9,
    "KC_WH_D": 0x00DA, "KC_MS_WH_DOWN": 0x00DA,
    "KC_WH_L": 0x00DB, "KC_MS_WH_LEFT": 0x00DB,
    "KC_WH_R": 0x00DC, "KC_MS_WH_RIGHT": 0x00DC,
    "KC_ACL0": 0x00DD, "KC_MS_ACCEL0": 0x00DD,
    "KC_ACL1": 0x00DE, "KC_MS_ACCEL1": 0x00DE,
    "KC_ACL2": 0x00DF, "KC_MS_ACCEL2": 0x00DF,
    # Modifiers
    "KC_LCTL": 0x00E0, "KC_LEFT_CTRL": 0x00E0, "KC_LCTRL": 0x00E0,
    "KC_LSFT": 0x00E1, "KC_LEFT_SHIFT": 0x00E1, "KC_LSHIFT": 0x00E1,
    "KC_LALT": 0x00E2, "KC_LEFT_ALT": 0x00E2,
    "KC_LGUI": 0x00E3, "KC_LEFT_GUI": 0x00E3, "KC_LCMD": 0x00E3, "KC_LWIN": 0x00E3,
    "KC_RCTL": 0x00E4, "KC_RIGHT_CTRL": 0x00E4, "KC_RCTRL": 0x00E4,
    "KC_RSFT": 0x00E5, "KC_RIGHT_SHIFT": 0x00E5, "KC_RSHIFT": 0x00E5,
    "KC_RALT": 0x00E6, "KC_RIGHT_ALT": 0x00E6, "KC_ALGR": 0x00E6,
    "KC_RGUI": 0x00E7, "KC_RIGHT_GUI": 0x00E7, "KC_RCMD": 0x00E7, "KC_RWIN": 0x00E7,
    # Shifted US symbols (LSFT(kc) = 0x0200 | kc)
    "KC_TILD": 0x0235, "KC_TILDE": 0x0235,
    "KC_EXLM": 0x021E, "KC_EXCLAIM": 0x021E,
    "KC_AT": 0x021F,
    "KC_HASH": 0x0220,
    "KC_DLR": 0x0221, "KC_DOLLAR": 0x0221,
    "KC_PERC": 0x0222, "KC_PERCENT": 0x0222,
    "KC_CIRC": 0x0223, "KC_CIRCUMFLEX": 0x0223,
    "KC_AMPR": 0x0224, "KC_AMPERSAND": 0x0224,
    "KC_ASTR": 0x0225, "KC_ASTERISK": 0x0225,
    "KC_LPRN": 0x0226, "KC_LEFT_PAREN": 0x0226,
    "KC_RPRN": 0x0227, "KC_RIGHT_PAREN": 0x0227,
    "KC_UNDS": 0x022D, "KC_UNDERSCORE": 0x022D,
    "KC_PLUS": 0x022E,
    "KC_LCBR": 0x022F, "KC_LEFT_CURLY_BRACE": 0x022F,
    "KC_RCBR": 0x0230, "KC_RIGHT_CURLY_BRACE": 0x0230,
    "KC_PIPE": 0x0231,
    "KC_COLN": 0x0233, "KC_COLON": 0x0233,
    "KC_DQUO": 0x0234, "KC_DQT": 0x0234, "KC_DOUBLE_QUOTE": 0x0234,
    "KC_LT": 0x0236, "KC_LABK": 0x0236, "KC_LEFT_ANGLE_BRACKET": 0x0236,
    "KC_GT": 0x0237, "KC_RABK": 0x0237, "KC_RIGHT_ANGLE_BRACKET": 0x0237,
    "KC_QUES": 0x0238, "KC_QUESTION": 0x0238,
    # Magic (0x7000..0x7022)
    "CL_SWAP": 0x7000, "QK_MAGIC_SWAP_CONTROL_CAPS_LOCK": 0x7000,
    "CL_NORM": 0x7001, "QK_MAGIC_UNSWAP_CONTROL_CAPS_LOCK": 0x7001,
    "CL_TOGG": 0x7002, "QK_MAGIC_TOGGLE_CONTROL_CAPS_LOCK": 0x7002,
    "CL_CAPS": 0x7003, "QK_MAGIC_CAPS_LOCK_AS_CONTROL_OFF": 0x7003,
    "CL_CTRL": 0x7004, "QK_MAGIC_CAPS_LOCK_AS_CONTROL_ON": 0x7004,
    "AG_LSWP": 0x7005, "QK_MAGIC_SWAP_LALT_LGUI": 0x7005,
    "AG_LNRM": 0x7006, "QK_MAGIC_UNSWAP_LALT_LGUI": 0x7006,
    "AG_RSWP": 0x7007, "QK_MAGIC_SWAP_RALT_RGUI": 0x7007,
    "AG_RNRM": 0x7008, "QK_MAGIC_UNSWAP_RALT_RGUI": 0x7008,
    "GU_ON": 0x7009, "QK_MAGIC_GUI_ON": 0x7009,
    "GU_OFF": 0x700A, "QK_MAGIC_GUI_OFF": 0x700A,
    "GU_TOGG": 0x700B, "QK_MAGIC_TOGGLE_GUI": 0x700B,
    "GE_SWAP": 0x700C, "QK_MAGIC_SWAP_GRAVE_ESC": 0x700C,
    "GE_NORM": 0x700D, "QK_MAGIC_UNSWAP_GRAVE_ESC": 0x700D,
    "BS_SWAP": 0x700E, "QK_MAGIC_SWAP_BACKSLASH_BACKSPACE": 0x700E,
    "BS_NORM": 0x700F, "QK_MAGIC_UNSWAP_BACKSLASH_BACKSPACE": 0x700F,
    "BS_TOGG": 0x7010, "QK_MAGIC_TOGGLE_BACKSLASH_BACKSPACE": 0x7010,
    "NK_ON": 0x7011, "QK_MAGIC_NKRO_ON": 0x7011,
    "NK_OFF": 0x7012, "QK_MAGIC_NKRO_OFF": 0x7012,
    "NK_TOGG": 0x7013, "QK_MAGIC_TOGGLE_NKRO": 0x7013,
    "AG_SWAP": 0x7014, "QK_MAGIC_SWAP_ALT_GUI": 0x7014,
    "AG_NORM": 0x7015, "QK_MAGIC_UNSWAP_ALT_GUI": 0x7015,
    "AG_TOGG": 0x7016, "QK_MAGIC_TOGGLE_ALT_GUI": 0x7016,
    "CG_LSWP": 0x7017, "QK_MAGIC_SWAP_LCTL_LGUI": 0x7017,
    "CG_LNRM": 0x7018, "QK_MAGIC_UNSWAP_LCTL_LGUI": 0x7018,
    "CG_RSWP": 0x7019, "QK_MAGIC_SWAP_RCTL_RGUI": 0x7019,
    "CG_RNRM": 0x701A, "QK_MAGIC_UNSWAP_RCTL_RGUI": 0x701A,
    "CG_SWAP": 0x701B, "QK_MAGIC_SWAP_CTL_GUI": 0x701B,
    "CG_NORM": 0x701C, "QK_MAGIC_UNSWAP_CTL_GUI": 0x701C,
    "CG_TOGG": 0x701D, "QK_MAGIC_TOGGLE_CTL_GUI": 0x701D,
    # Quantum / Space Cadet / Lighting
    "QK_BOOT": QK_BOOT, "QK_BOOTLOADER": QK_BOOT, "RESET": QK_BOOT,
    "QK_RBT": 0x7C01, "QK_REBOOT": 0x7C01,
    "EE_CLR": 0x7C03, "QK_CLEAR_EEPROM": 0x7C03,
    "QK_GESC": 0x7C16, "QK_GRAVE_ESCAPE": 0x7C16, "GRAVE_ESC": 0x7C16,
    "SC_LCPO": 0x7C18, "SC_RCPC": 0x7C19, "SC_LSPO": 0x7C1A, "SC_RSPC": 0x7C1B,
    "SC_LAPO": 0x7C1C, "SC_RAPC": 0x7C1D, "SC_SENT": 0x7C1E,
    "CM_ON": 0x7C50, "QK_COMBO_ON": 0x7C50,
    "CM_OFF": 0x7C51, "QK_COMBO_OFF": 0x7C51,
    "CM_TOGG": 0x7C52, "QK_COMBO_TOGGLE": 0x7C52,
    "CW_TOGG": 0x7C73, "QK_CAPS_WORD_TOGGLE": 0x7C73,
    "TL_LOWR": 0x7C77, "QK_TRI_LAYER_LOWER": 0x7C77,
    "TL_UPPR": 0x7C78, "QK_TRI_LAYER_UPPER": 0x7C78,
    "QK_REP": 0x7C79, "QK_REPEAT_KEY": 0x7C79,
    "QK_AREP": 0x7C7A, "QK_ALT_REPEAT_KEY": 0x7C7A,
    "QK_LLCK": 0x7C7B, "QK_LAYER_LOCK": 0x7C7B,
    "RGB_TOG": 0x7820, "RM_TOGG": 0x7820,
    "RGB_MOD": 0x7821, "RGB_MODE_FORWARD": 0x7821, "RM_NEXT": 0x7821,
    "RGB_RMOD": 0x7822, "RGB_MODE_REVERSE": 0x7822, "RM_PREV": 0x7822,
    "RGB_HUI": 0x7823, "RM_HUEU": 0x7823,
    "RGB_HUD": 0x7824, "RM_HUED": 0x7824,
    "RGB_SAI": 0x7825, "RM_SATU": 0x7825,
    "RGB_SAD": 0x7826, "RM_SATD": 0x7826,
    "RGB_VAI": 0x7827, "RM_VALU": 0x7827,
    "RGB_VAD": 0x7828, "RM_VALD": 0x7828,
    "RGB_SPI": 0x7829, "RM_SPDU": 0x7829,
    "RGB_SPD": 0x782A, "RM_SPDD": 0x782A,
}

# AULA F75 custom keycodes: SAFE_RANGE = QK_KB = 0x7E00 (src/smk/keycodes.h & Vial protocol 6)
for _i, _cname in enumerate(AULA_CUSTOM_NAMES):
    KEYCODES[_cname] = QK_KB_BASE + _i
    KEYCODES[f"QK_KB_{_i}"] = QK_KB_BASE + _i
    KEYCODES[f"USER{_i:02d}"] = QK_KB_BASE + _i
    KEYCODES[f"QK_USER_{_i}"] = QK_USER_BASE + _i

CODE_TO_NAME: dict[int, str] = {}
for _k, _v in KEYCODES.items():
    CODE_TO_NAME.setdefault(_v, _k)

MOD_WRAPPERS = {
    "LCTL": 0x01, "C": 0x01,
    "LSFT": 0x02, "S": 0x02,
    "LALT": 0x04, "A": 0x04,
    "LGUI": 0x08, "G": 0x08, "LCMD": 0x08, "LWIN": 0x08,
    "RCTL": 0x11, "RSFT": 0x12, "RALT": 0x14, "ALGR": 0x14, "RGUI": 0x18, "RCMD": 0x18, "RWIN": 0x18,
    "LCS": 0x03, "C_S": 0x03,
    "LCA": 0x05, "LSA": 0x06, "MEH": 0x07, "LCG": 0x09,
    "LSG": 0x0A, "SGUI": 0x0A, "SCMD": 0x0A, "SWIN": 0x0A,
    "LAG": 0x0C, "LCAG": 0x0D, "HYPR": 0x0F,
    "RCS": 0x13, "RCA": 0x15, "RSA": 0x16, "RCG": 0x19, "RSG": 0x1A, "RAG": 0x1C, "RCAG": 0x1D,
}

MT_WRAPPERS = {
    "LCTL_T": 0x01, "CTL_T": 0x01,
    "LSFT_T": 0x02, "SFT_T": 0x02,
    "LALT_T": 0x04, "ALT_T": 0x04,
    "LGUI_T": 0x08, "GUI_T": 0x08, "CMD_T": 0x08, "WIN_T": 0x08,
    "RCTL_T": 0x11, "RSFT_T": 0x12, "RALT_T": 0x14, "ALGR_T": 0x14,
    "RGUI_T": 0x18, "RCMD_T": 0x18, "RWIN_T": 0x18,
    "LCS_T": 0x03, "C_S_T": 0x03, "LCA_T": 0x05, "LSA_T": 0x06,
    "MEH_T": 0x07, "LCG_T": 0x09, "LSG_T": 0x0A, "SGUI_T": 0x0A, "SCMD_T": 0x0A, "SWIN_T": 0x0A,
    "LAG_T": 0x0C, "LCAG_T": 0x0D, "HYPR_T": 0x0F, "ALL_T": 0x0F,
    "RCS_T": 0x13, "RCA_T": 0x15, "RSA_T": 0x16, "RCG_T": 0x19, "RSG_T": 0x1A, "RAG_T": 0x1C, "RCAG_T": 0x1D,
}

MOD5_TO_WRAPPER: dict[int, str] = {}
for _w, _m in MOD_WRAPPERS.items():
    MOD5_TO_WRAPPER.setdefault(_m, _w)

MOD5_TO_MT: dict[int, str] = {}
for _w, _m in MT_WRAPPERS.items():
    MOD5_TO_MT.setdefault(_m, _w)


def format_mod5(mods: int) -> str:
    right = bool(mods & 0x10)
    prefix = "MOD_R" if right else "MOD_L"
    parts = []
    for bit, name in ((0x01, "CTL"), (0x02, "SFT"), (0x04, "ALT"), (0x08, "GUI")):
        if mods & bit:
            parts.append(prefix + name)
    return " | ".join(parts) if parts else "0"


def parse_mod5(expr: str) -> int:
    val = 0
    for part in expr.split("|"):
        p = part.strip().upper()
        if p not in MOD5:
            raise ValueError(f"unknown modifier {p!r}")
        val |= MOD5[p]
    return val


def parse_mods8(val) -> int:
    if isinstance(val, int):
        return val & 0xFF
    if isinstance(val, list):
        out = 0
        for item in val:
            out |= parse_mods8(item)
        return out
    if isinstance(val, str):
        if not val.strip():
            return 0
        out = 0
        for part in val.split("|"):
            p = part.strip().upper()
            if p not in MOD_BITS_8:
                raise ValueError(f"unknown 8-bit modifier {p!r}")
            out |= MOD_BITS_8[p]
        return out
    raise ValueError(f"invalid modifiers value: {val!r}")


def parse_keycode(val) -> int:
    if isinstance(val, int):
        return val & 0xFFFF
    s = str(val).strip()
    if s.startswith(("0x", "0X")):
        return int(s, 16) & 0xFFFF
    if s.isdigit():
        return int(s) & 0xFFFF
    if s in KEYCODES:
        return KEYCODES[s]
    su = s.upper()
    if su in KEYCODES:
        return KEYCODES[su]

    # Macro M0..M15 / QK_MACRO_0..QK_MACRO_31
    m = re.fullmatch(r"(?:M|QK_MACRO_)(\d+)", su)
    if m:
        return 0x7700 | (int(m.group(1)) & 0x7F)

    # Function-style QMK keycodes: NAME(args)
    m = re.fullmatch(r"([A-Z0-9_]+)\((.+)\)", su)
    if not m:
        raise ValueError(f"unknown keycode: {val!r}")
    fn, inner = m.group(1), m.group(2).strip()

    if fn == "MO":
        return 0x5220 | (int(inner) & 0x1F)
    if fn == "TO":
        return 0x5200 | (int(inner) & 0x1F)
    if fn == "DF":
        return 0x5240 | (int(inner) & 0x1F)
    if fn == "TG":
        return 0x5260 | (int(inner) & 0x1F)
    if fn == "OSL":
        return 0x5280 | (int(inner) & 0x1F)
    if fn == "OSM":
        return 0x52A0 | (parse_mod5(inner) & 0x1F)
    if fn == "TT":
        return 0x52C0 | (int(inner) & 0x1F)
    if fn == "TD":
        return 0x5700 | (int(inner) & 0xFF)
    if fn == "MACRO":
        return 0x7700 | (int(inner) & 0x7F)
    if fn == "LT":
        layer_s, kc_s = [x.strip() for x in inner.split(",", 1)]
        return 0x4000 | ((int(layer_s) & 0x0F) << 8) | (parse_keycode(kc_s) & 0xFF)
    if fn == "LM":
        layer_s, mod_s = [x.strip() for x in inner.split(",", 1)]
        return 0x5000 | ((int(layer_s) & 0x0F) << 5) | (parse_mod5(mod_s) & 0x1F)
    if fn == "MT":
        mod_s, kc_s = [x.strip() for x in inner.split(",", 1)]
        return 0x2000 | ((parse_mod5(mod_s) & 0x1F) << 8) | (parse_keycode(kc_s) & 0xFF)
    if fn in MT_WRAPPERS:
        return 0x2000 | (MT_WRAPPERS[fn] << 8) | (parse_keycode(inner) & 0xFF)
    if fn in MOD_WRAPPERS:
        sub = parse_keycode(inner)
        return ((MOD_WRAPPERS[fn] << 8) | sub) & 0x1FFF

    raise ValueError(f"unsupported keycode expression: {val!r}")


def format_keycode(code: int) -> str:
    # Normalize legacy VIA QK_USER range (0x7E40..0x7E58) to canonical AULA custom names
    if QK_USER_BASE <= code < QK_USER_BASE + len(AULA_CUSTOM_NAMES):
        return AULA_CUSTOM_NAMES[code - QK_USER_BASE]
    if code in CODE_TO_NAME:
        return CODE_TO_NAME[code]
    if 0x0100 <= code <= 0x1FFF:
        mods = (code >> 8) & 0x1F
        kc = format_keycode(code & 0xFF)
        if mods in MOD5_TO_WRAPPER:
            return f"{MOD5_TO_WRAPPER[mods]}({kc})"
        # Decompose remaining multi-mod combinations via nested wrappers
        right = mods & 0x10
        expr = kc
        for bit in (0x08, 0x04, 0x02, 0x01):
            if mods & bit:
                expr = f"{MOD5_TO_WRAPPER[right | bit]}({expr})"
        return expr
    if 0x2000 <= code <= 0x3FFF:
        mods = (code >> 8) & 0x1F
        kc = format_keycode(code & 0xFF)
        if mods in MOD5_TO_MT:
            return f"{MOD5_TO_MT[mods]}({kc})"
        return f"MT({format_mod5(mods)}, {kc})"
    if 0x4000 <= code <= 0x4FFF:
        return f"LT({(code >> 8) & 0x0F}, {format_keycode(code & 0xFF)})"
    if 0x5000 <= code <= 0x51FF:
        return f"LM({(code >> 5) & 0x0F}, {format_mod5(code & 0x1F)})"
    if 0x5200 <= code <= 0x521F:
        return f"TO({code & 0x1F})"
    if 0x5220 <= code <= 0x523F:
        return f"MO({code & 0x1F})"
    if 0x5240 <= code <= 0x525F:
        return f"DF({code & 0x1F})"
    if 0x5260 <= code <= 0x527F:
        return f"TG({code & 0x1F})"
    if 0x5280 <= code <= 0x529F:
        return f"OSL({code & 0x1F})"
    if 0x52A0 <= code <= 0x52BF:
        return f"OSM({format_mod5(code & 0x1F)})"
    if 0x52C0 <= code <= 0x52DF:
        return f"TT({code & 0x1F})"
    if 0x5700 <= code <= 0x57FF:
        return f"TD({code & 0xFF})"
    if 0x7700 <= code <= 0x777F:
        return f"M{code & 0x7F}"
    return f"0x{code:04X}"


def hex_to_hs(color_hex: str) -> tuple[int, int]:
    r, g, b = parse_hex_color(color_hex)
    h, sat, _v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    # Half-up rounding matches aula_vialrgb.c's fixed_hs table (e.g. yellow=43, magenta=213)
    return (int(h * 255.0 + 0.5) & 0xFF, int(sat * 255.0 + 0.5))


class VialDevice:
    def __init__(self, path: str):
        self.path = path
        self.fd = os.open(path, os.O_RDWR)
        while select.select([self.fd], [], [], 0.05)[0]:
            os.read(self.fd, 64)

    def __enter__(self) -> VialDevice:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def xfer(self, *payload: int) -> bytes:
        buf = bytes(payload).ljust(REPORT_SIZE, b"\x00")[:REPORT_SIZE]
        os.write(self.fd, b"\x00" + buf)
        if not select.select([self.fd], [], [], 2.0)[0]:
            raise RuntimeError(f"timeout waiting for reply to {[hex(x) for x in payload[:4]]}")
        return os.read(self.fd, 64)[:REPORT_SIZE]

    def is_unlocked(self) -> bool:
        r = self.xfer(VIAL_PREFIX, VIAL_GET_UNLOCK_STATUS)
        return r[0] == 1

    # --- Layout options ---
    def get_layout_options(self) -> int:
        r = self.xfer(VIA_GET_KEYBOARD_VALUE, VIA_KB_LAYOUT_OPTIONS)
        if r[0] == VIA_UNHANDLED:
            raise RuntimeError("firmware does not support VIA layout options")
        return r[5]

    def set_layout_options(self, val: int) -> None:
        r = self.xfer(VIA_SET_KEYBOARD_VALUE, VIA_KB_LAYOUT_OPTIONS, 0, 0, 0, val & 0xFF)
        if r[0] == VIA_UNHANDLED:
            raise RuntimeError("firmware rejected VIA layout options write")

    # --- VialRGB ---
    def get_vialrgb(self) -> dict:
        r = self.xfer(VIA_CUSTOM_GET_VALUE, VIALRGB_GET_MODE)
        if r[0] == VIA_UNHANDLED:
            raise RuntimeError("firmware does not support VialRGB")
        mode_id = r[2] | (r[3] << 8)
        speed = r[4]
        hue = r[5]
        sat = r[6]
        brightness = r[7]
        effect, rainbow = EFFECT_ID_TO_INFO.get(mode_id, (f"id:{mode_id}", False))
        return {
            "mode_id": mode_id,
            "effect": effect,
            "rainbow": rainbow,
            "speed": speed,
            "hue": hue,
            "saturation": sat,
            "brightness": brightness,
        }

    def set_vialrgb(self, mode_id: int, speed: int, hue: int, sat: int, brightness: int) -> None:
        r = self.xfer(
            VIA_CUSTOM_SET_VALUE,
            VIALRGB_SET_MODE,
            mode_id & 0xFF,
            (mode_id >> 8) & 0xFF,
            speed & 0xFF,
            hue & 0xFF,
            sat & 0xFF,
            brightness & 0xFF,
        )
        if r[0] == VIA_UNHANDLED:
            raise RuntimeError("firmware rejected VialRGB mode write")
        # Direct mode (id 1) is RAM-only; skip VIA_CUSTOM_SAVE to avoid needless flash wear.
        if mode_id != 1:
            self.xfer(VIA_CUSTOM_SAVE, VIALRGB_SET_MODE)

    # --- QMK settings ---
    def get_qmk_setting(self, qsid: int, width: int = 2) -> int:
        r = self.xfer(VIAL_PREFIX, VIAL_QMK_SETTINGS_GET, qsid & 0xFF, (qsid >> 8) & 0xFF)
        if r[0] != 0:
            raise RuntimeError(f"QSID {qsid} rejected (status {r[0]})")
        if width == 1:
            return r[1]
        return r[1] | (r[2] << 8)

    def set_qmk_setting(self, qsid: int, value: int, width: int = 2) -> None:
        if width == 1:
            r = self.xfer(VIAL_PREFIX, VIAL_QMK_SETTINGS_SET, qsid & 0xFF, (qsid >> 8) & 0xFF, value & 0xFF)
        else:
            r = self.xfer(
                VIAL_PREFIX,
                VIAL_QMK_SETTINGS_SET,
                qsid & 0xFF,
                (qsid >> 8) & 0xFF,
                value & 0xFF,
                (value >> 8) & 0xFF,
            )
        if r[0] != 0:
            raise RuntimeError(f"QSID {qsid} set failed (status {r[0]})")

    # --- Keymap & Encoder ---
    def get_layer_count(self) -> int:
        return self.xfer(VIA_GET_LAYER_COUNT)[1]

    def get_keymap_buffer(
        self, layers: int, rows: int = MATRIX_ROWS, cols: int = MATRIX_COLS
    ) -> list[list[list[int]]]:
        """Bulk-read all layers via VIA_GET_KEYMAP_BUFFER (28 bytes/packet)."""
        total_bytes = layers * rows * cols * 2
        buf = bytearray()
        chunk_max = REPORT_SIZE - 4
        offset = 0
        while offset < total_bytes:
            size = min(chunk_max, total_bytes - offset)
            r = self.xfer(VIA_GET_KEYMAP_BUFFER, (offset >> 8) & 0xFF, offset & 0xFF, size)
            buf.extend(r[4 : 4 + size])
            offset += size

        out: list[list[list[int]]] = []
        pos = 0
        for _ in range(layers):
            layer_rows = []
            for _ in range(rows):
                row_vals = []
                for _ in range(cols):
                    row_vals.append((buf[pos] << 8) | buf[pos + 1])
                    pos += 2
                layer_rows.append(row_vals)
            out.append(layer_rows)
        return out

    def get_keycode(self, layer: int, row: int, col: int) -> int:
        r = self.xfer(VIA_GET_KEYCODE, layer, row, col)
        return (r[4] << 8) | r[5]

    def set_keycode(self, layer: int, row: int, col: int, kc: int) -> None:
        r = self.xfer(VIA_SET_KEYCODE, layer, row, col, (kc >> 8) & 0xFF, kc & 0xFF)
        if r[0] == VIA_UNHANDLED:
            raise RuntimeError(f"set_keycode rejected for layer={layer} row={row} col={col}")

    def get_encoder(self, layer: int, enc: int = 0) -> tuple[int, int]:
        r = self.xfer(VIAL_PREFIX, VIAL_GET_ENCODER, layer, enc)
        return ((r[0] << 8) | r[1], (r[2] << 8) | r[3])

    def set_encoder(self, layer: int, direction: int, kc: int, enc: int = 0) -> None:
        self.xfer(VIAL_PREFIX, VIAL_SET_ENCODER, layer, enc, direction, (kc >> 8) & 0xFF, kc & 0xFF)

    # --- Dynamic entries (TD / Combo / Key Override) ---
    def get_dyn_entry(self, op: int, idx: int) -> bytes:
        r = self.xfer(VIAL_PREFIX, VIAL_DYNAMIC_ENTRY_OP, op, idx)
        if r[0] != 0:
            raise RuntimeError(f"dynamic entry op {op} idx {idx} failed")
        return r[1:11]

    def set_dyn_entry(self, op: int, idx: int, payload: bytes) -> None:
        r = self.xfer(VIAL_PREFIX, VIAL_DYNAMIC_ENTRY_OP, op, idx, *payload)
        if r[0] != 0:
            raise RuntimeError(f"dynamic entry set op {op} idx {idx} failed")


def decode_layout_options(opt: int) -> tuple[dict, dict]:
    indicators = {
        "connectionFlashes": not bool(opt & 0x20),
        "capsLockLight": not bool(opt & 0x10),
        "batteryLight": not bool(opt & 0x08),
    }
    wireless = {
        "lightsOffIdle": LIGHTS_OFF_IDLE_REV[(opt >> 6) & 0x03],
        "sleepIdle": SLEEP_IDLE_REV[(opt >> 1) & 0x03],
        "knobWake": not bool(opt & 0x01),
    }
    return indicators, wireless


def encode_layout_options(cur: int, indicators: dict | None, wireless: dict | None) -> int:
    opt = cur
    if indicators:
        if "connectionFlashes" in indicators and indicators["connectionFlashes"] is not None:
            opt = (opt & ~0x20) | (0 if indicators["connectionFlashes"] else 0x20)
        if "capsLockLight" in indicators and indicators["capsLockLight"] is not None:
            opt = (opt & ~0x10) | (0 if indicators["capsLockLight"] else 0x10)
        if "batteryLight" in indicators and indicators["batteryLight"] is not None:
            opt = (opt & ~0x08) | (0 if indicators["batteryLight"] else 0x08)
    if wireless:
        if "lightsOffIdle" in wireless and wireless["lightsOffIdle"] is not None:
            v = LIGHTS_OFF_IDLE_MAP[wireless["lightsOffIdle"]]
            opt = (opt & ~0xC0) | ((v & 0x03) << 6)
        if "sleepIdle" in wireless and wireless["sleepIdle"] is not None:
            v = SLEEP_IDLE_MAP[wireless["sleepIdle"]]
            opt = (opt & ~0x06) | ((v & 0x03) << 1)
        if "knobWake" in wireless and wireless["knobWake"] is not None:
            opt = (opt & ~0x01) | (0 if wireless["knobWake"] else 0x01)
    return opt


def read_live_state(dev: VialDevice, include_keymap: bool = False) -> dict:
    rgb = dev.get_vialrgb()
    indicators, wireless = decode_layout_options(dev.get_layout_options())

    gesc = dev.get_qmk_setting(QSID_GRAVE_ESC, 1)
    magic = dev.get_qmk_setting(QSID_MAGIC, 2)
    qmk = {
        "tappingTerm": dev.get_qmk_setting(QSID_TAPPING_TERM, 2),
        "quickTapTerm": dev.get_qmk_setting(QSID_QUICK_TAP_TERM, 2),
        "tappingToggle": dev.get_qmk_setting(QSID_TAPPING_TOGGLE, 1),
        "permissiveHold": bool(dev.get_qmk_setting(QSID_PERMISSIVE_HOLD, 1)),
        "holdOnOtherKeyPress": bool(dev.get_qmk_setting(QSID_HOLD_ON_OTHER_KEY_PRESS, 1)),
        "retroTapping": bool(dev.get_qmk_setting(QSID_RETRO_TAPPING, 1)),
        "comboTerm": dev.get_qmk_setting(QSID_COMBO_TERM, 2),
        "oneShotTimeout": dev.get_qmk_setting(QSID_OSK_TIMEOUT, 2),
        "oneShotTapToggle": dev.get_qmk_setting(QSID_OSK_TAP_TOGGLE, 1),
        "graveEscape": {k: bool(gesc & b) for k, b in GESC_BITS.items()},
        "magic": {k: bool(magic & b) for k, b in MAGIC_BITS.items()},
    }

    layers = dev.get_layer_count()
    encoders = {}
    for layer in range(layers):
        ccw, cw = dev.get_encoder(layer)
        encoders[str(layer)] = {"ccw": format_keycode(ccw), "cw": format_keycode(cw)}

    tap_dance = {}
    for i in range(8):
        raw = dev.get_dyn_entry(DYN_TD_GET, i)
        t, h, dt, th, term = struct.unpack("<5H", raw)
        if any((t, h, dt, th)):
            tap_dance[str(i)] = {
                "onTap": format_keycode(t),
                "onHold": format_keycode(h),
                "onDoubleTap": format_keycode(dt),
                "onTapHold": format_keycode(th),
                "tappingTerm": term,
            }

    combos = {}
    for i in range(8):
        raw = dev.get_dyn_entry(DYN_COMBO_GET, i)
        k1, k2, k3, k4, out = struct.unpack("<5H", raw)
        keys = [format_keycode(k) for k in (k1, k2, k3, k4) if k != 0]
        if keys or out != 0:
            combos[str(i)] = {"keys": keys, "output": format_keycode(out)}

    key_overrides = {}
    for i in range(4):
        raw = dev.get_dyn_entry(DYN_KO_GET, i)
        trig, repl, layer_mask, tmods, nmods, smods, opts = struct.unpack("<3H4B", raw)
        if trig != 0 or repl != 0 or (opts & 0x80):
            key_overrides[str(i)] = {
                "trigger": format_keycode(trig),
                "replacement": format_keycode(repl),
                "layers": layer_mask,
                "triggerMods": tmods,
                "negativeMods": nmods,
                "suppressedMods": smods,
                "options": opts & 0x7F,
                "enabled": bool(opts & 0x80),
            }

    state = {
        "lighting": {
            "effect": rgb["effect"],
            "rainbow": rgb["rainbow"],
            "brightness": rgb["brightness"],
            "speed": rgb["speed"],
            "hue": rgb["hue"],
            "saturation": rgb["saturation"],
        },
        "indicators": indicators,
        "wireless": wireless,
        "qmkSettings": qmk,
        "encoders": encoders,
        "tapDance": tap_dance,
        "combos": combos,
        "keyOverrides": key_overrides,
    }

    if include_keymap:
        buf = dev.get_keymap_buffer(layers)
        km = {}
        for layer in range(layers):
            layer_map = {}
            for r in range(MATRIX_ROWS):
                for c in range(MATRIX_COLS):
                    kc = buf[layer][r][c]
                    if kc != 0:
                        layer_map[f"{r},{c}"] = format_keycode(kc)
            km[str(layer)] = layer_map
        state["keymap"] = km

    return state


def _check_qk_boot_unlocked(dev: VialDevice, unlocked_cache: list[bool | None], kc: int, where: str) -> bool:
    """Return True if writing `kc` is allowed; warn and return False if QK_BOOT is blocked by lock."""
    if kc != QK_BOOT:
        return True
    if unlocked_cache[0] is None:
        unlocked_cache[0] = dev.is_unlocked()
    if not unlocked_cache[0]:
        print(
            f"warning: skipping QK_BOOT for {where} (keyboard is Vial-locked; unlock via Esc+Enter in Vial first).",
            file=sys.stderr,
        )
        return False
    return True


def apply_vil_file(
    dev: VialDevice, vil_path: Path, dry_run: bool, changes: list[str], unlocked_cache: list[bool | None]
) -> None:
    vil = json.loads(vil_path.read_text())

    # 1. Layout options (Vial stores -1 when unset)
    lo = vil.get("layout_options")
    if isinstance(lo, int) and lo >= 0:
        want = lo & 0xFF
        cur = dev.get_layout_options()
        if want != cur:
            changes.append(f"vil.layout_options: 0x{cur:02X} -> 0x{want:02X}")
            if not dry_run:
                dev.set_layout_options(want)

    # 2. Keymap layers (bulk read once, write only diffs)
    if "layout" in vil:
        layers = dev.get_layer_count()
        cur_km = dev.get_keymap_buffer(layers)
        for layer_idx, rows in enumerate(vil["layout"][:layers]):
            for r, cols in enumerate(rows[:MATRIX_ROWS]):
                for c, kc_val in enumerate(cols[:MATRIX_COLS]):
                    if kc_val == -1 or kc_val is None:
                        continue
                    want = parse_keycode(kc_val)
                    cur = cur_km[layer_idx][r][c]
                    if want != cur:
                        if not _check_qk_boot_unlocked(dev, unlocked_cache, want, f"vil.keymap[{layer_idx}][{r},{c}]"):
                            continue
                        changes.append(
                            f"vil.keymap[{layer_idx}][{r},{c}]: {format_keycode(cur)} -> {format_keycode(want)}"
                        )
                        if not dry_run:
                            dev.set_keycode(layer_idx, r, c, want)

    # 3. Encoders
    if "encoder_layout" in vil:
        layers = dev.get_layer_count()
        for layer_idx, encs in enumerate(vil["encoder_layout"][:layers]):
            if not encs:
                continue
            ccw_s, cw_s = encs[0]
            want_ccw, want_cw = parse_keycode(ccw_s), parse_keycode(cw_s)
            cur_ccw, cur_cw = dev.get_encoder(layer_idx)
            if want_ccw != cur_ccw and _check_qk_boot_unlocked(
                dev, unlocked_cache, want_ccw, f"vil.encoder[{layer_idx}].ccw"
            ):
                changes.append(
                    f"vil.encoder[{layer_idx}].ccw: {format_keycode(cur_ccw)} -> {format_keycode(want_ccw)}"
                )
                if not dry_run:
                    dev.set_encoder(layer_idx, 0, want_ccw)
            if want_cw != cur_cw and _check_qk_boot_unlocked(
                dev, unlocked_cache, want_cw, f"vil.encoder[{layer_idx}].cw"
            ):
                changes.append(
                    f"vil.encoder[{layer_idx}].cw: {format_keycode(cur_cw)} -> {format_keycode(want_cw)}"
                )
                if not dry_run:
                    dev.set_encoder(layer_idx, 1, want_cw)

    # 4. QMK settings (raw QSID map)
    if "settings" in vil:
        for qsid_s, val in vil["settings"].items():
            qsid = int(qsid_s)
            if qsid not in QSID_WIDTHS:
                continue
            w = QSID_WIDTHS[qsid]
            want = int(val) & (0xFF if w == 1 else 0xFFFF)
            cur = dev.get_qmk_setting(qsid, w)
            if want != cur:
                changes.append(f"vil.qsid[{qsid}]: {cur} -> {want}")
                if not dry_run:
                    dev.set_qmk_setting(qsid, want, w)

    # 5. Tap dance
    for idx, entry in enumerate(vil.get("tap_dance", [])[:8]):
        t, h, dt, th, term = entry
        kcs = [parse_keycode(t), parse_keycode(h), parse_keycode(dt), parse_keycode(th)]
        if any(not _check_qk_boot_unlocked(dev, unlocked_cache, kc, f"vil.tap_dance[{idx}]") for kc in kcs):
            continue
        want = struct.pack("<5H", *kcs, int(term) & 0xFFFF)
        cur = dev.get_dyn_entry(DYN_TD_GET, idx)
        if want != cur:
            changes.append(f"vil.tap_dance[{idx}] updated")
            if not dry_run:
                dev.set_dyn_entry(DYN_TD_SET, idx, want)

    # 6. Combos
    for idx, entry in enumerate(vil.get("combo", [])[:8]):
        vals = [parse_keycode(x) for x in entry[:5]]
        while len(vals) < 5:
            vals.append(0)
        if any(not _check_qk_boot_unlocked(dev, unlocked_cache, kc, f"vil.combo[{idx}]") for kc in vals):
            continue
        want = struct.pack("<5H", *vals)
        cur = dev.get_dyn_entry(DYN_COMBO_GET, idx)
        if want != cur:
            changes.append(f"vil.combo[{idx}] updated")
            if not dry_run:
                dev.set_dyn_entry(DYN_COMBO_SET, idx, want)

    # 7. Key overrides
    for idx, entry in enumerate(vil.get("key_override", [])[:4]):
        trig = parse_keycode(entry.get("trigger", "KC_NO"))
        repl = parse_keycode(entry.get("replacement", "KC_NO"))
        if any(not _check_qk_boot_unlocked(dev, unlocked_cache, kc, f"vil.key_override[{idx}]") for kc in (trig, repl)):
            continue
        want = struct.pack(
            "<3H4B",
            trig,
            repl,
            int(entry.get("layers", 0xFFFF)) & 0xFFFF,
            int(entry.get("trigger_mods", 0)) & 0xFF,
            int(entry.get("negative_mod_mask", 0)) & 0xFF,
            int(entry.get("suppressed_mods", 0)) & 0xFF,
            int(entry.get("options", 0x07)) & 0xFF,
        )
        cur = dev.get_dyn_entry(DYN_KO_GET, idx)
        if want != cur:
            changes.append(f"vil.key_override[{idx}] updated")
            if not dry_run:
                dev.set_dyn_entry(DYN_KO_SET, idx, want)

    if any(m for m in vil.get("macro", [])):
        print(
            "note: .vil file contains macros (writing macros over HID requires unlocking via Esc+Enter in Vial).",
            file=sys.stderr,
        )


def quantize_speed(v: int) -> int:
    # Matches aula_vialrgb.c: ((v * 5) >> 8)
    return ((v & 0xFF) * 5) >> 8


def quantize_brightness(v: int) -> int:
    # Matches aula_vialrgb.c: ((v * 9 + 127) // 255)
    return ((v & 0xFF) * 9 + 127) // 255


def resolve_lighting_target(cur: dict, lighting: dict) -> tuple[int, bool, int, int, int, int, bool]:
    """Resolve desired VialRGB fields and return (mode, rainbow, speed, hue, sat, bri, is_same)."""
    cur_mode = cur["mode_id"]
    cur_effect, cur_rb = cur["effect"], cur["rainbow"]

    has_explicit_color = any(lighting.get(k) is not None for k in ("color", "hue", "saturation"))
    if "rainbow" in lighting and lighting["rainbow"] is not None:
        want_rb = bool(lighting["rainbow"])
    elif has_explicit_color:
        # Setting an explicit color/hue/saturation implies single-color mode unless rainbow=true.
        want_rb = False
    else:
        want_rb = cur_rb

    want_effect = lighting.get("effect")
    if want_effect is None:
        if cur_effect in EFFECTS:
            single_id, rb_id = EFFECTS[cur_effect]
            want_mode = rb_id if want_rb else single_id
        else:
            want_mode = cur_mode
    elif isinstance(want_effect, int):
        want_mode = want_effect
        _, want_rb = EFFECT_ID_TO_INFO.get(want_mode, ("", want_rb))
    else:
        if want_effect not in EFFECTS:
            raise ValueError(f"unknown lighting effect {want_effect!r}; valid: {sorted(EFFECTS)}")
        single_id, rb_id = EFFECTS[want_effect]
        want_mode = rb_id if want_rb else single_id

    want_speed = cur["speed"] if lighting.get("speed") is None else int(lighting["speed"]) & 0xFF
    want_bri = cur["brightness"] if lighting.get("brightness") is None else int(lighting["brightness"]) & 0xFF
    want_hue = cur["hue"]
    want_sat = cur["saturation"]

    if lighting.get("color"):
        want_hue, want_sat = hex_to_hs(lighting["color"])
    if lighting.get("hue") is not None:
        want_hue = int(lighting["hue"]) & 0xFF
    if lighting.get("saturation") is not None:
        want_sat = int(lighting["saturation"]) & 0xFF

    if want_mode == 1:  # Direct mode ignores speed/brightness/hs in firmware
        same = want_mode == cur_mode
    elif want_mode == 0:  # Off mode ignores color; only compare speed/bri if explicitly requested
        same = (
            want_mode == cur_mode
            and (lighting.get("speed") is None or quantize_speed(want_speed) == quantize_speed(cur["speed"]))
            and (
                lighting.get("brightness") is None
                or quantize_brightness(want_bri) == quantize_brightness(cur["brightness"])
            )
        )
    else:
        same = (
            want_mode == cur_mode
            and quantize_speed(want_speed) == quantize_speed(cur["speed"])
            and quantize_brightness(want_bri) == quantize_brightness(cur["brightness"])
            and (want_rb or (want_hue == cur["hue"] and want_sat == cur["saturation"]))
        )
    return want_mode, want_rb, want_speed, want_hue, want_sat, want_bri, same


def apply_config(dev: VialDevice, cfg: dict, dry_run: bool) -> list[str]:
    changes: list[str] = []
    unlocked_cache: list[bool | None] = [None]

    # 0. Optional base .vil file first
    if vil_file := cfg.get("vilFile"):
        apply_vil_file(dev, Path(vil_file), dry_run, changes, unlocked_cache)

    # 1. Indicators & wireless (VIA layout options)
    if cfg.get("indicators") or cfg.get("wireless"):
        cur = dev.get_layout_options()
        want = encode_layout_options(cur, cfg.get("indicators"), cfg.get("wireless"))
        if want != cur:
            changes.append(f"layout_options: 0x{cur:02X} -> 0x{want:02X}")
            if not dry_run:
                dev.set_layout_options(want)

    # 2. Lighting (VialRGB)
    if lighting := cfg.get("lighting"):
        cur = dev.get_vialrgb()
        want_mode, _want_rb, want_speed, want_hue, want_sat, want_bri, same = resolve_lighting_target(
            cur, lighting
        )
        if not same:
            changes.append(
                f"lighting: mode {cur['mode_id']} -> {want_mode}, bri {cur['brightness']} -> {want_bri}, "
                f"spd {cur['speed']} -> {want_speed}, hs ({cur['hue']},{cur['saturation']}) -> ({want_hue},{want_sat})"
            )
            if not dry_run:
                dev.set_vialrgb(want_mode, want_speed, want_hue, want_sat, want_bri)

    # 3. QMK settings
    if qmk := cfg.get("qmkSettings"):
        scalar_map = [
            ("tappingTerm", QSID_TAPPING_TERM, 2),
            ("quickTapTerm", QSID_QUICK_TAP_TERM, 2),
            ("tappingToggle", QSID_TAPPING_TOGGLE, 1),
            ("comboTerm", QSID_COMBO_TERM, 2),
            ("oneShotTimeout", QSID_OSK_TIMEOUT, 2),
            ("oneShotTapToggle", QSID_OSK_TAP_TOGGLE, 1),
            ("permissiveHold", QSID_PERMISSIVE_HOLD, 1),
            ("holdOnOtherKeyPress", QSID_HOLD_ON_OTHER_KEY_PRESS, 1),
            ("retroTapping", QSID_RETRO_TAPPING, 1),
        ]
        for key, qsid, width in scalar_map:
            if key not in qmk or qmk[key] is None:
                continue
            want = int(bool(qmk[key])) if isinstance(qmk[key], bool) else int(qmk[key])
            cur = dev.get_qmk_setting(qsid, width)
            if want != cur:
                changes.append(f"qmkSettings.{key}: {cur} -> {want}")
                if not dry_run:
                    dev.set_qmk_setting(qsid, want, width)

        if gesc_cfg := qmk.get("graveEscape"):
            cur = dev.get_qmk_setting(QSID_GRAVE_ESC, 1)
            want = cur
            for k, bit in GESC_BITS.items():
                if k in gesc_cfg and gesc_cfg[k] is not None:
                    want = (want | bit) if gesc_cfg[k] else (want & ~bit)
            if want != cur:
                changes.append(f"qmkSettings.graveEscape: 0x{cur:02X} -> 0x{want:02X}")
                if not dry_run:
                    dev.set_qmk_setting(QSID_GRAVE_ESC, want, 1)

        if magic_cfg := qmk.get("magic"):
            cur = dev.get_qmk_setting(QSID_MAGIC, 2)
            want = cur
            for k, bit in MAGIC_BITS.items():
                if k in magic_cfg and magic_cfg[k] is not None:
                    want = (want | bit) if magic_cfg[k] else (want & ~bit)
            if want != cur:
                changes.append(f"qmkSettings.magic: 0x{cur:04X} -> 0x{want:04X}")
                if not dry_run:
                    dev.set_qmk_setting(QSID_MAGIC, want, 2)

    # 4. Sparse keymap overrides
    if km := cfg.get("keymap"):
        layers = dev.get_layer_count()
        for layer_s, keys in km.items():
            layer = int(layer_s)
            if not (0 <= layer < layers):
                raise ValueError(f"keymap layer {layer} out of range (0..{layers - 1})")
            for pos, kc_val in keys.items():
                r_s, c_s = pos.split(",", 1)
                r, c = int(r_s.strip()), int(c_s.strip())
                if not (0 <= r < MATRIX_ROWS and 0 <= c < MATRIX_COLS):
                    raise ValueError(f"keymap position {pos!r} out of range (0..{MATRIX_ROWS - 1}, 0..{MATRIX_COLS - 1})")
                want = parse_keycode(kc_val)
                cur = dev.get_keycode(layer, r, c)
                if want != cur:
                    if not _check_qk_boot_unlocked(dev, unlocked_cache, want, f"keymap[{layer}][{r},{c}]"):
                        continue
                    changes.append(
                        f"keymap[{layer}][{r},{c}]: {format_keycode(cur)} -> {format_keycode(want)}"
                    )
                    if not dry_run:
                        dev.set_keycode(layer, r, c, want)

    # 5. Encoders
    if encs := cfg.get("encoders"):
        layers = dev.get_layer_count()
        for layer_s, spec in encs.items():
            layer = int(layer_s)
            if not (0 <= layer < layers):
                raise ValueError(f"encoder layer {layer} out of range (0..{layers - 1})")
            cur_ccw, cur_cw = dev.get_encoder(layer)
            if spec.get("ccw") is not None:
                want = parse_keycode(spec["ccw"])
                if want != cur_ccw and _check_qk_boot_unlocked(dev, unlocked_cache, want, f"encoders[{layer}].ccw"):
                    changes.append(
                        f"encoders[{layer}].ccw: {format_keycode(cur_ccw)} -> {format_keycode(want)}"
                    )
                    if not dry_run:
                        dev.set_encoder(layer, 0, want)
            if spec.get("cw") is not None:
                want = parse_keycode(spec["cw"])
                if want != cur_cw and _check_qk_boot_unlocked(dev, unlocked_cache, want, f"encoders[{layer}].cw"):
                    changes.append(
                        f"encoders[{layer}].cw: {format_keycode(cur_cw)} -> {format_keycode(want)}"
                    )
                    if not dry_run:
                        dev.set_encoder(layer, 1, want)

    # 6. Tap dance (0..7)
    if tds := cfg.get("tapDance"):
        for idx_s, spec in tds.items():
            idx = int(idx_s)
            kcs = [
                parse_keycode(spec.get("onTap", "KC_NO")),
                parse_keycode(spec.get("onHold", "KC_NO")),
                parse_keycode(spec.get("onDoubleTap", "KC_NO")),
                parse_keycode(spec.get("onTapHold", "KC_NO")),
            ]
            if any(not _check_qk_boot_unlocked(dev, unlocked_cache, kc, f"tapDance[{idx}]") for kc in kcs):
                continue
            want = struct.pack("<5H", *kcs, int(spec.get("tappingTerm", 200)) & 0xFFFF)
            cur = dev.get_dyn_entry(DYN_TD_GET, idx)
            if want != cur:
                changes.append(f"tapDance[{idx}] updated")
                if not dry_run:
                    dev.set_dyn_entry(DYN_TD_SET, idx, want)

    # 7. Combos (0..7)
    if combos := cfg.get("combos"):
        for idx_s, spec in combos.items():
            idx = int(idx_s)
            raw_keys = list(spec.get("keys", []))[:4]
            while len(raw_keys) < 4:
                raw_keys.append("KC_NO")
            kcs = [parse_keycode(k) for k in raw_keys] + [parse_keycode(spec.get("output", "KC_NO"))]
            if any(not _check_qk_boot_unlocked(dev, unlocked_cache, kc, f"combos[{idx}]") for kc in kcs):
                continue
            want = struct.pack("<5H", *kcs)
            cur = dev.get_dyn_entry(DYN_COMBO_GET, idx)
            if want != cur:
                changes.append(f"combos[{idx}] updated")
                if not dry_run:
                    dev.set_dyn_entry(DYN_COMBO_SET, idx, want)

    # 8. Key overrides (0..3)
    if kos := cfg.get("keyOverrides"):
        for idx_s, spec in kos.items():
            idx = int(idx_s)
            trig = parse_keycode(spec.get("trigger", "KC_NO"))
            repl = parse_keycode(spec.get("replacement", "KC_NO"))
            if any(not _check_qk_boot_unlocked(dev, unlocked_cache, kc, f"keyOverrides[{idx}]") for kc in (trig, repl)):
                continue
            opts = int(spec.get("options", 0x07)) & 0x7F
            if spec.get("enabled", True):
                opts |= 0x80
            want = struct.pack(
                "<3H4B",
                trig,
                repl,
                int(spec.get("layers", 0xFFFF)) & 0xFFFF,
                parse_mods8(spec.get("triggerMods", 0)),
                parse_mods8(spec.get("negativeMods", 0)),
                parse_mods8(spec.get("suppressedMods", 0)),
                opts,
            )
            cur = dev.get_dyn_entry(DYN_KO_GET, idx)
            if want != cur:
                changes.append(f"keyOverrides[{idx}] updated")
                if not dry_run:
                    dev.set_dyn_entry(DYN_KO_SET, idx, want)

    return changes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_show = sub.add_parser("show", help="show current live keyboard settings")
    p_show.add_argument("--json", action="store_true", help="output JSON")
    p_show.add_argument("--keymap", action="store_true", help="also dump non-empty keymap entries")

    p_exp = sub.add_parser("export", help="export full live keyboard config to a JSON file")
    p_exp.add_argument("output", type=Path, help="output JSON file path")

    p_app = sub.add_parser("apply", help="apply a JSON config file (flash-safe diff)")
    p_app.add_argument(
        "config",
        nargs="?",
        type=Path,
        help="JSON config path (defaults to $AULA_F75_CONFIG_FILE)",
    )
    p_app.add_argument("--dry-run", action="store_true", help="show changes without writing")
    p_app.add_argument(
        "--if-present",
        action="store_true",
        help="exit 0 quietly if keyboard is not plugged in via USB",
    )
    p_app.add_argument("--quiet", action="store_true", help="suppress output when no changes are needed")

    args = ap.parse_args()

    with hid_lock():
        hid_path = find_raw_hid()
        if hid_path is None:
            if args.cmd == "apply" and args.if_present:
                return 0
            sys.exit(
                "error: no AULA F75 Vial Raw HID interface (258a:010c, 0xFF60) found. Plug in USB cable."
            )

        try:
            dev_cm = VialDevice(hid_path)
        except PermissionError:
            sys.exit(
                f"error: permission denied opening {hid_path} — check udev rules or run with doas/sudo."
            )

        with dev_cm as dev:
            if args.cmd == "show":
                state = read_live_state(dev, include_keymap=args.keymap)
                if args.json:
                    print(json.dumps(state, indent=2))
                else:
                    l = state["lighting"]
                    ind = state["indicators"]
                    w = state["wireless"]
                    q = state["qmkSettings"]
                    print(f"Device: {hid_path}")
                    print(
                        f"Lighting:   effect={l['effect']} (rainbow={l['rainbow']}) "
                        f"brightness={l['brightness']} speed={l['speed']} hs=({l['hue']}, {l['saturation']})"
                    )
                    print(
                        f"Indicators: connectionFlashes={ind['connectionFlashes']} "
                        f"capsLockLight={ind['capsLockLight']} batteryLight={ind['batteryLight']}"
                    )
                    print(
                        f"Wireless:   lightsOffIdle={w['lightsOffIdle']} "
                        f"sleepIdle={w['sleepIdle']} knobWake={w['knobWake']}"
                    )
                    print(
                        f"QMK:        tappingTerm={q['tappingTerm']}ms quickTap={q['quickTapTerm']}ms "
                        f"comboTerm={q['comboTerm']}ms nkro={q['magic']['nkro']}"
                    )
                    print(
                        "Encoders:   "
                        + ", ".join(f"L{k}=({v['ccw']}/{v['cw']})" for k, v in state["encoders"].items())
                    )
                return 0

            if args.cmd == "export":
                state = read_live_state(dev, include_keymap=True)
                args.output.write_text(json.dumps(state, indent=2) + "\n")
                print(f"Exported live keyboard configuration to {args.output}")
                return 0

            if args.cmd == "apply":
                cfg_path = args.config
                if cfg_path is None:
                    env_cfg = os.environ.get("AULA_F75_CONFIG_FILE")
                    if not env_cfg:
                        sys.exit("error: no config path given and AULA_F75_CONFIG_FILE is not set.")
                    cfg_path = Path(env_cfg)
                if not cfg_path.is_file():
                    sys.exit(f"error: config file not found: {cfg_path}")
                cfg = json.loads(cfg_path.read_text())
                changes = apply_config(dev, cfg, dry_run=args.dry_run)
                if not changes:
                    if not args.quiet:
                        print("Already up to date (0 writes).")
                else:
                    prefix = "[dry-run] Would apply" if args.dry_run else "Applied"
                    print(f"{prefix} {len(changes)} change(s):")
                    for ch in changes:
                        print(f"  - {ch}")
                return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
