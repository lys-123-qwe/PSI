#!/usr/bin/env python3
"""Static checks for the official F-count-SPDZ runtime adapter."""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FCOUNT = os.path.join(ROOT, "thirdparty", "ptpsi-ccs23", "fcount")
sys.path.insert(0, FCOUNT)

import run_fcount  # noqa: E402


class OfficialAdapterTest(unittest.TestCase):
    def test_renders_upstream_variable_length_structure(self) -> None:
        source = run_fcount.render_official_template(
            run_fcount.OFFICIAL_MPC,
            [2, 0, 1, 3],
            [1, 0, 1, 2],
            3,
            input_player_b=1,
        )
        self.assertIn("P1_COUNT = 6", source)
        self.assertIn("P2_COUNT = 4", source)
        self.assertIn("P1_LENGTHS = [2, 0, 1, 3]", source)
        self.assertIn("P2_LENGTHS = [1, 0, 1, 2]", source)
        self.assertIn("P2_data.input_from(1)", source)
        self.assertIn("COMPARE %s", source)
        self.assertNotIn("P2_count =", source)
        self.assertIn(run_fcount.sha256_file(run_fcount.OFFICIAL_MPC), source)

    def test_bucket_guard_refuses_silent_truncation(self) -> None:
        with self.assertRaises(RuntimeError):
            run_fcount.bucketize([1, 4, 7], 3, max_set=1)

    def test_template_lengths_must_match(self) -> None:
        with self.assertRaises(ValueError):
            run_fcount.render_official_template(
                run_fcount.OFFICIAL_MPC, [1, 2], [1], 0,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
