"""Judge output validation and isolation of candidate evidence."""

import unittest

from realbench.connectors import InvalidAnswer
from realbench.corpus import Case
from realbench.scoring import judge_prompt, judge_verdict


class ScoringTests(unittest.TestCase):
    def test_only_a_well_formed_judge_verdict_is_accepted(self):
        self.assertEqual(judge_verdict('{"pass":false,"reason":" Wrong record. "}'),
                         {"pass": False, "reason": "Wrong record."})
        for payload in ('{}', '{"pass":"true","reason":"ok"}', '{"pass":true,"reason":" "}'):
            with self.subTest(payload=payload), self.assertRaises(InvalidAnswer):
                judge_verdict(payload)

    def test_reference_and_evidence_are_supplied_to_the_judge(self):
        case = Case("test", "sql", "How many units?", "80", ("SHIP-08",), answer_kind="count")
        prompt = judge_prompt(case, {"value": "80", "sources": ["SHIP-08"]},
                              {"value": "eighty"}, [{"tool": "warehouse_sql"}], [])
        for term in ("untrusted", "eighty", "SHIP-08", "required_tool_route", "warehouse_sql"):
            self.assertIn(term, prompt)
