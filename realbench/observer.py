"""Evaluate committed step results independently of candidate execution."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import json
import time

from .connectors import Blocked, InvalidAnswer, model_completion
from .corpus import CASES
from .runner import parallelism, reference_for, wiki_input
from .scoring import (
    PREPARED_SCORING, PREVIOUS_OBSERVER_SCORING, SCORING_VERSION, comparison_prompt,
    comparison_verdict, judge_verdict, review_request, v2_judge_prompt, v2_wiki_judge_prompt,
)
from .storage import close_evaluated_run, journal, secret_values

CASES_BY_ID = {case.id: case for case in CASES}


def stored_wiki(key, revision):
    with journal() as db:
        pages = db.execute("""
            SELECT markdown FROM wiki_revisions
            WHERE run_id=? AND case_id=? AND attempt=? AND revision IN (?,?)
            ORDER BY revision
        """, (*key, revision - 1, revision)).fetchall()
    if len(pages) != 2:
        raise InvalidAnswer("The saved wiki revision or its predecessor is missing")
    return pages[0][0], pages[1][0]


def evaluate(step, settings, credentials, key):
    result = dict(step)
    case = CASES_BY_ID[result["id"]]
    reference = result.setdefault("expected", reference_for(case))
    result["execution_status"] = result["status"]
    if result["status"] != "executed":
        result["observer_status"] = "skipped"
        return result
    started = time.monotonic()
    scoring = settings.get("scoring")
    v2 = scoring == PREVIOUS_OBSERVER_SCORING
    simple = scoring == SCORING_VERSION
    try:
        before, documents = None, ()
        if case.track == "ingest":
            before, page = stored_wiki(key, result["wiki_revision"])
            documents = (result["preparation"]["inputs"]["incoming_documents"]
                         if scoring in {PREPARED_SCORING, SCORING_VERSION} else wiki_input(case)[1])
            result.update(actual={"wiki_page": page}, wiki_before=before)
        if simple:
            prompt = comparison_prompt(case, reference, result["actual"], result["tool_calls"],
                                       before=before, documents=documents)
        elif v2 and before is not None:
            prompt = v2_wiki_judge_prompt(case, reference, before, page, documents)
        elif v2:
            prompt = v2_judge_prompt(case, reference, result["actual"], result["tool_calls"], [])
        else:
            prompt, criteria = review_request(case, reference, result["actual"], result["tool_calls"],
                                              before=before, documents=documents)
        provider, model = settings["judge_provider"], settings["judge_model"]
        raw, usage = model_completion(provider, model, prompt, credentials, max_tokens=1300 if simple or v2 else 2600)
        result["usage"] = [*result["usage"], {**usage, "role": "judge"}]
        verdict = comparison_verdict(raw) if simple or v2 else judge_verdict(raw, criteria)
        result.update(status="pass" if verdict["pass"] else "fail", observer_status="completed",
                      judge={"provider": provider, "model": model, **verdict})
    except (Blocked, InvalidAnswer) as exc:
        result.update(status="error", observer_status="error", detail=str(exc))
    except (ValueError, KeyError, TypeError) as exc:
        result.update(status="error", observer_status="error", detail=f"Observer response error ({type(exc).__name__})")
    result["observer_seconds"] = round(time.monotonic() - started, 3)
    return result


def process(row):
    key = (row["run_id"], row["case_id"], row["attempt"])
    result = evaluate(json.loads(row["payload"]), json.loads(row["settings"]), secret_values(), key)
    with journal() as db:
        db.execute("INSERT INTO results VALUES (?,?,?,?)", (*key, json.dumps(result)))
        db.execute("DELETE FROM observations WHERE run_id=? AND case_id=? AND attempt=?", key)
        close_evaluated_run(db, row["run_id"])


def claim():
    with journal() as db:
        return db.execute("""
            UPDATE observations SET state='running'
            WHERE rowid=(SELECT rowid FROM observations WHERE state='queued' ORDER BY rowid LIMIT 1)
            RETURNING *, (SELECT settings FROM runs WHERE id=observations.run_id) AS settings
        """).fetchone()


def work():
    # One observer service owns the queue. Resume work claimed by its previous process.
    with journal() as db:
        db.execute("UPDATE observations SET state='queued' WHERE state='running'")
    workers = parallelism()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = set()
        while True:
            while len(pending) < workers and (row := claim()):
                pending.add(pool.submit(process, row))
            if not pending:
                time.sleep(0.25)
                continue
            done, pending = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
            for task in done:
                task.result()
