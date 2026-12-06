"""Provider model catalog coverage without credentials or network calls."""

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from realbench.connectors import Blocked, list_models


class CatalogTests(unittest.TestCase):
    def respond(self, rows, **metadata):
        return {}, json.dumps({"data": rows, **metadata})

    def test_openai_filters_specialized_models_and_keeps_chat_models(self):
        rows = [{"id": name} for name in
                ("gpt-4.1-mini", "gpt-6-luna", "gpt-4o-mini-transcribe", "text-embedding-3-small")]
        with patch("realbench.connectors.request", return_value=self.respond(rows)) as call:
            models = list_models("openai", {"OPENAI_API_KEY": "test-key"})
        self.assertEqual(call.call_args.args[0], "https://api.openai.com/v1/models")
        self.assertEqual([model["id"] for model in models], ["gpt-4.1-mini", "gpt-6-luna"])

    @patch.dict("os.environ", {"OPENROUTER_UPSTREAM": "openai"})
    def test_router_catalog_uses_the_same_pinned_provider(self):
        rows = [{"id": "openai/gpt-4.1-mini", "name": "GPT-4.1 Mini"},
                {"id": "openai/gpt-4.1-mini:batch"}]
        with patch("realbench.connectors.request", return_value=self.respond(rows)) as call:
            models = list_models("openrouter", {"OPENROUTER_API_KEY": "test-key"})
        params = parse_qs(urlsplit(call.call_args.args[0]).query)
        self.assertEqual(params["providers"], ["openai"])
        self.assertEqual(models, [{"id": "openai/gpt-4.1-mini",
                                   "label": "GPT-4.1 Mini · openai/gpt-4.1-mini"}])

    @patch.dict("os.environ", {"OPENROUTER_UPSTREAM": ""})
    def test_router_catalog_needs_no_upstream_setting(self):
        rows = [{"id": "vendor/new-model"}]
        with patch("realbench.connectors.request", return_value=self.respond(rows)) as call:
            models = list_models("openrouter", {"OPENROUTER_API_KEY": "test-key"})
        params = parse_qs(urlsplit(call.call_args.args[0]).query)
        self.assertNotIn("providers", params)
        self.assertEqual(models[0]["id"], "vendor/new-model")

    def test_anthropic_follows_model_catalog_pagination(self):
        first = self.respond([{"id": "claude-a", "display_name": "A"}], has_more=True, last_id="claude-a")
        second = self.respond([{"id": "claude-b", "display_name": "B"}], has_more=False)
        with patch("realbench.connectors.request", side_effect=[first, second]) as call:
            models = list_models("anthropic", {"ANTHROPIC_API_KEY": "test-key"})
        self.assertIn("after_id=claude-a", call.call_args.args[0])
        self.assertEqual([model["id"] for model in models], ["claude-a", "claude-b"])

    def test_models_are_newest_first_and_undated_last(self):
        rows = [{"id": "gpt-4.1-mini", "created": 1744588800},
                {"id": "gpt-6-luna", "created": 1792800000},
                {"id": "gpt-5.4-no-date"}]
        with patch("realbench.connectors.request", return_value=self.respond(rows)):
            models = list_models("openai", {"OPENAI_API_KEY": "test-key"})
        self.assertEqual([model["id"] for model in models],
                         ["gpt-6-luna", "gpt-4.1-mini", "gpt-5.4-no-date"])
        self.assertEqual(models[1]["release_date"], "2025-04-14")
        self.assertNotIn("release_date", models[2])

    def test_missing_key_does_not_call_provider(self):
        with patch("realbench.connectors.request") as call:
            with self.assertRaisesRegex(Blocked, "OPENAI_API_KEY is missing"):
                list_models("openai", {})
        call.assert_not_called()
