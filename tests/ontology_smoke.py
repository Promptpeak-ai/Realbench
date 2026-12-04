"""Opt-in check of a real NVIDIA ontology build using the bundled Ollama runtime."""

import json
import os

from realbench.connectors import request
from realbench.provision import ensure_model
from realbench.runner import ontology_coverage

model = os.getenv("ONTOLOGY_SMOKE_MODEL", "qwen2.5:1.5b")
ensure_model(os.environ["REALBENCH_ONTOLOGY_EMBED_MODEL"])
ensure_model(model)
address = os.environ["REALBENCH_COMPILER_URL"]
payload = {"id": "000000000001", "provider": "local", "model": model, "credentials": {},
           "smoke": os.getenv("ONTOLOGY_SMOKE_SCOPE") == "focused"}
artifact = json.loads(request(address + "/build", payload, timeout=int(os.getenv("REALBENCH_ONTOLOGY_TIMEOUT_SECONDS", "2700")) + 30)[1])
stats = {key: value for key, value in artifact.items() if key != "terms"}
stats.update(term_count=len(artifact.get("terms", [])), coverage=ontology_coverage(artifact))
print(json.dumps(stats, indent=2), flush=True)
assert artifact["state"] == "ready" and artifact["model_calls"] and artifact["terms"], stats
