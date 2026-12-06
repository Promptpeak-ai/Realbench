"""Provider calls and scoped Streamable HTTP MCP clients."""

from datetime import date, datetime, timezone
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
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

def compatible_endpoint(provider, credentials):
    endpoints = {
        "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
        "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
        "local": (os.getenv("LOCAL_BASE_URL", os.getenv("REALBENCH_OLLAMA", "http://host.docker.internal:11434") + "/v1"), "LOCAL_API_KEY"),
    }
    base, key_name = endpoints[provider]
    key = credentials.get(key_name)
    if provider != "local" and not key:
        raise Blocked(f"{key_name} is missing")
    return base.rstrip("/"), {"Authorization": f"Bearer {key}"} if key else {}


def anthropic_headers(credentials):
    key = credentials.get("ANTHROPIC_API_KEY")
    if not key:
        raise Blocked("ANTHROPIC_API_KEY is missing")
    return {"x-api-key": key, "anthropic-version": "2023-06-01"}


# Known upstream announcements for the models in our bundled installer.
LOCAL_RELEASE_DATES = {"qwen3:4b": "2025-04-29", "gemma3:4b": "2025-03-12",
                       "llama3.2:3b": "2024-09-25", "qwen2.5:1.5b": "2024-09-19"}


def model_date(provider, row):
    value = row.get("release_date")
    if not value and provider == "local":
        return LOCAL_RELEASE_DATES.get(row["id"])
    if not value:
        value = row.get("created") or row.get("created_at")
    try:
        if type(value) is int and value > 0:
            return datetime.fromtimestamp(value, timezone.utc).date().isoformat()
        if isinstance(value, str):
            return date.fromisoformat(value[:10]).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def list_models(provider, credentials):
    """Return display labels and identifiers for the configured inference route."""
    if provider == "anthropic":
        cursor = ""
        rows = []
        for _ in range(10):
            params = {"limit": 100}
            if cursor:
                params["after_id"] = cursor
            page = json.loads(request("https://api.anthropic.com/v1/models?" + urlencode(params),
                                      headers=anthropic_headers(credentials), timeout=12)[1])
            rows.extend(page["data"])
            next_cursor = page.get("last_id")
            if not page.get("has_more") or not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
    else:
        base, headers = compatible_endpoint(provider, credentials)
        suffix = "/models"
        if provider == "openrouter":
            filters = {"input_modalities": "text", "output_modalities": "text"}
            if upstream := os.getenv("OPENROUTER_UPSTREAM"):
                filters["providers"] = upstream
            suffix += "?" + urlencode(filters)
        rows = json.loads(request(base + suffix, headers=headers, timeout=12)[1])["data"]

    if not isinstance(rows, list):
        raise Blocked("The provider returned an invalid model catalog")
    identifiers = {}
    for row in rows:
        model_id = row.get("id")
        if not isinstance(model_id, str) or not model_id or len(model_id) > 160:
            continue
        if provider == "openai" and not model_id.startswith(("gpt-", "chatgpt-", "o1", "o3", "o4", "ft:gpt-")):
            continue
        if provider in {"openai", "openrouter"} and re.search(
            r"(?:-image|-realtime|-audio|-transcri|-tts|-search|-research|-codex|-moderation|-pro(?:$|[-:])|:batch$)",
            model_id,
        ):
            continue
        if provider == "local" and re.search(r"embed|rerank", model_id, re.IGNORECASE):
            continue
        name = row.get("display_name") or row.get("name")
        label = f"{name} · {model_id}" if isinstance(name, str) and name != model_id else model_id
        entry = {"id": model_id, "label": label}
        reported_date = model_date(provider, row)
        if reported_date:
            entry["release_date"] = reported_date
            entry["label"] += f" · {reported_date}"
        identifiers[model_id] = entry
    alphabetical = sorted(identifiers.values(), key=lambda row: row["id"].casefold())
    return sorted(alphabetical, key=lambda row: row.get("release_date", ""), reverse=True)


def model_completion(provider, model, prompt, credentials, max_tokens=1300):
    message, usage = model_turn(provider, model, [{"role": "user", "content": prompt}],
                                credentials, max_tokens=max_tokens)
    return message_text(provider, message), usage


