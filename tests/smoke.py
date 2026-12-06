"""Test the real HTTP app and worker against the Compose stack with synthetic inputs."""

import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = os.getenv("REALBENCH_TEST_URL", "http://127.0.0.1:8080")

def read(path, body=None):
    options = {} if body is None else dict(
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urlopen(Request(BASE + path, **options), timeout=10) as response:
        return response.read()

def api(path, body=None):
    return json.loads(read("/api/" + path, body))

meta = api("meta")
assert set(meta["tracks"]) == {"sql", "ontology", "email", "ingest", "retrieve"}
assert meta["cases"] == 100
assert meta["scoring"] == "observer-v8"
assert "local" in meta["configured_providers"]
assert {model["id"] for model in api("models?provider=local")["models"]} == {"fixture-candidate", "fixture-judge"}
for provider, error in (("local", "judge"), ("unknown", "supported provider")):
    try:
        api("runs", {"provider": provider, "model": "fixture-candidate"})
    except HTTPError as exc:
        assert exc.code == 400
        assert error in json.load(exc)["error"]
    else:
        raise AssertionError(f"An invalid run for {provider} was accepted")

configured_before = api("settings")["credentials"]["OPENAI_API_KEY"]
settings = api("settings", {"bc_enabled": True, "bc_url": "", "ao_enabled": False,
                            "credentials": {"OPENAI_API_KEY": "fixture-local-test-value"}})
assert settings["credentials"]["OPENAI_API_KEY"] is True
assert "fixture-local-test-value" not in json.dumps(settings)
settings = api("settings", {"credentials": {"OPENAI_API_KEY": None}})
assert settings["credentials"]["OPENAI_API_KEY"] is configured_before
api("settings", {"bc_url": "https://example.com/mcp", "bc_tools": ""})
assert "bc" not in api("meta")["tracks"]
api("settings", {"bc_tools": "list_sales_orders"})
assert {"bc", "combined"} <= set(api("meta")["tracks"])
api("settings", {"bc_url": "", "bc_tools": ""})
api("settings", {"default_judge_provider": "local", "default_judge_model": "fixture-judge"})
meta = api("meta")
assert meta["default_judge_model"] == "fixture-judge"
assert set(meta["tracks"]) == {"sql", "email", "ingest", "retrieve"}
assert meta["cases"] == 80
catalog = api("data")
assert len(catalog["erp"]) == 1000
assert len(catalog["documents"]) >= 250
assert api("data/sql/shipment_lines")["total"] == 500
for invalid in ([], ["sql", "sql"], ["unknown"], ["bc"], "sql"):
    try:
        api("runs", {"provider": "local", "model": "fixture-candidate",
                     "judge_provider": "local", "judge_model": "fixture-judge", "track_plan": invalid})
    except HTTPError as exc:
        assert exc.code == 400
    else:
        raise AssertionError(f"Invalid track selection accepted: {invalid}")

id = api("runs", {"provider": "local", "model": "fixture-candidate",
                  "judge_provider": "local", "judge_model": "fixture-judge"})["id"]
running = None
preparing = None
observing = None
for _ in range(600):
    run = api("runs/" + id + "?detail=summary&attempts=1")
    assert len(run["attempts"]) == run["total"]
    if not preparing:
        preparing = next((attempt for attempt in run["attempts"] if attempt.get("phase") == "expectation"), None)
    if not running:
        running = next((attempt for attempt in run["attempts"] if attempt.get("phase") == "candidate"), None)
    if not observing:
        observing = next((attempt for attempt in run["attempts"] if attempt["status"] == "evaluating"), None)
    if run["state"] == "completed":
        break
    time.sleep(0.1)
assert run["state"] == "completed", run["state"]
assert preparing and running
assert observing and observing["phase"] in {"observer", "observer_queue"}
assert "results" not in run
run = api("runs/" + id)
attempt = api(f"runs/{id}/attempts/IN-00/1")
assert attempt["status"] == "pass"
assert attempt["question"] in attempt["input"]
assert attempt["expected"]["value"] and "[INC-114]" in attempt["actual"]["wiki_page"]
assert attempt["wiki_revision"] == 1 and attempt["wiki_before"]
assert (attempt["execution_status"], attempt["observer_status"]) == ("executed", "completed")
assert attempt["judge"]["pass"] is True
assert (attempt["judge_provider"], attempt["judge_model"]) == ("local", "fixture-judge")
instructions, evidence = attempt["judge_prompt"].split("\n", 1)
assert "independent Observer" in instructions
evidence = json.loads(evidence)
assert evidence["expected"] == attempt["expected"]
assert evidence["actual"] == attempt["actual"]
assert evidence["task"] == attempt["question"]
assert json.loads(attempt["judge_response"])["reason"] == attempt["judge"]["reason"]
assert attempt["preparation"]["analysis"] == "Reference source: INC-114."
assert attempt["expected"]["outcome"] == "Expected: C-318."
assert attempt["expected"] == api(f"runs/{id}/attempts/IN-00/2")["expected"]
assert attempt["expected"]["outcome"] not in attempt["input"]
assert run["scoring"] == meta["scoring"]
assert (run["judge_provider"], run["judge_model"]) == ("local", "fixture-judge")
assert run["done"] == run["total"] == meta["cases"] * meta["attempts"]
assert run["execution_done"] == run["total"] and run["observer_pending"] == 0
assert {area["track"] for area in run["summary"]} == set(meta["tracks"])
for area in run["summary"]:
    assert area["eligible"] == 20
    assert area["stable"] == (20 if area["track"] == "ingest" else 0)
for result in run["results"]:
    if result["track"] in {"sql", "retrieve"}:
        assert result["tool_protocol"] == "native"
        assert len(result["tool_calls"]) == 1
        assert result["tool_calls"][0]["call_id"] == "fixture-call"
    if result["status"] == "pass":
        assert result["judge"]["pass"]
        assert result["usage"][-1]["role"] == "judge"
    assert "checks" not in result["judge"] and "judge_prompt" not in result and "judge_response" not in result
report = read("/api/runs/" + id + "/report.md")
assert b"Judge: local / fixture-judge" in report and b"Case analysis" in report
assert any(row["id"] == id for row in api("runs"))
api("settings", {"bc_enabled": True, "ao_enabled": True, "bc_url": os.getenv("REALBENCH_TEST_MCP", "http://fixture-provider:8089/mcp"),
                 "bc_tools": "get_sales_invoice"})
assert "bc" in api("meta")["tracks"]
assert api("integrations/check", {"integration": "bc"})["tools"][0]["name"] == "get_sales_invoice"
mcp_run_id = api("runs", {"provider": "local", "model": "fixture-candidate",
                         "judge_provider": "local", "judge_model": "fixture-judge"})["id"]
for _ in range(600):
    mcp_run = api(f"runs/{mcp_run_id}?detail=summary")
    if mcp_run["state"] == "completed":
        break
    time.sleep(0.1)
assert mcp_run["state"] == "completed" and mcp_run["done"] == mcp_run["total"] == 420
for case_id in ("BC-00", "MX-00"):
    checked = api(f"runs/{mcp_run_id}/attempts/{case_id}/1")
    assert checked["observer_status"] == "completed", checked["status"]
    assert checked["tool_calls"][0]["tool"] == "bc__get_sales_invoice"
    assert json.loads(checked["tool_calls"][0]["result"])["structuredContent"]["net"] == "800.00"
ontology_run = api(f"runs/{mcp_run_id}")
assert ontology_run["ontology"]["state"] == "ready"
assert ["shipment_lines.shipment_id", "shipments.id"] in ontology_run["ontology"]["coverage"]["relationships_found"]
ontology_attempt = api(f"runs/{mcp_run_id}/attempts/AO-00/1")
assert ontology_attempt["tool_calls"][0]["tool"] == "ao__search_terms"
assert ontology_attempt["observer_status"] == "completed"
api("settings", {"bc_enabled": False, "ao_enabled": False})
assert "bc" not in api("meta")["tracks"]
if os.getenv("GITHUB_OUTPUT"):
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"run_id={id}", file=output)
print(f"Verified complete run {id}, report, API and dataset")

targeted_id = api("runs", {"provider": "local", "model": "fixture-candidate",
                          "judge_provider": "local", "judge_model": "fixture-judge",
                          "track_plan": ["email"]})["id"]
for _ in range(600):
    targeted = api("runs/" + targeted_id + "?detail=summary")
    if targeted["state"] == "completed":
        break
    time.sleep(0.1)
assert targeted["state"] == "completed" and targeted["done"] == targeted["total"] == 60
assert [area["track"] for area in targeted["summary"]] == ["email"]
draft = api(f"runs/{targeted_id}/attempts/EM-01/1")
assert draft["actual"]["email_draft"] and "email_thread" in draft["judge_prompt"]
assert "-R1" not in draft["input"]
