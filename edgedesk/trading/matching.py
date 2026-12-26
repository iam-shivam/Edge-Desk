"""Small price-time matching engine. Prices are integer paise, size is in shares.

A queue position is local to one symbol and survives partial execution. External
liquidity belongs to simulated participants. Only the OMS can supply paper IDs.
"""
from collections import deque
from dataclasses import dataclass


@dataclass
class Lot:
    priority: int
    qty: int
    order_id: int | None = None


def opposite(side):
    return "SELL" if side == "BUY" else "BUY"


class OrderBook:
    """Few price levels per side, each with a FIFO queue. No wall clock or IO."""

    def __init__(self, anchor):
        self.anchor = anchor
        self.sequence = 0
        self.levels = {"BUY": {}, "SELL": {}}

    def prices(self, side):
        return sorted(self.levels[side], reverse=side == "BUY")

    def _rest(self, side, price, lot):
        self.levels[side].setdefault(price, deque()).append(lot)

    def submit(self, side, qty, price=None, tif="IOC", order_id=None):
        """Return the incoming priority, unfilled quantity and ordered executions.

        A market order has no price and can never rest. Plan before mutating so
        FOK or a self-cross rejection cannot consume even one share.
        """
        if side not in ("BUY", "SELL") or tif not in ("GTC", "IOC", "FOK"):
            raise ValueError("Choose a valid side and time in force.")
        if type(qty) is not int or not 1 <= qty <= 1_000_000:
            raise ValueError("Enter a positive whole share quantity up to 1,000,000.")
        if price is not None and (type(price) is not int or not 1 <= price <= 100_000_000):
            raise ValueError("Invalid limit price in paise.")
        if price is None and tif == "GTC":
            raise ValueError("Market orders must use IOC or FOK.")
        other = opposite(side)
        levels = self.levels[other]
        remaining, matches = qty, []
        for px in self.prices(other):
            if price is not None and (px > price if side == "BUY" else px < price):
                break
            for lot in levels[px]:
                if order_id is not None and lot.order_id is not None:
                    raise ValueError("This would match your own order. Cancel that order first.")
                size = min(remaining, lot.qty)
                matches.append(dict(price=px, qty=size, maker=lot.priority,
                                    order_id=order_id or lot.order_id))
                remaining -= size
                if not remaining:
                    break
            if not remaining:
                break
        if remaining and tif == "FOK":
            raise ValueError("Insufficient executable quantity for fill or kill.")
        self.sequence += 1
        for match in matches:
            px = match["price"]
            queue = levels[px]
            queue[0].qty -= match["qty"]
            if not queue[0].qty:
                queue.popleft()
                if not queue:
                    del levels[px]
        if remaining and tif == "GTC":
            self._rest(side, price, Lot(self.sequence, remaining, order_id))
        return self.sequence, remaining, matches

    def depth(self, side, count=10):
        rows = []
        for price in self.prices(side)[:count]:
            queue = self.levels[side][price]
            rows.append(dict(price=price, qty=sum(l.qty for l in queue), orders=len(queue),
                             own=sum(l.qty for l in queue if l.order_id is not None)))
        return rows

    def external(self):
        """Only fictional makers. Account orders always come from the locked OMS."""
        return dict(anchor=self.anchor, sequence=self.sequence,
                    lots=[[lot.priority, side, price, lot.qty]
                          for side, levels in self.levels.items()
                          for price, queue in levels.items()
                          for lot in queue if lot.order_id is None])

    @classmethod
    def restore(cls, market, orders):
        book = cls(market["anchor"])
        book.sequence = market["sequence"]
        lots = [(seq, side, price, qty, None) for seq, side, price, qty in market["lots"]]
        lots.extend((o["priority"], o["side"], o["price"], o["qty"]-o["filled"], o["id"])
                    for o in orders)
        last = 0
        for seq, side, price, qty, order_id in sorted(lots, key=lambda lot: lot[0]):
            if not last < seq <= book.sequence or qty <= 0:
                raise ValueError("Inconsistent exchange queue.")
            book._rest(side, price, Lot(seq, qty, order_id))
            last = seq
        bids, asks = book.prices("BUY"), book.prices("SELL")
        if bids and asks and bids[0] >= asks[0]:
            raise ValueError("Crossed resting exchange book.")
        return book

    def replenish(self, step):
        """Quote a bounded five-paise ladder. Never cross a resting paper order."""
        for offset, side in enumerate(("BUY", "SELL")):
            contra = self.prices(opposite(side))
            for distance in range(1, 11):
                price = self.anchor + (-5 if side == "BUY" else 5) * distance
                if not 1 <= price <= 100_000_000:
                    continue
                if contra and (price >= contra[0] if side == "BUY" else price <= contra[0]):
                    continue
                queue = self.levels[side].get(price, ())
                if step and queue and distance == 3 + (step + offset * 3) % 8:
                    # Simulate a maker refreshing one deeper level. Never
                    # cancel client shares or let new lots jump the queue.
                    queue = deque(lot for lot in queue if lot.order_id is not None)
                    self.levels[side][price] = queue
                if any(lot.order_id is None for lot in queue):
                    continue
                # Small lots near the touch make multi-price fills visible on a
                # default paper account. Further levels carry more size.
                size = 1 + ((distance * 13 + step * 7 + offset * 11) % 4) + (distance-1)**2
                if distance > 2:
                    size += (step // 3 + distance * 17 + offset * 5) % (distance * 3)
                for qty in (size, size + distance):
                    self.submit(side, qty, price, "GTC")
