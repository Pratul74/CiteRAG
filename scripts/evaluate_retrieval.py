from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from core.config import settings


@dataclass(frozen=True)
class Fixture:
    source: str
    text: str


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    question: str
    expected_source: str | None


_EVALUATION_ROOT = Path(__file__).resolve().parents[1] / "evaluation"
FIXTURES = tuple(
    Fixture(path.name, path.read_text(encoding="utf-8"))
    for path in sorted((_EVALUATION_ROOT / "fixtures").glob("*.txt"))
)
CASES = tuple(EvalCase(**row) for row in json.loads(
    (_EVALUATION_ROOT / "cases.json").read_text(encoding="utf-8")
))

_STOP_WORDS = {
    "a", "an", "and", "are", "at", "does", "do", "each", "for", "has", "how",
    "in", "is", "many", "most", "of", "the", "to", "what", "which", "with",
}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {word[:-1] if len(word) > 4 and word.endswith("s") else word for word in words if word not in _STOP_WORDS}


def _chunks(chunk_size: int, chunk_overlap: int) -> list[dict]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    chunks = []
    for fixture in FIXTURES:
        for index, doc in enumerate(splitter.split_documents([
            Document(page_content=fixture.text, metadata={"source": fixture.source}),
        ])):
            chunks.append({"source": fixture.source, "index": index, "text": doc.page_content})
    return chunks


async def evaluate(
    *,
    mode: str = "stub",
    top_k: int | None = None,
    score_threshold: float | None = None,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> dict:
    if mode not in {"stub", "real"}:
        raise ValueError("mode must be 'stub' or 'real'")
    k = top_k or settings.RETRIEVAL_TOP_K
    threshold = settings.RETRIEVAL_SCORE_THRESHOLD if score_threshold is None else score_threshold
    size = chunk_size or settings.CHUNK_SIZE
    overlap = chunk_overlap if chunk_overlap is not None else (
        settings.CHUNK_OVERLAP if settings.CHUNK_OVERLAP is not None else 100
    )
    if not -1 <= threshold <= 1 or not 0 <= overlap < size:
        raise ValueError("score threshold must be within [-1, 1] and overlap must be less than chunk size")

    chunks = _chunks(size, overlap)
    if mode == "real":
        from rag.embeddings import MistralEmbedding

        embedder = MistralEmbedding()
        vectors = await embedder.aembed_batch([item["text"] for item in chunks] + [case.question for case in CASES])
        chunk_vectors = vectors[:len(chunks)]
        query_vectors = vectors[len(chunks):]
    else:
        chunk_terms = [_tokens(item["text"]) for item in chunks]
        query_vectors = [_tokens(case.question) for case in CASES]

    rows = []
    hits = 0
    answerable_count = 0
    emitted = 0
    correct_citations = 0
    not_found_correct = 0
    not_found_count = 0

    for case_index, case in enumerate(CASES):
        ranked = []
        if mode == "real":
            query_vector = query_vectors[case_index]
            query_norm = math.sqrt(sum(value * value for value in query_vector)) or 1.0
            for chunk, vector in zip(chunks, chunk_vectors):
                vector_norm = math.sqrt(sum(value * value for value in vector)) or 1.0
                score = sum(a * b for a, b in zip(query_vector, vector)) / (query_norm * vector_norm)
                ranked.append((score, chunk))
        else:
            query_terms = query_vectors[case_index]
            for chunk, terms in zip(chunks, chunk_terms):
                recall = len(query_terms & terms) / max(1, len(query_terms))
                ranked.append((2 * recall - 1, chunk))
        ranked.sort(key=lambda item: (-item[0], item[1]["source"], item[1]["index"]))
        selected = [(score, chunk) for score, chunk in ranked if score >= threshold][:k]
        predicted_source = selected[0][1]["source"] if selected else None
        predicted_found = predicted_source is not None
        retrieval_hit = None
        if case.expected_source is not None:
            answerable_count += 1
            retrieval_hit = any(chunk["source"] == case.expected_source for _, chunk in selected)
            hits += int(retrieval_hit)
        else:
            not_found_count += 1
            not_found_correct += int(not predicted_found)
        if predicted_found:
            emitted += 1
            correct_citations += int(predicted_source == case.expected_source)
        rows.append({
            "case_id": case.case_id,
            "predicted_found": predicted_found,
            "retrieval_hit": retrieval_hit,
            "cited_source": predicted_source,
            "top_score": round(selected[0][0], 4) if selected else None,
        })

    return {
        "mode": mode,
        "parameters": {
            "top_k": k, "score_threshold": threshold,
            "chunk_size": size, "chunk_overlap": overlap,
        },
        "metrics": {
            "retrieval_hit_rate": hits / answerable_count if answerable_count else None,
            "citation_precision": correct_citations / emitted if emitted else None,
            "not_found_accuracy": not_found_correct / not_found_count if not_found_count else None,
            "answerable_cases": answerable_count,
            "not_found_cases": not_found_count,
            "fixture_chunks": len(chunks),
        },
        "cases": rows,
        "citation_precision_note": "The harness treats the top-ranked result as the single citation; it does not call an LLM.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("stub", "real"), default="stub")
    parser.add_argument("--top-k", type=int)
    parser.add_argument("--score-threshold", type=float)
    parser.add_argument("--chunk-size", type=int)
    parser.add_argument("--chunk-overlap", type=int)
    args = parser.parse_args()
    result = asyncio.run(evaluate(
        mode=args.mode, top_k=args.top_k, score_threshold=args.score_threshold,
        chunk_size=args.chunk_size, chunk_overlap=args.chunk_overlap,
    ))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
