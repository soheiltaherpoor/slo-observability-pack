# 1. Generate the rules from a spec

Status: accepted

## Context

One SLO needs about a dozen rules: a recording rule per window, four alerts and a budget gauge. Ten SLOs is over a hundred rules that differ only in a name, an objective and an error query. Hand-edited, they drift: one service gets a 5-minute window where the rest use 30 minutes, a threshold is copied with the wrong objective, and no one notices until an alert fails to fire.

Existing generators such as Sloth and Pyrra solve this well, but they are extra components to run or deploy, and their output is not always something a reviewer can read in a pull request.

## Decision

A small standard-library-plus-PyYAML script, `tools/slogen.py`, turns a spec into a plain Prometheus rules file. The output is committed. CI regenerates it and fails when it differs from what is in the repository, so the spec and the rules cannot disagree.

The script validates strictly: unknown keys, a bad objective or a missing `$WINDOW` is an error, because a silent typo in an SLO spec means a missing alert.

## Consequences

- Nothing runs in production besides Prometheus; the generator is a build step.
- Reviewers see the real rules in the diff.
- The tool does only what this pack needs: one budget window, one fixed alert scheme, no Kubernetes operator. If you need those, use Sloth or Pyrra instead; the alert scheme here is the same one they use.
- PyYAML is a development dependency only.
