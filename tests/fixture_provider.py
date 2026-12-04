"""OpenAI-compatible HTTP fixture for the Compose smoke test."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FixtureProvider(BaseHTTPRequestHandler):
    def reply(self, body):
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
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
            answer = {"pass": True, "reason": "Fixture verdict"}
        elif model == "fixture-candidate":
            answer = {"value": "Fixture answer", "sources": []}
        else:
            self.send_error(400)
            return
        self.reply({"model": model, "choices": [{"message": {"content": json.dumps(answer)}}]})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8089), FixtureProvider).serve_forever()
