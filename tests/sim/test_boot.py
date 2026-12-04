#!/usr/bin/env python3
"""Boot/init firmware test, driven through the patched uCsim simulator."""

import unittest

from sim import Sim
from devices import F75Sim

SIM = Sim()


def setUpModule():
    reason = SIM.available()
    if reason:
        raise unittest.SkipTest(reason)


class TestFullBoot(unittest.TestCase):
    def test_boot_runs_full_init_to_main_loop(self):
        """From RESET through the complete real startup to the main loop."""
        kb = F75Sim()
        try:
            stopped = kb.boot()
            main_loop = kb.sym["kb_update_switches"]
        finally:
            kb.close()
        self.assertEqual(stopped, main_loop)


if __name__ == "__main__":
    unittest.main()
