"""Exercise live-track behavior with isolated, deterministic model responses."""

import json
from threading import Event
import unittest
from unittest.mock import patch

from realbench.corpus import CASES, DOCS, WIKI
from realbench.runner import bounded_tool_result, summarize, execute, find_documents, run_plan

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

    def test_candidate_execution_is_separate_from_judging(self):
        case = self.by_track["sql"]
        usage = {"input": 1, "output": 1}
        candidate_tool = {"id": "call_1", "type": "function",
                          "function": {"name": "warehouse_sql", "arguments": '{"sql": "SELECT quantity, shipment_id"}'}}
        candidate_answer = {"value": "eighty units", "sources": [case.sources[0]]}
        replies = [({"content": "I will look it up.", "tool_calls": [candidate_tool]}, usage),
                   ({"content": json.dumps(candidate_answer)}, usage)]
        sent = []

        def turn(provider, model, messages, credentials, **options):
            sent.append((model, list(messages), options["tools"]))
            return replies.pop(0)

        with patch("realbench.connectors.model_turn", side_effect=turn), \
             patch("realbench.runner.query_warehouse", return_value={"rows": [[80, case.sources[0]]]}):
            result = execute(case, self.run, 1, {})
        self.assertEqual(result["status"], "executed")
        self.assertEqual(result["actual"], candidate_answer)
        self.assertEqual([model for model, _, _ in sent], ["candidate", "candidate"])
        self.assertEqual(sent[0][2][0]["input_schema"]["required"], ["sql"])
        self.assertEqual(sent[1][1][-2]["tool_calls"], [candidate_tool])
        self.assertEqual(sent[1][1][-1]["tool_call_id"], "call_1")
        self.assertEqual(result["tool_calls"][0]["call_id"], "call_1")
        self.assertNotIn("expected", result)
        self.assertNotIn("judge", result)

    def test_candidate_text_never_executes_a_tool(self):
        text = '{"tool":"wiki_search","arguments":{"query":"CR-1042"}}'
        with patch("realbench.connectors.model_turn", return_value=({"content": text}, {})) as turn, \
             patch("realbench.runner.find_documents") as search:
            result = execute(self.by_track["retrieve"], self.run, 1, {})
        turn.assert_called_once()
        search.assert_not_called()
        self.assertEqual(result["tool_calls"], [])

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
            if case.track == "email" and "in_reply_to" not in reply:
                self.assertEqual(case.input_documents, (reply["id"],))
                self.assertEqual(case.value, "Arrival date unconfirmed")
                continue
            original = emails[reply["in_reply_to"]]
            self.assertEqual((original["release"], reply["release"]), (1, 2))
            self.assertEqual(original["thread_id"], reply["thread_id"])
            self.assertNotIn(case.value, original["body"])
            self.assertIn(case.value, reply["body"])
            if case.track == "retrieve":
                self.assertIn(reply["id"], WIKI[case.order]["sources"])
                self.assertIn(reply["id"], [doc["id"] for doc in find_documents(case.question)])
        self.assertEqual(tracks, {"email", "ingest", "retrieve"})

    def test_wiki_updates_receive_the_authoritative_document(self):
        documents = {doc["id"]: doc for doc in DOCS}
        receipt_cases = []
        for case in (case for case in CASES if case.track == "ingest"):
            self.assertEqual(case.input_documents, case.sources, case.id)
            source = documents[case.input_documents[0]]
            self.assertEqual(source["order"], case.order, case.id)
            self.assertEqual(source["release"], 2, case.id)
            if source["type"] == "Goods receipt":
                self.assertEqual(case.value, "Closed")
                self.assertIn("discrepancy is closed", source["body"])
                receipt_cases.append(case)
        self.assertEqual(len(receipt_cases), 5)

    def test_independent_attempts_run_while_ontology_is_building(self):
        ran_sql = Event()
        completed_build = {"state": "ready"}

        def build(run, credentials):
            self.assertTrue(ran_sql.wait(3), "SQL did not start while the ontology was building")
            return completed_build

        def record(case, run, settings, credentials, ontology=None):
            if case.track == "sql":
                ran_sql.set()
                self.assertIsNone(ontology)
            else:
                self.assertIs(ontology, completed_build)

        tracks = ("sql", "ontology")
        cases = [self.by_track[track] for track in tracks]
        with patch("realbench.runner.CASES", cases), patch("realbench.runner.build_ontology", side_effect=build) as builder, \
             patch("realbench.runner.run_case", side_effect=record) as recorded:
            run_plan(self.run, {"track_plan": tracks, "parallelism": 2, "ao_enabled": True}, {})
        builder.assert_called_once()
        self.assertCountEqual([call.args[0].track for call in recorded.call_args_list], tracks)


class CoverageTests(unittest.TestCase):
    def test_partial_plan_reports_planned_and_scored_cases(self):
        def outcomes(case_id, statuses):
            return [dict(track="sql", id=case_id, status=status) for status in statuses]

        summary, = summarize(outcomes("SQL-00", ["pass"] * 3)
                             + outcomes("SQL-01", ["error", "blocked", "pass"])
                             + outcomes("SQL-02", ["fail", "blocked", "pass"]), ("sql",))
        self.assertEqual((summary["stable"], summary["eligible"], summary["planned"]), (1, 2, 20))

    def test_large_tool_results_keep_whole_rows(self):
        rows = [[str(i), "Synthetic row " * 80] for i in range(12)]
        result = bounded_tool_result({"columns": ["id", "note"], "rows": rows})
        retained = json.loads(result)
        self.assertLessEqual(len(result), 6500)
        self.assertTrue(retained["truncated"])
        self.assertEqual(retained["rows"], rows[:len(retained["rows"])])
        self.assertEqual(len(retained["rows"]) + retained["omitted"], len(rows))
