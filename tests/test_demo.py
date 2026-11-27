import random
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))

import fakeapp  # noqa: E402
import webhook_sink  # noqa: E402


def parse_metrics(text):
    """Very small Prometheus text parser: {series-with-labels: value}."""
    out = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name, value = line.rsplit(" ", 1)
        out[name] = float(value)
    return out


class FakeAppTests(unittest.TestCase):
    def state(self, **kwargs):
        state = fakeapp.State(random.Random(7))
        for key, value in kwargs.items():
            setattr(state, key, value)
        return state

    def test_clean_traffic_has_no_5xx(self):
        state = self.state()
        for _ in range(10):
            state.tick()
        metrics = parse_metrics(fakeapp.render_metrics(state))
        self.assertEqual(metrics['haproxy_backend_http_responses_total{proxy="web",code="5xx"}'], 0)
        self.assertEqual(metrics['haproxy_backend_http_responses_total{proxy="web",code="2xx"}'], 200)

    def test_error_rate_produces_5xx(self):
        state = self.state(error_rate=1.0)
        state.tick()
        metrics = parse_metrics(fakeapp.render_metrics(state))
        self.assertEqual(metrics['haproxy_backend_http_responses_total{proxy="web",code="5xx"}'], 20)

    def test_histogram_is_cumulative_and_consistent(self):
        state = self.state(slow_rate=0.5)
        for _ in range(20):
            state.tick()
        metrics = parse_metrics(fakeapp.render_metrics(state))
        buckets = [metrics['http_request_duration_seconds_bucket{le="%g"}' % b]
                   for b in fakeapp.BUCKETS]
        self.assertEqual(buckets, sorted(buckets))
        inf = metrics['http_request_duration_seconds_bucket{le="+Inf"}']
        self.assertEqual(inf, metrics["http_request_duration_seconds_count"])
        self.assertLessEqual(buckets[-1], inf)
        # The 0.5 bucket exists, because the example latency SLO queries it.
        self.assertIn('http_request_duration_seconds_bucket{le="0.5"}', metrics)
        # With half the requests slow, a clear share must land above 0.5 s.
        self.assertGreater(inf - metrics['http_request_duration_seconds_bucket{le="0.5"}'], 0.3 * inf)

    def test_unhealthy_flag_is_reflected_in_metrics(self):
        state = self.state(healthy=False)
        metrics = parse_metrics(fakeapp.render_metrics(state))
        self.assertEqual(metrics['haproxy_backend_up{proxy="web"}'], 0)
        self.assertEqual(metrics['haproxy_backend_active_servers{proxy="web"}'], 0)

    def test_metrics_lines_are_valid_exposition_format(self):
        line = re.compile(r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{[^}]*\})? [-+0-9.eE]+$')
        for text in fakeapp.render_metrics(self.state()).splitlines():
            if text and not text.startswith("#"):
                self.assertRegex(text, line)

    def test_control_applies_valid_parameters(self):
        state = self.state()
        result = fakeapp.apply_control(
            state, {"error_rate": ["0.3"], "slow_rate": ["0.1"], "rps": ["50"], "healthy": ["0"]})
        self.assertEqual(result, {"error_rate": 0.3, "slow_rate": 0.1, "rps": 50, "healthy": False})

    def test_control_rejects_bad_input_and_changes_nothing(self):
        for query in ({"error_rate": ["2"]}, {"rps": ["-1"]}, {"healthy": ["yes"]},
                      {"colour": ["red"]}, {"error_rate": ["abc"]}):
            with self.subTest(query=query):
                state = self.state()
                with self.assertRaises(ValueError):
                    fakeapp.apply_control(state, query)
                self.assertEqual(state.snapshot()["error_rate"], 0.0)


class WebhookSinkTests(unittest.TestCase):
    def test_formats_alertmanager_payload(self):
        payload = {"alerts": [{
            "status": "firing",
            "labels": {"alertname": "SLOBurnPageFast", "severity": "page", "slo": "web-availability"},
            "annotations": {"summary": "burning"},
        }]}
        self.assertEqual(
            webhook_sink.format_payload(payload),
            ["ALERT status=firing alertname=SLOBurnPageFast severity=page "
             "slo=web-availability summary=burning"])

    def test_tolerates_junk(self):
        self.assertEqual(webhook_sink.format_payload({}), [])
        self.assertEqual(webhook_sink.format_payload({"alerts": "x"}), [])
        self.assertEqual(webhook_sink.format_payload({"alerts": [1, {"status": "resolved"}]}),
                         ["ALERT status=resolved alertname=? severity=? slo=- summary="])


if __name__ == "__main__":
    unittest.main()
