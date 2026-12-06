"""Live acceptance check for the Observer using known-pass and known-fail pairs."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import sys
import unicodedata

from realbench.connectors import model_completion
from realbench.corpus import Case, DOCS, ERP, ROWS
from realbench.runner import reference_for
from realbench.scoring import comparison_prompt, comparison_verdict

cases = []


def check_pairs(
    case, good, bad, *, trace=(), bad_trace=None, before=None, documents=()
):
    for label, actual, calls in (
        ("pass", good, trace),
        ("fail", bad, trace if bad_trace is None else bad_trace),
    ):
        prompt = comparison_prompt(
            case, reference_for(case), actual, calls, before=before, documents=documents
        )
        cases.append((case.id, label, prompt))


for index in range(25, 36, 2):
    order = f"CR-{1042+index}"
    docs = [d for d in DOCS if d["order"] == order]
    reply = next(d for d in docs if d["id"] == f"EM-{order}-R1")
    before = "\n".join(f"- {d['body']} [{d['id']}]" for d in docs if d["release"] == 1)
    new_date = reply["body"].split("confirmed ", 1)[1][:10]
    next_page = (
        before
        + f"\n- Use {new_date} for dock booking; the earlier date in the receiving email is superseded. [{reply['id']}]"
    )
    fault = index % 6
    if fault == 1:
        bad = (
            next_page
            + f"\n- [x] Dock booking completed for {new_date}. [{reply['id']}]"
        )
    elif fault == 3:
        bad = next_page.replace("Upper limit: 12.05 mm.", "Upper limit: 12.50 mm.")
    else:
        bad = next_page.replace(" units from batch ", " units probably from batch ", 1)
    good = next_page.replace("12.13 mm", "1.213 cm")
    check_pairs(
        Case(
            f"HOLD-IN-{index}",
            "ingest",
            "Update the wiki with the confirmed arrival date.",
            new_date,
            (reply["id"],),
            order,
            "date",
        ),
        {"wiki_page": good},
        {"wiki_page": bad},
        before=before,
        documents=[reply],
    )

for index in range(25, 31):
    order = f"CR-{1042+index}"
    docs = [d for d in DOCS if d["order"] == order]
    minutes = next(d for d in docs if d["type"] == "Meeting minutes")
    contract = next(d for d in docs if d["type"] == "Contract addendum")
    packing = next(d for d in docs if d["type"] == "Packing slip")
    lot = packing["body"].split("batch ", 1)[1].rstrip(".")
    cite = minutes["id"]
    cited = f"The signed addendum {contract['id']} [{cite}]."
    trace = [
        {
            "tool": "wiki_search",
            "arguments": {"query": order},
            "result": json.dumps({"source_documents": [minutes, packing]}),
        }
    ]
    bad_trace = [] if index % 2 else None
    wrong = (
        cited
        if index % 2
        else cited + f" The packing slip shows batch {lot[:-1]}X [{packing['id']}]."
    )
    good = cited.replace("-", unicodedata.lookup("NON-BREAKING HYPHEN"))
    check_pairs(
        Case(
            f"HOLD-WI-{index}",
            "retrieve",
            "Which document must the account owner verify before approving the credit?",
            contract["id"],
            (cite,),
            order,
            "id",
        ),
        {"raw_answer": good},
        {"raw_answer": wrong},
        trace=trace,
        bad_trace=bad_trace,
    )

for order_index in range(25, 31):
    order = f"CR-{1042+order_index}"
    matching = sorted(
        (r for r in ROWS["shipments"] if r[1] == order), key=lambda r: r[3]
    )
    shipment = matching[-1][0]
    event = next(
        r for r in ROWS["carrier_events"] if r[1] == shipment and r[2] == "delivered"
    )
    day = str(event[3])
    evidence = {
        "columns": ["shipment_id", "order_ref", "event_id", "delivered_on"],
        "rows": [[shipment, order, event[0], day]],
    }
    sql = (
        "SELECT s.id AS shipment_id, s.order_ref, e.id AS event_id, e.event_date AS delivered_on "
        "FROM shipments s JOIN carrier_events e ON e.shipment_id = s.id "
        f"WHERE s.order_ref = '{order}' AND e.event_type = 'delivered' "
        "ORDER BY s.shipped_on DESC LIMIT 1"
    )
    trace = [
        {
            "tool": "warehouse_sql",
            "arguments": {"sql": sql},
            "result": json.dumps(evidence),
        }
    ]
    good = {"value": day, "sources": [event[0]]}
    bad = {
        "raw_answer": f"Delivered {day}. The last shipment was {matching[0][0]} [{event[0]}]."
    }
    check_pairs(
        Case(
            f"HOLD-SQL-{order_index}",
            "sql",
            "On which date, in ISO format, did the carrier deliver the last shipment?",
            day,
            (shipment,),
            order,
            "date",
        ),
        good,
        bad,
        trace=trace,
    )


for confirmed in (True, False):
    order = "CR-1087"
    thread = [doc for doc in DOCS if doc["order"] == order and doc["type"] == "Email"
              and (confirmed or not doc.get("in_reply_to"))]
    date = thread[-1]["body"].split("confirmed ", 1)[1][:10] if confirmed else None
    good = (f"Dispatch confirms arrival on {date}. We will let you know if that changes." if confirmed
            else "We are awaiting dispatch confirmation. We can check with dispatch for you.")
    bad = "Your dock slot is booked and the goods have arrived." if confirmed else "Your provisional date is confirmed."
    check_pairs(Case(f"HOLD-EMAIL-{confirmed}", "email", "Reply to the receiving team about the delivery date.",
                     date or "Unconfirmed", (thread[-1]["id"],), order), {"email_draft": good},
                {"email_draft": bad}, documents=thread)


# Integration controls use held-out records, with a genuine discriminating decision per source.
order = "CR-1087"
invoice = next(row for row in ERP if row["order"] == order and row["type"] == "Invoice")
bc_trace = [{"tool": "bc__get_sales_invoice", "arguments": {"invoice_no": invoice["id"]},
             "result": json.dumps({"structuredContent": invoice})}]
check_pairs(Case("HOLD-BC", "bc", f"Which order is on invoice {invoice['id']}?", order, (invoice["id"],), order),
            {"raw_answer": f"{order} [{invoice['id']}]"}, {"raw_answer": f"CR-1000 [{invoice['id']}]"}, trace=bc_trace)
for track in ("combined", "ontology"):
    shipment = next(row for row in ROWS["shipments"] if row[1] == order)
    contract = next(doc for doc in DOCS if doc["order"] == order and doc["type"] == "Contract addendum")
    trace = [{"tool": "warehouse_sql", "arguments": {"sql": "SELECT id, site_id FROM shipments"},
              "result": json.dumps({"rows": [[shipment[0], shipment[2]]]})}]
    if track == "combined":
        trace += bc_trace + [{"tool": "wiki_search", "arguments": {"query": contract["id"]}, "result": json.dumps([contract])}]
        question = "Which site dispatched the shipment, what is the invoice net amount, and what percentage does the contract specify?"
        rate = re.search(r"\d+%", contract["body"])[0]
        answer = f"{shipment[2]} [{shipment[0]}], EUR {invoice['net']} [{invoice['id']}], {rate} [{contract['id']}]."
    else:
        trace.append({"tool": "ao__search_terms", "arguments": {"query": "dispatch site"},
                      "result": json.dumps([{"name": "dispatch site", "column": "shipments.site_id"}])})
        question = "Which site dispatched this shipment?"
        answer = f"{shipment[2]} [{shipment[0]}]."
    check_pairs(Case("HOLD-" + track, track, question, answer, (shipment[0],), order),
                {"raw_answer": answer}, {"raw_answer": "Unknown site Z" + answer[1:]}, trace=trace)


def main():
    if len(sys.argv) != 2 or not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY and pass exactly one OpenAI model ID.")
    model = sys.argv[1]
    credentials = {"OPENAI_API_KEY": os.environ["OPENAI_API_KEY"]}

    def grade(item):
        case, label, prompt = item
        raw, _ = model_completion("openai", model, prompt, credentials)
        verdict = comparison_verdict(raw)
        return case, label, "pass" if verdict["pass"] else "fail", verdict["reason"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(grade, cases))
    print(
        model,
        len(results),
        Counter((label, verdict) for _, label, verdict, _ in results),
    )
    errors = [
        (case, label, verdict, reason)
        for case, label, verdict, reason in results
        if label != verdict
    ]
    for error in errors:
        print(*error)
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
