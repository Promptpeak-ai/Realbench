"""Verify native tool requests and continuation messages for each provider API."""

from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from realbench.connectors import Blocked, ToolConversation, text_tool


class ToolConversationTests(unittest.TestCase):
    def setUp(self):
        self.tool = text_tool("lookup", "Read a record", "query", "Record ID")

    @patch.dict("os.environ", {"OPENROUTER_UPSTREAM": "test-provider"})
    def test_compatible_endpoints_use_native_calls(self):
        for provider in ("openrouter", "local"):
            with self.subTest(provider=provider):
                self.check_provider(provider)

    def test_openai_responses_replays_reasoning_and_matches_parallel_calls(self):
        outputs = [{"type": "reasoning", "encrypted_content": "opaque", "summary": []}]
        for i in ("1", "2"):
            outputs.append({"type": "function_call", "id": "item" + i, "call_id": "call" + i,
                            "name": "lookup", "arguments": json.dumps({"query": i})})
        final = [{"type": "message", "content": [{"type": "output_text", "text": "Done."}]}]
        conversation = ToolConversation("openai", "model", "Read both records", {"OPENAI_API_KEY": "test"}, [self.tool])
        sent = []
        def send(url, payload, headers):
            self.assertTrue(url.endswith("/responses"))
            sent.append(deepcopy(payload))
            return {}, json.dumps({"status": "completed", "output": outputs if len(sent) == 1 else final,
                                   "usage": {"input_tokens": 12, "output_tokens": 8}})
        with patch("realbench.connectors.request", side_effect=send):
            _, calls, usage = conversation.complete()
            self.assertEqual(calls, [("call1", "lookup", {"query": "1"}), ("call2", "lookup", {"query": "2"})])
            conversation.add_results([("call1", "first"), ("call2", "second")])
            self.assertEqual(conversation.complete()[:2], ("Done.", []))
        self.assertFalse(sent[0]["store"])
        self.assertEqual(sent[0]["tools"][0]["parameters"], self.tool["schema"])
        self.assertEqual(sent[1]["input"][1:-2], outputs)
        self.assertEqual(sent[1]["input"][-2:], [
            {"type": "function_call_output", "call_id": "call1", "output": "first"},
            {"type": "function_call_output", "call_id": "call2", "output": "second"}])
        self.assertEqual((usage["input"], usage["output"]), (12, 8))

    def test_incomplete_openai_turn_does_not_execute_partial_calls(self):
        conversation = ToolConversation("openai", "model", "Read a record", {"OPENAI_API_KEY": "test"}, [self.tool])
        reply = {"status": "incomplete", "output": [{"type": "function_call", "arguments": "{"}]}
        with patch("realbench.connectors.request", return_value=({}, json.dumps(reply))):
            with self.assertRaises(Blocked):
                conversation.complete()
        self.assertEqual(len(conversation.messages), 1)

    def test_anthropic_matches_results_to_each_call(self):
        self.check_provider("anthropic")

    @patch.dict("os.environ", {"OPENROUTER_UPSTREAM": ""})
    def test_openrouter_without_a_pin_requires_tool_support(self):
        conversation = ToolConversation("openrouter", "vendor/new-model", "Look up a record",
                                        {"OPENROUTER_API_KEY": "test-key"}, [self.tool])
        error = HTTPError("https://openrouter.ai/api/v1/chat/completions", 404, "", None,
                          BytesIO(b'{"error":{"message":"No endpoints found that support tool use."}}'))

        def send(url, payload, headers):
            self.assertEqual(payload["provider"], {"require_parameters": True})
            raise Blocked("Upstream HTTP 404") from error

        with patch("realbench.connectors.request", side_effect=send):
            with self.assertRaisesRegex(Blocked, "no compatible endpoint for native tool calling"):
                conversation.complete()

    def check_provider(self, provider):
        sent = []
        calls = [("one", "C-1"), ("two", "C-2")]
        native_calls = [{"id": call_id, "type": "function", "function": {
            "name": "lookup", "arguments": json.dumps({"query": query})}}
            for call_id, query in calls]
        reasoning = [{"type": "reasoning.encrypted", "data": "opaque"}]
        if provider == "anthropic":
            initial = [{"type": "text", "text": "Searching."}] + [
                {"type": "tool_use", "id": call_id, "name": "lookup", "input": {"query": query}}
                for call_id, query in calls]
            replies = [{"content": initial}, {"content": [{"type": "text", "text": "Done."}]}]
        else:
            initial = {"role": "assistant", "content": "Searching.", "tool_calls": native_calls}
            if provider == "openrouter":
                initial["reasoning_details"] = reasoning
            replies = [{"choices": [{"message": message}]} for message in
                       (initial, {"role": "assistant", "content": "Done."})]

        def send(url, payload, headers):
            sent.append(deepcopy(payload))
            return {}, json.dumps(replies.pop(0))

        credentials = {f"{provider.upper()}_API_KEY": "test-key"}
        conversation = ToolConversation(provider, "model", "Look up two records", credentials, [self.tool])
        with patch("realbench.connectors.request", side_effect=send):
            text, actual_calls, _ = conversation.complete()
            self.assertEqual(text, "Searching.")
            self.assertEqual(actual_calls, [(call_id, "lookup", {"query": query}) for call_id, query in calls])
            conversation.add_results([("one", "first"), ("two", "second")])
            self.assertEqual(conversation.complete()[:2], ("Done.", []))

        self.assertEqual(sent[0]["tools"], sent[1]["tools"])
        followup = sent[1]["messages"][1:]
        if provider == "anthropic":
            self.assertEqual(sent[0]["tools"][0]["input_schema"], self.tool["schema"])
            self.assertEqual(followup[0]["content"], initial)
            self.assertEqual(followup[1]["role"], "user")
            self.assertEqual([block["tool_use_id"] for block in followup[1]["content"]], ["one", "two"])
        else:
            self.assertEqual(sent[0]["tools"][0]["function"]["parameters"], self.tool["schema"])
            self.assertEqual(followup[0]["tool_calls"], native_calls)
            self.assertEqual([message["tool_call_id"] for message in followup[1:]], ["one", "two"])
            if provider == "openrouter":
                self.assertEqual(followup[0]["reasoning_details"], reasoning)
                self.assertEqual(sent[0]["provider"]["only"], ["test-provider"])
                self.assertTrue(sent[0]["provider"]["require_parameters"])
