"""Isolated, single-equity replay. No database, wall clock, broker or external state.

Bars and commands are one-based. An order after N closes is first eligible at
open N+1+latency. The previous completed volume is a liquidity proxy shared
FIFO across both sides. A bar's high, low and eventual volume never influence
its opening fills. Money is integer paise including fees in the cost basis.
"""
from itertools import groupby

PENDING = {"OPEN", "PARTIAL"}


def _integer(value, label, minimum=1, maximum=None):
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"Invalid {label}.")
    return value


def _rounded(amount, numerator, denominator=10_000):
    """Nearest paise, ties up, for nonnegative amounts."""
    return (amount * numerator + denominator // 2) // denominator


class _Book:
    def __init__(self, settings):
        self.capital = self.cash = _integer(settings["capital"], "capital")
        self.fee = _integer(settings["fee_bps"], "fee", 0, 10_000)
        self.slip = _integer(settings["slippage_bps"], "slippage", 0, 10_000)
        self.participation = _integer(settings["participation_bps"], "participation", 0, 10_000)
        self.latency = _integer(settings["latency"], "latency", 0)
        self.loss = _integer(settings["loss_bps"], "loss limit", 1, 10_000)
        self.qty = self.cost = self.fees = self.realized = 0
        self.reserved = self.held_qty = 0
        self.halted = False
        self.peak = self.capital
        self.drawdown = 0
        self.orders, self.fills, self.events, self.curve = [], [], [], []

    def event(self, message):
        self.events.append(dict(bar=self.bar, message=message))

    def execution_price(self, price, buy):
        return max(1, _rounded(price, 10_000 + (self.slip if buy else -self.slip)))

    def reserve(self, order, qty):
        # A limit cannot spend beyond its cap. Market and stop commitments
        # are estimates and are checked again against actual slipped fills.
        value = order["basis"] * qty
        return value + _rounded(value, self.fee)

    def close_order(self, order, status, reason):
        if order["status"] in PENDING:
            self.reserved -= order["reserved"]
            if order["side"] == "SELL":
                self.held_qty -= order["qty"] - order["filled"]
        order.update(status=status, reason=reason, reserved=0)
        self.event(f"#{order['id']} {status} · {reason}")

    def risk(self, mark):
        equity = self.cash + self.qty * mark
        if not self.halted and (self.capital - equity) * 10_000 >= self.capital * self.loss:
            self.halted = True
            self.event("Daily loss reached. New buys blocked for this session. Sells remain available.")
            for order in self.orders:
                if order["side"] == "BUY" and order["status"] in PENDING:
                    self.close_order(order, "CANCELLED", "Daily loss reached.")
        return equity

    def submit(self, cmd, mark, last):
        if cmd["action"] == "cancel":
            key = _integer(cmd["order_id"], "order ID")
            if key > len(self.orders) or self.orders[key-1]["status"] not in PENDING:
                self.event(f"Cancel #{key} declined · no such working order.")
            else:
                self.close_order(self.orders[key-1], "CANCELLED", "Cancelled by user.")
            return

        side, kind, price = cmd["side"], cmd["kind"], cmd.get("price")
        if (cmd["action"] != "order" or side not in ("BUY", "SELL")
                or kind not in ("LIMIT", "STOP", "MARKET")):
            raise ValueError("Invalid replay command.")
        qty = _integer(cmd["qty"], "order quantity")
        if kind == "MARKET":
            if price is not None:
                raise ValueError("A market order does not take a price.")
        else:
            _integer(price, "limit or stop price")
        basis = price if kind == "LIMIT" else self.execution_price(max(mark, price or 0), True)
        order = dict(id=len(self.orders) + 1, after=self.bar, side=side, kind=kind, qty=qty,
                     price=price, basis=basis, filled=0, reserved=0, triggered=False, status="NEW",
                     eligible_bar=self.bar + 1 + self.latency, reason="")
        self.orders.append(order)
        if last:
            return self.close_order(order, "REJECTED", "Session closed. No later opening price.")
        if side == "BUY":
            if self.halted:
                return self.close_order(order, "REJECTED", "Daily loss reached.")
            amount = self.reserve(order, qty)
            if amount > self.cash - self.reserved:
                return self.close_order(order, "REJECTED", "Insufficient unreserved cash including fees.")
            self.reserved += amount
            order["reserved"] = amount
        else:
            if qty > self.qty - self.held_qty:
                return self.close_order(order, "REJECTED", "Insufficient unreserved shares.")
            self.held_qty += qty
        order["status"] = "OPEN"
        self.event(f"#{order['id']} {side} {qty} {kind} queued after bar {self.bar}.")

    def fill(self, order, opening, price, qty):
        buy = order["side"] == "BUY"
        value = qty * price
        fee = _rounded(value, self.fee)
        remaining = order["qty"] - order["filled"] - qty
        if buy:
            revised = self.reserved - order["reserved"]
            reserve = self.reserve(order, remaining)
            if revised + reserve + value + fee > self.cash:
                self.close_order(order, "CANCELLED", "Fill and remaining commitment exceed available cash.")
                return False
            self.reserved = revised + reserve
            order["reserved"] = reserve
            self.cash -= value + fee
            self.qty += qty
            self.cost += value + fee
        else:
            # Average-cost inventory. A final sale always consumes the residual paise.
            basis = _rounded(self.cost, qty, self.qty)
            self.cost -= basis
            self.qty -= qty
            self.held_qty -= qty
            self.cash += value - fee
            self.realized += value - fee - basis
        self.fees += fee
        order["filled"] += qty
        order["status"] = "PARTIAL" if remaining else "FILLED"
        self.fills.append(dict(bar=self.bar, order_id=order["id"], side=order["side"],
                               qty=qty, open=opening, price=price, fee=fee))
        self.event(f"#{order['id']} {order['status']} · {qty} shares at open with modeled costs.")
        self.risk(opening)
        return True

    def match(self, opening, previous_volume):
        self.risk(opening)
        capacity = previous_volume * self.participation // 10_000
        for order in self.orders:
            if order["status"] not in PENDING or self.bar < order["eligible_bar"]:
                continue
            buy = order["side"] == "BUY"
            price = self.execution_price(opening, buy)
            trigger = order["price"]
            if order["kind"] == "LIMIT" and (price > trigger if buy else price < trigger):
                continue
            if order["kind"] == "STOP" and not order["triggered"]:
                if opening < trigger if buy else opening > trigger:
                    continue
                order["triggered"] = True
                self.event(f"#{order['id']} stop triggered at an eligible open.")
            qty = min(capacity, order["qty"] - order["filled"])
            if qty and self.fill(order, opening, price, qty):
                capacity -= qty

    def mark(self, close):
        equity = self.risk(close)
        self.peak = max(self.peak, equity)
        dd = 100 * (self.peak - equity) / self.peak
        self.drawdown = max(self.drawdown, dd)
        self.curve.append(dict(equity=equity, drawdown_pct=dd))
        if (not 0 <= self.reserved <= self.cash or not 0 <= self.held_qty <= self.qty
                or self.cash + self.cost != self.capital + self.realized):
            raise ArithmeticError("Replay balances did not reconcile.")

    def result(self, close):
        unrealized = self.qty * close - self.cost
        summary = dict(cash=self.cash, reserved=self.reserved, available=self.cash-self.reserved,
                       qty=self.qty, available_qty=self.qty-self.held_qty, equity=self.curve[-1]["equity"],
                       realized=self.realized, unrealized=unrealized, pnl=self.realized + unrealized,
                       fees=self.fees, drawdown_pct=self.drawdown, halted=self.halted)
        return dict(summary=summary, curve=self.curve, orders=self.orders, fills=self.fills, events=self.events)


def simulate(bars, commands, settings, cursor):
    """Replay a validated session prefix. Callers own timestamps and OHLC validation.

    No state persists across calls. The final close expires working orders,
    leaving held shares marked to the last close without a fabricated sale.
    """
    _integer(cursor, "cursor", 1, len(bars))
    if len(bars) > 75:
        raise ValueError("Use at most 75 five-minute bars.")
    book = _Book(settings)
    groups = groupby(commands, key=lambda c: _integer(c["after"], "command bar"))
    after, actions = next(groups, (None, None))
    volume = 0
    for index, bar in enumerate(bars[:cursor], 1):
        book.bar = index
        book.match(_integer(bar["open"], "open"), volume)
        close = _integer(bar["close"], "close")
        book.mark(close)
        last = index == len(bars)
        if last:
            for order in book.orders:
                if order["status"] in PENDING:
                    book.close_order(order, "EXPIRED", "Session ended. Remainder expired.")
        if after == index:
            for cmd in actions:
                book.submit(cmd, close, last)
            after, actions = next(groups, (None, None))
            if after is not None and after < index:
                raise ValueError("Use commands in replay order.")
        volume = bar.get("volume")
        volume = 0 if volume is None else _integer(volume, "volume", 0)
    return book.result(close)
