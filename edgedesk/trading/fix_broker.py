"""Independent, fictional FIX broker accounts backed by Edge Desk's paper OMS."""
from datetime import datetime, timezone
from decimal import Decimal
import re

from edgedesk.trading import fix_wire as wire, fix_lifecycle as lifecycle, oms_core
from edgedesk.trading.matching import OrderBook

MARKS = {"INFY": 10000, "RELIANCE": 12500, "TCS": 20000}
SIDES = {"1": "BUY", "2": "SELL"}
POLICIES = {"1": "GTC", "3": "IOC", "4": "FOK"}
STATUS = {"OPEN": "0", "PARTIAL": "1", "FILLED": "2", "CANCELLED": "4"}
FIELDS = {
    "D": {11, 55, 54, 60, 38, 40, 44, 59},
    "G": {11, 41, 55, 54, 60, 38, 40, 44, 59},
    "F": {11, 41, 55, 54, 60, 38},
    "H": {11, 55, 54},
    "U1": {11, 55, 54, 38},
    "U3": {11, 19, 150, 31, 32, 58},
    "U4": {11, 55, 31},
}


def money(paise):
    return f"{paise // 100}.{paise % 100:02d}"


def price(text):
    if not re.fullmatch(r"[0-9]{1,7}(\.[0-9]{1,2})?", text):
        raise ValueError("Enter an INR limit with at most two decimals.")
    paise = int(Decimal(text) * 100)
    if not 0 < paise <= 100_000_000 or paise % 5:
        raise ValueError("The simulated tick is INR 0.05.")
    return paise


def quantity(value):
    if not re.fullmatch("[1-9][0-9]{0,5}", value):
        raise ValueError("Use a positive whole share quantity up to 999999.")
    return int(value)


def now():
    return datetime.now(timezone.utc).isoformat()


def require(ok, text):
    if not ok:
        raise ValueError(text)


