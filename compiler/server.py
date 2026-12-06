"""Internal API that launches one pinned NVIDIA compiler process per requested run."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import subprocess
import sys
from threading import Lock

import psycopg

from .task import drop_catalog

BUILD = Lock()
TIMEOUT_SECONDS = int(os.getenv("REALBENCH_ONTOLOGY_TIMEOUT_SECONDS", "2700"))

class Handler(BaseHTTPRequestHandler):
    def send(self, code, payload):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self.send(200, {"ok": True})
        else:
            self.send(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/build":
            return self.send(404, {"error": "Not found"})
        length = int(self.headers.get("Content-Length", "0"))
        if length < 2 or length > 65536:
            return self.send(400, {"error": "Invalid build payload"})
        try:
            payload = json.loads(self.rfile.read(length))
            if not re.fullmatch(r"[a-f0-9]{12}", payload["id"]):
                raise ValueError("Invalid run ID")
        except (ValueError, KeyError, TypeError):
            return self.send(400, {"error": "Invalid build configuration"})
        if not BUILD.acquire(blocking=False):
            return self.send(409, {"error": "Another ontology is compiling"})
        try:
            execution = subprocess.run(
                [sys.executable, "-m", "compiler.task"],
                input=json.dumps(payload), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=TIMEOUT_SECONDS,
            )
            if execution.returncode:
                if os.getenv("REALBENCH_COMPILER_DEBUG") == "1":
                    print(execution.stderr[-12000:], file=sys.stderr, flush=True)
                error = execution.stdout.strip().splitlines()[-1] if execution.stdout.strip() else ""
                detail = error.removeprefix("REALBENCH_ERROR: ") if error.startswith("REALBENCH_ERROR: ") else "NVIDIA compiler could not finish"
                return self.send(200, {"state": "blocked", "detail": detail})
            output = json.loads(execution.stdout.strip().splitlines()[-1])
            self.send(200, output)
        except subprocess.TimeoutExpired:
            try:
                drop_catalog("rb_" + payload["id"])
            except psycopg.Error:
                print("Could not remove the timed-out ontology catalog", file=sys.stderr, flush=True)
            self.send(200, {"state": "blocked", "detail": "NVIDIA ontology build exceeded its configured time budget"})
        except (ValueError, IndexError):
            self.send(200, {"state": "blocked", "detail": "NVIDIA compiler returned an invalid catalog"})
        finally:
            BUILD.release()

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 3010), Handler).serve_forever()
