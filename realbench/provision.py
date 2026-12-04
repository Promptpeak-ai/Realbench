"""Explicit setup of the bundled local models and NVIDIA semantic catalog."""

import json
import os
import re
from threading import Lock, Thread

from .connectors import Blocked, request

_LOCK = Lock()
_TASK = {"state": "idle", "detail": ""}

def ollama(path, data=None, timeout=10):
    base = os.getenv("REALBENCH_OLLAMA")
    if not base:
        raise Blocked("Bundled Ollama endpoint is not configured")
    return json.loads(request(base + path, data, timeout=timeout)[1])

def set_status(state, detail):
    with _LOCK:
        _TASK.update(state=state, detail=detail)

def status():
    with _LOCK:
        result = dict(_TASK)
    base = os.getenv("REALBENCH_ONTOLOGY_BASE")
    result["bundled"] = bool(base)
    if base:
        try:
            result["ontology"] = json.loads(request(base + "/api/semantic-compilation/status", timeout=4)[1])
        except Blocked:
            result["ontology"] = {"unreachable": True}
    return result

def start(action, model=""):
    if action not in {"pull", "ontology"}:
        raise ValueError("Invalid infrastructure action")
    if action == "pull" and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,156}", model):
        raise ValueError("Enter a valid Ollama model name")
    with _LOCK:
        if _TASK["state"] == "running":
            raise ValueError("A local setup task is already running")
        _TASK.update(state="running", detail="Starting container setup")
    Thread(target=provision, args=(action, model), daemon=True).start()

def ensure_model(name):
    installed = {row["name"] for row in ollama("/api/tags").get("models", [])}
    if name in installed or f"{name}:latest" in installed:
        return
    response = ollama("/api/pull", {"model": name, "stream": False}, timeout=1800)
    if response.get("status") != "success":
        raise Blocked("Ollama did not complete the download")

def provision(action, model):
    try:
        name = os.environ["REALBENCH_ONTOLOGY_EMBED_MODEL"] if action == "ontology" else model
        set_status("running", "Checking or downloading " + name)
        ensure_model(name)
        set_status("completed", "Embedding model ready; the candidate ontology is built during a benchmark run."
                   if action == "ontology" else "Model is available in the bundled Ollama service")
    except (Blocked, ValueError, KeyError) as exc:
        set_status("failed", str(exc) if isinstance(exc, Blocked) else f"Setup failed ({type(exc).__name__})")