class Broker:
    """A new instance per session. Never opens a broker, feed or database connection."""

    def __init__(self):
        self.state = oms_core.new_account()
        self.state["depth"] = {}
        for symbol, anchor in MARKS.items():
            oms_core.apply(self.state, dict(action="tick", symbol=symbol, price=anchor, volume=1000), now())
            book = OrderBook(anchor)
            for px, qty in ((anchor-5, 40), (anchor-10, 60), (anchor-15, 100)):
                book.submit("BUY", qty, px, "GTC")
            for px, qty in ((anchor, 40), (anchor+5, 60), (anchor+10, 100)):
                book.submit("SELL", qty, px, "GTC")
            self.state["depth"][symbol] = book.external()
        self.orders = {}
        self.by_ticket = {}
        self.used = set()
        self.serial = 0
        self.matches = {}
        self.origins = {}
        self.marks = dict(MARKS)

    def exec_id(self):
        self.serial += 1
        return f"E{self.serial:06d}"

    def report(self, order, event, *, trade=None, original=None, request=None, reason=None, execution=None):
        filled, total = order["filled"], order["qty"]
        avg = (Decimal(order["value"]) / (100 * filled)) if filled else Decimal(0)
        fields = {37: order["id"], 11: request or order["client"]}
        if original:
            fields[41] = original
        fields.update({17: "0" if event == "I" else execution or self.exec_id(), 150: event,
                       39: STATUS[order["status"]], 55: order["symbol"], 54: order["side"], 38: total})
        if trade:
            fields.update({32: trade["qty"], 31: money(trade["price"])})
        fields.update({151: total-filled if order["status"] in oms_core.PENDING else 0,
                       14: filled, 6: f"{avg:.6f}", 60: wire.utc()})
        if reason:
            fields[58] = reason
        return "8", fields

    def reject(self, msg, reason):
        kind = msg[35]
        client = msg.get(11, "NONE")[:40]
        if kind in ("F", "G"):
            orig = msg.get(41, "NONE")[:40]
            order = self.orders.get(orig)
            return "9", {37: order["id"] if order else "NONE", 11: client, 41: orig,
                         39: STATUS[order["status"]] if order else "8", 434: "1" if kind == "F" else "2",
                         102: "2" if order else "1", 58: reason}
        if kind == "D":
            return "8", {37: "NONE", 11: client, 17: self.exec_id(), 150: "8", 39: "8", 103: "99",
                         55: msg.get(55, "NONE")[:30], 54: msg.get(54, "1")[:1],
                         151: 0, 14: 0, 6: "0", 60: wire.utc(), 58: reason}
        return "j", {45: msg[34], 372: kind, 380: "0", 58: reason}

    def handle(self, msg):
        try:
            return self._request(msg)
        except ValueError as exc:
            return [self.reject(msg, str(exc))]

    def _request(self, m):
        kind = m[35]
        require(kind in FIELDS, "Unsupported message.")
        require(not set(m).difference(wire.HEADER, FIELDS[kind]), "Unsupported order field.")
        client = m.get(11, "")
        require(re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", client), "Invalid ClOrdID.")
        if kind != "H":
            require(client not in self.used, "Duplicate ClOrdID.")
            self.used.add(client)
        if kind == "U3":
            event = m.get(150)
            required = {11, 19, 150, 58} | ({31, 32} if event == "G" else set())
            require(set(m).difference(wire.HEADER) == required, "Invalid correction or bust fields.")
            return lifecycle.amend(self, event, m[19], quantity(m[32]) if event=="G" else None,
                                   price(m[31]) if event=="G" else None, m[58], now())
        if kind == "U4":
            require(m.get(55) in MARKS, "Choose a simulated symbol.")
            self.marks[m[55]] = price(m.get(31, ""))
            return [("U5", {11:client,55:m[55],31:m[31],58:"Simulated risk mark updated"})]
        symbol, side = m.get(55), m.get(54)
        require(symbol in MARKS and side in SIDES, "Choose a simulated symbol and side.")
        if kind in ("D", "F", "G"):
            wire.timestamp(m.get(60, ""))
        prior = None
        if kind in ("F", "G", "H"):
            prior = self.orders.get(client if kind == "H" else m.get(41))
            require(prior and prior["symbol"] == symbol and prior["side"] == side,
                    "Unknown order or symbol/side mismatch.")
            if kind == "H":
                return [self.report(prior, "I")]
            require(prior["client"] == m[41] and prior["status"] in oms_core.PENDING,
                    "Use the current working ClOrdID.")
        qty = quantity(m.get(38, ""))
        if kind == "F":
            require(qty == prior["qty"], "Cancel quantity must equal total order quantity.")
            oms_core.apply(self.state, dict(action="cancel", order_id=prior["ticket"]), now())
            prior["status"] = "CANCELLED"
            return [self.report(prior, "4", original=m[41], request=client)]

        cmd = dict(action="exchange", symbol=symbol, side=SIDES[side], qty=qty,
                   market=self.state["depth"][symbol])
        output = []
        if kind == "U1":
            # Private simulator control, never a customer trade request.
            cmd["flow"] = True
        else:
            require(m.get(40) in ("1", "2") and m.get(59) in POLICIES,
                    "Use market or limit and specify GTC, IOC or FOK.")
            limit = m[40] == "2"
            require(limit == (44 in m), "Price required only for a limit order.")
            cmd.update(kind="LIMIT" if limit else "MARKET", tif=POLICIES[m[59]],
                       price=price(m[44]) if limit else None)
            if prior:
                require(qty > prior["filled"], "Total must exceed cumulative fills.")
                old = self.state["orders"][prior["ticket"]-1]
                cmd.update(qty=qty-prior["filled"], replace_id=prior["ticket"], expected_filled=old["filled"])
                basis = cmd["price"] if limit else MARKS[symbol]
                require(prior["value"] + cmd["qty"] * basis <= self.state["limits"]["max_order"],
                        "Replacement exceeds the total order limit.")
        result = oms_core.apply(self.state, cmd, now())
        if kind != "U1":
            ticket = result["order_id"]
            order = dict(id=prior["id"] if prior else f"P{ticket:06d}", client=client,
                         ticket=ticket, symbol=symbol, side=side, qty=qty,
                         price=cmd["price"], tif=cmd["tif"], kind=cmd["kind"],
                         filled=prior["filled"] if prior else 0, value=prior["value"] if prior else 0)
            order["status"] = "PARTIAL" if order["filled"] else "OPEN"
            if prior:
                del self.by_ticket[prior["ticket"]]
                prior.update(order)
                order = prior
            self.orders[client] = self.by_ticket[ticket] = order
            output.append(self.report(order, "5" if prior else "0", original=m.get(41)))
        for trade in result["trades"]:
            if not trade["order_id"]:
                continue
            item = self.by_ticket[trade["order_id"]]
            item["filled"] += trade["qty"]
            item["value"] += trade["qty"] * trade["price"]
            item["status"] = "FILLED" if item["filled"] == item["qty"] else "PARTIAL"
            # Capture the venue print before constructing the broker wire report.
            execution = self.exec_id()
            self.origins[execution] = trade["order_id"]
            ticket = self.state["orders"][trade["order_id"]-1]
            self.matches[execution] = dict(order=item["id"], symbol=ticket["symbol"],
                                           side="1" if ticket["side"] == "BUY" else "2",
                                           qty=trade["qty"], price=trade["price"], cumulative=item["filled"])
            output.append(self.report(item, "F", trade=trade, execution=execution))
        output.extend(self.cancellations())
        if kind == "U1":
            output.append(("U2", {11: client, 55: symbol, 58: "Simulated liquidity processed"}))
        return output

    def cancellations(self):
        output = []
        for ticket, item in self.by_ticket.items():
            current = self.state["orders"][ticket-1]
            if current["status"] == "CANCELLED" and item["status"] != "CANCELLED":
                item["status"] = "CANCELLED"
                output.append(self.report(item, "4", reason=current["reason"]))
        return output

    def checkpoint(self):
        return dict(state=self.state, serial=self.serial, used=sorted(self.used), matches=self.matches,
                    origins=self.origins, marks=self.marks,
                    orders=list(self.by_ticket.values()),
                    aliases={name:item["ticket"] for name,item in self.orders.items()})

    @classmethod
    def restore(cls, data):
        broker = cls.__new__(cls)
        broker.state, broker.serial = data["state"], data["serial"]
        broker.matches, broker.used = data["matches"], set(data["used"])
        broker.by_ticket = {o["ticket"]:o for o in data["orders"]}
        broker.orders = {k:broker.by_ticket[v] for k,v in data["aliases"].items()}
        broker.marks = data.get("marks", dict(MARKS))
        broker.origins = (data["origins"] if "origins" in data else
                          lifecycle.original_tickets(broker.state, broker.matches, broker.by_ticket))
        if not oms_core.view(broker.state)["integrity"]["ok"]:
            raise ValueError("Invalid FIX ledger.")
        return broker

    def snapshot(self):
        view = oms_core.view(self.state)
        depth = {}
        for symbol in MARKS:
            book = OrderBook.restore(self.state["depth"][symbol], oms_core.resting(self.state, symbol))
            depth[symbol] = dict(bids=book.depth("BUY"), asks=book.depth("SELL"))
        return dict(summary=view["summary"], positions=view["positions"], integrity=view["integrity"],
                    journal=view["journal"][:20], depth=depth, limits=view["limits"],
                    orders=[dict(o) for o in reversed(self.by_ticket.values())])
