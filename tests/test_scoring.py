"""Regression cases for value normalization boundaries."""

import unittest

from realbench.corpus import Case
from realbench.scoring import matches_value


class ScoringTests(unittest.TestCase):
    def assert_variants(self, kind, expected, accepted, rejected, aliases=()):
        case = Case("test", "retrieve", "", expected, answer_kind=kind, accepted_values=aliases)
        for value in accepted:
            with self.subTest(value=value):
                self.assertTrue(matches_value(value, case))
        for value in rejected:
            with self.subTest(value=value):
                self.assertFalse(matches_value(value, case))

    def test_numeric_formats_match_exact_values(self):
        self.assert_variants("eur", "1250.50", [1250.5, "  EUR 1250,50 ", "1250.500 €"],
                             ["$1250.50", "1250.51 EUR", "about 1250.50", "1,250", "1250,500 €"])
        self.assert_variants("percent", "3", [3, "3%", "3,0 per cent"], ["0.03", "3.1%", "33%", True])
        self.assert_variants("count", "80", [80, "80 units"], ["79", "80.1 units", "80 plus 2", True])

    def test_text_identifiers_and_dates_are_bounded(self):
        self.assert_variants("text", "Quality manager", ["QUALITY   MANAGER", "the quality manager"],
                             ["not the quality manager", "warehouse manager"], ("the quality manager",))
        self.assert_variants("id", "VN-037", [" vn-037 "], ["VN-0370", "VN-038"])
        self.assert_variants("date", "2026-05-01", [" 2026-05-01 "], ["05/01/2026", "2026-05-02", "2026-05-0"])
