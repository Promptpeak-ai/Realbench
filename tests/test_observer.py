"""Observer reads committed step evidence and persists a separate verdict."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from realbench.corpus import CASES
from realbench.observer import claim, evaluate, process
from realbench.runner import attempt_record, record_attempt
from realbench.storage import initialize_journal, journal


class ObserverTests(unittest.TestCase):
    def setUp(self):
        self.settings = {"judge_provider": "local", "judge_model": "judge"}
        self.usage = {"input": 1, "output": 1}

    def test_written_revision_is_observed_even_after_a_newer_revision(self):
        case = next(case for case in CASES if case.id == "IN-01")
        run = {"id": "run", "provider": "local", "model": "candidate", "settings": json.dumps(self.settings)}
        page = "# Delivery notes\n\nDispatch confirmed the date [EM-CR-1043-R1]."

        def judge(provider, model, prompt, credentials, **kwargs):
            payload = json.loads(prompt.split("\n", 1)[1])
            checks = {key: {"pass": False, "reason": "Test verdict.", "evidence": []}
                      for key in payload["criteria"]}
            return json.dumps({"checks": checks}), self.usage
        key = (run["id"], case.id, 1)
        with TemporaryDirectory() as temporary, patch("realbench.storage.ROOT", Path(temporary)):
            initialize_journal()
            with journal() as db:
                db.execute("INSERT INTO runs (id,state,provider,model,plan,total,settings) VALUES (?,?,?,?,?,?,?)",
                           ("run", "evaluating", "local", "candidate", "cronus-v2", 1, run["settings"]))
            with patch("realbench.runner.model_completion", return_value=(page, self.usage)):
                record_attempt(case, run, 1, {})
            with journal() as db:
                db.execute("INSERT INTO wiki_revisions VALUES (?,?,?,?,?)", (*key, 2, "Later change"))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM results").fetchone()[0], 0)
            item = claim()
            with patch("realbench.observer.model_completion",
                       side_effect=judge) as model:
                process(item)
            prompt = model.call_args.args[2]
            self.assertIn("Dispatch confirmed the date [EM-CR-1043-R1].",
                          json.loads(prompt.split("\n", 1)[1])["observed_output"].values())
            self.assertIn("Dispatch confirmed the date", prompt)
            self.assertNotIn("Later change", prompt)
            with journal() as db:
                result = json.loads(db.execute("SELECT payload FROM results").fetchone()[0])
                self.assertEqual(db.execute("SELECT state FROM runs").fetchone()[0], "completed")
                self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 0)
            self.assertEqual(result["actual"]["wiki_page"], page)
            self.assertEqual((result["execution_status"], result["observer_status"]), ("executed", "completed"))
            self.assertEqual(result["wiki_revision"], 1)
            self.assertIn("changes", result["judge"]["checks"])

    def test_invalid_judge_is_a_separate_error_after_candidate_execution(self):
        case = next(case for case in CASES if case.track == "retrieve")
        step = {**attempt_record(case, 1), "status": "executed", "actual": {"raw_answer": "A reply"},
                "usage": [], "tool_calls": []}
        with patch("realbench.observer.model_completion", return_value=('{"pass":"true"}', self.usage)):
            result = evaluate(step, self.settings, {}, ("run", case.id, 1))
        self.assertEqual((result["status"], result["execution_status"], result["observer_status"]),
                         ("error", "executed", "error"))
        self.assertEqual(result["actual"], step["actual"])

    def test_missing_revision_is_an_error_without_a_judge_call(self):
        case = next(case for case in CASES if case.track == "ingest")
        with TemporaryDirectory() as temporary, patch("realbench.storage.ROOT", Path(temporary)):
            initialize_journal()
            with patch("realbench.observer.model_completion") as model:
                result = evaluate({**attempt_record(case, 1), "status": "executed", "wiki_revision": 1},
                                  self.settings, {}, ("run", case.id, 1))
            self.assertEqual(result["observer_status"], "error")
            model.assert_not_called()

    def test_existing_v2_observation_uses_original_contract(self):
        case = next(case for case in CASES if case.track == "retrieve")
        step = {**attempt_record(case, 1), "status": "executed", "actual": {"raw_answer": "A reply"},
                "usage": [], "tool_calls": []}
        settings = {**self.settings, "scoring": "observer-v2"}
        with patch("realbench.observer.model_completion",
                   return_value=('{"pass":true,"reason":"Historical verdict."}', self.usage)):
            result = evaluate(step, settings, {}, ("run", case.id, 1))
        self.assertEqual(result["status"], "pass")
        self.assertNotIn("checks", result["judge"])

    def test_expectation_is_saved_before_candidate_execution_and_shared(self):
        from realbench.runner import run_case
        from realbench.scoring import SCORING_VERSION

        case = next(case for case in CASES if case.id == "IN-01")
        settings = {**self.settings, "scoring": SCORING_VERSION}
        run = {"id": "run", "provider": "local", "model": "candidate", "settings": json.dumps(settings)}
        reply = "# Receiving\nConfirmed: May 27 [EM-CR-1043-R1]."

        def completion(provider, model, prompt, credentials):
            if model == "judge":
                return ('{"analysis":"Dispatch superseded the booking date.","outcome":"Use May 27."}', self.usage)
            self.assertNotIn("Use May 27.", prompt)
            with journal() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM case_expectations").fetchone()[0], 1)
            return reply, self.usage

        with TemporaryDirectory() as temporary, patch("realbench.storage.ROOT", Path(temporary)):
            initialize_journal()
            with journal() as db:
                db.executemany("INSERT INTO runs (id,state,provider,model,plan,total,settings) VALUES (?,?,?,?,?,?,?)",
                               [(key, "running", "local", "candidate", "cronus-v2", 3, run["settings"])
                                for key in ("run", "second")])
            with patch("realbench.runner.model_completion", side_effect=completion) as model:
                run_case(case, run, settings, {})
                run_case(case, {**run, "id": "second", "model": "other"}, settings, {})
            self.assertEqual(sum(call.args[1] == "judge" for call in model.call_args_list), 1)
            with journal() as db:
                results = [json.loads(row[0]) for row in db.execute(
                    "SELECT payload FROM observations ORDER BY run_id, attempt")]
            self.assertEqual([row["reused"] for row in results], [False] * 3 + [True] * 3)
            self.assertEqual([row["expected"]["outcome"] for row in results], ["Use May 27."] * 6)

    def test_v5_keeps_observer_verdict_for_unmodified_wiki_text(self):
        from realbench.scoring import SCORING_VERSION

        case = next(case for case in CASES if case.id == "IN-02")
        settings = {**self.settings, "scoring": SCORING_VERSION}
        previous = "Shipment batch C-326."
        page = "Batch C‑324 was blocked [INC‑116]. Shipment batch C-326."
        key = ("run", case.id, 1)
        step = {**attempt_record(case, 1), "status": "executed", "wiki_revision": 1,
                "expected": {"outcome": "C-324 was blocked according to INC-116."},
                "preparation": {"inputs": {"incoming_documents": [{"id": "INC-116"}]}},
                "usage": [], "tool_calls": []}
        with patch("realbench.observer.stored_wiki", return_value=(previous, page)), \
                patch("realbench.legacy_scoring.observer_request", side_effect=AssertionError("Legacy rules called")), \
                patch("realbench.observer.model_completion",
                      return_value=('{"pass":true,"reason":"The cited ticket matches."}', self.usage)) as model:
            result = evaluate(step, settings, {}, key)
        prompt = model.call_args.args[2]
        self.assertIn(page, prompt)
        self.assertIn(step["expected"]["outcome"], prompt)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["judge"]["reason"], "The cited ticket matches.")
        self.assertNotIn("checks", result["judge"])
