# slo-observability-pack

[![CI](https://github.com/soheiltaherpoor/slo-observability-pack/actions/workflows/ci.yml/badge.svg)](https://github.com/soheiltaherpoor/slo-observability-pack/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Write an SLO in five lines of YAML, get tested multi-window burn-rate alerts for Prometheus. Includes probe, HAProxy, host and MySQL alert rules, Grafana dashboards, and a one-command demo that breaks a fake service and shows the page arriving.

## Why

Most alert rules fire on a threshold ("5xx above 1% for 5 minutes"). They page on blips that cost no budget and stay silent during a slow leak that quietly burns the month. Burn-rate alerts on an SLO fix both, but the rules are tedious to write by hand: seven windows, four thresholds, a budget gauge, per service. Written by hand they drift, and nobody notices until a page does not fire.

So here the rules are generated from a short spec, and the generated rules are unit-tested with `promtool`: an outage pages, a recovered outage stops paging, a slow leak opens a ticket instead.

## Contents

| Path | What it is |
| --- | --- |
| `slo/slos.yaml` | Example SLO spec: HAProxy availability, application latency, blackbox probe |
| `tools/slogen.py` | Spec to recording rules, burn-rate alerts and an error-budget gauge |
| `rules/generated/slo.rules.yml` | Its output for the example spec (committed, checked for drift in CI) |
| `rules/*.rules.yml` | Hand-written alerts: blackbox and TLS expiry, HAProxy, node, MySQL |
| `tools/dashboards.py`, `grafana/` | Grafana dashboards (SLO overview, HAProxy, host) and provisioning |
| `prometheus/` | Example Prometheus, Alertmanager and blackbox exporter configs |
| `demo/` | Docker Compose stack with a traffic simulator you can break |
| `tests/` | `promtool` rule tests, Python unit tests, an end-to-end smoke test |

## Try it

Needs Docker with Compose. Ports are bound to `127.0.0.1`.

```sh
make demo
# Prometheus http://127.0.0.1:9090   Grafana http://127.0.0.1:3000   Alertmanager http://127.0.0.1:9093

# Break the fake web backend: 30% of its responses become 5xx.
curl 'http://127.0.0.1:8081/control?error_rate=0.3'

# Within about a minute the page reaches the webhook sink.
docker compose -f demo/docker-compose.yml logs -f webhook-sink
```

```text
ALERT status=firing alertname=SLOBurnPageFast severity=page slo=web-availability summary=SLO web-availability: burning error budget 14.4x too fast (5m/1m windows)
```

(Illustrative; timing varies.) Put it back with `curl 'http://127.0.0.1:8081/control?error_rate=0'`, and stop everything with `make demo-down`. Other knobs: `slow_rate` makes API requests exceed 500 ms, `healthy=0` fails the health endpoint and the probe.

The demo uses compressed windows (5 minutes instead of 1 hour, and so on) so that it reacts in seconds. See [ADR 3](docs/decisions/0003-compressed-windows-for-the-demo.md).

## Use it for real

1. Edit `slo/slos.yaml` (see "Writing an SLO" below).
2. `pip install -r requirements.txt && make generate`. This rewrites `rules/generated/slo.rules.yml` and the dashboards.
3. Load `rules/*.rules.yml` and `rules/generated/*.rules.yml` into Prometheus. `prometheus/prometheus.example.yml` shows the layout and the scrape jobs the hand-written rules expect (`haproxy`, `node`, `mysql`, `blackbox-http`).
4. Point Alertmanager at your pager and chat tool, starting from `prometheus/alertmanager.example.yml`. Any webhook receiver works, for example [alert-chatops-bridge](https://github.com/soheiltaherpoor/alert-chatops-bridge). Import or provision `grafana/dashboards/`; they expect a Prometheus data source with the UID `prometheus`.

The generator needs PyYAML. The rules it writes need nothing but Prometheus.

## Writing an SLO

```yaml
slos:
  - name: web-availability        # lowercase slug, used as the slo label
    service: web                  # becomes the service label
    objective: 0.999              # 99.9% over the budget window
    runbook_url: https://example.com/runbooks/web   # optional, added to the alerts
    errors: 'sum(rate(haproxy_backend_http_responses_total{proxy="web",code="5xx"}[$WINDOW]))'
    total:  'sum(rate(haproxy_backend_http_responses_total{proxy="web"}[$WINDOW]))'
```

Write every range as `[$WINDOW]`; the generator substitutes `5m`, `1h`, `30d` and the rest. There are two ways to say what an error is:

- `errors` plus `total`: two rate expressions, divided for you. A counter that has not been incremented yet counts as zero errors, not as a gap.
- `error_ratio`: one expression that already returns the failed fraction, such as `1 - avg(avg_over_time(probe_success{...}[$WINDOW]))` for a blackbox probe.

The example spec shows three shapes: HAProxy status codes, a latency histogram (requests slower than a bucket count as errors), and probes. Typos in key names, an objective outside 0 to 1, a missing `$WINDOW` and duplicate names are rejected with a message and exit code 2.

## How the alerts work

Every SLO gets four alerts, each comparing a long and a short window against a multiple of the budget rate. The budget rate is `1 - objective`; burning at 1x uses up exactly the budget over 30 days.

| Alert | Severity | Burn rate | Windows | Budget used when it fires |
| --- | --- | --- | --- | --- |
| `SLOBurnPageFast` | page | 14.4x | 1h and 5m | 2% in an hour |
| `SLOBurnPageSlow` | page | 6x | 6h and 30m | 5% in six hours |
| `SLOBurnTicketFast` | ticket | 3x | 1d and 2h | 10% in a day |
| `SLOBurnTicketSlow` | ticket | 1x | 3d and 6h | 10% in three days |

The long window says the problem is big enough to matter. The short window says it is still happening, so the alert resets within minutes of the fix instead of an hour later. Both must be over the line. The numbers come from the Google SRE Workbook chapter on alerting on SLOs; [ADR 2](docs/decisions/0002-multiwindow-multi-burn-rate-alerts.md) explains why they were kept.

Recording rules, for use in your own dashboards and queries:

| Series | Meaning |
| --- | --- |
| `slo:sli_error:ratio_rate<window>` | Failed fraction over the window, labelled `slo` and `service` |
| `slo:error_budget_remaining:ratio` | `1` is untouched, `0` is spent, negative is overspent |
| `slo:objective:ratio` | The objective, so dashboards need no hard-coded numbers |

Alertmanager is configured so that a page for an SLO inhibits that SLO's tickets while it lasts, and only those.

## Testing

| Check | Where | What it proves |
| --- | --- | --- |
| `make promtool` | CI job `prometheus` | Rule syntax, config syntax, and the unit tests in `tests/promtool/` |
| `make test` | CI job `test`, Python 3.9, 3.12, 3.13 | Generator validation and output, dashboards, config consistency, demo helpers |
| `make check-generated` | CI job `lint` | Committed rules and dashboards match what the generator produces now |
| `make smoke` | CI job `smoke` | The demo stack really goes from injected errors to a notification |

The promtool tests replay four scenarios against the generated rules: a sustained outage pages on both page windows; an outage that ended ten minutes ago no longer fires the fast page while the slow page still does; a leak of about 0.5% opens tickets but does not page; healthy traffic raises nothing and leaves the budget at 1. The hand-written alerts have tests for probes, TLS expiry, HAProxy, MySQL and node.

## Limitations

- **Low traffic.** With a handful of requests an hour, one failure is a huge ratio and the alerts get noisy; with none, the ratio is empty and nothing fires. Use probe-based SLOs for quiet services, or add a minimum-traffic condition to the spec's expressions.
- **Cost of the 30-day window.** `slo:sli_error:ratio_rate30d` reads 30 days of samples every 5 minutes for each SLO. That is fine for a few SLOs on a modest Prometheus; with many, lengthen the interval of the `slo-error-budget` group.
- **Dashboards are checked structurally, not rendered.** CI validates the JSON, the data source reference and that every `slo:` series they use is produced by the rules. Nobody opens them in a Grafana here, so expect small layout tweaks.
- **Metric names.** The HAProxy rules use the built-in Prometheus endpoint of HAProxy 2.0 and later, not the older `haproxy_exporter`. The MySQL rules deliberately stop at `mysql_up` and connection use, because replication and Galera metric names differ between MySQL, MariaDB and Percona releases.
- **Thresholds are starting points.** The hand-written alerts use common defaults (10% disk, 80% connections, 14 and 3 days of certificate life). Tune them to your systems.
- **Static annotations.** Burn-rate annotations do not show the current value. That keeps the rule tests exact; look at the dashboard for the number.
- **The demo is for a laptop.** It changes state on a plain GET and runs Grafana with anonymous admin access.

## Design decisions

1. [Generate the rules from a spec](docs/decisions/0001-generate-rules-from-a-spec.md)
2. [Multi-window, multi-burn-rate alerts](docs/decisions/0002-multiwindow-multi-burn-rate-alerts.md)
3. [Compressed windows for the demo](docs/decisions/0003-compressed-windows-for-the-demo.md)

## License

MIT. See [LICENSE](LICENSE). Security notes are in [SECURITY.md](SECURITY.md).
