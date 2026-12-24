"""Paper-only walk-forward experiments. The dashboard never submits raw market bars."""
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import Field, model_validator

from edgedesk.backtesting import market_replay
from edgedesk.trading.paper_store import Conflict
from edgedesk.backtesting.replay_api import Input, Qty, Settings
from edgedesk.backtesting import replay_data
from edgedesk.market.research import SYMS
from edgedesk.backtesting import walkforward

BASE = "/api/v1/experiments"
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_-]{1,96}$")]
Id = Annotated[int, Field(gt=0, le=2147483647)]
Model = Literal["hold", "breakout", "trend"]


class Experiment(Input):
    name: Annotated[str, Field(min_length=1, max_length=72)]
    symbols: Annotated[list[str], Field(min_length=1, max_length=6)]
    source: Literal["demo", "scanner"] = "demo"
    train: Annotated[int, Field(ge=2, le=29)] = 10
    test: Annotated[int, Field(ge=1, le=15)] = 5
    models: Annotated[list[Model], Field(min_length=1, max_length=3)] = Field(
        default_factory=lambda: ["hold", "breakout", "trend"])
    quantity: Qty = 10
    settings: Settings = Field(default_factory=lambda: Settings(**market_replay.DEFAULTS))

    @model_validator(mode="after")
    def validate_config(self):
        if not self.name.strip() or not self.name.isprintable():
            raise ValueError("Use a visible name.")
        if len(set(self.symbols)) != len(self.symbols) or any(s not in SYMS for s in self.symbols):
            raise ValueError("Use distinct watchlist stocks.")
        if len(set(self.models)) != len(self.models):
            raise ValueError("Use distinct models.")
        return self


@lru_cache(maxsize=1)
def _demo():
    return {s: sorted(replay_data.demo(s)) for s in SYMS}


def _call(operation, *args):
    try:
        return operation(*args)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, "Experiment not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def router(store, worker, replays, token):
    routes = APIRouter(prefix=BASE)

    @routes.get("")
    def catalog():
        with replays.lock:
            scanner = {s: sorted(days) for s, days in replays.feed.items() if days}
        return dict(csrf=token, account=store.source, storage=store.engine.dialect.name,
                    worker=worker.is_alive(), version=walkforward.VERSION, demo=_demo(), scanner=scanner,
                    settings=market_replay.DEFAULTS, runs=store.recent())

    @routes.post("", status_code=202)
    def submit(body: Experiment, key: Key):
        def snapshot():
            if body.source == "demo":
                return {s: replay_data.demo(s) for s in body.symbols}
            with replays.lock:
                # observe() swaps in a new dictionary. Existing complete sessions never mutate.
                return {s: replays.feed.get(s, {}) for s in body.symbols}

        saved = _call(store.enqueue, key, body.name.strip(), body.model_dump(exclude={"name"}), snapshot)
        worker.wake()
        return saved

    @routes.get("/{run_id}")
    def detail(run_id: Id):
        return _call(store.detail, run_id)

    @routes.post("/{run_id}/{action}", status_code=202)
    def control(run_id: Id, action: Literal["cancel", "retry", "rerun"], key: Key, body: Input):
        saved = _call(store.control, key, run_id, action)
        worker.wake()
        return saved

    return routes
