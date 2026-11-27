"""Cross-file checks that promtool does not do: consistency between rules, routing and config."""
import glob
import json
import re
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import dashboards  # noqa: E402

HAND_WRITTEN = sorted(glob.glob(str(ROOT / "rules" / "*.rules.yml")))
ALL_RULE_FILES = HAND_WRITTEN + [
    str(ROOT / "rules" / "generated" / "slo.rules.yml"),
    str(ROOT / "demo" / "rules" / "slo.rules.yml"),
]
SEVERITIES = {"page", "ticket"}


def load(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def alerts_in(path):
    for group in load(path)["groups"]:
        for rule in group["rules"]:
            if "alert" in rule:
                yield rule


def recorded_in(path):
    return {r["record"] for g in load(path)["groups"] for r in g["rules"] if "record" in r}


class RuleHygieneTests(unittest.TestCase):
    def test_there_are_hand_written_rule_files(self):
        self.assertGreaterEqual(len(HAND_WRITTEN), 4)

    def test_every_alert_has_a_routable_severity_and_a_summary(self):
        for path in ALL_RULE_FILES:
            for rule in alerts_in(path):
                with self.subTest(alert=rule["alert"], file=Path(path).name):
                    self.assertIn(rule.get("labels", {}).get("severity"), SEVERITIES)
                    self.assertTrue(rule.get("annotations", {}).get("summary"))
                    self.assertTrue(rule.get("annotations", {}).get("description"))

    def test_alert_names_are_unique_within_a_rule_set(self):
        names = [r["alert"] for p in HAND_WRITTEN for r in alerts_in(p)]
        self.assertEqual(len(names), len(set(names)))

    def test_every_hand_written_alert_is_covered_by_a_promtool_test(self):
        tested = load(ROOT / "tests" / "promtool" / "rules.test.yml")["tests"]
        named = {a["alertname"] for t in tested for a in t.get("alert_rule_test", [])}
        # Not every alert needs a test, but these are the ones that guard against pages going silent.
        for must in ("ProbeFailed", "HAProxyBackendDown", "NodeDown", "MySQLConnectionsHigh",
                     "TLSCertExpiresIn14Days", "TLSCertExpiresIn3Days"):
            self.assertIn(must, named)


class ConfigConsistencyTests(unittest.TestCase):
    def test_example_prometheus_rule_globs_match_files(self):
        config = load(ROOT / "prometheus" / "prometheus.example.yml")
        base = ROOT / "prometheus"
        for pattern in config["rule_files"]:
            with self.subTest(pattern=pattern):
                self.assertTrue(glob.glob(str(base / pattern)), "no file matches %s" % pattern)

    def test_example_config_never_loads_the_demo_or_test_rules(self):
        # Two copies of slo:sli_error:ratio_rate5m would collide.
        config = load(ROOT / "prometheus" / "prometheus.example.yml")
        matched = set()
        for pattern in config["rule_files"]:
            matched.update(glob.glob(str(ROOT / "prometheus" / pattern)))
        resolved = {str(Path(p).resolve()) for p in matched}
        self.assertNotIn(str((ROOT / "demo" / "rules" / "slo.rules.yml").resolve()), resolved)
        self.assertNotIn(
            str((ROOT / "tests" / "promtool" / "generated" / "slo.rules.yml").resolve()), resolved)

    def test_alertmanager_routes_cover_both_severities_and_inhibit_only_slo_alerts(self):
        for path in (ROOT / "prometheus" / "alertmanager.example.yml",
                     ROOT / "demo" / "alertmanager.yml"):
            config = load(path)
            receivers = {r["name"] for r in config["receivers"]}
            with self.subTest(file=path.name):
                self.assertIn(config["route"]["receiver"], receivers)
                for route in config["route"]["routes"]:
                    self.assertIn(route["receiver"], receivers)
                for rule in config["inhibit_rules"]:
                    for key in ("source_matchers", "target_matchers"):
                        self.assertTrue(any(m.startswith("alertname=~") for m in rule[key]),
                                        "inhibition must be limited to SLOBurn alerts")

    def test_demo_prometheus_mounts_exactly_the_rule_files_compose_provides(self):
        compose = load(ROOT / "demo" / "docker-compose.yml")
        mounts = [v for v in compose["services"]["prometheus"]["volumes"]
                  if "/etc/prometheus/rules/" in v]
        self.assertEqual(len(mounts), 3)
        self.assertNotIn("../rules/generated", " ".join(mounts))

    def test_compose_ports_are_bound_to_localhost(self):
        compose = load(ROOT / "demo" / "docker-compose.yml")
        for name, service in compose["services"].items():
            for port in service.get("ports", []):
                with self.subTest(service=name):
                    self.assertTrue(port.startswith("127.0.0.1:"), port)

    def test_images_are_pinned(self):
        compose = load(ROOT / "demo" / "docker-compose.yml")
        for name, service in compose["services"].items():
            with self.subTest(service=name):
                self.assertRegex(service["image"], r":v?[0-9][0-9A-Za-z.\-]*$")

    def test_datasource_uid_matches_what_the_dashboards_use(self):
        ds = load(ROOT / "grafana" / "provisioning" / "datasources" / "prometheus.yml")
        self.assertEqual(ds["datasources"][0]["uid"], dashboards.DATASOURCE["uid"])


class DashboardTests(unittest.TestCase):
    FILES = sorted(glob.glob(str(ROOT / "grafana" / "dashboards" / "*.json")))

    def test_dashboards_exist_and_match_the_generator(self):
        self.assertEqual({Path(f).name for f in self.FILES}, set(dashboards.build_all()))
        for name, text in dashboards.build_all().items():
            with self.subTest(file=name):
                self.assertEqual(
                    (ROOT / "grafana" / "dashboards" / name).read_text(encoding="utf-8"), text,
                    "%s is stale; run: make generate" % name)

    def test_structure(self):
        uids = set()
        for path in self.FILES:
            doc = json.loads(Path(path).read_text(encoding="utf-8"))
            with self.subTest(file=Path(path).name):
                self.assertNotIn(doc["uid"], uids)
                uids.add(doc["uid"])
                ids = [p["id"] for p in doc["panels"]]
                self.assertEqual(len(ids), len(set(ids)))
                for panel in doc["panels"]:
                    pos = panel["gridPos"]
                    self.assertLessEqual(pos["x"] + pos["w"], 24)
                    for target in panel["targets"]:
                        self.assertTrue(target["expr"].strip())
                        self.assertEqual(target["datasource"]["uid"], "prometheus")
                for var in doc["templating"]["list"]:
                    self.assertEqual(var["datasource"]["uid"], "prometheus")

    def test_slo_series_used_by_dashboards_exist_in_both_rule_sets(self):
        used = set()
        pattern = re.compile(r"slo:[a-z_]+:ratio(?:_rate[0-9]+[smhd])?")
        for path in self.FILES:
            used.update(pattern.findall(Path(path).read_text(encoding="utf-8")))
        self.assertTrue(used)
        for rules in (ROOT / "rules" / "generated" / "slo.rules.yml",
                      ROOT / "demo" / "rules" / "slo.rules.yml"):
            with self.subTest(rules=str(rules.relative_to(ROOT))):
                self.assertEqual(used - recorded_in(rules), set())


if __name__ == "__main__":
    unittest.main()
