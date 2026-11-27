PYTHON ?= python3
PROM_IMAGE ?= prom/prometheus:v3.5.0
AM_IMAGE ?= prom/alertmanager:v0.28.1
BB_IMAGE ?= prom/blackbox-exporter:v0.27.0

PROMTOOL = docker run --rm --entrypoint promtool -v "$(CURDIR)":/work -w /work $(PROM_IMAGE)
AMTOOL = docker run --rm --entrypoint amtool -v "$(CURDIR)":/work -w /work $(AM_IMAGE)

.PHONY: help generate check-generated test promtool amtool blackbox-check compose-check smoke demo demo-down

help:
	@echo "generate         rebuild generated rules and dashboards from their sources"
	@echo "check-generated  fail if generated files are out of date"
	@echo "test             Python unit tests (no Docker needed)"
	@echo "promtool         check and unit-test the rules with promtool (needs Docker)"
	@echo "amtool           check the Alertmanager configs (needs Docker)"
	@echo "blackbox-check   check the blackbox exporter config (needs Docker)"
	@echo "compose-check    validate the demo compose file (needs Docker)"
	@echo "smoke            run the demo stack and wait for a page (needs Docker, ~3 min)"
	@echo "demo             start the demo stack; demo-down stops it"

generate:
	$(PYTHON) tools/slogen.py --spec slo/slos.yaml --output rules/generated/slo.rules.yml
	$(PYTHON) tools/slogen.py --spec demo/slos.yaml --profile demo --output demo/rules/slo.rules.yml
	$(PYTHON) tools/slogen.py --spec tests/promtool/slos.yaml --output tests/promtool/generated/slo.rules.yml
	$(PYTHON) tools/dashboards.py

check-generated:
	$(PYTHON) tools/slogen.py --check --spec slo/slos.yaml --output rules/generated/slo.rules.yml
	$(PYTHON) tools/slogen.py --check --spec demo/slos.yaml --profile demo --output demo/rules/slo.rules.yml
	$(PYTHON) tools/slogen.py --check --spec tests/promtool/slos.yaml --output tests/promtool/generated/slo.rules.yml
	$(PYTHON) tools/dashboards.py --check

test:
	$(PYTHON) -m unittest discover -s tests -v

promtool:
	$(PROMTOOL) check rules rules/*.rules.yml rules/generated/slo.rules.yml demo/rules/slo.rules.yml
	$(PROMTOOL) check config prometheus/prometheus.example.yml
	docker run --rm --entrypoint promtool \
		-v "$(CURDIR)/demo/prometheus.yml":/etc/prometheus/prometheus.yml:ro \
		-v "$(CURDIR)/demo/rules/slo.rules.yml":/etc/prometheus/rules/slo.rules.yml:ro \
		-v "$(CURDIR)/rules/probes.rules.yml":/etc/prometheus/rules/probes.rules.yml:ro \
		-v "$(CURDIR)/rules/haproxy.rules.yml":/etc/prometheus/rules/haproxy.rules.yml:ro \
		$(PROM_IMAGE) check config /etc/prometheus/prometheus.yml
	$(PROMTOOL) test rules tests/promtool/slo.test.yml tests/promtool/rules.test.yml

amtool:
	$(AMTOOL) check-config prometheus/alertmanager.example.yml demo/alertmanager.yml

blackbox-check:
	docker run --rm -v "$(CURDIR)/prometheus/blackbox.yml":/etc/blackbox.yml:ro $(BB_IMAGE) --config.file=/etc/blackbox.yml --config.check

compose-check:
	docker compose -f demo/docker-compose.yml config --quiet

smoke:
	bash tests/smoke.sh

demo:
	docker compose -f demo/docker-compose.yml up -d
	@echo "Prometheus http://127.0.0.1:9090  Grafana http://127.0.0.1:3000  Alertmanager http://127.0.0.1:9093"
	@echo "Break it:  curl 'http://127.0.0.1:8081/control?error_rate=0.3'"
	@echo "Watch it:  docker compose -f demo/docker-compose.yml logs -f webhook-sink"

demo-down:
	docker compose -f demo/docker-compose.yml down -v
