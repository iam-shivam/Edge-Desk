"""Fixed public URLs shared by the two HTTP servers and the HTML exporter."""
from pathlib import Path

from edgedesk.paths import FRONTEND

ASSETS = ("style.css", "trading.css", "streaming.css", "derivatives.css", "payoff.css",
          "quant.js", "trading.js", "streaming.js", "volatility.js", "payoff.js", "derivatives.js",
          "risk.css", "risk.js", "replay_chart.css", "replay_chart.js", "replay.css", "replay.js",
          "operations.css", "studies.js", "settlement.js", "access.css", "access.js",
          "reliability.css", "benchmark.js", "reliability.js", "platform.css", "platform.js", "close.css", "close.js",
          "trades.css", "trades.js", "servicing.css", "servicing.js", "exchange.css", "exchange.js",
          "execution.css", "execution.js", "algorithms.css", "algorithms.js",
          "routing.css", "routing.js", "intelligence.css", "intelligence.js",
          "anomaly.css", "anomaly.js", "resilience.css", "resilience.js",
          "deployments.css", "deployments.js", "canary.css", "canary.js",
          "governance.css", "governance.js", "fix.css", "fix.js",
          "clearing.css", "clearing.js", "margin.css", "margin.js", "lifecycle.css", "lifecycle.js",
          "accounting.css", "accounting.js", "app.js")


def asset_path(name: str) -> Path:
    """Resolve only names on the public dashboard allowlist."""
    if name not in ASSETS:
        raise ValueError("Unknown dashboard asset")
    return FRONTEND / ("css" if name.endswith(".css") else "js") / name
