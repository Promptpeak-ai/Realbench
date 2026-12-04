"""Exercise live-track behavior with isolated, deterministic model responses."""

import json
from threading import Event
import unittest
from unittest.mock import patch

from realbench.corpus import CASES, DOCS, WIKI
from realbench.runner import ATTEMPTS, execute, find_documents, run_plan

class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.by_track = {name: next(case for case in CASES if case.track == name)
                         for name in {case.track for case in CASES}}
        self.settings = {"bc_enabled": False, "ao_enabled": False, "judge_provider": "local", "judge_model": "judge"}
        self.run = {"provider": "local", "model": "candidate", "settings": json.dumps(self.settings)}

    def test_business_central_disabled(self):
        for name in ("bc", "combined"):
            with patch("realbench.runner.model_completion") as model:
                result = execute(self.by_track[name], self.run, 1, {})
                self.assertEqual(result["status"], "skipped")
                model.assert_not_called()

    def test_judge_alone_scores_the_candidate(self):
        case = self.by_track["sql"]
        usage = {"input": 1, "output": 1}
        candidate_tool = {"tool": "warehouse_sql", "arguments": {"sql": "SELECT quantity, shipment_id"}}
        candidate_answer = {"value": "eighty units", "sources": [case.sources[0]]}
        for verdict in (True, False):
            replies = [(json.dumps(obj), usage) for obj in
                       (candidate_tool, candidate_answer, {"pass": verdict, "reason": "Judged the trace"})]
            with patch("realbench.runner.model_completion", side_effect=replies) as model, \
                 patch("realbench.runner.query_warehouse", return_value={"rows": [[80, case.sources[0]]]}):
                result = execute(case, self.run, 1, {})
            self.assertEqual(result["status"], "pass" if verdict else "fail")
            self.assertEqual([call.args[1] for call in model.call_args_list], ["candidate", "candidate", "judge"])
            self.assertIn("eighty units", model.call_args.args[2])
            self.assertNotIn("score_checks", result)

    def test_malformed_judge_is_an_error_not_an_incorrect_candidate(self):
        usage = {"input": 1, "output": 1}
        replies = [("The shipment contained eighty units.", usage), ('{"pass":"true"}', usage)]
        with patch("realbench.runner.model_completion", side_effect=replies):
            result = execute(self.by_track["sql"], self.run, 1, {})
        self.assertEqual(result["status"], "error")
        self.assertIn("eighty units", result["actual"]["raw_answer"])

    def test_reference_search_returns_matching_order(self):
        matches = find_documents("What credit applies to CR-1042?")
        self.assertIn("VN-037", [doc["id"] for doc in matches])
        self.assertEqual(sum(doc["order"] == "CR-1042" for doc in matches), 8)
        self.assertGreater(len({doc["type"] for doc in DOCS}), 8)

    def test_email_cases_use_confirmed_replies(self):
        emails = {doc["id"]: doc for doc in DOCS if doc["type"] == "Email"}
        self.assertEqual(len(emails), 100)
        tracks = set()
        for case in CASES:
            if case.sources[0] not in emails:
                continue
            tracks.add(case.track)
            reply = emails[case.sources[0]]
            original = emails[reply["in_reply_to"]]
            self.assertEqual((original["release"], reply["release"]), (1, 2))
            self.assertEqual(original["thread_id"], reply["thread_id"])
            self.assertNotIn(case.value, original["body"])
            self.assertIn(case.value, reply["body"])
            if case.track == "retrieve":
                self.assertIn(reply["id"], WIKI[case.order]["sources"])
                self.assertIn(reply["id"], [doc["id"] for doc in find_documents(case.question)])
        self.assertEqual(tracks, {"ingest", "retrieve"})

    def test_independent_attempts_run_while_ontology_is_building(self):
        ran_sql = Event()
        completed_build = {"state": "ready"}

        def build(run, credentials):
            self.assertTrue(ran_sql.wait(3), "SQL did not start while the ontology was building")
            return completed_build

        def record(case, run, attempt, credentials, ontology=None):
            if case.track == "sql":
                ran_sql.set()
                self.assertIsNone(ontology)
            else:
                self.assertIs(ontology, completed_build)

        tracks = ("sql", "ontology")
        cases = [self.by_track[track] for track in tracks]
        with patch("realbench.runner.CASES", cases), patch("realbench.runner.build_ontology", side_effect=build) as builder, \
             patch("realbench.runner.record_attempt", side_effect=record) as recorded:
            run_plan(self.run, {"track_plan": tracks, "parallelism": 2, "ao_enabled": True}, {})
        builder.assert_called_once()
        self.assertCountEqual([(call.args[0].track, call.args[2]) for call in recorded.call_args_list],
                              [(track, attempt) for track in tracks for attempt in range(1, ATTEMPTS + 1)])
