import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import slogen  # noqa: E402


def spec(**overrides):
    entry = {
        "name": "web-availability",
        "service": "web",
        "objective": 0.999,
        "errors": 'sum(rate(errors_total[$WINDOW]))',
        "total": 'sum(rate(requests_total[$WINDOW]))',
    }
    entry.update(overrides)
    return {"slos": [entry]}


def rules_of(text):
    return yaml.safe_load(text)["groups"]


class ParseSpecTests(unittest.TestCase):
    def test_valid_spec_parses(self):
        slos = slogen.parse_spec(spec(runbook_url="https://example.com/rb"))
        self.assertEqual(len(slos), 1)
        self.assertEqual(slos[0].name, "web-availability")
        self.assertEqual(slos[0].runbook_url, "https://example.com/rb")

    def test_error_ratio_alone_is_valid(self):
        data = spec(error_ratio="1 - avg(avg_over_time(probe_success[$WINDOW]))")
        del data["slos"][0]["errors"]
        del data["slos"][0]["total"]
        self.assertEqual(len(slogen.parse_spec(data)), 1)

    def problems(self, data):
        with self.assertRaises(slogen.SpecError) as ctx:
            slogen.parse_spec(data)
        return " | ".join(ctx.exception.problems)

    def test_objective_must_be_strictly_between_zero_and_one(self):
        for bad in (0, 1, 1.5, -0.1, "0.999", True, None):
            with self.subTest(objective=bad):
                self.assertIn("objective", self.problems(spec(objective=bad)))

    def test_window_placeholder_is_required(self):
        self.assertIn("$WINDOW", self.problems(spec(errors="sum(rate(errors_total[5m]))")))

    def test_errors_and_total_go_together(self):
        data = spec()
        del data["slos"][0]["total"]
        self.assertIn("both errors and total", self.problems(data))

    def test_error_ratio_excludes_errors_and_total(self):
        self.assertIn("not both", self.problems(spec(error_ratio="vector(0) + $WINDOW")))

    def test_name_must_be_a_slug(self):
        for bad in ("Web", "web availability", "-web", "", 5):
            with self.subTest(name=bad):
                self.assertIn("name must match", self.problems(spec(name=bad)))

    def test_duplicate_names_are_rejected(self):
        data = spec()
        data["slos"].append(dict(data["slos"][0]))
        self.assertIn("duplicate", self.problems(data))

    def test_unknown_keys_are_rejected_so_typos_do_not_pass_silently(self):
        self.assertIn("unknown key", self.problems(spec(objectve=0.99)))

    def test_service_must_be_label_safe(self):
        self.assertIn("service", self.problems(spec(service="my service")))

    def test_runbook_url_must_be_http(self):
        self.assertIn("runbook_url", self.problems(spec(runbook_url="ftp://example.com")))

    def test_empty_or_wrong_shaped_spec(self):
        for bad in ({}, {"slos": []}, [], "x", {"slos": ["web"]}):
            with self.subTest(spec=bad):
                with self.assertRaises(slogen.SpecError):
                    slogen.parse_spec(bad)

    def test_all_problems_are_reported_together(self):
        text = self.problems(spec(name="Bad Name", objective=2))
        self.assertIn("name", text)
        self.assertIn("objective", text)


