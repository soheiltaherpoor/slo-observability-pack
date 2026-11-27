#!/usr/bin/env python3
"""Build the Grafana dashboards in grafana/dashboards/ from Python.

Writing the JSON through a builder keeps ids, grid positions and the data
source reference consistent, and keeps diffs readable. Run `make generate`
after changing this file; CI fails if the committed JSON is out of date.

Exit codes: 0 ok, 1 files differ from disk (--check).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DATASOURCE = {"type": "prometheus", "uid": "prometheus"}
GREEN, ORANGE, RED = "green", "orange", "red"


class Dashboard:
    def __init__(self, uid: str, title: str, tags: Sequence[str]) -> None:
        self.uid = uid
        self.title = title
        self.tags = list(tags)
        self.panels: List[dict] = []
        self.variables: List[dict] = []

    def variable(self, name: str, query: str, multi: bool = False) -> None:
        var = {
            "name": name,
            "label": name,
            "type": "query",
            "datasource": DATASOURCE,
            "query": {"query": query, "refId": "var-%s" % name},
            "definition": query,
            "refresh": 2,
            "sort": 1,
            "multi": multi,
            "includeAll": multi,
            "current": {},
        }
        if multi:
            var["allValue"] = ".*"
        self.variables.append(var)

    def _panel(self, kind: str, title: str, targets: List[dict], x: int, y: int,
               w: int, h: int, unit: str, steps: Optional[List[dict]],
               extra: Optional[dict] = None) -> None:
        defaults: Dict[str, object] = {"unit": unit}
        if steps:
            defaults["thresholds"] = {"mode": "absolute", "steps": steps}
        panel = {
            "id": len(self.panels) + 1,
            "type": kind,
            "title": title,
            "datasource": DATASOURCE,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "fieldConfig": {"defaults": defaults, "overrides": []},
            "options": {},
            "targets": targets,
        }
        if extra:
            panel.update(extra)
        self.panels.append(panel)

    @staticmethod
    def _targets(queries: Sequence[Tuple[str, str]], instant: bool = False) -> List[dict]:
        out = []
        for index, (expr, legend) in enumerate(queries):
            target = {
                "refId": chr(ord("A") + index),
                "datasource": DATASOURCE,
                "expr": expr,
                "legendFormat": legend,
            }
            if instant:
                target["instant"] = True
                target["format"] = "table"
            out.append(target)
        return out

    def stat(self, title: str, expr: str, x: int, y: int, unit: str = "none",
             steps: Optional[List[dict]] = None, w: int = 4, h: int = 4) -> None:
        self._panel("stat", title, self._targets([(expr, "")]), x, y, w, h, unit, steps)

    def timeseries(self, title: str, queries: Sequence[Tuple[str, str]], x: int, y: int,
                   unit: str = "none", w: int = 12, h: int = 8) -> None:
        self._panel("timeseries", title, self._targets(queries), x, y, w, h, unit, None)

    def table(self, title: str, expr: str, x: int, y: int, unit: str = "none",
              w: int = 24, h: int = 8) -> None:
        extra = {"transformations": [{
            "id": "organize",
            "options": {"excludeByName": {"Time": True, "__name__": True}},
        }]}
        self._panel("table", title, self._targets([(expr, "")], instant=True),
                    x, y, w, h, unit, None, extra)

    def to_json(self) -> str:
        doc = {
            "uid": self.uid,
            "title": self.title,
            "tags": self.tags,
            "schemaVersion": 39,
            "version": 1,
            "editable": True,
            "graphTooltip": 1,
            "refresh": "30s",
            "time": {"from": "now-6h", "to": "now"},
            "templating": {"list": self.variables},
            "annotations": {"list": []},
            "panels": self.panels,
        }
        return json.dumps(doc, indent=2) + "\n"


def higher_is_better(good: float) -> List[dict]:
    return [{"color": RED, "value": None}, {"color": GREEN, "value": good}]


def lower_is_better(warn: float, bad: float) -> List[dict]:
    return [{"color": GREEN, "value": None}, {"color": ORANGE, "value": warn},
            {"color": RED, "value": bad}]


def slo_overview() -> Dashboard:
    d = Dashboard("slo-overview", "SLO overview", ["slo", "sre"])
    d.variable("slo", "label_values(slo:objective:ratio, slo)")
    selector = '{slo="$slo"}'
    d.stat("Objective", "slo:objective:ratio%s" % selector, 0, 0, "percentunit")
    d.stat("Error budget remaining", "slo:error_budget_remaining:ratio%s" % selector,
           4, 0, "percentunit", higher_is_better(0.25))
    d.stat("Burn rate, 5m", "slo:sli_error:ratio_rate5m%s / (1 - slo:objective:ratio%s)"
           % (selector, selector), 8, 0, "none", lower_is_better(1, 6))
    d.stat("Burn rate, 1h", "slo:sli_error:ratio_rate1h%s / (1 - slo:objective:ratio%s)"
           % (selector, selector), 12, 0, "none", lower_is_better(1, 6))
    d.stat("Error ratio, 5m", "slo:sli_error:ratio_rate5m%s" % selector, 16, 0, "percentunit")
    d.timeseries("Error ratio against the budget rate", [
        ("slo:sli_error:ratio_rate5m%s" % selector, "5m"),
        ("slo:sli_error:ratio_rate1h%s" % selector, "1h"),
        ("1 - slo:objective:ratio%s" % selector, "budget rate (burn rate 1)"),
    ], 0, 4, "percentunit", 12, 8)
    d.timeseries("Error budget remaining", [
        ("slo:error_budget_remaining:ratio%s" % selector, "remaining"),
    ], 12, 4, "percentunit", 12, 8)
    d.table("All SLOs: budget remaining", "slo:error_budget_remaining:ratio", 0, 12, "percentunit")
    return d


def haproxy_overview() -> Dashboard:
    d = Dashboard("haproxy-overview", "HAProxy backend", ["haproxy"])
    d.variable("proxy", "label_values(haproxy_backend_up, proxy)")
    sel = '{proxy="$proxy"}'
    d.stat("Backend up", "haproxy_backend_up%s" % sel, 0, 0, "none", higher_is_better(1))
    d.stat("Active servers", "haproxy_backend_active_servers%s" % sel, 4, 0, "none",
           higher_is_better(1))
    d.stat("Queued requests", "haproxy_backend_current_queue%s" % sel, 8, 0, "none",
           lower_is_better(1, 10))
    d.stat("5xx share, 5m",
           'sum(rate(haproxy_backend_http_responses_total{proxy="$proxy",code="5xx"}[5m]))'
           ' / sum(rate(haproxy_backend_http_responses_total%s[5m]))' % sel,
           12, 0, "percentunit", lower_is_better(0.001, 0.01))
    d.timeseries("Responses per second by status class", [
        ("sum by (code) (rate(haproxy_backend_http_responses_total%s[5m]))" % sel, "{{code}}"),
    ], 0, 4, "reqps")
    d.timeseries("Average response time", [
        ("haproxy_backend_response_time_average_seconds%s" % sel, "average"),
    ], 12, 4, "s")
    return d


def node_overview() -> Dashboard:
    d = Dashboard("node-overview", "Host overview", ["node"])
    d.variable("instance", "label_values(node_uname_info, instance)", multi=True)
    inst = 'instance=~"$instance"'
    d.timeseries("CPU busy", [
        ('1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle",%s}[5m]))' % inst,
         "{{instance}}"),
    ], 0, 0, "percentunit")
    d.timeseries("Memory available", [
        ("node_memory_MemAvailable_bytes{%s} / node_memory_MemTotal_bytes{%s}" % (inst, inst),
         "{{instance}}"),
    ], 12, 0, "percentunit")
    d.timeseries("Disk space free", [
        ('node_filesystem_avail_bytes{fstype!~"tmpfs|overlay|squashfs|ramfs",%s}'
         ' / node_filesystem_size_bytes{fstype!~"tmpfs|overlay|squashfs|ramfs",%s}' % (inst, inst),
         "{{instance}} {{mountpoint}}"),
    ], 0, 8, "percentunit")
    d.timeseries("Load per core", [
        ("node_load1{%s} / count by (instance) (node_cpu_seconds_total{mode=\"idle\",%s})"
         % (inst, inst), "{{instance}}"),
    ], 12, 8, "none")
    d.timeseries("Network traffic", [
        ('sum by (instance) (rate(node_network_receive_bytes_total{device!~"lo|veth.*|docker.*",%s}[5m]))'
         % inst, "{{instance}} in"),
        ('sum by (instance) (rate(node_network_transmit_bytes_total{device!~"lo|veth.*|docker.*",%s}[5m]))'
         % inst, "{{instance}} out"),
    ], 0, 16, "Bps", 24, 8)
    return d


def build_all() -> Dict[str, str]:
    dashboards = [slo_overview(), haproxy_overview(), node_overview()]
    return {"%s.json" % d.uid: d.to_json() for d in dashboards}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--output-dir", default="grafana/dashboards")
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if a file on disk differs")
    args = parser.parse_args(argv)

    out_dir = Path(args.output_dir)
    drift = False
    for name, text in sorted(build_all().items()):
        path = out_dir / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                print("%s is out of date; run: make generate" % path, file=sys.stderr)
                drift = True
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print("wrote %s" % path)
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
