import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'research_notes'))
import shadow_revenue as shadow


class BaseDayTests(unittest.TestCase):
    def setUp(self):
        days = pd.to_datetime(['2026-10-01', '2026-10-02', '2026-10-05', '2026-12-11', '2026-12-14', '2026-12-23', '2026-12-24', '2026-12-28'])
        self.nav = pd.Series([100., 100., 101., 110., 121., 130., 143., 157.3], index=days)

    def test_first_session_after_a_weekend_registration_is_counted(self):
        self.assertAlmostEqual(shadow.segment(self.nav, shadow.CAND_FIXED), .1)
        self.assertAlmostEqual(shadow.segment(self.nav[:'2026-12-14'], shadow.SR_FIXED), .1)
        self.assertAlmostEqual(shadow.segment(self.nav[:'2026-12-24'], shadow.ADX_FIXED), .1)

    def test_close_execution_start_keeps_its_own_close_as_base(self):
        self.assertAlmostEqual(shadow.segment(self.nav[:'2026-10-05'], shadow.LIVE_START), .01)

    def test_five_way_split_uses_the_same_base(self):
        five = shadow.split_five([self.nav, self.nav * 2])
        for start in (shadow.LIVE_START, shadow.SR_FIXED, shadow.CAND_FIXED):
            self.assertAlmostEqual(shadow.segment(five(start), start), shadow.segment(self.nav, start))

    def test_no_data_after_registration_returns_none(self):
        self.assertIsNone(shadow.segment(self.nav[:'2026-12-24'], shadow.CAND_FIXED))


if __name__ == '__main__':
    unittest.main()
