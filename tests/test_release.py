"""Regression cases for benchmark failure attribution and source evidence."""
import json
import unittest
from unittest.mock import patch

import psycopg

from realbench.connectors import Blocked, model_completion
from realbench.corpus import CASES_BY_ID, DOCS, ROWS
from realbench.runner import execute
from realbench.scoring import evidence_error


class ReleaseTests(unittest.TestCase):
    def test_empty_provider_choice_is_an_infrastructure_error(self):
        with patch("realbench.connectors.request", return_value=({}, '{"choices":[]}')):
            with self.assertRaisesRegex(Blocked, "no usable completion"):
                model_completion("local", "test", "Question", {})

    def test_warehouse_outage_is_blocked_before_scoring(self):
        call = {"id": "1", "function": {"name": "warehouse_sql", "arguments": '{"sql":"SELECT 1"}'}}
        run = {"provider": "local", "model": "test", "settings": "{}"}
        with patch("realbench.connectors.model_turn", return_value=({"tool_calls": [call]}, {})), \
             patch("realbench.runner.query_warehouse", side_effect=psycopg.OperationalError("offline")):
            result = execute(CASES_BY_ID["SQL-00"], run, 1, {})
        self.assertEqual(result["status"], "blocked")

    def test_citations_require_a_real_result_and_a_record_id(self):
        case = CASES_BY_ID["SQL-00"]
        trail = [{"tool": "warehouse_sql", "result": json.dumps({"rows": [["S-2042", 80]]})}]
        for answer in ["80", "80 [warehouse_sql]", "80 [S-9999]", "80 [S-204]"]:
            self.assertTrue(evidence_error(case, {"raw_answer": answer}, trail))
        self.assertIsNone(evidence_error(case, {"raw_answer": "80 [S‑2042]"}, trail))
        self.assertTrue(evidence_error(case, {"raw_answer": "80 [S-2042]"}, []))

    def test_dispatch_correction_is_effective_on_the_shipment_date(self):
        for doc in (doc for doc in DOCS if doc["type"] == "Ticket"):
            with self.subTest(doc=doc["id"]):
                shipment, = [r for r in ROWS["shipments"] if r[0] in doc["body"] and r[1] == doc["order"]]
                self.assertEqual(doc["effective"], shipment[3].isoformat())

    def test_receipt_postdates_dispatch_and_matches_delivery(self):
        for doc in (doc for doc in DOCS if doc["type"] == "Goods receipt"):
            with self.subTest(doc=doc["id"]):
                shipment, = [r for r in ROWS["shipments"] if r[0] in doc["body"] and r[1] == doc["order"]]
                delivered, = [r for r in ROWS["carrier_events"] if r[1] == shipment[0] and r[2] == "delivered"]
                self.assertEqual(doc["effective"], delivered[3].isoformat())
                self.assertLessEqual(shipment[3], delivered[3])
