from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from scripts.evaluate_retrieval import evaluate
from core.config import settings
from langchain_core.documents import Document
from services.observability import (
    metrics_snapshot, record_duration, record_retrieval_scores,
    record_token_usage, reset_metrics,
)
from rag.pipeline import RAGPipeline
from rag.splitters import SplitterFactory


class ObservabilityTests(unittest.TestCase):
    def test_stub_evaluation_reports_retrieval_citation_and_not_found_metrics(self):
        result = asyncio.run(evaluate(mode="stub"))
        self.assertEqual(result["metrics"]["retrieval_hit_rate"], 1.0)
        self.assertEqual(result["metrics"]["citation_precision"], 1.0)
        self.assertEqual(result["metrics"]["not_found_accuracy"], 1.0)
        self.assertEqual(result["metrics"]["answerable_cases"], 3)
        self.assertEqual(result["metrics"]["not_found_cases"], 1)

    def test_tuning_parameters_change_eval_chunking_and_are_reported(self):
        baseline = asyncio.run(evaluate(mode="stub"))
        tuned = asyncio.run(evaluate(mode="stub", chunk_size=100, chunk_overlap=20, top_k=2))
        strict = asyncio.run(evaluate(mode="stub", score_threshold=0.8))
        self.assertGreater(tuned["metrics"]["fixture_chunks"], baseline["metrics"]["fixture_chunks"])
        self.assertLess(strict["metrics"]["retrieval_hit_rate"], baseline["metrics"]["retrieval_hit_rate"])
        self.assertEqual(tuned["parameters"]["top_k"], 2)
        self.assertEqual(tuned["parameters"]["chunk_size"], 100)
        self.assertEqual(tuned["parameters"]["chunk_overlap"], 20)

    def test_provider_token_usage_is_aggregated_without_prompt_or_output(self):
        reset_metrics()
        handler = type("FakeUsage", (), {"usage_metadata": {
            "model": {"input_tokens": 11, "output_tokens": 7, "total_tokens": 18},
        }})()
        RAGPipeline._record_usage(handler)
        metrics = metrics_snapshot()["token_usage"]
        self.assertEqual(metrics, {"input": 11, "output": 7, "total": 18, "requests": 1})

    def test_latency_and_retrieval_score_histograms_are_aggregated(self):
        reset_metrics()
        record_duration("retrieval", 0.2)
        record_retrieval_scores([-0.1, 0.1, 0.4, 0.6, 0.9])
        metrics = metrics_snapshot()
        self.assertEqual(metrics["durations"]["retrieval"]["buckets"]["100ms_to_500ms"], 1)
        self.assertEqual(metrics["retrieval_scores"]["buckets"]["lt_0"], 1)
        self.assertEqual(metrics["retrieval_scores"]["buckets"]["ge_0_75"], 1)
        self.assertAlmostEqual(metrics["retrieval_scores"]["mean"], 0.38)

    def test_pipeline_uses_configured_chunk_size_and_overlap(self):
        pipeline = RAGPipeline.__new__(RAGPipeline)
        pipeline.splitter_factory = SplitterFactory
        source = Document(
            page_content="one two three four five six seven eight nine ten " * 8,
            metadata={"source_type": "text"},
        )
        with patch.object(settings, "CHUNK_SIZE", 80), patch.object(settings, "CHUNK_OVERLAP", 10):
            chunks = pipeline._split([source])
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(max(len(chunk.page_content) for chunk in chunks), 80)


if __name__ == "__main__":
    unittest.main()
