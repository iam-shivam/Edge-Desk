"""Ensure the native Prometheus, Collector and Grafana examples agree with the app."""
import json
import os
import unittest

from edgedesk.paths import ROOT
from edgedesk.operations.observability import Telemetry

try:
    import yaml
except ImportError as exc:
    if os.getenv("EDGE_REQUIRE_API"):
        raise
    raise unittest.SkipTest("Install the optional test dependencies") from exc


MON = ROOT / "monitoring"


def read(name):
    return yaml.safe_load((MON / name).read_text("utf8"))


class MonitoringTests(unittest.TestCase):
    def test_native_and_team_configs(self):
        personal, team = [read(file)["scrape_configs"][0] for file in
                          ("prometheus.yml","prometheus-team.yml")]
        self.assertEqual(team.pop("authorization"),dict(type="Bearer",credentials_file="../local/metrics.token"))
        self.assertEqual(personal,team)
        self.assertEqual(team["metrics_path"],"/api/v1/ops/metrics")
        self.assertEqual(team["static_configs"][0]["targets"],["127.0.0.1:8787"])
        rules = read("alerts.yml")["groups"][0]["rules"]
        self.assertEqual(len(set(r["alert"] for r in rules)),8)
        self.assertIn("EdgeDeskRecoveryHold", {r["alert"] for r in rules})
        self.assertTrue(all(r["for"] and 'job="edgedesk"' in r["expr"] for r in rules))
        otlp = read("otel-collector.yml")
        self.assertEqual(otlp["receivers"]["otlp"]["protocols"]["http"]["endpoint"],"127.0.0.1:4318")
        self.assertEqual(otlp["service"]["pipelines"]["traces"]["receivers"],["otlp"])

    def test_provisioned_panels(self):
        sheet = json.loads((MON/"grafana/dashboards/edgedesk.json").read_text("utf8"))
        data = read("grafana/provisioning/datasources/prometheus.yml")["datasources"][0]
        self.assertEqual(data["url"],"http://127.0.0.1:9090")
        self.assertEqual(len({p["id"] for p in sheet["panels"]}),10)
        for panel in sheet["panels"]:
            self.assertEqual(panel["datasource"]["uid"],data["uid"])
            for target in panel["targets"]:
                self.assertEqual(target["datasource"]["uid"],data["uid"])
                self.assertIn('job="edgedesk"', target["expr"])

    def test_missing_backup_is_unknown_not_zero_age(self):
        diagnostics = dict(backup=dict(verified=False), tracing=dict(enabled=False,exported=0,failed=0),
                           surveillance=dict(alive=True,ready=False,backlog=3,error=False))
        missing = Telemetry().prometheus(diagnostics=diagnostics)
        self.assertIn("edge_backup_verified 0", missing)
        self.assertNotIn("edge_backup_age_seconds", missing)
        self.assertIn("edge_surveillance_backlog 3", missing)
        diagnostics["backup"].update(verified=True,bytes=1054,age_seconds=300,verify_seconds=2)
        present = Telemetry().prometheus(diagnostics=diagnostics)
        self.assertIn("edge_backup_age_seconds 300",present)
        self.assertIn("edge_backup_verify_seconds 2",present)
