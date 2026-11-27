# 3. Compressed windows for the demo

Status: accepted

## Context

The real rules need an hour of bad data before the fastest page can fire, and a 30-day window to show the budget. A demo that makes you wait an hour shows nothing. A demo that lowers the thresholds instead would demonstrate rules that are not the ones people copy.

## Decision

`tools/slogen.py` has a second profile, `demo`. It keeps the same four burn rates and the same alert structure, and shrinks the windows: 5m/1m, 15m/3m, 30m/5m and 1h/10m, with a one-hour budget window. The demo stack scrapes every 5 seconds and loads the output from `demo/rules/`, never `rules/generated/`.

The demo SLOs live in `demo/slos.yaml`, pointed at the metrics of a small traffic simulator, so nothing in the real spec is bent to fit the demo.

## Consequences

- An injected error rate turns into a page in under a minute.
- The burn-rate numbers in the demo are not a 30-day budget. They are the same arithmetic over shorter windows, which is enough to show the mechanism and not enough to size a real SLO.
- The two rule sets define the same series names, so they must never be loaded into the same Prometheus. A test checks that the example Prometheus configuration does not match the demo or test rule files.
- A smoke test in CI runs the stack and fails if the page does not arrive, so the demo cannot silently rot.
