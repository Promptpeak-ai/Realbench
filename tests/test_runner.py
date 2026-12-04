"""Exercise live-track behavior with isolated, deterministic model responses."""

import json
import unittest
from unittest.mock import patch

from realbench.corpus import CASES, DOCS
from realbench.runner import execute, find_documents

class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.by_track = {name: next(case for case in CASES if case.track == name)
                         for name in {case.track for case in CASES}}
        self.settings = {"bc_enabled": False, "ao_enabled": False, "review_provider": "", "review_model": ""}
        self.run = {"provider": "local", "model": "candidate", "settings": json.dumps(self.settings)}

    def test_business_central_disabled(self):
        for name in ("bc", "combined"):
            with patch("realbench.runner.model_completion") as model:
                result = execute(self.by_track[name], self.run, 1, {})
                self.assertEqual(result["status"], "skipped")
                model.assert_not_called()

    def test_legacy_reviewer_setting_is_ignored_and_tool_sources_are_verified(self):
        case = self.by_track["sql"]
        self.settings.update(review_provider="local", review_model="legacy-judge")
        self.run["settings"] = json.dumps(self.settings)
        usage = {"input": 1, "output": 1}
        candidate_tool = {"tool": "warehouse_sql", "arguments": {"sql": "SELECT quantity, shipment_id"}}
        candidate_answer = {"value": "80 units", "sources": [case.sources[0].lower()]}
        replies = [(json.dumps(obj), usage) for obj in (candidate_tool, candidate_answer)]
        for returned_source, expected_status in ((case.sources[0], "pass"), (case.sources[0] + "0", "fail")):
            with patch("realbench.runner.model_completion", side_effect=replies) as model, \
                 patch("realbench.runner.query_warehouse", return_value={"rows": [[80, returned_source]]}):
                result = execute(case, self.run, 1, {})
            self.assertEqual(result["status"], expected_status)
            self.assertEqual([call.args[1] for call in model.call_args_list], ["candidate", "candidate"])
            self.assertEqual(result["score_checks"]["sources_in_tool_results"], expected_status == "pass")

    def test_reference_search_returns_matching_order(self):
        matches = find_documents("What credit applies to CR-1042?")
        self.assertIn("VN-037", [doc["id"] for doc in matches])
        self.assertEqual(sum(doc["order"] == "CR-1042" for doc in matches), 8)
        self.assertGreater(len({doc["type"] for doc in DOCS}), 8)
