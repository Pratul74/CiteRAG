from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from core.config import settings
from rag.pipeline import RAGPipeline
from schemas import StructuredAnswer
from services.ask_errors import AskRateLimited, AskTimeout, AskUpstreamFailure, InvalidModelOutput


class FakeChain:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    async def ainvoke(self, payload, config=None):
        self.calls.append(payload)
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        if callable(output):
            return await output()
        return output


class TemporaryProviderError(Exception):
    status_code = 503


class ProviderRateLimitError(Exception):
    status_code = 429


class LLMFailureTests(unittest.TestCase):
    def setUp(self):
        self.pipeline = RAGPipeline.__new__(RAGPipeline)

    def test_transient_provider_error_retries_within_attempt_limit(self):
        chain = FakeChain([TemporaryProviderError(), {
            "found": True,
            "summary": "Supported summary.",
            "points": [{"heading": "Evidence", "detail": "Supported detail.", "source_ids": [1]}],
        }])
        with patch.object(settings, "LLM_MAX_ATTEMPTS", 3), \
                patch.object(settings, "LLM_RETRY_BASE_DELAY_SECONDS", 0):
            answer = asyncio.run(self.pipeline._invoke_structured(chain, {"question": "q"}))
        self.assertIsInstance(answer, StructuredAnswer)
        self.assertEqual(len(chain.calls), 2)

    def test_provider_failure_after_retries_maps_to_safe_error(self):
        chain = FakeChain([ProviderRateLimitError() for _ in range(3)])
        with patch.object(settings, "LLM_MAX_ATTEMPTS", 3), \
                patch.object(settings, "LLM_RETRY_BASE_DELAY_SECONDS", 0), \
                self.assertRaises(AskRateLimited):
            asyncio.run(self.pipeline._invoke_structured(chain, {}))
        self.assertEqual(len(chain.calls), 3)

    def test_provider_timeout_maps_to_safe_error(self):
        async def too_slow():
            await asyncio.sleep(0.05)

        chain = FakeChain([too_slow])
        with patch.object(settings, "LLM_CALL_TIMEOUT_SECONDS", 0.001), \
                patch.object(settings, "LLM_MAX_ATTEMPTS", 1), \
                self.assertRaises(AskTimeout):
            asyncio.run(self.pipeline._invoke_structured(chain, {}))

    def test_transient_timeout_retries_then_succeeds(self):
        async def too_slow_once():
            await asyncio.sleep(0.05)

        chain = FakeChain([too_slow_once, {
            "found": False, "summary": "", "points": [],
        }])
        with patch.object(settings, "LLM_CALL_TIMEOUT_SECONDS", 0.001), \
                patch.object(settings, "LLM_MAX_ATTEMPTS", 2), \
                patch.object(settings, "LLM_RETRY_BASE_DELAY_SECONDS", 0):
            answer = asyncio.run(self.pipeline._invoke_structured(chain, {}))
        self.assertFalse(answer.found)
        self.assertEqual(len(chain.calls), 2)

    def test_invalid_structured_output_gets_one_repair_attempt(self):
        invalid = {"found": "yes", "summary": "bad", "points": []}
        valid = {"found": False, "summary": "", "points": []}
        chain = FakeChain([invalid, valid])
        with patch.object(settings, "LLM_MAX_ATTEMPTS", 1):
            answer = asyncio.run(self.pipeline._invoke_structured(chain, {"question": "q"}))
        self.assertFalse(answer.found)
        self.assertEqual(len(chain.calls), 2)
        self.assertIn("did not match", chain.calls[1]["repair_guidance"])

    def test_repeated_invalid_output_returns_typed_error(self):
        chain = FakeChain([
            {"found": "yes", "summary": "bad", "points": []},
            {"found": "still invalid", "summary": "bad", "points": []},
        ])
        with patch.object(settings, "LLM_MAX_ATTEMPTS", 1), \
                self.assertRaises(InvalidModelOutput):
            asyncio.run(self.pipeline._invoke_structured(chain, {}))
        self.assertEqual(len(chain.calls), 2)

    def test_non_transient_provider_error_is_not_retried(self):
        chain = FakeChain([ValueError("provider diagnostics")])
        with patch.object(settings, "LLM_MAX_ATTEMPTS", 3), \
                self.assertRaises(AskUpstreamFailure):
            asyncio.run(self.pipeline._invoke_structured(chain, {}))
        self.assertEqual(len(chain.calls), 1)


if __name__ == "__main__":
    unittest.main()
