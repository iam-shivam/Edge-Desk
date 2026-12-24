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
COPY edgedesk/ ./edgedesk/
COPY frontend/ ./frontend/
COPY paper_api.py terminal.py daily_worker.py ./

USER 10001:10001
EXPOSE 8787
CMD ["python", "-B", "paper_api.py", "--host", "0.0.0.0", "--port", "8787", "--source", "demo"]
