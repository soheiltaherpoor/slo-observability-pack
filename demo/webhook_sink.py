#!/usr/bin/env python3
"""Stand-in for a pager or chat bridge: print every alert Alertmanager sends.

One line per alert, easy to grep:
    ALERT status=firing alertname=SLOBurnPageFast severity=page slo=web-availability summary=...
"""
from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Dict, List


def format_alert(alert: Dict[str, object]) -> str:
    labels = alert.get("labels") or {}
    annotations = alert.get("annotations") or {}
    return "ALERT status=%s alertname=%s severity=%s slo=%s summary=%s" % (
        alert.get("status", "?"),
        labels.get("alertname", "?"),
        labels.get("severity", "?"),
        labels.get("slo", "-"),
        annotations.get("summary", ""),
    )


def format_payload(payload: Dict[str, object]) -> List[str]:
    alerts = payload.get("alerts")
    if not isinstance(alerts, list):
        return []
    return [format_alert(a) for a in alerts if isinstance(a, dict)]


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - name fixed by BaseHTTPRequestHandler
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            payload = {}
        for line in format_payload(payload if isinstance(payload, dict) else {}):
            print(line, flush=True)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--host", default="0.0.0.0")  # inside the container
    parser.add_argument("--port", type=int, default=9099)
    args = parser.parse_args()
    print("webhook sink listening on %s:%d" % (args.host, args.port), flush=True)
    HTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
