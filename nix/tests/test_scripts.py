"""Unit tests for AULA F75 host tools (config, cava, backup, common)."""

from __future__ import annotations

import hashlib
import unittest

import backup
import cava
import common
import config


class TestCommon(unittest.TestCase):
    def test_parse_hex_color(self) -> None:
        self.assertEqual(common.parse_hex_color("#ff8800"), (255, 136, 0))
        self.assertEqual(common.parse_hex_color("00ffaa"), (0, 255, 170))
        with self.assertRaises(ValueError):
            common.parse_hex_color("#fff")
        with self.assertRaises(ValueError):
            common.parse_hex_color("#zzzzzz")


class TestConfigKeycodes(unittest.TestCase):
    def test_custom_keycodes_use_qk_kb_base(self) -> None:
        self.assertEqual(config.parse_keycode("FX_NEXT"), 0x7E00)
        self.assertEqual(config.parse_keycode("BAT_SHOW"), 0x7E0E)
        self.assertEqual(config.parse_keycode("IND_CHARGE"), 0x7E18)
        self.assertEqual(config.parse_keycode("USER00"), 0x7E00)
        self.assertEqual(config.parse_keycode("QK_KB_14"), 0x7E0E)
        # Round-trip both canonical QK_KB and legacy QK_USER codes to canonical names
        self.assertEqual(config.format_keycode(0x7E0E), "BAT_SHOW")
        self.assertEqual(config.format_keycode(0x7E4E), "BAT_SHOW")

    def test_vial_legacy_vil_aliases(self) -> None:
        cases = {
            "KC_LCTRL": 0x00E0,
            "KC_RCTRL": 0x00E4,
            "KC_LSHIFT": 0x00E1,
            "KC_RSHIFT": 0x00E5,
            "KC_BSPACE": 0x002A,
            "KC_SCOLON": 0x0033,
            "KC_LBRACKET": 0x002F,
            "KC_RBRACKET": 0x0030,
            "KC_BSLASH": 0x0031,
            "KC_CAPSLOCK": 0x0039,
            "KC_PSCREEN": 0x0046,
            "KC_SCROLLLOCK": 0x0047,
            "KC_PGDOWN": 0x004E,
            "KC_NUMLOCK": 0x0053,
            "KC_KP_ENTER": 0x0058,
            "KC_EXLM": 0x021E,
            "KC_LPRN": 0x0226,
            "KC_UNDS": 0x022D,
            "RESET": 0x7C00,
            "RM_TOGG": 0x7820,
            "NK_TOGG": 0x7013,
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(config.parse_keycode(name), expected)

    def test_format_and_parse_roundtrip(self) -> None:
        exprs = [
            "KC_A",
            "KC_ESC",
            "BAT_SHOW",
            "LCTL_T(KC_ESC)",
            "RSFT_T(KC_ENT)",
            "LCTL(KC_C)",
            "LCS(KC_TAB)",
            "LT(1, KC_SPC)",
            "LM(2, MOD_LCTL)",
            "MO(1)",
            "TO(0)",
            "DF(1)",
            "TG(2)",
            "OSL(1)",
            "OSM(MOD_LSFT)",
            "TT(1)",
            "TD(3)",
            "M4",
        ]
        for expr in exprs:
            with self.subTest(expr=expr):
                code = config.parse_keycode(expr)
                formatted = config.format_keycode(code)
                self.assertEqual(config.parse_keycode(formatted), code)
                self.assertFalse(formatted.startswith("0x"), f"{expr} fell back to hex {formatted}")


class TestConfigProtocol(unittest.TestCase):
    def test_layout_options_roundtrip(self) -> None:
        for opt in (0x00, 0x39, 0xA5, 0xFF):
            ind, wl = config.decode_layout_options(opt)
            reencoded = config.encode_layout_options(0, ind, wl)
            self.assertEqual(reencoded, opt)

    def test_hex_to_hs_matches_firmware_fixed_hs(self) -> None:
        # Matches fixed_hs[7][2] in src/keyboards/aula-f75/aula_vialrgb.c
        self.assertEqual(config.hex_to_hs("#ff0000"), (0, 255))
        self.assertEqual(config.hex_to_hs("#00ff00"), (85, 255))
        self.assertEqual(config.hex_to_hs("#0000ff"), (170, 255))
        self.assertEqual(config.hex_to_hs("#ffff00"), (43, 255))
        self.assertEqual(config.hex_to_hs("#ff00ff"), (213, 255))
        self.assertEqual(config.hex_to_hs("#00ffff"), (128, 255))
        self.assertEqual(config.hex_to_hs("#ffffff"), (0, 0))

    def test_lighting_explicit_color_disables_inherited_rainbow(self) -> None:
        cur = {
            "mode_id": 14,  # horizontal_wave rainbow
            "effect": "horizontal_wave",
            "rainbow": True,
            "speed": 127,
            "hue": 0,
            "saturation": 255,
            "brightness": 141,
        }
        mode, rb, _spd, hue, sat, bri, same = config.resolve_lighting_target(
            cur, {"effect": "solid", "color": "#ffffff", "brightness": 141}
        )
        self.assertEqual(mode, 2)  # SOLID_COLOR, not CYCLE_ALL (13)
        self.assertFalse(rb)
        self.assertEqual((hue, sat, bri), (0, 0, 141))
        self.assertFalse(same)

    def test_lighting_direct_and_off_diff(self) -> None:
        cur_direct = {
            "mode_id": 1,
            "effect": "direct",
            "rainbow": False,
            "speed": 0,
            "hue": 0,
            "saturation": 0,
            "brightness": 0,
        }
        *_, same = config.resolve_lighting_target(cur_direct, {"effect": "direct"})
        self.assertTrue(same)

        cur_off = {
            "mode_id": 0,
            "effect": "off",
            "rainbow": False,
            "speed": 63,
            "hue": 10,
            "saturation": 200,
            "brightness": 141,
        }
        *_, same_off = config.resolve_lighting_target(cur_off, {"effect": "off"})
        self.assertTrue(same_off)

    def test_quantize_roundtrip(self) -> None:
        for lvl in range(5):
            wire = (lvl * 255) // 4
            self.assertEqual(config.quantize_speed(wire), lvl)
        for lvl in range(10):
            wire = (lvl * 255) // 9
            self.assertEqual(config.quantize_brightness(wire), lvl)


class TestCava(unittest.TestCase):
    def test_render_bars_skips_indicator_slot_and_bounds(self) -> None:
        bars = [1.0] * cava.COLS
        for theme in ("gradient", "rainbow", "fire", "cyber", "mono"):
            leds = cava.render_bars(bars, theme, (0, 255, 170), 0.85, 0.2, peak_holds=[1.0] * cava.COLS)
            self.assertEqual(len(leds), cava.NUM_LEDS)
            # (row=0, col=14) => index 14 * 6 + 0 = 84 must remain dark
            self.assertEqual(leds[14 * cava.ROWS + 0], (0, 0, 0))
            for r, g, b in leds:
                self.assertTrue(0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255)


class TestBackup(unittest.TestCase):
    def test_detect_firmware(self) -> None:
        vial_img = bytearray(common.FULL_SIZE)
        vial_img[0x100:0x110] = "vial:123".encode("utf-16le")
        self.assertEqual(backup.detect_firmware(bytes(vial_img))["kind"], "vial")

        stock_img = bytearray(common.FULL_SIZE)
        stock_img[0x200:0x20E] = "BY Tech".encode("utf-16le")
        stock_img[0x300:0x308] = b"AULA-F75"
        info = backup.detect_firmware(bytes(stock_img))
        self.assertEqual(info["kind"], "stock")
        self.assertEqual(
            info["bootloader_md5"],
            hashlib.md5(bytes(stock_img[0xF000:0x10000])).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
