# Local monitoring

Edge Desk works without a collector, Grafana, Prometheus or Docker. The optional stack runs on loopback. The dashboard has its own live metrics and local request IDs even when every external service is off.

| Service | Local address | Data |
| --- | --- | --- |
| [System health](http://127.0.0.1:8787/#health) | 127.0.0.1 port 8787 | Recent requests, service status, trace export counts and the last backup check |
| [Prometheus](http://127.0.0.1:9090/targets) | 127.0.0.1 port 9090 | HTTP and worker metrics from `/api/v1/ops/metrics` |
| [Grafana](http://127.0.0.1:3000/d/edgedesk-operations) | 127.0.0.1 port 3000 | Ten panels backed by the local Prometheus server |
| OpenTelemetry Collector | 127.0.0.1 port 4318 | Optional OTLP/HTTP trace receiver |

## 1. Start the paper app

From the project directory in a virtual environment run the following commands.

```sh
python -m pip install -r requirements.txt
python -B paper_api.py --source demo
```

Back up existing books before an upgrade. Migration 0021 adds a nullable producer span ID to the outbox. Older rows keep their financial metadata. Open **System health** and check **Monitoring and recovery**. A missing receipt shows **Unknown**. See the [backup and restore guide](RECOVERY.md) to create and verify a recovery point.

## 2. Scrape the metrics

Download the native [Prometheus package](https://prometheus.io/download/) and put its directory on PATH. Use a new shell in the project folder. Keep the database and credentials under the Git-ignored local directory. Use the same host and port as the paper app if you customize the configuration.

```sh
promtool check config monitoring/prometheus.yml
promtool test rules monitoring/test-alerts.yml
prometheus --config.file=monitoring/prometheus.yml --web.listen-address=127.0.0.1:9090 --storage.tsdb.path=local/prometheus --storage.tsdb.retention.time=7d
```

For **Team Desk**, use an authorized admin, risk or auditor session. Issue a short-lived key with only the **metrics** scope under API keys. Save its raw token in a private local file named `local/metrics.token`, with no quotes or Bearer prefix. Use the [team configuration](../monitoring/prometheus-team.yml) in place of the personal configuration. It reads the key using the [authorization credentials file](https://prometheus.io/docs/prometheus/latest/configuration/configuration/). Keep the key off the command line and out of Git. Rotate before expiry. Ordinary role checks, account routing and quotas still apply. The supplied path targets the home account. For another book, prefix the metrics path with its account route and use a key issued for that book.

Verify the target shows **UP**. Generate a few paper requests. Query `edge_outbox_worker_alive` or `edge_surveillance_backlog` and inspect the [alerts](http://127.0.0.1:9090/alerts). Eight rules cover recovery holds, failed scrapes, dead letters, queue age, surveillance health, trace export failures, overdue backups and slow responses. These are local [Prometheus alert rules](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/). No alerts are sent to third parties. Delivery requires a separately configured notification service.

## 3. Provision Grafana

Use a fresh [Grafana OSS distribution](https://grafana.com/grafana/download?edition=oss&platform=windows). Keep the bundled Prometheus plugin. In a new PowerShell window at the repository root, set the installation directory to your own extracted folder and run the following. Use a dedicated instance because the provisioning directory controls which dashboards and data sources it loads.

```powershell
$homePath = 'C:\Tools\grafana'
$env:GF_SERVER_HTTP_ADDR = '127.0.0.1'
$env:GF_SERVER_HTTP_PORT = '3000'
$env:GF_PATHS_PROVISIONING = (Resolve-Path 'monitoring/grafana/provisioning').Path
$env:EDGE_DASHBOARDS_PATH = (Resolve-Path 'monitoring/grafana/dashboards').Path
$env:GF_PLUGINS_PREINSTALL_DISABLED = 'true'
$env:GF_ANALYTICS_REPORTING_ENABLED = 'false'
$env:GF_ANALYTICS_CHECK_FOR_UPDATES = 'false'
$env:GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES = 'false'
& (Join-Path $homePath 'bin/grafana.exe') server --homepath $homePath
```

Sign in locally and change the initial password. [File provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/) loads the **Edge Desk** folder and **Edge Desk · Paper operations** dashboard. You can also use the [dashboard JSON](../monitoring/grafana/dashboards/edgedesk.json) in an existing instance with the `edgedesk-prom` data source UID. Query rates need multiple scrapes. The P95 panel uses histogram buckets over five minutes and excludes the scraper. The app uses recent individual observations. Expect different readings.

## 4. Enable traces when needed

Start an [OpenTelemetry Collector](https://opentelemetry.io/docs/collector/configuration/) that includes the OTLP receiver, batch processor and debug exporter.

```sh
otelcol --config=monitoring/otel-collector.yml
```

Stop the previous Paper Desk process. In its Python environment run the following PowerShell commands.

```powershell
python -m pip install -r requirements-observability.txt
$env:EDGE_OTLP_ENDPOINT = 'http://127.0.0.1:4318/v1/traces'
python -B paper_api.py --source demo
```

Submit a simulated order. Copy its **Trace ID** from **System health** or **Event monitor**. Look for the same ID in the local collector output. It connects the HTTP server span, the SQL transaction and the outbox delivery span. The outbox carries the producing span ID across process restarts. Requests use fresh IDs and ignore incoming trace headers. The spans use bounded route templates, method, status, database type, read/write mode and delivery attempt information. No request bodies, headers, raw SQL, actor names or exception text are recorded by the instrumentation.

This example uses [batched OTLP export](https://opentelemetry.io/docs/languages/python/exporters/). The exporter runs outside financial transactions. The bounded queue can drop spans under pressure. Export counters cover completed batch attempts and exclude queue drops. Traces printed by the collector are temporary. The supplied Grafana panels show metrics and export health. For persistent trace search, configure a local trace backend separately. To disable export, remove `EDGE_OTLP_ENDPOINT` from the shell and restart Paper Desk.

## Checks and limits

```sh
python -m pip install -r requirements-test.txt -r requirements-observability.txt
python -B -m unittest tests.python.test_tracing tests.python.test_monitoring tests.python.test_recovery_backup
python -B -m edgedesk.operations.recovery drill
```

The test receiver decodes real OTLP messages and checks the request-to-worker parent chain. The native monitoring configuration assumes loopback networking on the host. Containers have independent network namespaces. The existing optional Compose stack stays separate. Do not expose the personal metrics endpoint or debug collector publicly.
