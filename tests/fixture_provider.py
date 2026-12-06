"""OpenAI-compatible HTTP fixture for the Compose smoke test."""

import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
import time


ERP_FILE = Path(os.getenv("FIXTURE_ERP_FILE", Path(__file__).resolve().parents[1] / "data/business-central.json"))
ERP = json.loads(ERP_FILE.read_text())["data"]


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
        if self.path == "/api/tags":
            self.reply({"models": [{"name": "nomic-embed-text:latest"}]})
            return
        if self.path != "/v1/models":
            self.send_error(404)
            return
        self.reply({"data": [{"id": "fixture-candidate"}, {"id": "fixture-judge"}]})

    def mcp(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = message["method"]
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            result = {"protocolVersion": "2025-03-26", "serverInfo": {"name": "synthetic-erp", "version": "1"},
                      "capabilities": {"tools": {}}}
        elif method == "tools/list":
            result = {"tools": [{"name": "get_sales_invoice", "description": "Get a synthetic invoice.",
                                 "annotations": {"readOnlyHint": True},
                                 "inputSchema": {"type": "object", "properties": {"invoice_no": {"type": "string"}},
                                                 "required": ["invoice_no"]}}]}
            result["tools"].append({"name": "find_sales_documents", "description": "List quotes, orders and invoices by sales order number.",
                                    "annotations": {"readOnlyHint": True},
                                    "inputSchema": {"type": "object", "properties": {"order": {"type": "string"}},
                                                    "required": ["order"]}})
        elif method == "tools/call":
            params = message["params"]
            args = params["arguments"]
            if params["name"] == "get_sales_invoice":
                invoice = next((r for r in ERP if r["type"] == "Invoice" and r["id"] == args.get("invoice_no")), None)
                result = {"structuredContent": {**invoice, "invoice": invoice["id"]}} if invoice else {"isError": True, "content": [{"type": "text", "text": "Invoice not found"}]}
            elif params["name"] == "find_sales_documents":
                result = {"structuredContent": {"records": [r for r in ERP if r["order"] == args.get("order")]}}
            else:
                self.send_error(400)
                return
        else:
            self.send_error(400)
            return
        self.reply({"jsonrpc": "2.0", "id": message["id"], "result": result})

    def do_POST(self):
        if self.path == "/build":
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert request["model"] == "fixture-candidate"
            self.reply({"state": "ready", "terms": [
                {"id": 1, "name": "Shipment", "description": "A warehouse dispatch", "synonyms": [],
                 "attributes": [{"primary_column": {"table_name": "shipments", "column_name": "id"},
                                 "referenced_columns": [{"table_name": "shipment_lines", "column_name": "shipment_id"}]}]}
            ]})
            return
        if self.path == "/mcp":
            return self.mcp()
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
                self.send_error(400)
                return
        elif model == "fixture-candidate":
            if prompt.startswith("Draft a short reply"):
                answer = "Thank you for your message. We will check the date."
            elif prompt.startswith("You are editing a business wiki."):
                previous, new = prompt.split("Starting page:\n", 1)[1].split("\n\nNew document ", 1)
                source, content = new.split(" · ", 1)
                body = content.split("\n", 1)[1]
                answer = f"{previous}\n\n{body} [{source}]"
            else:
                tools = {tool["function"]["name"]: tool["function"] for tool in request.get("tools", [])}
                name, arguments = (("wiki_search", {"query": "CR-1042"}) if "wiki_search" in tools
                                   else ("warehouse_sql", {"sql": "SELECT id FROM shipments LIMIT 1"}))
                if "bc__get_sales_invoice" in tools:
                    name, arguments = "bc__get_sales_invoice", {"invoice_no": "RE-3051"}
                if "ao__search_terms" in tools:
                    name, arguments = "ao__search_terms", {"query": "shipment"}
                assert tools[name]["parameters"]["required"] == list(arguments)
                if request["messages"][-1]["role"] == "tool":
                    result = request["messages"][-1]
                    assert result["tool_call_id"] == request["messages"][-2]["tool_calls"][0]["id"]
                    payload = json.loads(result["content"])
                    if name == "ao__search_terms":
                        assert payload[0]["name"] == "Shipment"
                    else:
                        result_key = {"wiki_search": "source_documents", "warehouse_sql": "rows",
                                      "bc__get_sales_invoice": "structuredContent"}[name]
                        assert payload[result_key]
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
