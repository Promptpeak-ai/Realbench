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
        message = {}
        prompt = request["messages"][0]["content"]
        if model == "fixture-judge":
            payload = json.loads(prompt.split("\n", 1)[1])
            if prompt.startswith("Prepare the expected business result"):
                facts = payload["reference_facts"]
                answer = json.dumps({"analysis": f"Reference source: {', '.join(facts['sources'])}.",
                                     "outcome": f"Expected: {facts['value']}."})
            elif prompt.startswith("As the independent Observer"):
                passed = "wiki_page" in payload["actual"]
                answer = json.dumps({"pass": passed, "reason": "Fixture verdict."})
            else:
                checks = {}
                for key, instruction in payload["criteria"].items():
                    passing = "starting_page" in payload
                    quote = [next(reversed(payload["observed_output"]))] if passing else []
                    if passing and instruction.startswith("Audit the exact assertion at "):
                        quote = [instruction.split(" at ", 1)[1].split(" ", 1)[0]]
                    checks[key] = {"pass": passing, "reason": "Fixture criterion.", "evidence": quote}
                answer = json.dumps({"checks": checks})
        elif model == "fixture-candidate":
            if prompt.startswith("You are editing a business wiki."):
                previous, new = prompt.split("Starting page:\n", 1)[1].split("\n\nNew document ", 1)
                source, content = new.split(" · ", 1)
                body = content.split("\n", 1)[1]
                answer = f"{previous}\n\n{body} [{source}]"
            else:
                tools = {tool["function"]["name"]: tool["function"] for tool in request.get("tools", [])}
                name, arguments = (("wiki_search", {"query": "CR-1042"}) if "wiki_search" in tools
                                   else ("warehouse_sql", {"sql": "SELECT id FROM shipments LIMIT 1"}))
                assert tools[name]["parameters"]["required"] == list(arguments)
                if request["messages"][-1]["role"] == "tool":
                    result = request["messages"][-1]
                    assert result["tool_call_id"] == request["messages"][-2]["tool_calls"][0]["id"]
                    payload = json.loads(result["content"])
                    assert payload["source_documents"] if name == "wiki_search" else payload["rows"]
                    answer = json.dumps({"value": "Fixture answer", "sources": []})
                else:
                    message["tool_calls"] = [{"id": "fixture-call", "type": "function",
                                              "function": {"name": name, "arguments": json.dumps(arguments)}}]
                    answer = None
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
        self.reply({"model": model, "choices": [{"message": {"role": "assistant", "content": answer, **message}}]})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8089), FixtureProvider).serve_forever()
