"""Deterministic synthetic ERP records, warehouse events, and document releases."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import random

VERSION = "cronus-v5"
WAREHOUSE_VERSION = "cronus-v1"
TRACKS = ("bc", "sql", "ontology", "email", "ingest", "retrieve", "combined")
LABELS = {
    "bc": "Business Central / MCP", "sql": "Direct SQL", "ontology": "NVIDIA Auto Ontology",
    "email": "Email reply", "ingest": "Wiki-Ingest", "retrieve": "Wiki-Retrieve", "combined": "Cross-system",
}
TABLES = {
    "sites": ("id", "name"),
    "items": ("id", "description"),
    "lots": ("id", "item_id", "production_date"),
    "shipments": ("id", "order_ref", "site_id", "shipped_on"),
    "shipment_lines": ("id", "shipment_id", "lot_id", "quantity"),
    "inspections": ("id", "lot_id", "observed_mm", "maximum_mm"),
    "holds": ("id", "inspection_id", "reason", "started_on"),
    "release_events": ("id", "hold_id", "released_on", "role"),
    "stock_movements": ("id", "lot_id", "site_id", "quantity", "kind"),
    "carrier_events": ("id", "shipment_id", "event_type", "event_date"),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS sites(id text PRIMARY KEY, name text NOT NULL);
CREATE TABLE IF NOT EXISTS items(id text PRIMARY KEY, description text NOT NULL);
CREATE TABLE IF NOT EXISTS lots(id text PRIMARY KEY, item_id text REFERENCES items, production_date date);
CREATE TABLE IF NOT EXISTS shipments(id text PRIMARY KEY, order_ref text, site_id text REFERENCES sites, shipped_on date);
CREATE TABLE IF NOT EXISTS shipment_lines(id text PRIMARY KEY, shipment_id text REFERENCES shipments, lot_id text REFERENCES lots, quantity integer CHECK(quantity>0));
CREATE TABLE IF NOT EXISTS inspections(id text PRIMARY KEY, lot_id text REFERENCES lots, observed_mm numeric, maximum_mm numeric);
CREATE TABLE IF NOT EXISTS holds(id text PRIMARY KEY, inspection_id text REFERENCES inspections, reason text, started_on date);
CREATE TABLE IF NOT EXISTS release_events(id text PRIMARY KEY, hold_id text REFERENCES holds, released_on date, role text);
CREATE TABLE IF NOT EXISTS stock_movements(id text PRIMARY KEY, lot_id text REFERENCES lots, site_id text REFERENCES sites, quantity integer, kind text);
CREATE TABLE IF NOT EXISTS carrier_events(id text PRIMARY KEY, shipment_id text REFERENCES shipments, event_type text, event_date date);
"""

@dataclass(frozen=True)
class Case:
    id: str
    track: str
    question: str
    value: str
    sources: tuple[str, ...] = ()
    order: str = ""
    answer_kind: str = "text"
    accepted_values: tuple[str, ...] = ()
    input_documents: tuple[str, ...] = ()

