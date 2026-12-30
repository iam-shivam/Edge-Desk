"""Internal runner for a verified demo release slot. Invoked by release.py in isolated mode."""
from contextlib import closing
import json
from pathlib import Path
import socket
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.request import build_opener, ProxyHandler

APP = Path(__file__).resolve().parents[1]
SLOT = APP.parent
sys.path.insert(0, str(APP))
import uvicorn

from edgedesk.operations.recovery import inspect_book
from edgedesk.streaming.stream_bus import EventBus
from edgedesk.trading.paper_store import PaperStore, database_engine
from edgedesk.web.paper_api import create_app


def application(testing):
    book = PaperStore(database_engine(SLOT/"paper.sqlite3"))
    if testing:
        book.start()
        books, slots = inspect_book(book.engine)
        if slots or len(books) != 1:
            raise RuntimeError("Staging requires a dedicated demo book")
    app = create_app(store=book, run_dashboard=not testing, run_outbox_worker=not testing,
                     run_close_worker=False, run_risk_worker=not testing, run_experiment_worker=not testing,
                     bus=EventBus("staging", url=""))
    if not testing:
        app.state.deployment_file = SLOT.parent.parent / "status.json"
        app.state.deployment_slot = SLOT.name
    return app


def probe():
    """Exercise real ASGI startup and HTTP routing on an ephemeral loopback port."""
    app = application(True)
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        opener = build_opener(ProxyHandler({}))

        def read(path):
            with opener.open(url+path, timeout=25) as response:
                return json.load(response)

        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
        worker = Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic()+90
            while not server.started:
                if not worker.is_alive() or monotonic() > deadline:
                    raise RuntimeError("Server start failed")
                sleep(.05)
            health = read("/api/v1/health")
            ledger = read("/api/v1/paper/reconcile")
            settlement = read("/api/v1/posttrade")
            control = read("/api/v1/ops/resilience")
            read("/api/v1/ops/deployments")
            with opener.open(url+"/deployments.js", timeout=15) as response:
                if not response.read(256):
                    raise RuntimeError("Missing dashboard")
            if (health["status"] != "ok" or health["source"] != "demo" or health["mode"] != "paper"
                    or not ledger["ok"] or not settlement["audit"]["ok"] or control["phase"] != "OPEN"):
                raise RuntimeError("Readiness checks failed")
        finally:
            server.should_exit = True
            worker.join(45)
        if worker.is_alive():
            raise RuntimeError("Staging probe did not stop")
    (SLOT/"probe.json").write_text(json.dumps(dict(ok=True, revision=ledger["revision"],
                                                       postings=ledger["postings"])), encoding="utf8")


if __name__ == "__main__":
    if sys.argv[1:] == ["probe"]:
        probe()
    elif len(sys.argv) == 3 and sys.argv[1] == "serve":
        uvicorn.run(application(False), host="127.0.0.1", port=int(sys.argv[2]), proxy_headers=False,
                    ws="websockets-sansio", ws_max_size=4096)
    else:
        raise SystemExit(2)
