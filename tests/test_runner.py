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

    def test_candidate_uses_sql_and_independent_reviewer(self):
        case = self.by_track["sql"]
        self.settings.update(review_provider="local", review_model="judge")
        self.run["settings"] = json.dumps(self.settings)
        usage = {"input": 1, "output": 1}
        candidate_tool = {"tool": "warehouse_sql", "arguments": {"sql": "SELECT 80"}}
        candidate_answer = {"value": "80", "sources": [case.sources[0]]}
        verdict = {"pass": False, "reason": "The constant is unsupported by the trace."}
        replies = [(json.dumps(obj), usage) for obj in (candidate_tool, candidate_answer, verdict)]
        with patch("realbench.runner.model_completion", side_effect=replies) as model,              patch("realbench.runner.query_warehouse", return_value={"rows": [[80]]}) as sql:
            result = execute(case, self.run, 1, {})
        sql.assert_called_once_with("SELECT 80")
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["review"]["model"], "judge")
        self.assertEqual([call.args[1] for call in model.call_args_list], ["candidate", "candidate", "judge"])

    def test_reference_search_returns_matching_order(self):
        matches = find_documents("What credit applies to CR-1042?")
        self.assertIn("VN-037", [doc["id"] for doc in matches])
        self.assertEqual(sum(doc["order"] == "CR-1042" for doc in matches), 8)
        self.assertGreater(len({doc["type"] for doc in DOCS}), 8)
