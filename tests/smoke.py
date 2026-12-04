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
assert meta["cases"] == 120
assert meta["scoring"] == "llm-judge-v1"
assert api("models?provider=demo")["models"] == [{"id": "realbench-demo", "label": "Built-in example benchmark"}]
if "local" in meta["configured_providers"]:
    try:
        api("runs", {"provider": "local", "model": "candidate-without-judge"})
    except HTTPError as exc:
        assert exc.code == 400
        assert "judge" in json.load(exc)["error"]
    else:
        raise AssertionError("A live run without a judge was accepted")

configured_before = api("settings")["credentials"]["OPENAI_API_KEY"]
settings = api("settings", {"bc_enabled": False,
                            "credentials": {"OPENAI_API_KEY": "fixture-local-test-value"}})
assert settings["credentials"]["OPENAI_API_KEY"] is True
assert "fixture-local-test-value" not in json.dumps(settings)
settings = api("settings", {"credentials": {"OPENAI_API_KEY": None}})
assert settings["credentials"]["OPENAI_API_KEY"] is configured_before
assert "review_provider" not in settings and "review_model" not in settings
catalog = api("data")
assert len(catalog["erp"]) == 1000
assert len(catalog["documents"]) >= 250
assert api("data/sql/shipment_lines")["total"] == 500
id = api("runs", {"provider": "demo", "model": "compose-smoke"})["id"]
for _ in range(90):
    run = api("runs/" + id)
    if run["state"] == "completed":
        break
    time.sleep(0.5)
assert run["state"] == "completed", run["state"]
assert run["scoring"] == meta["scoring"]
assert "judge" not in run["results"][0]
assert run["done"] == run["total"] == meta["cases"] * meta["attempts"]
assert all(area["eligible"] == 20 for area in run["summary"])
assert sum(area["stable"] for area in run["summary"]) == 108
assert b"Simulation" in read("/api/runs/" + id + "/report.md")
assert any(row["id"] == id for row in api("runs"))
if os.getenv("GITHUB_OUTPUT"):
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"run_id={id}", file=output)
print(f"Verified complete run {id}, report, API and dataset")
