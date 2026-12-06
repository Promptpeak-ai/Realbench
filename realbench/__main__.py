"""RealBench HTTP API and Compose entry points."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from .corpus import CASES_BY_ID, DOCS, ERP, LABELS, TABLES, TRACKS, VERSION
from .runner import ATTEMPTS, attempt_record, connect, enabled_tracks, parallelism, planned_cases, reference_for, summarize, work
from .scoring import LEGACY_SCORING, SCORING_VERSION, SCORING_WITH_EXPECTATIONS
from .connectors import Blocked, list_models
from . import provision
from . import observer
from .storage import initialize, journal, read_settings, table_preview, secret_values, SECRET_NAMES

PREVIEW = os.getenv("REALBENCH_PREVIEW") == "1"
WEB = Path(__file__).resolve().parent.parent / "web"
CLOUD_KEYS = {"openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
PROVIDERS = {"local", *CLOUD_KEYS}


def configured_providers():
    if PREVIEW:
        return []
    credentials = secret_values()
    providers = [provider for provider, key in CLOUD_KEYS.items() if credentials.get(key)]
    if os.getenv("REALBENCH_OLLAMA") or os.getenv("LOCAL_BASE_URL") or credentials.get("LOCAL_API_KEY"):
        providers.insert(0, "local")
    return providers

ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/fonts/bricolage-grotesque-latin.woff2": ("fonts/bricolage-grotesque-latin.woff2", "font/woff2"),
}

def report(run):
    safe = lambda value: str(value).replace("\n", " ").replace("\r", " ").replace("|", "\\|")
    lines = ["# RealBench result", "", f"Run: {safe(run['id'])}", f"Model: {safe(run['model'])}",
             f"Provider: {safe(run['provider'])}", f"Dataset: {safe(run['plan'])}", f"Status: {safe(run['state'])}", f"Scoring: {safe(run['scoring'])}",
             f"Processed attempts: {run['done']}/{run['total']}", "",
             "| Track | Stable cases | Scored cases | Planned cases | Failed attempts | Skipped | Blocked | Errors |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    if run.get("judge_provider"):
        lines[2:2] = [f"Judge: {safe(run['judge_provider'])} / {safe(run['judge_model'])}", ""]
    if run["parallelism"]:
        lines[2:2] = [f"Parallel workers: {run['parallelism']}", ""]
    if run["review_provider"]:
        lines[2:2] = [f"Historical review model: {safe(run['review_provider'])} / {safe(run['review_model'])}", ""]
    if run["provider"] == "demo":
        lines[2:2] = ["**Simulation. These values are illustrative.**", ""]
    for track in run["summary"]:
        lines.append("| " + " | ".join(str(track[key]) for key in
                     ("label", "stable", "eligible", "planned", "fail", "skipped", "blocked", "error")) + " |")
    upstreams = sorted({item["upstream"] for row in run["results"] for item in row["usage"]
                        if item.get("upstream") and item.get("role") != "judge"})
    if upstreams:
        lines[2:2] = [f"Candidate inference providers: {safe(', '.join(upstreams))}", ""]
    build = run.get("ontology")
    if build:
        coverage = build.get("coverage", {})
        lines.extend(["", "## Candidate-built NVIDIA ontology", "",
                      f"- State: {safe(build['state'])}",
                      f"- Terms: {len(build.get('terms', []))}",
                      f"- Compilation seconds: {safe(build.get('compile_seconds', '—'))}",
                      f"- Candidate model calls: {safe(build.get('model_calls', '—'))}",
                      f"- Required mappings found: {len(coverage.get('found', []))}",
                      f"- Missing mappings: {safe(coverage.get('missing', []))}",
                      f"- Detail: {safe(build.get('detail', '—'))}"])
    lines.extend(["", "## Case results", ""])
    for row in run["results"]:
        usage = row["usage"]
        tokens = sum(item["input"] + item["output"] for item in usage)
        detail = row.get("detail", row.get("actual", {}))
        lines.append(f"- **{row['id']} / {row['attempt']}** {row['status']} · {row['seconds']} s · {tokens} tokens. "
                     f"Expected: {safe(row['expected'])}. Observed: {safe(detail)}")
        if preparation := row.get("preparation"):
            lines.append(f"  - Case analysis ({safe(preparation['provider'])}/{safe(preparation['model'])}): "
                         f"{safe(preparation['analysis'])}")
        if "observer_status" in row:
            lines.append(f"  - Execution: {safe(row['execution_status'])}. Observer: {safe(row['observer_status'])}.")
        if row.get("tool_protocol") == "native":
            lines.append("  - Tool protocol: native API tool calling.")
        if "wiki_revision" in row:
            lines.append(f"  - Wiki revision: {row['wiki_revision']}.")
        checks = row.get("score_checks")
        if checks:
            lines.append("  - Checks: " + ", ".join(f"{key}={'pass' if value else 'fail'}" for key, value in checks.items()))
        judge = row.get("judge")
        if judge:
            lines.append(f"  - Judge ({safe(judge['provider'])}/{safe(judge['model'])}): "
                         f"{'pass' if judge['pass'] else 'fail'}. {safe(judge['reason'])}")
            for name, criterion in judge.get("checks", {}).items():
                status = {True: "pass", False: "fail", None: "unverified"}[criterion["pass"]]
                quote = f" Evidence: {safe(criterion['evidence'])}" if criterion["evidence"] else ""
                lines.append(f"    - {safe(name)} · {status}. {safe(criterion['reason'])}{quote}")
        review = row.get("review")
        if review:
            lines.append(f"  - Historical review ({safe(review['provider'])}/{safe(review['model'])}): "
                         f"{'pass' if review['pass'] else 'fail'}. {safe(review.get('reason', ''))}")
        for call in row["tool_calls"]:
            lines.append(f"  - Tool: {safe(call['tool'])}. Arguments: {safe(call['arguments'])}.")
    return "\n".join(lines) + "\n"

def get_run(id, summary_only=False, include_attempts=False):
    with journal() as db:
        db.execute("BEGIN")
        row = db.execute("SELECT * FROM runs WHERE id=?", (id,)).fetchone()
        if row is None:
            raise KeyError(id)
        fields = ("json_object('id', case_id, 'attempt', attempt, 'track', json_extract(payload, '$.track'), "
                  "'question', json_extract(payload, '$.question'), 'status', json_extract(payload, '$.status'))") if summary_only else "payload"
        results = [json.loads(item[0]) for item in db.execute(
            f"SELECT {fields} FROM results WHERE run_id=? ORDER BY case_id, attempt", (id,))]
        artifact = db.execute("SELECT payload FROM ontology_builds WHERE run_id=?", (id,)).fetchone()
        activity = {}
        pending_count = db.execute("SELECT COUNT(*) FROM observations WHERE run_id=?", (id,)).fetchone()[0]
        if include_attempts:
            activity = {(item[0], item[1]): item[2] for item in db.execute(
                "SELECT case_id, attempt, json_extract(payload, '$.phase') FROM attempt_activity WHERE run_id=?", (id,))}
            pending_keys = {(item[0], item[1]): item[2] for item in db.execute(
                "SELECT case_id, attempt, state FROM observations WHERE run_id=?", (id,))}
    run = {key: row[key] for key in row.keys() if key != "settings"}
    settings = json.loads(row["settings"])
    ontology = json.loads(artifact[0]) if artifact else None
    if summary_only and ontology:
        ontology = {key: ontology.get(key) for key in ("state", "detail")}
    run.update(done=len(results), execution_done=len(results) + pending_count, observer_pending=pending_count if settings.get("scoring") == SCORING_VERSION else 0,
               summary=summarize(results, settings.get("track_plan", TRACKS)),
               scoring=settings.get("scoring", LEGACY_SCORING),
               parallelism=settings.get("parallelism"),
               judge_provider=settings.get("judge_provider", ""), judge_model=settings.get("judge_model", ""),
               ontology=ontology,
               review_provider=settings.get("review_provider", ""), review_model=settings.get("review_model", ""))
    if not summary_only:
        run["results"] = results
    if include_attempts:
        states = {}
        if row["plan"] == VERSION:
            for case in planned_cases(settings.get("track_plan", TRACKS)):
                for number in range(1, ATTEMPTS + 1):
                    phase = activity.get((case.id, number))
                    state = ("running" if phase else "pending") if row["state"] in {"running", "queued"} else "unavailable"
                    if (observer_state := pending_keys.get((case.id, number))) and settings.get("scoring") == SCORING_VERSION:
                        state, phase = "evaluating", "observer" if observer_state == "running" else "observer_queue"
                    states[case.id, number] = dict(id=case.id, track=case.track, question=case.question,
                                                   attempt=number, status=state, phase=phase)
        for result in results:
            states[result["id"], result["attempt"]] = {key: result.get(key) for key in
                                                       ("id", "track", "question", "attempt", "status")}
        run["attempts"] = list(states.values())
    return run

def get_attempt(id, case_id, number):
    with journal() as db:
        db.execute("BEGIN")
        run = db.execute("SELECT state,plan,settings,provider,model FROM runs WHERE id=?", (id,)).fetchone()
        if not run:
            raise KeyError(id)
        key = (id, case_id, number)
        result = db.execute("SELECT payload FROM results WHERE run_id=? AND case_id=? AND attempt=?", key).fetchone()
        evaluation = db.execute("SELECT payload,state FROM observations WHERE run_id=? AND case_id=? AND attempt=?", key).fetchone() if not result else None
        draft = db.execute("SELECT payload FROM attempt_activity WHERE run_id=? AND case_id=? AND attempt=?", key).fetchone() if not result and not evaluation else None
        if evaluation:
            snapshot = json.loads(evaluation["payload"])
            if (revision := snapshot.get("wiki_revision")) is not None:
                page = db.execute("SELECT markdown FROM wiki_revisions WHERE run_id=? AND case_id=? AND attempt=? AND revision=?",
                                  (*key, revision)).fetchone()
                if page:
                    snapshot["actual"] = {"wiki_page": page[0]}
    live = run["state"] in {"running", "queued"}
    settings = json.loads(run["settings"]) if run["plan"] == VERSION else {}
    case = CASES_BY_ID.get(case_id)
    if result:
        attempt = json.loads(result[0])
    elif evaluation:
        if settings.get("scoring") == SCORING_VERSION:
            attempt = {**snapshot, "execution_status": snapshot["status"], "observer_status": evaluation["state"],
                       "status": "evaluating", "phase": "observer" if evaluation["state"] == "running" else "observer_queue"}
        else:
            attempt = {**snapshot, "execution_status": snapshot["status"], "observer_status": "skipped",
                       "status": "unavailable", "detail": "This attempt was awaiting judgment when its scoring version was retired."}
    elif draft:
        attempt = {**json.loads(draft[0]), "status": "running" if live else "unavailable"}
    else:
        if (run["plan"] != VERSION or not case or case.track not in settings.get("track_plan", TRACKS)
                or not 1 <= number <= ATTEMPTS):
            raise KeyError(case_id)
        attempt = {**attempt_record(case, number), "status": "pending" if live else "unavailable"}
    if ("expected" not in attempt and run["plan"] == VERSION
            and settings.get("scoring") not in SCORING_WITH_EXPECTATIONS and case):
        attempt["expected"] = reference_for(case)
    return {**attempt, "run_state": run["state"], "provider": run["provider"], "model": run["model"],
            "track_label": LABELS.get(attempt["track"], attempt["track"])}

def public_settings(settings):
    credentials = secret_values()
    return {**settings, "credentials": {name: bool(credentials.get(name)) for name in SECRET_NAMES}}

class Handler(BaseHTTPRequestHandler):
    def send(self, data, status=200, mime="application/json", headers=None):
        body = json.dumps(data, default=str).encode() if mime == "application/json" else data
        self.send_response(status)
        self.send_header("Content-Type", mime if mime.startswith("font/") else mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)
        try:
            if path in ASSETS:
                name, mime = ASSETS[path]
                return self.send((WEB / name).read_bytes(), mime=mime)
            if path == "/api/health":
                return self.send({"status": "ok"})
            if path == "/api/meta":
                with journal() as db:
                    settings = read_settings(db)
                tracks = enabled_tracks(settings)
                return self.send({"version": VERSION, "cases": len(planned_cases(tracks)), "tracks": {track: LABELS[track] for track in tracks},
                                  "attempts": ATTEMPTS, "parallelism": parallelism(), "preview": PREVIEW, "scoring": SCORING_VERSION,
                                  "configured_providers": configured_providers(),
                                  "default_judge_provider": settings["default_judge_provider"],
                                  "default_judge_model": settings["default_judge_model"]})
            if path == "/api/models":
                provider = query.get("provider", [""])[0]
                if provider not in PROVIDERS:
                    raise ValueError("Invalid model provider")
                if PREVIEW:
                    return self.send({"error": "Model catalog access is disabled in this preview"}, 403)
                try:
                    models = list_models(provider, secret_values())
                except (KeyError, TypeError, ValueError, AttributeError):
                    raise Blocked("The provider returned an invalid model catalog") from None
                return self.send({"models": models})
            if path == "/api/infrastructure":
                return self.send(provision.status())
            if path == "/api/settings":
                with journal() as db:
                    return self.send(public_settings(read_settings(db)))
            if path == "/api/runs":
                with journal() as db:
                    return self.send([dict(row) for row in db.execute(
                        "SELECT id, created, finished, state, provider, model, plan, total, "
                        "COALESCE(json_extract(settings, '$.scoring'), ?) AS scoring, "
                        "json_extract(settings, '$.judge_provider') AS judge_provider, "
                        "json_extract(settings, '$.judge_model') AS judge_model "
                        "FROM runs ORDER BY created DESC, rowid DESC", (LEGACY_SCORING,))])
            if path.startswith("/api/runs/"):
                ending = path.removeprefix("/api/runs/").split("/")
                if len(ending) == 4 and ending[1] == "attempts":
                    return self.send(get_attempt(ending[0], ending[2], int(ending[3])))
                row = get_run(ending[0], summary_only=len(ending) == 1 and query.get("detail") == ["summary"],
                              include_attempts=len(ending) == 1 and query.get("attempts") == ["1"])
                if ending[1:] == ["ontology.json"] and row["ontology"]:
                    return self.send(json.dumps(row["ontology"], indent=2).encode(), mime="application/octet-stream",
                                     headers={"Content-Disposition": f'attachment; filename="ontology-{row["id"]}.json"'})
                if ending[1:] == ["report.md"]:
                    return self.send(report(row).encode(), mime="text/markdown",
                                     headers={"Content-Disposition": f'attachment; filename="realbench-{row["id"]}.md"'})
                if len(ending) == 1:
                    return self.send(row)
            if path == "/api/data":
                return self.send({"version": VERSION, "tables": list(TABLES), "documents": DOCS, "erp": ERP})
            if path.startswith("/api/data/sql/"):
                return self.send(table_preview(path.rsplit("/", 1)[-1], max(0, int(query.get("offset", ["0"])[0]))))
        except Blocked as exc:
            return self.send({"error": str(exc)}, 422)
        except KeyError:
            return self.send({"error": "Not found"}, 404)
        except ValueError:
            return self.send({"error": "Invalid request"}, 400)
        return self.send({"error": "Not found"}, 404)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length < 65536 or self.headers.get_content_type() != "application/json":
                return self.send({"error": "A JSON request body is required"}, 400)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected an object")
            if self.path == "/api/infrastructure":
                if PREVIEW:
                    return self.send({"error": "Model setup is disabled in this preview"}, 403)
                provision.start(data.get("action"), data.get("model", ""))
                return self.send({"status": "accepted"}, 202)
            if self.path == "/api/runs":
                provider, model = data.get("provider"), data.get("model", "")
                if provider not in PROVIDERS or not isinstance(model, str) or not 1 <= len(model.strip()) <= 160:
                    raise ValueError("A supported provider and a model identifier are required")
                if PREVIEW:
                    return self.send({"error": "This preview is read-only"}, 403)
                judge_provider, judge_model = data.get("judge_provider"), data.get("judge_model")
                available = configured_providers()
                if provider not in available:
                    raise ValueError("Configure the candidate provider first")
                if judge_provider not in available or not isinstance(judge_model, str) or not 1 <= len(judge_model.strip()) <= 160:
                    raise ValueError("Choose a configured judge provider and model")
                judge = {"judge_provider": judge_provider, "judge_model": judge_model.strip()}
                id = uuid4().hex[:12]
                with journal() as db:
                    settings = {**read_settings(db), "scoring": SCORING_VERSION, **judge}
                    settings.update(track_plan=enabled_tracks(settings), parallelism=parallelism())
                    total = len(planned_cases(settings["track_plan"])) * ATTEMPTS
                    db.execute("INSERT INTO runs (id,state,provider,model,plan,total,settings) VALUES (?,?,?,?,?,?,?)",
                               (id, "queued", provider, model.strip(), VERSION, total, json.dumps(settings)))
                return self.send({"id": id}, 201)
            if self.path == "/api/settings":
                with journal() as db:
                    settings = read_settings(db)
                    if "default_judge_provider" in data or "default_judge_model" in data:
                        provider = data.get("default_judge_provider", settings["default_judge_provider"])
                        model = data.get("default_judge_model", settings["default_judge_model"])
                        if not isinstance(model, str) or not (
                            (provider == "" and model == "")
                            or (provider in PROVIDERS and 1 <= len(model.strip()) <= 160)
                        ):
                            raise ValueError("Choose a provider and model for the default judge")
                        settings.update(default_judge_provider=provider, default_judge_model=model.strip())
                    for kind in ("bc", "ao"):
                        for field in ("enabled", "url", "tools"):
                            key = f"{kind}_{field}"
                            if key not in data:
                                continue
                            value = data[key]
                            if field == "enabled" and type(value) is not bool:
                                raise ValueError(f"{key} must be a boolean")
                            if field != "enabled" and (not isinstance(value, str) or len(value) > 1600):
                                raise ValueError(f"Invalid {key}")
                            if field == "url" and value:
                                url = urlsplit(value)
                                if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password or url.fragment:
                                    raise ValueError(f"{key} requires a valid HTTP(S) URL without embedded credentials")
                            settings[key] = value
                    credentials = data.get("credentials", {})
                    if not isinstance(credentials, dict):
                        raise ValueError("Invalid credential request")
                    if PREVIEW and credentials:
                        return self.send({"error": "Credential storage is disabled in this preview"}, 403)
                    secret_values(credentials)
                    db.execute("INSERT INTO settings (key,value) VALUES ('integrations',?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(settings),))
                return self.send(public_settings(settings))
            if self.path == "/api/integrations/check":
                if PREVIEW:
                    return self.send({"error": "Live integration checks are disabled in this preview"}, 403)
                kind = data.get("integration")
                if kind not in {"bc", "ao"}:
                    raise ValueError("Choose Business Central or Auto Ontology")
                with journal() as db:
                    settings = read_settings(db)
                return self.send({"tools": connect(kind, settings, secret_values()).tools()})
        except (ValueError, TypeError) as exc:
            return self.send({"error": str(exc)}, 400)
        except Blocked as exc:
            return self.send({"error": str(exc)}, 422)
        self.send({"error": "Not found"}, 404)

def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"web", "worker", "observer"}:
        raise SystemExit("Usage: python -m realbench [web|worker|observer]")
    if sys.argv[1] == "worker":
        work()
        return
    if sys.argv[1] == "observer":
        observer.work()
        return
    initialize()
    host = os.getenv("REALBENCH_HOST", "0.0.0.0")
    port = int(os.getenv("REALBENCH_HTTP_PORT", "8080"))
    ThreadingHTTPServer((host, port), Handler).serve_forever()

if __name__ == "__main__":
    main()
