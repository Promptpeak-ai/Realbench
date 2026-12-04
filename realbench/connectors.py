"""Provider calls and scoped Streamable HTTP MCP clients."""

import json
import os
import re
from urllib.parse import quote, urlencode
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

class Blocked(RuntimeError):
    """External configuration prevents this case from running."""

class InvalidAnswer(ValueError):
    """The model did not return the agreed response format."""

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def request(url, payload=None, headers=None, timeout=55):
    req = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                  headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            return response.headers, response.read(2_000_001).decode()
    except HTTPError as exc:
        raise Blocked(f"Upstream HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise Blocked("Upstream connection failed or timed out") from exc

def model_completion(provider, model, prompt, credentials, max_tokens=1300):
    if provider == "anthropic":
        key = credentials.get("ANTHROPIC_API_KEY")
        if not key:
            raise Blocked("ANTHROPIC_API_KEY is missing")
        _, raw = request("https://api.anthropic.com/v1/messages",
                         {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]},
                         {"x-api-key": key, "anthropic-version": "2023-06-01"})
        reply = json.loads(raw)
        output = "".join(part.get("text", "") for part in reply["content"] if part["type"] == "text")
        usage = reply.get("usage", {})
        return output, {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0),
                        "served_model": reply.get("model", model)}
    endpoints = {
        "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
        "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
        "local": (os.getenv("LOCAL_BASE_URL", os.getenv("REALBENCH_OLLAMA", "http://host.docker.internal:11434") + "/v1"), "LOCAL_API_KEY"),
    }
    base, key_name = endpoints[provider]
    key = credentials.get(key_name)
    if provider != "local" and not key:
        raise Blocked(f"{key_name} is missing")
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    if provider == "openrouter":
        upstream = os.getenv("OPENROUTER_UPSTREAM")
        if not upstream:
            raise Blocked("Set OPENROUTER_UPSTREAM for reproducible routing")
        payload["provider"] = {"order": [upstream], "only": [upstream], "allow_fallbacks": False}
    _, raw = request(base.rstrip("/") + "/chat/completions", payload,
                     {"Authorization": f"Bearer {key}"} if key else {})
    reply = json.loads(raw)
    usage = reply.get("usage") or {}
    return reply["choices"][0]["message"]["content"] or "", {
        "input": usage.get("prompt_tokens", 0), "output": usage.get("completion_tokens", 0),
        "served_model": reply.get("model", model), "upstream": reply.get("provider"), "cost_usd": usage.get("cost"),
    }

def parse_object(text):
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InvalidAnswer("Expected a JSON object") from exc
    if not isinstance(obj, dict):
        raise InvalidAnswer("Expected a JSON object")
    return obj

class MCP:
    def __init__(self, url, token, permitted):
        if not url or not permitted:
            raise Blocked("Configure an MCP endpoint and permitted read-only tool names")
        self.url = url
        self.headers = {"Accept": "application/json, text/event-stream"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.permitted = set(permitted)
        self.sequence = 0
        protocol = "2025-03-26"
        response = self.rpc("initialize", {"protocolVersion": protocol,
                            "capabilities": {}, "clientInfo": {"name": "realbench", "version": "0.1.0"}})
        self.headers["MCP-Protocol-Version"] = response.get("protocolVersion", protocol)
        self.rpc("notifications/initialized", {}, notification=True)

    def rpc(self, method, params, notification=False):
        self.sequence += 1
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            message["id"] = self.sequence
        headers, body = request(self.url, message, self.headers)
        if headers.get("Mcp-Session-Id"):
            self.headers["Mcp-Session-Id"] = headers["Mcp-Session-Id"]
        if notification:
            return None
        if "text/event-stream" in headers.get("Content-Type", ""):
            events = []
            for block in body.replace("\r\n", "\n").split("\n\n"):
                data = "\n".join(line[5:].lstrip() for line in block.splitlines() if line.startswith("data:"))
                if data:
                    events.append(json.loads(data))
            reply = next((event for event in events if event.get("id") == self.sequence), {})
        else:
            reply = json.loads(body)
        if "result" not in reply:
            raise Blocked(f"MCP call {method} returned no result")
        return reply["result"]

    def tools(self):
        cursor = None
        found = []
        for _ in range(20):
            page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            found.extend({"name": tool["name"], "description": tool.get("description", ""),
                          "schema": tool.get("inputSchema", {})}
                         for tool in page.get("tools", []) if tool["name"] in self.permitted
                         and tool.get("annotations", {}).get("readOnlyHint") is not False)
            cursor = page.get("nextCursor")
            if not cursor:
                break
        if not found:
            raise Blocked("The MCP server exposes none of the configured read tools")
        return found

    def call(self, name, arguments):
        if name not in self.permitted:
            raise InvalidAnswer("The model selected a tool outside the permitted catalog")
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise Blocked(f"MCP tool {name} reported an error")
        return result

class BuiltinOntology:
    """The official private FastAPI service, reached only on the Compose network."""

    def __init__(self):
        self.base = os.environ["REALBENCH_ONTOLOGY_BASE"]
        state = self.get("/api/semantic-compilation/status")
        if not state.get("calculated"):
            raise Blocked("Prepare the bundled ontology in Integrations before running this track")

    def get(self, path):
        return json.loads(request(self.base + path)[1])

    def tools(self):
        return [
            {"name": "search_terms", "description": "Search the compiled Auto Ontology business glossary.",
             "schema": {"query": "substring of a business term, e.g. Shipment"}},
            {"name": "get_term_columns", "description": "Resolve a glossary term to actual warehouse columns.",
             "schema": {"term_id": "an identifier returned from search_terms"}},
            {"name": "describe_table", "description": "Read the compiled description and glossary mappings for a table.",
             "schema": {"table_id": "table identifier from get_term_columns"}},
        ]

    def call(self, name, arguments):
        if name == "search_terms":
            encoded = urlencode({"query": str(arguments.get("query", "")), "limit": 12})
            return self.get("/api/terms?" + encoded)
        if name == "get_term_columns":
            term = quote(str(arguments.get("term_id", "")), safe="")
            return self.get(f"/api/terms/{term}/column-attributes?limit=28")
        if name == "describe_table":
            table = quote(str(arguments.get("table_id", "")), safe="")
            return self.get(f"/api/exploration/tables/{table}/details")
        raise InvalidAnswer("Unknown Auto Ontology tool")

class RunOntology:
    """Search the glossary snapshot generated by the current candidate only."""

    def __init__(self, artifact):
        if not artifact or artifact.get("state") != "ready":
            message = artifact.get("detail", "Ontology build unavailable") if artifact else "Ontology build unavailable"
            raise Blocked(message)
        self.terms = artifact["terms"]

    def tools(self):
        return [
            {"name": "search_terms", "description": "Search the current model's compiled business glossary.",
             "schema": {"query": "a term name or concept, such as shipment"}},
            {"name": "get_term_columns", "description": "Resolve a term to source warehouse columns.",
             "schema": {"term_id": "id from search_terms"}},
        ]

    def call(self, name, arguments):
        if name == "search_terms":
            query = str(arguments.get("query", "")).casefold().split()
            ranked = sorted(self.terms, key=lambda row: -sum(word in json.dumps(row, default=str).casefold() for word in query))
            return [{key: row.get(key) for key in ("id", "name", "description", "synonyms")} for row in ranked[:8]]
        if name == "get_term_columns":
            index = str(arguments.get("term_id", ""))
            return next((row["attributes"] for row in self.terms if str(row["id"]) == index), [])
        raise InvalidAnswer("Unknown run ontology tool")
