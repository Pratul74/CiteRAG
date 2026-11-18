from __future__ import annotations

import contextvars
import json
import logging
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone


_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("citerag_request_id", default="-")
_lock = threading.Lock()
_counters: Counter[tuple[str, str]] = Counter()
_durations: dict[str, dict[str, float]] = {}
_scores = {
    "count": 0, "sum": 0.0, "min": None, "max": None,
    "buckets": {"lt_0": 0, "0_to_0_25": 0, "0_25_to_0_5": 0, "0_5_to_0_75": 0, "ge_0_75": 0},
}
_tokens = {"input": 0, "output": 0, "total": 0, "requests": 0}
_logger = logging.getLogger("citerag.events")
_logger.setLevel(logging.INFO)
_logger.propagate = False
if not _logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(_handler)


def current_request_id() -> str:
    return _request_id.get()


def new_request_id(_supplied: str | None) -> str:
    return str(uuid.uuid4())


def set_request_id(value: str):
    return _request_id.set(value)


def reset_request_id(token) -> None:
    _request_id.reset(token)


def emit_event(event: str, **fields) -> None:
    """Emit only whitelisted scalar telemetry fields; never pass content here."""
    allowed = {
        "request_id", "route", "method", "status_code", "duration_ms", "error_code",
        "count", "score_min", "score_max", "score_mean", "input_tokens", "output_tokens",
        "total_tokens", "document_id", "attempt", "outcome",
    }
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        "request_id": current_request_id(),
    }
    payload.update({key: value for key, value in fields.items() if key in allowed and isinstance(value, (str, int, float, type(None)))})
    _logger.info(json.dumps(payload, separators=(",", ":"), sort_keys=True))


def increment(name: str, label: str = "all", amount: int = 1) -> None:
    with _lock:
        _counters[(name, label)] += amount


def record_duration(name: str, seconds: float) -> None:
    ms = max(0.0, seconds * 1000)
    with _lock:
        metric = _durations.setdefault(name, {
            "count": 0.0, "sum_ms": 0.0, "max_ms": 0.0,
            "buckets": {"le_100ms": 0, "100ms_to_500ms": 0, "500ms_to_1s": 0, "1s_to_5s": 0, "gt_5s": 0},
        })
        metric["count"] += 1
        metric["sum_ms"] += ms
        metric["max_ms"] = max(metric["max_ms"], ms)
        if ms <= 100:
            metric["buckets"]["le_100ms"] += 1
        elif ms <= 500:
            metric["buckets"]["100ms_to_500ms"] += 1
        elif ms <= 1000:
            metric["buckets"]["500ms_to_1s"] += 1
        elif ms <= 5000:
            metric["buckets"]["1s_to_5s"] += 1
        else:
            metric["buckets"]["gt_5s"] += 1


def record_retrieval_scores(scores: list[float]) -> None:
    if not scores:
        return
    with _lock:
        _scores["count"] += len(scores)
        _scores["sum"] += sum(scores)
        _scores["min"] = min(scores) if _scores["min"] is None else min(_scores["min"], min(scores))
        _scores["max"] = max(scores) if _scores["max"] is None else max(_scores["max"], max(scores))
        for score in scores:
            bucket = (
                "lt_0" if score < 0 else
                "0_to_0_25" if score < 0.25 else
                "0_25_to_0_5" if score < 0.5 else
                "0_5_to_0_75" if score < 0.75 else
                "ge_0_75"
            )
            _scores["buckets"][bucket] += 1


def record_token_usage(input_tokens: int, output_tokens: int, total_tokens: int | None = None) -> None:
    with _lock:
        _tokens["input"] += max(0, input_tokens)
        _tokens["output"] += max(0, output_tokens)
        _tokens["total"] += max(0, total_tokens if total_tokens is not None else input_tokens + output_tokens)
        _tokens["requests"] += 1


def metrics_snapshot() -> dict:
    with _lock:
        scores = dict(_scores)
        if scores["count"]:
            scores["mean"] = scores["sum"] / scores["count"]
        else:
            scores["mean"] = None
        return {
            "counters": {f"{name}:{label}": value for (name, label), value in sorted(_counters.items())},
            "durations": {name: dict(values) for name, values in sorted(_durations.items())},
            "retrieval_scores": scores,
            "token_usage": dict(_tokens),
        }


class RequestTelemetryMiddleware:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        request_id = new_request_id(headers.get(b"x-request-id", b"").decode("latin-1"))
        scope["headers"] = [
            (key, value) for key, value in scope.get("headers", []) if key.lower() != b"x-request-id"
        ] + [(b"x-request-id", request_id.encode("ascii"))]
        context_token = set_request_id(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_context(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = list(message.get("headers", []))
                response_headers.append((b"x-request-id", request_id.encode("ascii")))
                message["headers"] = response_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_context)
        except Exception:
            increment("errors", "unhandled")
            raise
        finally:
            elapsed = time.perf_counter() - started
            route = getattr(scope.get("route"), "path", "unmatched")
            increment("requests", route)
            if status_code >= 500:
                increment("errors", "server_error")
            elif status_code == 429:
                increment("errors", "rate_limited")
            elif status_code >= 400:
                increment("errors", "client_error")
            record_duration("request", elapsed)
            emit_event(
                "http_request", request_id=request_id, route=route,
                method=scope.get("method", ""), status_code=status_code,
                duration_ms=round(elapsed * 1000, 3),
            )
            reset_request_id(context_token)


def reset_metrics() -> None:
    with _lock:
        _counters.clear()
        _durations.clear()
        _scores.update(count=0, sum=0.0, min=None, max=None)
        _scores["buckets"] = {
            "lt_0": 0, "0_to_0_25": 0, "0_25_to_0_5": 0,
            "0_5_to_0_75": 0, "ge_0_75": 0,
        }
        _tokens.update(input=0, output=0, total=0, requests=0)