def model_turn(provider, model, messages, credentials, *, tools=(), max_tokens=2500):
    if provider == "anthropic":
        payload = {"model": model, "max_tokens": max_tokens, "messages": messages}
        if tools:
            payload["tools"] = list(tools)
        _, raw = request("https://api.anthropic.com/v1/messages", payload, anthropic_headers(credentials))
        reply = json.loads(raw)
        usage = reply.get("usage", {})
        return {"role": "assistant", "content": reply["content"]}, {
            "input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0),
            "served_model": reply.get("model", model),
        }
    base, headers = compatible_endpoint(provider, credentials)
    payload = {"model": model, "messages": messages}
    if tools:
        payload["tools"] = [
            {"type": "function", "function": {"name": tool["name"], "description": tool["description"],
                                             "parameters": tool["input_schema"]}}
            for tool in tools
        ]
    if provider == "openrouter":
        routing = {}
        if upstream := os.getenv("OPENROUTER_UPSTREAM"):
            routing.update(order=[upstream], only=[upstream], allow_fallbacks=False)
        if tools:
            routing["require_parameters"] = True
        if routing:
            payload["provider"] = routing
    try:
        _, raw = request(base + "/chat/completions", payload, headers)
    except Blocked as exc:
        cause = exc.__cause__
        if tools and provider == "openrouter" and isinstance(cause, HTTPError) and cause.code == 404:
            error_body = cause.read(4096).lower()
            if b"no endpoints found that support tool use" in error_body:
                raise Blocked("OpenRouter has no compatible endpoint for native tool calling on this model") from exc
        raise
    reply = json.loads(raw)
    choices = reply.get("choices") if isinstance(reply, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get("message"), dict):
        raise Blocked("Provider returned no usable completion choice")
    usage = reply.get("usage") or {}
    return choices[0]["message"], {
        "input": usage.get("prompt_tokens", 0), "output": usage.get("completion_tokens", 0),
        "served_model": reply.get("model", model), "upstream": reply.get("provider"), "cost_usd": usage.get("cost"),
    }


def message_text(provider, message):
    if provider == "anthropic":
        return "".join(part["text"] for part in message["content"] if part["type"] == "text")
    return message.get("content") or ""


def text_tool(name, description, parameter, hint):
    return {"name": name, "description": description,
            "schema": {"type": "object", "properties": {parameter: {"type": "string", "description": hint}},
                       "required": [parameter], "additionalProperties": False}}


class ToolConversation:
    def __init__(self, provider, model, prompt, credentials, tools):
        self.provider = provider
        self.model = model
        self.credentials = credentials
        self.messages = [{"role": "user", "content": prompt}]
        self.tools = [{"name": tool["name"], "description": tool.get("description", ""),
                       "input_schema": tool.get("schema") or {"type": "object"}} for tool in tools]

    def _openai_response(self):
        base, headers = compatible_endpoint("openai", self.credentials)
        tools = [{"type": "function", "name": tool["name"], "description": tool["description"],
                  "parameters": tool["input_schema"], "strict": False} for tool in self.tools]
        _, raw = request(base + "/responses", {"model": self.model, "input": self.messages,
                         "tools": tools, "store": False, "include": ["reasoning.encrypted_content"]}, headers)
        reply = json.loads(raw)
        if not isinstance(reply, dict) or reply.get("status") != "completed":
            raise Blocked("OpenAI returned no completed tool conversation turn")
        output = reply.get("output")
        if not isinstance(output, list) or not output or not all(isinstance(item, dict) for item in output):
            raise Blocked("OpenAI returned no completed tool conversation turn")
        calls = [(item["call_id"], item["name"], parse_object(item["arguments"]))
                 for item in output if item["type"] == "function_call"]
        text = "".join(part.get("text", part.get("refusal", "")) for item in output
                       if item["type"] == "message" for part in item["content"])
        if calls:
            self.messages.extend(output)
        usage = reply.get("usage") or {}
        return text, calls, {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0),
                             "served_model": reply.get("model", self.model)}

    def complete(self):
        if self.provider == "openai":
            return self._openai_response()
        message, usage = model_turn(self.provider, self.model, self.messages, self.credentials, tools=self.tools)
        if self.provider == "anthropic":
            calls = [(part["id"], part["name"], part["input"]) for part in message["content"]
                     if part["type"] == "tool_use"]
            assistant = message
        else:
            tool_calls = message.get("tool_calls") or []
            calls = [(call["id"], call["function"]["name"], parse_object(call["function"]["arguments"]))
                     for call in tool_calls]
            assistant = {"role": "assistant", "tool_calls": tool_calls}
            if message.get("content") is not None:
                assistant["content"] = message["content"]
            if self.provider == "openrouter" and message.get("reasoning_details"):
                assistant["reasoning_details"] = message["reasoning_details"]
        if calls:
            self.messages.append(assistant)
        return message_text(self.provider, message), calls, usage

    def add_results(self, results):
        if self.provider == "openai":
            self.messages.extend({"type": "function_call_output", "call_id": call_id, "output": content}
                                 for call_id, content in results)
        elif self.provider == "anthropic":
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call_id, "content": content}
                for call_id, content in results
            ]})
        else:
            self.messages.extend({"role": "tool", "tool_call_id": call_id, "content": content}
                                 for call_id, content in results)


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
        return result

class RunOntology:
    """Search the glossary snapshot generated by the current candidate only."""

    def __init__(self, artifact):
        if not artifact or artifact.get("state") != "ready":
            message = artifact.get("detail", "Ontology build unavailable") if artifact else "Ontology build unavailable"
            raise Blocked(message)
        self.terms = artifact["terms"]

    def tools(self):
        return [
            text_tool("search_terms", "Search the current model's compiled business glossary.",
                      "query", "A term name or concept, such as shipment"),
            text_tool("get_term_columns", "Resolve a term to source warehouse columns.",
                      "term_id", "ID returned by search_terms"),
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
