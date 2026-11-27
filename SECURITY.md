# Security policy

This repository holds a rule generator, Prometheus rules, Grafana dashboards and a local demo stack. Nothing here needs credentials, and the demo binds every port to `127.0.0.1` only.

The demo turns on anonymous admin access in Grafana so that it opens without a login. Use it on a workstation, never on a shared or internet-facing host.

If you find a vulnerability in the generator, or a rule or configuration here that would put a reader at risk if used as shown, please report it privately through GitHub's "Report a vulnerability" button on the Security tab rather than in a public issue.

Keep real hostnames, addresses and tokens out of forks of this repository. The examples use only documentation addresses (RFC 5737) and `example.com`.
