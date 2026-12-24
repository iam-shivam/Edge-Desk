FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && groupadd --gid 10001 edge \
    && useradd --uid 10001 --gid edge --home-dir /app/local --no-create-home edge \
    && install -d -o edge -g edge /app/local

# Keep source files root-owned. Only the scanner's scratch folder needs writes.
COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY oms_core.py paper_api.py paper_store.py paper_seed.py ./
COPY stream_bus.py market_pipe.py live_stream.py statement_check.py streaming.js streaming.css ./
COPY terminal.py feeds.py engine.py desk.py paper.py research.py lab.py ./
COPY private_bots.py bot_answers.py nse_calls.py nse_mcp.py openalgo_quotes.py ./
COPY options_flow.py context_feed.py experiments.py ./
COPY quant_lab.py pairs_lab.py portfolio_lab.py risk_paths.py ./
COPY index.html app.js style.css quant.js trading.js trading.css ./
COPY derivatives.py option_math.py vol_models.py volatility.js derivatives.js derivatives.css payoff.js payoff.css ./
COPY risk_api.py risk_engine.py risk_store.py risk_examples.py risk.js risk.css ./
COPY market_replay.py replay_engine.py replay_data.py replay_api.py replay_chart.js replay_chart.css replay.js replay.css ./
COPY walkforward.py experiment_store.py experiment_api.py study_audit.py ./
COPY posttrade.py posttrade_store.py posttrade_api.py operations.css studies.js settlement.js ./
COPY access.css access.js identity_api.py identity_store.py approval_api.py approval_store.py team_access.py ./

COPY outbox.py financial_events.py observability.py operations_api.py reliability.js reliability.css ./
COPY api_keys.py key_api.py quota_store.py quota_api.py tenant_directory.py workspace_api.py platform.js platform.css ./
COPY daily_close.py close_supervisor.py daily_worker.py close_api.py case_store.py case_api.py close.js close.css ./

USER 10001:10001
EXPOSE 8787
CMD ["python", "-B", "paper_api.py", "--host", "0.0.0.0", "--port", "8787", "--source", "demo"]