class BuildTests(unittest.TestCase):
    def build(self, profile="standard", **overrides):
        slos = slogen.parse_spec(spec(**overrides))
        return slogen.build(slos, slogen.PROFILES[profile], "test.yaml")

    def alerts(self, text):
        return {r["alert"]: r for g in rules_of(text) for r in g["rules"] if "alert" in r}

    def test_four_alerts_with_the_expected_severities(self):
        alerts = self.alerts(self.build())
        self.assertEqual(
            {name: rule["labels"]["severity"] for name, rule in alerts.items()},
            {"SLOBurnPageFast": "page", "SLOBurnPageSlow": "page",
             "SLOBurnTicketFast": "ticket", "SLOBurnTicketSlow": "ticket"},
        )

    def test_thresholds_for_999(self):
        alerts = self.alerts(self.build())
        expected = {"SLOBurnPageFast": "0.0144", "SLOBurnPageSlow": "0.006",
                    "SLOBurnTicketFast": "0.003", "SLOBurnTicketSlow": "0.001"}
        for name, limit in expected.items():
            with self.subTest(alert=name):
                self.assertEqual(alerts[name]["expr"].count("> %s" % limit), 2)

    def test_thresholds_for_99(self):
        alerts = self.alerts(self.build(objective=0.99))
        self.assertIn("> 0.144", alerts["SLOBurnPageFast"]["expr"])
        self.assertIn("> 0.06", alerts["SLOBurnPageSlow"]["expr"])
        self.assertIn("> 0.03", alerts["SLOBurnTicketFast"]["expr"])
        self.assertIn("> 0.01", alerts["SLOBurnTicketSlow"]["expr"])

    def test_alert_pairs_a_long_and_a_short_window(self):
        expr = self.alerts(self.build())["SLOBurnPageFast"]["expr"]
        self.assertIn("ratio_rate1h{", expr)
        self.assertIn("ratio_rate5m{", expr)
        self.assertIn(" and ", expr)

    def test_every_window_used_by_an_alert_is_recorded(self):
        text = self.build()
        recorded = {r["record"] for g in rules_of(text) for r in g["rules"] if "record" in r}
        for window in ("5m", "30m", "1h", "2h", "6h", "1d", "3d", "30d"):
            self.assertIn("slo:sli_error:ratio_rate%s" % window, recorded)
        self.assertIn("slo:error_budget_remaining:ratio", recorded)
        self.assertIn("slo:objective:ratio", recorded)

    def test_window_placeholder_is_fully_replaced(self):
        self.assertNotIn("$WINDOW", self.build())

    def test_missing_error_series_counts_as_zero_errors(self):
        text = self.build()
        self.assertIn(") or vector(0)) / (", text)

    def test_error_ratio_expression_is_used_as_given(self):
        data = spec(error_ratio="1 - avg(avg_over_time(probe_success[$WINDOW]))")
        del data["slos"][0]["errors"]
        del data["slos"][0]["total"]
        text = slogen.build(slogen.parse_spec(data), slogen.PROFILES["standard"], "t")
        self.assertIn("1 - avg(avg_over_time(probe_success[5m]))", text)
        self.assertNotIn("or vector(0)) /", text)

    def test_budget_group_runs_on_its_own_interval(self):
        groups = {g["name"]: g for g in rules_of(self.build())}
        self.assertEqual(groups["slo-error-budget"]["interval"], "5m")
        self.assertNotIn("interval", groups["slo-web-availability"])

    def test_runbook_annotation_only_when_given(self):
        without = self.alerts(self.build())["SLOBurnPageFast"]["annotations"]
        with_url = self.alerts(self.build(runbook_url="https://example.com/rb"))[
            "SLOBurnPageFast"]["annotations"]
        self.assertNotIn("runbook_url", without)
        self.assertEqual(with_url["runbook_url"], "https://example.com/rb")

    def test_annotations_are_static_text_with_no_templates(self):
        text = self.build()
        for group in rules_of(text):
            for rule in group["rules"]:
                for value in rule.get("annotations", {}).values():
                    self.assertNotIn("{{", value)

    def test_output_is_deterministic(self):
        self.assertEqual(self.build(), self.build())

    def test_demo_profile_uses_short_windows_and_the_same_burn_rates(self):
        text = self.build("demo")
        recorded = {r["record"] for g in rules_of(text) for r in g["rules"] if "record" in r}
        self.assertIn("slo:sli_error:ratio_rate1m", recorded)
        self.assertNotIn("slo:sli_error:ratio_rate30d", recorded)
        self.assertIn("> 0.0144", self.alerts(text)["SLOBurnPageFast"]["expr"])

    def test_demo_budget_window_is_not_recorded_twice(self):
        text = self.build("demo")
        names = [r["record"] for g in rules_of(text) for r in g["rules"] if "record" in r]
        self.assertEqual(names.count("slo:sli_error:ratio_rate1h"), 1)

    def test_decimal_formatting_has_no_float_noise(self):
        self.assertEqual(slogen.threshold(slogen.parse_spec(spec(objective=0.9995))[0], 14.4), "0.0072")
        self.assertEqual(slogen.threshold(slogen.parse_spec(spec(objective=0.5))[0], 1.0), "0.5")


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return slogen.main(list(args))

    def test_write_then_check_then_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "slos.yaml"
            spec_path.write_text(yaml.safe_dump(spec()), encoding="utf-8")
            out = Path(tmp) / "out" / "slo.rules.yml"
            self.assertEqual(self.run_cli("--spec", str(spec_path), "--output", str(out)), 0)
            self.assertEqual(
                self.run_cli("--spec", str(spec_path), "--output", str(out), "--check"), 0)
            out.write_text(out.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
            self.assertEqual(
                self.run_cli("--spec", str(spec_path), "--output", str(out), "--check"), 1)

    def test_bad_spec_exits_2_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "slos.yaml"
            spec_path.write_text(yaml.safe_dump(spec(objective=3)), encoding="utf-8")
            out = Path(tmp) / "slo.rules.yml"
            self.assertEqual(self.run_cli("--spec", str(spec_path), "--output", str(out)), 2)
            self.assertFalse(out.exists())

    def test_missing_spec_exits_2(self):
        self.assertEqual(self.run_cli("--spec", "/nonexistent/slos.yaml", "--output", "/tmp/x"), 2)


class CommittedFilesTests(unittest.TestCase):
    """The generated files in the repository match what the generator produces now."""

    CASES = (
        ("slo/slos.yaml", "standard", "rules/generated/slo.rules.yml"),
        ("demo/slos.yaml", "demo", "demo/rules/slo.rules.yml"),
        ("tests/promtool/slos.yaml", "standard", "tests/promtool/generated/slo.rules.yml"),
    )

    def test_committed_rules_are_up_to_date(self):
        for source, profile, target in self.CASES:
            with self.subTest(target=target):
                expected = slogen.generate(ROOT / source, profile, source)
                self.assertEqual((ROOT / target).read_text(encoding="utf-8"), expected,
                                 "%s is stale; run: make generate" % target)

    def test_example_specs_are_valid(self):
        for source, _, _ in self.CASES:
            with self.subTest(spec=source):
                self.assertTrue(slogen.load_spec(ROOT / source))


if __name__ == "__main__":
    unittest.main()