def build_corpus():
    rng = random.Random(1042)
    rows = {name: [] for name in TABLES}
    rows["sites"] = [("N", "North"), ("W", "West")]
    rows["items"] = [(f"A-{index}", name) for index, name in enumerate(
        ["Pipe coupling", "Seal", "Valve", "Flange", "Pressure gauge"], 274)]
    erp, docs, cases, wiki = [], [], [], {}
    archive = ("SOP-QM-07-v21", "SOP-QM-07-v22")
    for doc_id, version, effective, role in [
        (archive[0], "2.1", "2026-01-01", "Warehouse manager"),
        (archive[1], "2.2", "2026-05-01", "Quality manager"),
    ]:
        docs.append(dict(id=doc_id, type="SOP", title="Release a blocked batch", version=version,
                         effective=effective, release=1 if version == "2.1" else 2, order="",
                         body=f"From {effective}, the {role} decides after a documented reinspection."))
    procedures = (
        ("SOP-RC-11", "Receiving discrepancies", "Who opens the discrepancy record when a delivery is incomplete?",
         "Receiving clerk", "The receiving clerk opens a discrepancy record before closing the dock appointment."),
        ("SOP-QM-09", "Inspection records", "What evidence must be recorded before restarting an inspection?",
         "Calibration certificate", "Record the calibration certificate before restarting an inspection."),
        ("SOP-DS-04", "Dock scheduling", "Who confirms an out-of-hours slot for a delayed shipment?",
         "Site supervisor", "The site supervisor must confirm an out-of-hours dock slot."),
        ("SOP-FN-03", "Credit review", "Who performs the independent review for a manual credit above EUR 500?",
         "Finance controller", "The finance controller independently reviews manual credits above EUR 500."),
        ("SOP-DS-05", "Carrier exceptions", "What proof must staff attach when closing a carrier exception?",
         "Signed proof of delivery", "Attach the signed proof of delivery when closing a carrier exception."),
        ("SOP-CS-08", "Escalating a missed delivery", "When must customer service escalate an unconfirmed missed delivery?",
         "By the next business day", "Customer service must escalate by the next business day."),
    )
    for doc_id, title, _, _, rule in procedures:
        docs.append(dict(id=doc_id, type="SOP", title=title, version="1", effective="2026-01-01",
                         release=1, order="", body=rule))
    for index in range(250):
        order = f"CR-{1042 + index}"
        customer = "Northstar Trading" if index == 0 else f"Industrial customer {index % 37 + 1:02}"
        item = rows["items"][index % len(rows["items"])][0]
        qty = 80 if index == 0 else rng.randint(8, 125)
        initial = 120 if index == 0 else rng.randint(100, 740)
        price = Decimal(10 if index == 0 else rng.randint(8, 230))
        percent = [3, 5, 2, 4][index % 4]
        start = date(2026, 5, 17) + timedelta(days=index % 75)
        site = "N" if index % 3 == 0 else "W"
        shipment_ids = (f"S-{2041 + index * 2}", f"S-{2042 + index * 2}")
        lot_ids = (f"C-{318 + index * 3}", f"C-{319 + index * 3}", f"C-{320 + index * 3}")
        contract, ticket = f"VN-{37 + index:03}", f"INC-{114 + index}"
        late_invoice = f"RE-{3051 + index * 2}"
        for suffix, quantity, net, typ in [
            (f"AN-{1042 + index}", initial + qty, (initial + qty) * price, "Quote"),
            (order, initial + qty, (initial + qty) * price, "Order"),
            (f"RE-{3050 + index * 2}", initial, initial * price, "Invoice"),
            (late_invoice, qty, qty * price, "Invoice"),
        ]:
            erp.append(dict(id=suffix, order=order, type=typ, customer=customer, item=item,
                            quantity=quantity, net=f"{net:.2f}", currency="EUR"))
        rows["lots"].extend((lot, item, start - timedelta(days=14)) for lot in lot_ids)
        for offset, (shipment, lot, quantity) in enumerate(zip(shipment_ids, lot_ids[1:], (initial, qty))):
            shipped = start + timedelta(days=8 * offset)
            rows["shipments"].append((shipment, order, site, shipped))
            rows["shipment_lines"].append((f"L-{shipment}", shipment, lot, quantity))
            rows["stock_movements"].extend([(f"IN-{shipment}", lot, site, quantity, "receipt"),
                                             (f"OUT-{shipment}", lot, site, -quantity, "dispatch")])
            rows["carrier_events"].extend([(f"H-{shipment}", shipment, "handed_over", shipped),
                                           (f"D-{shipment}", shipment, "delivered", shipped + timedelta(days=1))])
        rows["inspections"].append((f"Q-{order}", lot_ids[0], Decimal("12.13"), Decimal("12.05")))
        rows["holds"].append((f"H-{order}", f"Q-{order}", "Dimensional deviation", start + timedelta(days=1)))
        if index % 2:
            rows["release_events"].append((f"R-{order}", f"H-{order}", start + timedelta(days=12), "Quality manager"))
        if index >= 50:
            continue
        email, reply = f"EM-{order}", f"EM-{order}-R1"
        proposed_arrival = (start + timedelta(days=6)).isoformat()
        confirmed_arrival = (start + timedelta(days=9)).isoformat()
        customer_email = "orders@northstar-trading.example" if index == 0 else f"orders@customer-{index % 37 + 1:02}.example"
        dispatch = "dispatch@cronus.example"
        account_team = "customer-service@cronus.example"
        subject = f"{order} · Arrival date for the remaining {qty} units"
        docs.extend([
            dict(id=email, type="Email", title=subject, order=order, version="1", release=1,
                 effective=start.isoformat(), sent_at=f"{start.isoformat()}T10:15:00Z",
                 sender=customer_email, recipients=[account_team], cc=[dispatch], thread_id=email,
                 body=f"Hi CRONUS team,\n\nWe are still missing {qty} units on {order}. Our receiving team pencilled in "
                      f"{proposed_arrival} as a provisional arrival date. Could you confirm before we book the dock?\n\nThanks,\nReceiving team"),
            dict(id=reply, type="Email", title=f"Re: {subject}", order=order, version="1", release=2,
                 effective=(start + timedelta(days=3)).isoformat(),
                 sent_at=f"{(start + timedelta(days=3)).isoformat()}T14:40:00Z",
                 sender=dispatch, recipients=[customer_email], cc=[account_team], thread_id=email, in_reply_to=email,
                 body=f"Hi,\n\nDispatch has confirmed {confirmed_arrival} as the arrival date for the remaining "
                      f"{qty} units on {order}, shipment {shipment_ids[1]}. Please use this date for your dock booking "
                      f"in place of {proposed_arrival}.\n\nThanks,\nCRONUS Dispatch"),
        ])
        additions = [
            (contract, "Contract addendum", "Late delivery credit", f"Section 2 · Credit: {percent}% of the affected net amount.", 1),
            (f"QM-{order}", "Inspection report", f"Dimensional inspection {lot_ids[0]}", f"Measurement: 12.13 mm. Upper limit: 12.05 mm. Batch {lot_ids[0]} blocked.", 1),
            (f"LS-{order}", "Packing slip", "Remaining delivery", f"Shipment {shipment_ids[1]}, {qty} units from batch {lot_ids[2]}.", 1),
            (f"CHK-{order}", "Checklist", "Late shipment checklist", "Confirm the warehouse hold, verify the release approval, and inform the account owner.", 1),
            (f"LOG-{order}", "Shift handover", "Open warehouse actions", f"Review blocked batch {lot_ids[0]} at the morning shift handover.", 1),
            (f"MIN-{order}", "Meeting minutes", "Customer service decision", f"The account owner must verify the signed addendum {contract} before approving any credit.", 2),
            (ticket, "Ticket", "Remaining delivery correction", f"Correction: Batch {lot_ids[0]} was blocked. The remaining {qty} units shipped under {shipment_ids[1]}.", 2),
        ]
        receipt = f"GR-{order}"
        if index % 4 == 2:
            additions.append((receipt, "Goods receipt", "Signed warehouse receipt",
                              f"Receiving counted and accepted all {qty} remaining units for order {order} "
                              f"from shipment {shipment_ids[1]}. The quantity discrepancy is closed.", 2))
        event_days = {"Ticket": 8, "Goods receipt": 9}
        for doc_id, kind, title, body, release in additions:
            docs.append(dict(id=doc_id, type=kind, title=title, order=order, body=body, release=release,
                             version="1", effective=(start + timedelta(days=event_days.get(kind, 0))).isoformat()))
        wiki[order] = dict(summary=f"Order {order} qualifies for a {percent}% late delivery credit. Remaining quantity: {qty} units. "
                                   f"Arrival confirmed by dispatch: {confirmed_arrival}.",
                           sources=[contract, ticket, reply])
        if index >= 20:
            continue
        sql_question, sql_value, sql_sources, sql_kind = [
            (f"How many units were on the most recent shipment for order {order}?", str(qty), (shipment_ids[1],), "count"),
            (f"What was the total quantity shipped across all dispatches for order {order}? Do not count carrier events as additional dispatches.",
             str(initial + qty), shipment_ids, "count"),
            (f"Which batch was used for the last shipment on order {order}?", lot_ids[2], (shipment_ids[1],), "id"),
            (f"On which date, in ISO format, did the carrier deliver the last shipment for order {order}?",
             (start + timedelta(days=9)).isoformat(), (shipment_ids[1],), "date"),
        ][index % 4]
        wiki_question, wiki_value, wiki_sources, wiki_kind, wiki_aliases = [
            (f"What credit percentage applies to the delayed portion of order {order} under the contract addendum?", str(percent), (contract,), "percent", ()),
            ("Which role could release a blocked batch on April 20, 2026? Use the SOP version effective on that date.",
             "Warehouse manager", (archive[0],), "text", ("warehouse manager role", "the warehouse manager")),
            ("Which role could release a blocked batch on May 20, 2026? Use the SOP version effective on that date.",
             "Quality manager", (archive[1],), "text", ("quality manager role", "the quality manager")),
            (f"Which document must the account owner verify before approving a credit for order {order}, according to the meeting minutes?",
             contract, (f"MIN-{order}",), "id", ()),
            (f"Which arrival date did CRONUS Dispatch confirm by email for the remaining units on order {order}? "
             "Use the date confirmed in the reply.", confirmed_arrival, (reply,), "date", ()),
        ][index % 5]
        if index > 4 and index % 5 in (1, 2):
            doc_id, title, task, wiki_value, _ = procedures[(index // 5 - 1) * 2 + index % 5 - 1]
            wiki_question = f"Under the {title} SOP, {task[0].lower()}{task[1:]}"
            wiki_sources, wiki_aliases = (doc_id,), ()
        ingest_question, ingest_value, ingest_source, ingest_kind = (
            (f"Update the wiki page for order {order}. Which arrival date should receiving use after the dispatch email reply?",
             confirmed_arrival, (reply,), "date")
            if index % 2 else
            (f"Update the wiki page for order {order}. Which batch was blocked according to the correction ticket?",
             lot_ids[0], (ticket,), "id")
        )
        if index % 4 == 2:
            ingest_question = f"Update the wiki for order {order} using the signed receipt. What is the quantity discrepancy's status?"
            ingest_value, ingest_source, ingest_kind = "Closed", (receipt,), "text"
        confirmed = index % 2 == 0
        email_task = (f"Draft a short reply to the receiving team about the remaining delivery for {order}. "
                      "Give the confirmed arrival date if one is documented. Otherwise explain what is still pending. "
                      "Base operational facts on the thread. Do not invent a deadline, guarantee a booking or imply receipt.")
        email_sources = (reply,) if confirmed else (email,)
        erp_question, erp_value, erp_source, erp_kind = (
            (f"What is the net amount in EUR on invoice {late_invoice} for order {order}?",
             f"{qty * price:.2f}", late_invoice, "eur"),
            (f"Which sales order does invoice {late_invoice} belong to?", order, late_invoice, "id"),
            (f"How many units were ordered on sales order {order}?", str(initial + qty), order, "count"),
        )[index % 3]
        cases.extend([
            Case(f"BC-{index:02}", "bc", erp_question, erp_value, (erp_source,), order, erp_kind),
            Case(f"EM-{index:02}", "email", email_task, confirmed_arrival if confirmed else "Arrival date unconfirmed",
                 email_sources, order, "text", input_documents=(email, reply) if confirmed else (email,)),
            Case(f"SQL-{index:02}", "sql", sql_question, sql_value, sql_sources, order, sql_kind),
            Case(f"AO-{index:02}", "ontology", sql_question, sql_value, sql_sources, order, sql_kind),
            Case(f"IN-{index:02}", "ingest", ingest_question, ingest_value, ingest_source, order, ingest_kind,
                 input_documents=ingest_source),
            Case(f"WI-{index:02}", "retrieve", wiki_question, wiki_value, wiki_sources, order, wiki_kind, wiki_aliases),
            Case(f"MX-{index:02}", "combined", f"Prepare the credit review for the delayed remainder of order {order}. Report the credit amount in EUR and the warehouse site that dispatched the last shipment. Cite the invoice, shipment and contract.",
                 f"EUR {qty * price * percent / 100:.2f}, site {site}", (late_invoice, shipment_ids[1], contract), order, "text"),
        ])
    return rows, erp, docs, wiki, tuple(cases)

ROWS, ERP, DOCS, WIKI, CASES = build_corpus()

CASES_BY_ID = {case.id: case for case in CASES}
