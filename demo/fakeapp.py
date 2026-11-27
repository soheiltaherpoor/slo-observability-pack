#!/usr/bin/env python3
"""Traffic simulator for the demo stack. Standard library only.

It fakes the metrics of a HAProxy backend named "web" and of an application
that exposes a request-duration histogram, and it serves /healthz for the
blackbox probe. Break it on purpose with the /control endpoint:

    curl 'http://127.0.0.1:8081/control?error_rate=0.3'    # 30% of web responses become 5xx
    curl 'http://127.0.0.1:8081/control?slow_rate=0.5'     # half of the API requests take over 500 ms
    curl 'http://127.0.0.1:8081/control?healthy=0'         # /healthz returns 503, backend reported down
    curl 'http://127.0.0.1:8081/control?error_rate=0&slow_rate=0&healthy=1'   # back to normal

The endpoint changes state on a plain GET. That is fine for a localhost demo
and exactly why this file must never run anywhere else.
"""
from __future__ import annotations

import argparse
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlparse

BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5)
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


class State:
    """Counters and knobs. All access goes through the lock."""

    def __init__(self, rng: Optional[random.Random] = None) -> None:
        self.lock = threading.Lock()
        self.rng = rng or random.Random()
        self.error_rate = 0.0
        self.slow_rate = 0.0
        self.rps = 20
        self.healthy = True
        self.responses: Dict[str, int] = {"2xx": 0, "5xx": 0}
        self.bucket_counts: List[int] = [0] * len(BUCKETS)
        self.latency_count = 0
        self.latency_sum = 0.0

    def tick(self) -> None:
        """Simulate one second of traffic."""
        with self.lock:
            for _ in range(self.rps):
                code = "5xx" if self.rng.random() < self.error_rate else "2xx"
                self.responses[code] += 1
                if self.rng.random() < self.slow_rate:
                    latency = self.rng.uniform(0.6, 2.0)
                else:
                    latency = self.rng.uniform(0.01, 0.4)
                self.latency_count += 1
                self.latency_sum += latency
                for index, bound in enumerate(BUCKETS):
                    if latency <= bound:
                        self.bucket_counts[index] += 1
                        break

    def snapshot(self) -> Dict[str, object]:
        with self.lock:
            return {
                "error_rate": self.error_rate,
                "slow_rate": self.slow_rate,
                "rps": self.rps,
                "healthy": self.healthy,
            }


def render_metrics(state: State) -> str:
    with state.lock:
        lines = [
            "# HELP haproxy_backend_up 1 if the backend has a healthy server.",
            "# TYPE haproxy_backend_up gauge",
            'haproxy_backend_up{proxy="web"} %d' % (1 if state.healthy else 0),
            "# HELP haproxy_backend_active_servers Active servers in the backend.",
            "# TYPE haproxy_backend_active_servers gauge",
            'haproxy_backend_active_servers{proxy="web"} %d' % (2 if state.healthy else 0),
            "# HELP haproxy_backend_current_queue Requests waiting for a server.",
            "# TYPE haproxy_backend_current_queue gauge",
            'haproxy_backend_current_queue{proxy="web"} 0',
            "# HELP haproxy_backend_http_responses_total HTTP responses by status class.",
            "# TYPE haproxy_backend_http_responses_total counter",
        ]
        for code in ("2xx", "5xx"):
            lines.append(
                'haproxy_backend_http_responses_total{proxy="web",code="%s"} %d'
                % (code, state.responses[code])
            )
        lines += [
            "# HELP http_request_duration_seconds API request duration.",
            "# TYPE http_request_duration_seconds histogram",
        ]
        cumulative = 0
        for bound, count in zip(BUCKETS, state.bucket_counts):
            cumulative += count
            lines.append('http_request_duration_seconds_bucket{le="%g"} %d' % (bound, cumulative))
        lines.append('http_request_duration_seconds_bucket{le="+Inf"} %d' % state.latency_count)
        lines.append("http_request_duration_seconds_sum %.6f" % state.latency_sum)
        lines.append("http_request_duration_seconds_count %d" % state.latency_count)
    return "\n".join(lines) + "\n"


def apply_control(state: State, query: Dict[str, List[str]]) -> Dict[str, object]:
    """Apply ?error_rate=&slow_rate=&rps=&healthy=. Raises ValueError on bad input."""
    updates: Dict[str, object] = {}
    for key, values in query.items():
        value = values[-1]
        if key in ("error_rate", "slow_rate"):
            number = float(value)
            if not 0.0 <= number <= 1.0:
                raise ValueError("%s must be between 0 and 1" % key)
            updates[key] = number
        elif key == "rps":
            number_i = int(value)
            if not 0 <= number_i <= 1000:
                raise ValueError("rps must be between 0 and 1000")
            updates[key] = number_i
        elif key == "healthy":
            if value not in ("0", "1"):
                raise ValueError("healthy must be 0 or 1")
            updates[key] = value == "1"
        else:
            raise ValueError("unknown parameter %r" % key)
    with state.lock:
        for key, value in updates.items():
            setattr(state, key, value)
    return state.snapshot()


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: str, content_type: str = CONTENT_TYPE) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - name fixed by BaseHTTPRequestHandler
            url = urlparse(self.path)
            if url.path == "/metrics":
                self._send(200, render_metrics(state))
            elif url.path == "/healthz":
                ok = state.snapshot()["healthy"]
                self._send(200 if ok else 503, "ok\n" if ok else "unhealthy\n")
            elif url.path == "/control":
                try:
                    result = apply_control(state, parse_qs(url.query))
                except ValueError as exc:
                    self._send(400, json.dumps({"error": str(exc)}) + "\n", "application/json")
                    return
                self._send(200, json.dumps(result) + "\n", "application/json")
            else:
                self._send(404, "not found\n")

        def log_message(self, *args) -> None:  # keep the container log quiet
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--host", default="0.0.0.0")  # inside the container; compose binds it to 127.0.0.1
    parser.add_argument("--port", type=int, default=8081)
    args = parser.parse_args()

    state = State()

    def ticker() -> None:
        while True:
            time.sleep(1)
            state.tick()

    threading.Thread(target=ticker, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    print("fakeapp listening on %s:%d" % (args.host, args.port), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
