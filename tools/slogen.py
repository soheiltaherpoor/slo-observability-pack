#!/usr/bin/env python3
"""Generate Prometheus recording rules and burn-rate alerts from a small SLO spec.

The spec lists SLOs with an objective and an error query. For every SLO the tool
writes one recording rule per window and four multi-window, multi-burn-rate
alerts (the scheme from the Google SRE Workbook), plus an error-budget gauge.

Exit codes: 0 ok, 1 generated file differs from disk (--check), 2 bad spec or usage.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only without PyYAML
    sys.exit("slogen needs PyYAML: pip install -r requirements.txt")

PLACEHOLDER = "$WINDOW"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SERVICE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
DURATION_RE = re.compile(r"^(\d+)([smhd])$")
UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
SPEC_KEYS = {
    "name", "service", "objective", "errors", "total", "error_ratio",
    "description", "runbook_url",
}


class SpecError(Exception):
    """The spec is invalid. ``problems`` holds one message per problem."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class Tier:
    key: str
    alert: str
    severity: str
    burn: float
    long: str
    short: str


@dataclass(frozen=True)
class Profile:
    name: str
    tiers: Tuple[Tier, ...]
    budget_window: str
    budget_interval: str


PROFILES: Dict[str, Profile] = {
    # Real windows: budget over 30 days, 2% / 5% / 10% / 10% of it burned per tier.
    "standard": Profile(
        name="standard",
        tiers=(
            Tier("page_fast", "SLOBurnPageFast", "page", 14.4, "1h", "5m"),
            Tier("page_slow", "SLOBurnPageSlow", "page", 6.0, "6h", "30m"),
            Tier("ticket_fast", "SLOBurnTicketFast", "ticket", 3.0, "1d", "2h"),
            Tier("ticket_slow", "SLOBurnTicketSlow", "ticket", 1.0, "3d", "6h"),
        ),
        budget_window="30d",
        budget_interval="5m",
    ),
    # Compressed windows so the demo reacts in about a minute. Same burn rates.
    "demo": Profile(
        name="demo",
        tiers=(
            Tier("page_fast", "SLOBurnPageFast", "page", 14.4, "5m", "1m"),
            Tier("page_slow", "SLOBurnPageSlow", "page", 6.0, "15m", "3m"),
            Tier("ticket_fast", "SLOBurnTicketFast", "ticket", 3.0, "30m", "5m"),
            Tier("ticket_slow", "SLOBurnTicketSlow", "ticket", 1.0, "1h", "10m"),
        ),
        budget_window="1h",
        budget_interval="15s",
    ),
}


@dataclass(frozen=True)
class SLO:
    name: str
    service: str
    objective: float
    errors: Optional[str] = None
    total: Optional[str] = None
    error_ratio: Optional[str] = None
    description: str = ""
    runbook_url: str = ""


def duration_seconds(value: str) -> int:
    match = DURATION_RE.match(value)
    if not match:
        raise ValueError("bad duration %r" % value)
    return int(match.group(1)) * UNIT_SECONDS[match.group(2)]


def _dec(value: float) -> Decimal:
    return Decimal(repr(value))


def _plain(value: Decimal) -> str:
    """Decimal without exponent or trailing zeros, e.g. 0.0144 or 99.9."""
    text = format(value.normalize(), "f")
    return text


def parse_spec(data: object) -> List[SLO]:
    problems: List[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("slos"), list) or not data["slos"]:
        raise SpecError(["spec must be a mapping with a non-empty 'slos' list"])

    slos: List[SLO] = []
    seen = set()
    for index, raw in enumerate(data["slos"]):
        where = "slos[%d]" % index
        if not isinstance(raw, dict):
            problems.append("%s: must be a mapping" % where)
            continue
        name = raw.get("name")
        if isinstance(name, str):
            where = "slo %r" % name
        unknown = sorted(set(raw) - SPEC_KEYS)
        if unknown:
            problems.append("%s: unknown key(s): %s" % (where, ", ".join(unknown)))
        if not isinstance(name, str) or not NAME_RE.match(name):
            problems.append("%s: name must match %s" % (where, NAME_RE.pattern))
        elif name in seen:
            problems.append("%s: duplicate name" % where)
        else:
            seen.add(name)
        service = raw.get("service")
        if not isinstance(service, str) or not SERVICE_RE.match(service):
            problems.append("%s: service must match %s" % (where, SERVICE_RE.pattern))
        objective = raw.get("objective")
        if (
            isinstance(objective, bool)
            or not isinstance(objective, (int, float))
            or not 0 < objective < 1
        ):
            problems.append("%s: objective must be a number between 0 and 1 (exclusive)" % where)

        errors, total, ratio = raw.get("errors"), raw.get("total"), raw.get("error_ratio")
        if ratio is not None and (errors is not None or total is not None):
            problems.append("%s: use either error_ratio or errors+total, not both" % where)
        elif ratio is None and (errors is None or total is None):
            problems.append("%s: give error_ratio, or both errors and total" % where)
        for key, expr in (("errors", errors), ("total", total), ("error_ratio", ratio)):
            if expr is None:
                continue
            if not isinstance(expr, str) or not expr.strip():
                problems.append("%s: %s must be a non-empty string" % (where, key))
            elif PLACEHOLDER not in expr:
                problems.append("%s: %s must contain %s" % (where, key, PLACEHOLDER))

        url = raw.get("runbook_url", "")
        if url and (not isinstance(url, str) or not re.match(r"^https?://", url)):
            problems.append("%s: runbook_url must start with http:// or https://" % where)
        description = raw.get("description", "")
        if not isinstance(description, str):
            problems.append("%s: description must be a string" % where)

        if not problems:
            slos.append(
                SLO(
                    name=name,
                    service=service,
                    objective=float(objective),
                    errors=errors.strip() if errors else None,
                    total=total.strip() if total else None,
                    error_ratio=ratio.strip() if ratio else None,
                    description=description.strip(),
                    runbook_url=url or "",
                )
            )
    if problems:
        raise SpecError(problems)
    return slos


