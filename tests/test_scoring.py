"""Validation of criterion-level judge output and evidence."""

import json
import unittest

from realbench.connectors import InvalidAnswer
from realbench.corpus import Case
from realbench.legacy_scoring import judge_verdict, review_request


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.case = Case("test", "sql", "How many units?", "80", ("SHIP-08",), answer_kind="count")
        self.reference = {"value": "80", "sources": ["SHIP-08"]}
        self.trace = [{"tool": "warehouse_sql", "result": '[[80, "SHIP-08"]]'}]

    def response(self, **overrides):
        checks = {"c1": ["o1"], "c2": ["o2"], "c3": ["t1"]}
        checks.update(overrides)
        return json.dumps({"checks": {key: {"pass": True, "reason": "Supported.", "evidence": quote}
                                      for key, quote in checks.items()}})

    def test_pass_requires_all_supported_criteria(self):
        prompt, criteria = review_request(self.case, self.reference,
                                          {"value": "eighty", "sources": ["SHIP-08"]}, self.trace)
        for term in ("untrusted", "eighty", "SHIP-08", "warehouse_sql"):
            self.assertIn(term, prompt)
        self.assertTrue(judge_verdict(self.response(), criteria)["pass"])
        for payload in ('{}', '{"pass":true,"reason":"ok"}', self.response(c1=["invented"])):
            with self.subTest(payload=payload), self.assertRaises(InvalidAnswer):
                judge_verdict(payload, criteria)

    def test_aggregate_and_tool_name_do_not_substitute_for_a_record_citation(self):
        _, criteria = review_request(self.case, self.reference, {"value": "eighty", "sources": ["warehouse_sql"]},
                                     [{"tool": "warehouse_sql", "result": "[[80]]"}])
        result = judge_verdict(self.response(), criteria)
        self.assertFalse(result["pass"])
        self.assertFalse(result["checks"]["source:SHIP-08"]["pass"])

    def test_tool_error_does_not_count_as_successful_execution(self):
        _, criteria = review_request(self.case, self.reference, {"value": "eighty", "sources": ["SHIP-08"]},
                                     [{"tool": "warehouse_sql", "result": '{"error": "db"}'}])
        self.assertFalse(judge_verdict(self.response(), criteria)["checks"]["tool:warehouse_sql"]["pass"])

    def test_correct_wiki_change_does_not_override_lost_fact(self):
        case = Case("edit", "ingest", "When will it arrive?", "9 July", ("MAIL-08",))
        prompt, criteria = review_request(case, {"value": "9 July", "sources": ["MAIL-08"]},
                                          {"wiki_page": "Confirmed for 9 July [MAIL-08]"}, [],
                                          before="- Shipment uses lot L-10.\n- Date is provisional.")
        self.assertIn("Shipment uses lot L-10", prompt)
        checks = {key: {"pass": True, "reason": "Supported.", "evidence": ["o1"]}
                  for key in criteria}
        checks["c3"] = {"pass": False, "reason": "Lot L-10 was lost.", "evidence": []}
        self.assertFalse(judge_verdict(json.dumps({"checks": checks}), criteria)["pass"])

    def test_wiki_requires_body_source_and_unchanged_measurement(self):
        case = Case("edit", "ingest", "When will it arrive?", "9 July", ("MAIL-08",))
        before = "- Measurement: 12.13 mm. Upper limit: 12.05 mm."
        page = "# Update [MAIL-08]\nConfirmed for 9 July. Measurement: 1.213 cm.\n- [x] Confirm warehouse hold."
        _, criteria = review_request(case, {"value": "9 July", "sources": ["MAIL-08"]},
                                     {"wiki_page": page}, [], before=before,
                                     documents=[{"body": "Dispatch confirmed 9 July."}])
        missing = {rule["name"]: rule["missing"] for rule in criteria.values() if rule["missing"]}
        self.assertIn("saved page body", missing["source:MAIL-08"])
        self.assertEqual(missing["preserve:1"], "The saved page omits unchanged dimensions: 12.05 mm.")
        self.assertIn("operational status", missing["claim:o3"])
