"""OpenAI-compatible HTTP fixture for the Compose smoke test."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
import time


class FixtureProvider(BaseHTTPRequestHandler):
    lock = Lock()
    active = 0
    peak = 0

    def reply(self, body):
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/activity":
            with self.lock:
                peak = self.peak
            self.reply({"peak": peak})
            return
        if self.path != "/v1/models":
            self.send_error(404)
            return
        self.reply({"data": [{"id": "fixture-candidate"}, {"id": "fixture-judge"}]})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = request["model"]
        if model == "fixture-judge":
            answer = json.dumps({"pass": True, "reason": "Fixture verdict"})
        elif model == "fixture-candidate":
            prompt = request["messages"][0]["content"]
            answer = "# Fixture wiki\n\nSaved from the candidate." if prompt.startswith("You are editing a business wiki.") \
                else json.dumps({"value": "Fixture answer", "sources": []})
        else:
            self.send_error(400)
            return
        cls = type(self)
        with cls.lock:
            cls.active += 1
            cls.peak = max(cls.peak, cls.active)
        try:
            time.sleep(0.025)
        finally:
            with cls.lock:
                cls.active -= 1
        self.reply({"model": model, "choices": [{"message": {"content": answer}}]})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8089), FixtureProvider).serve_forever()