def load_spec(path: Path) -> List[SLO]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SpecError(["%s: not valid YAML: %s" % (path, exc)])
    return parse_spec(data)


def error_ratio_expr(slo: SLO, window: str) -> str:
    if slo.error_ratio:
        return slo.error_ratio.replace(PLACEHOLDER, window)
    errors = slo.errors.replace(PLACEHOLDER, window)
    total = slo.total.replace(PLACEHOLDER, window)
    # "or vector(0)": a counter that has never been incremented is a zero, not a gap.
    return "((%s) or vector(0)) / (%s)" % (errors, total)


def budget_rate(slo: SLO) -> Decimal:
    return Decimal(1) - _dec(slo.objective)


def threshold(slo: SLO, burn: float) -> str:
    return _plain(_dec(burn) * budget_rate(slo))


def record_name(window: str) -> str:
    return "slo:sli_error:ratio_rate%s" % window


def tier_windows(profile: Profile) -> List[str]:
    windows = {w for tier in profile.tiers for w in (tier.long, tier.short)}
    return sorted(windows, key=duration_seconds)


def _q(value: str) -> str:
    return json.dumps(value)


def _labels(lines: List[str], indent: str, labels: Sequence[Tuple[str, str]]) -> None:
    lines.append("%slabels:" % indent)
    for key, value in labels:
        lines.append("%s  %s: %s" % (indent, key, _q(value)))


def _record(lines: List[str], name: str, expr: str, slo: SLO) -> None:
    lines.append("      - record: %s" % name)
    lines.append("        expr: %s" % _q(expr))
    _labels(lines, "        ", [("slo", slo.name), ("service", slo.service)])


def build(slos: Sequence[SLO], profile: Profile, source: str) -> str:
    lines = [
        "# Generated by tools/slogen.py from %s (profile: %s)." % (source, profile.name),
        "# Do not edit by hand; change the spec and run: make generate",
        "groups:",
    ]
    windows = tier_windows(profile)

    for slo in slos:
        lines.append("  - name: slo-%s" % slo.name)
        lines.append("    rules:")
        for window in windows:
            _record(lines, record_name(window), error_ratio_expr(slo, window), slo)
        pct = _plain(_dec(slo.objective) * 100)
        for tier in profile.tiers:
            limit = threshold(slo, tier.burn)
            selector = '{slo="%s"}' % slo.name
            expr = "%s%s > %s and %s%s > %s" % (
                record_name(tier.long), selector, limit,
                record_name(tier.short), selector, limit,
            )
            lines.append("      - alert: %s" % tier.alert)
            lines.append("        expr: %s" % _q(expr))
            _labels(lines, "        ", [("severity", tier.severity)])
            lines.append("        annotations:")
            lines.append("          summary: %s" % _q(
                "SLO %s: burning error budget %gx too fast (%s/%s windows)"
                % (slo.name, tier.burn, tier.long, tier.short)))
            lines.append("          description: %s" % _q(
                "Error ratio over %s and %s is above %gx the rate the %s%% objective allows for service %s."
                % (tier.long, tier.short, tier.burn, pct, slo.service)))
            if slo.runbook_url:
                lines.append("          runbook_url: %s" % _q(slo.runbook_url))

    lines.append("  - name: slo-error-budget")
    lines.append("    interval: %s" % profile.budget_interval)
    lines.append("    rules:")
    for slo in slos:
        if profile.budget_window not in windows:
            _record(lines, record_name(profile.budget_window),
                    error_ratio_expr(slo, profile.budget_window), slo)
        remaining = "1 - (%s{slo=\"%s\"} / %s)" % (
            record_name(profile.budget_window), slo.name, _plain(budget_rate(slo)))
        _record(lines, "slo:error_budget_remaining:ratio", remaining, slo)
        _record(lines, "slo:objective:ratio", "vector(%s)" % _plain(_dec(slo.objective)), slo)
    return "\n".join(lines) + "\n"


def generate(spec_path: Path, profile_name: str, source_label: Optional[str] = None) -> str:
    profile = PROFILES[profile_name]
    label = source_label or Path(spec_path).as_posix()
    return build(load_spec(Path(spec_path)), profile, label)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--spec", required=True, help="path to the SLO spec (YAML)")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="standard")
    parser.add_argument("--output", required=True, help="rules file to write")
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if the file on disk differs")
    args = parser.parse_args(argv)

    try:
        text = generate(Path(args.spec), args.profile, args.spec)
    except SpecError as exc:
        for problem in exc.problems:
            print("error: %s" % problem, file=sys.stderr)
        return 2
    except OSError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    out = Path(args.output)
    if args.check:
        current = out.read_text(encoding="utf-8") if out.exists() else None
        if current != text:
            print("%s is out of date; run: make generate" % args.output, file=sys.stderr)
            return 1
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print("wrote %s" % args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
