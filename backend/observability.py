"""
Observability: structured logging and metrics.

- Every request is logged as one JSON line: request id, method, route, status,
  duration and user. JSON logs are easy to search in tools like CloudWatch,
  Splunk or the ELK stack.
- Every response carries an X-Request-ID header, so a user's error report can be
  matched to the exact log line.
- In-memory counters and latency figures are exposed at /api/metrics, as JSON or
  in Prometheus text format (?format=prometheus) for Grafana dashboards.
- Unexpected errors are caught, logged with the request id, and returned as a
  clean JSON 500 response instead of a crash page (graceful failure).
"""

import json
import logging
import sys
import threading
import time
import uuid
from collections import Counter, deque

from flask import g, jsonify, request

logger = logging.getLogger("ticket_app")

_lock = threading.Lock()
_requests = Counter()            # (method, route, status) -> count
_latencies = deque(maxlen=2000)  # most recent request durations in ms
_events = Counter()              # business events: tickets_created, agent_runs, ...
_started = time.time()


class JsonFormatter(logging.Formatter):
    def format(self, record):
        entry = {"time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname,
                 "message": record.getMessage()}
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def setup_logging(level=logging.INFO):
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False


def log(message: str, **fields):
    logger.info(message, extra={"fields": fields})


def record_event(name: str, amount: int = 1):
    with _lock:
        _events[name] += amount


def init_app(app):
    setup_logging()

    @app.before_request
    def start_timer():
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        g.started = time.perf_counter()

    @app.after_request
    def log_request(response):
        duration_ms = round((time.perf_counter() - g.get("started", time.perf_counter())) * 1000, 1)
        route = request.url_rule.rule if request.url_rule else "unmatched"
        with _lock:
            _requests[(request.method, route, response.status_code)] += 1
            _latencies.append(duration_ms)
        user = g.get("user")
        log("request", request_id=g.get("request_id"), method=request.method, route=route,
            status=response.status_code, duration_ms=duration_ms,
            user=user["email"] if user else None)
        response.headers["X-Request-ID"] = g.get("request_id", "")
        return response

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc):
        from werkzeug.exceptions import HTTPException
        if isinstance(exc, HTTPException):          # 404, 405 etc. keep their normal status
            return jsonify({"error": exc.description}), exc.code
        logger.error("unhandled_error", exc_info=exc,
                     extra={"fields": {"request_id": g.get("request_id"), "route": request.path}})
        record_event("errors")
        return jsonify({"error": "Something went wrong on our side. Please try again.",
                        "request_id": g.get("request_id")}), 500


def _percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))]


def snapshot() -> dict:
    with _lock:
        latencies = list(_latencies)
        by_status = Counter()
        for (_, _, status), count in _requests.items():
            by_status[f"{status // 100}xx"] += count
        return {
            "uptime_seconds": round(time.time() - _started),
            "requests_total": sum(_requests.values()),
            "requests_by_status_class": dict(by_status),
            "requests_by_route": [{"method": m, "route": r, "status": s, "count": c}
                                  for (m, r, s), c in sorted(_requests.items())],
            "latency_ms": {"avg": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
                           "p95": _percentile(latencies, 95), "max": max(latencies, default=0.0)},
            "events": dict(_events),
        }


def prometheus_text() -> str:
    data = snapshot()
    lines = ["# TYPE http_requests_total counter"]
    for row in data["requests_by_route"]:
        lines.append(f'http_requests_total{{method="{row["method"]}",route="{row["route"]}",'
                     f'status="{row["status"]}"}} {row["count"]}')
    lines += ["# TYPE http_request_latency_ms gauge",
              f'http_request_latency_ms{{stat="avg"}} {data["latency_ms"]["avg"]}',
              f'http_request_latency_ms{{stat="p95"}} {data["latency_ms"]["p95"]}',
              "# TYPE app_events_total counter"]
    lines += [f'app_events_total{{event="{name}"}} {count}' for name, count in sorted(data["events"].items())]
    return "\n".join(lines) + "\n"


def reset():
    """Used by tests."""
    with _lock:
        _requests.clear()
        _latencies.clear()
        _events.clear()
