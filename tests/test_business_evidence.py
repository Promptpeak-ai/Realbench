"""Cross-check benchmark answers against independently joined business records."""

from decimal import Decimal
import re
import unittest

from realbench.corpus import CASES, DOCS, ERP, ROWS


class BusinessEvidenceTests(unittest.TestCase):
    def test_credit_matches_the_invoice_for_the_last_shipped_quantity(self):
        for case in (case for case in CASES if case.track == "combined"):
            with self.subTest(case=case.id):
                shipments = [row for row in ROWS["shipments"] if row[1] == case.order]
                shipment, _, site, _ = max(shipments, key=lambda row: row[3])
                quantity = sum(row[3] for row in ROWS["shipment_lines"] if row[1] == shipment)
                invoice, = [row for row in ERP if row["type"] == "Invoice"
                            and row["order"] == case.order and row["quantity"] == quantity]
                contract, = [doc for doc in DOCS if doc["order"] == case.order
                             and doc["type"] == "Contract addendum"]
                rate = Decimal(re.search(r"(\d+(?:\.\d+)?)%", contract["body"])[1])
                credit = Decimal(invoice["net"]) * rate / 100
                self.assertEqual(case.value, f"EUR {credit:.2f}, site {site}")
                self.assertEqual(set(case.sources), {invoice["id"], shipment, contract["id"]})

    def test_confirmed_arrival_matches_the_delivery_event_for_the_named_shipment(self):
        for reply in (doc for doc in DOCS if doc.get("in_reply_to")):
            with self.subTest(reply=reply["id"]):
                shipment = re.search(r"shipment (S-\d+)", reply["body"])[1]
                arrival = re.search(r"confirmed (\d{4}-\d{2}-\d{2})", reply["body"])[1]
                event, = [row for row in ROWS["carrier_events"]
                          if row[1] == shipment and row[2] == "delivered"]
                self.assertEqual(arrival, event[3].isoformat())
                original, = [doc for doc in DOCS if doc["id"] == reply["in_reply_to"]]
                self.assertEqual(reply["order"], original["order"])
                self.assertIn(original["sender"], reply["recipients"])
                self.assertLess(original["sent_at"], reply["sent_at"])
