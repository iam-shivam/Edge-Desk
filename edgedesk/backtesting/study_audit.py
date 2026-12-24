"""Reconcile test-period executions independently of the matching engine.

The research books are flat at each start. This check reconstructs signed cash,
fees and marked residuals from the report. It never posts to a paper account.
"""
from functools import lru_cache


def reconcile(report, config):
    settings = config["settings"]
    errors, rows, seen = [], [], set()
    symbols = sorted(config["symbols"])
    capital = len(symbols) * settings["capital"]

    def check(valid, message):
        if not valid:
            errors.append(message)

    def compare(scope, record, expected):
        for field, value in expected.items():
            check(record.get(field) == value, f"{scope} · {field} differs from executions.")

    def totals(items):
        return {k: sum(item[k] for item in items)
                for k in ("pnl", "fees", "slippage", "fills", "residual_qty", "trades")}

    previous = ""
    equity = capital
    days = []
    for day in report["days"]:
        date = day["day"]
        check(date > previous, f"{date} · duplicate or out-of-order test date.")
        previous = date
        check(sorted(leg["symbol"] for leg in day["legs"]) == symbols,
              f"{date} · symbol list differs from the experiment.")
        legs = []
        for leg in day["legs"]:
            scope = f"{date} {leg['symbol']}"
            balance = qty = fees = slip = last = 0
            for item in leg["executions"]:
                key = (date, leg["symbol"], item["order_id"], item["bar"])
                check(key not in seen, f"{scope} · duplicate execution.")
                seen.add(key)
                check(last <= item["bar"] <= 75 and item["time"][:10] == date,
                      f"{scope} · invalid execution sequence.")
                last = item["bar"]
                side = item["side"]
                check(side in ("BUY", "SELL") and item["qty"] > 0, f"{scope} · invalid side or quantity.")
                sign = 1 if side == "BUY" else -1
                price = max(1, (item["open"] * (10000 + sign * settings["slippage_bps"]) + 5000) // 10000)
                amount = item["qty"] * price
                fee = (amount * settings["fee_bps"] + 5000) // 10000
                compare(scope, item, dict(price=price, fee=fee))
                qty += sign * item["qty"]
                balance -= sign * amount + fee
                fees += fee
                slip += abs(price - item["open"]) * item["qty"]
                check(0 <= qty <= config["quantity"] and settings["capital"] + balance >= 0,
                      f"{scope} · inventory or cash limit breach.")
            marked = qty * leg["close"]
            result = dict(pnl=balance + marked, fees=fees, slippage=slip,
                          residual_qty=qty, fills=len(leg["executions"]), trades=int(bool(leg["executions"])))
            compare(scope, leg, result)
            legs.append(result)
            rows.append(dict(day=date, symbol=leg["symbol"], cash_delta=balance, marked=marked, **result))
        daily = totals(legs)
        equity += daily["pnl"]
        compare(date, day, dict(daily, equity=equity))
        days.append(dict(daily, fold=day["fold"], day=date))
    check(len(report["folds"]) == report["total_folds"] and
          len(days) == config["test"] * report["total_folds"] > 0, "Incomplete test windows.")
    for i, fold in enumerate(report["folds"], 1):
        period = [d for d in days if d["fold"] == i]
        check(fold["index"] == i and len(period) == config["test"] and period and
              fold["train_end"] < fold["test_start"] == period[0]["day"] and
              fold["test_end"] == period[-1]["day"], f"Window {i} · unexpected dates.")
        compare(f"Window {i}", fold, totals(period))
    summary = totals(days)
    compare("Report", report["summary"], dict(summary, equity=equity, capital=capital, test_days=len(days)))
    return dict(ok=not errors, errors=errors, rows=rows, **summary,
                difference=report["summary"]["pnl"] - summary["pnl"])


@lru_cache(maxsize=1)
def example():
    """Only synthetic inputs, even for a public-feed HTML export."""
    from edgedesk.backtesting import market_replay
    from edgedesk.backtesting import replay_data
    from edgedesk.backtesting import walkforward

    symbols = ["RELIANCE", "INFY", "HDFCBANK"]
    sessions = {s: replay_data.demo(s) for s in symbols}
    cfg = dict(symbols=symbols, train=10, test=5, models=["breakout", "trend"],
               quantity=10, settings=market_replay.DEFAULTS.copy(), source="demo")
    report = walkforward.calculate(dict(version=walkforward.VERSION, sessions=sessions, config=cfg))
    days = sorted(set.intersection(*(set(x) for x in sessions.values())))
    return dict(id=1, name="Opening range vs moving averages", config=cfg, version=walkforward.VERSION,
                digest=report["input_digest"], report_digest=walkforward.digest(report), first_day=days[0],
                calendar=days,
                last_day=days[-1], days=len(days), completed=len(report["folds"]), total=report["total_folds"],
                status="completed", attempts=1, recoveries=0, summary=report["summary"], report=report,
                audit=reconcile(report, cfg))
