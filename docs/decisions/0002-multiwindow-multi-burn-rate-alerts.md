# 2. Multi-window, multi-burn-rate alerts

Status: accepted

## Context

Threshold alerts ("error ratio above 1% for 5 minutes") have two failure modes. They page on short blips that spend almost no budget, and they miss a steady leak just under the threshold that spends the whole budget. Lengthening the `for:` duration trades one problem for the other, and a long window alone makes the alert slow to reset after the fix.

## Decision

Use the scheme from the Google SRE Workbook: alert on how fast the error budget is being burned, using a long and a short window together.

- 14.4x over 1 hour and 5 minutes pages. At that speed 2% of a 30-day budget is gone in an hour.
- 6x over 6 hours and 30 minutes pages. 5% in six hours.
- 3x over 1 day and 2 hours opens a ticket. 10% in a day.
- 1x over 3 days and 6 hours opens a ticket. 10% in three days.

Both windows of a pair must be over the line. The long one says the damage is real; the short one says it is still happening, so the alert clears soon after the fix. The alerts carry no `for:` duration: the windows already do that job.

Pages and tickets use two severities only, `page` and `ticket`, which is all Alertmanager needs to route on. A page inhibits that SLO's tickets.

## Consequences

- A total outage of a 99.9% SLO pages within a couple of minutes; a 0.5% leak never pages and opens a ticket within a day.
- Four alerts per SLO is more than one, but they answer different questions and a ticket is cheap.
- The budget window is fixed at 30 days. A different window needs different tier tables, so it needs a code change, not a spec option.
- With very low traffic the ratios are noisy. The README says so.
