"""Small, reproducible Isolation Forest for simulated trading activity.

Fit on generated normal traffic only. No external model, account pooling or
training on investigators' decisions. Scores express isolation, not intent.
"""
from collections import Counter
from functools import lru_cache
from math import ceil, log, log2
from random import Random
from statistics import median

MODEL = "paper-iforest-1"
SEED = 23156
TREES, SAMPLE, WARMUP = 48, 64, 8
NAMES = ("Size multiple", "Orders in 60s", "Rejections in 60s", "Side reversals", "Symbols in 60s")
DEFAULTS = dict(rejections=5, fast_seconds=10, volume_multiple=4, cutoff=64)


def vector(history, order):
    """One account only. The latest 32 prior decisions bound the activity graph."""
    rows = [h for h in history if 0 <= order["time"] - h["time"] <= 60] + [order]
    typical = median(h["qty"] for h in history)
    edges = Counter()
    last = {}
    for h in rows:
        if h["accepted"]:
            symbol, side = h["symbol"], h["side"]
            if symbol in last and last[symbol] != side:
                edges[symbol] += 1
            last[symbol] = side
    x = (round(order["qty"]/typical, 3), len(rows), sum(not h["accepted"] for h in rows),
         sum(edges.values()), len({h["symbol"] for h in rows}))
    return x, dict(reversals=dict(edges), median_qty=typical, revisions=[h["revision"] for h in rows])


def large_order(qty, typical):
    return qty >= max(10, 6*typical)


def _sim(seed, kind, *, include_size=False):
    rng = Random(seed)
    now = 0
    history = []
    for i in range(32):
        now += rng.randint(7, 52)
        history.append(dict(symbol=rng.choice("ABCD"), side=rng.choice(("BUY", "SELL")),
                            qty=rng.randint(1, 12), time=now, accepted=rng.random()>.06, revision=i))
    if kind in ("burst", "reversals", "rejects"):
        for i in range(rng.randint(8, 16)):
            now += rng.randint(1, 3)
            history.append(dict(symbol="A" if kind=="reversals" else rng.choice("ABCDEFGH"),
                                side="BUY" if i%2 else "SELL", time=now, revision=len(history),
                                qty=rng.randint(1, 12), accepted=kind!="rejects"))
    else:
        now += rng.randint(7, 52)
    row = dict(symbol="A", side="BUY", qty=rng.randint(40, 200) if kind=="size" else rng.randint(1, 12),
               time=now, accepted=kind!="rejects" and rng.random()>.05, revision=len(history))
    x, graph = vector(history[-32:], row)
    return (x, large_order(row["qty"], graph["median_qty"])) if include_size else x


def _correction(n):
    return 2 * (sum(1/k for k in range(1, n)) - (n-1)/n) if n>1 else 0


def _tree(rows, depth, rng):
    if len(rows) < 2 or depth >= ceil(log2(SAMPLE)):
        return depth + _correction(len(rows))
    columns = list(zip(*rows))
    varying = [i for i,c in enumerate(columns) if min(c)<max(c)]
    if not varying:
        return depth + _correction(len(rows))
    i = rng.choice(varying)
    lo, hi = min(columns[i]), max(columns[i])
    cut = lo + (hi-lo)*rng.random()
    left = [r for r in rows if r[i] <= cut]
    right = [r for r in rows if r[i] > cut]
    return i, cut, _tree(left, depth+1, rng), _tree(right, depth+1, rng)


def _path(node, x):
    while isinstance(node, tuple):
        i, cut, left, right = node
        node = left if x[i] <= cut else right
    return node


@lru_cache(maxsize=1)
def fitted():
    rows = [_sim(SEED+i, "normal") for i in range(320)]
    rng = Random(SEED)
    trees = [_tree(rng.sample(rows, SAMPLE), 0, rng) for _ in range(TREES)]
    return trees, tuple(median(col) for col in zip(*rows))


def score(x):
    trees, _ = fitted()
    avg = sum(_path(t, x) for t in trees) / len(trees)
    return round(100 * 2**(-avg/_correction(SAMPLE)), 2)


def explain(x, value):
    # Local sensitivity, one substitution at a time. Deltas need not add up.
    _, reference = fitted()
    rows = []
    for i, name in enumerate(NAMES):
        changed = list(x)
        changed[i] = reference[i]
        rows.append(dict(name=name, observed=x[i], typical=reference[i],
                         delta=round(value-score(changed), 2)))
    return sorted(rows, key=lambda r:-r["delta"])


@lru_cache(maxsize=1)
def holdout():
    return tuple((kind, score(_sim(SEED+1000+i, kind))) for i, kind in enumerate(
        ["normal"]*120 + [k for k in ("burst", "rejects", "reversals", "size") for _ in range(30)]))


@lru_cache(maxsize=1)
def size_validation():
    # A second, disjoint seed range for comparing the complementary size rule.
    rows = []
    for i, kind in enumerate(["normal"]*120 + ["size"]*30):
        x, large = _sim(SEED+10000+i, kind, include_size=True)
        rows.append((kind, score(x), large))
    return tuple(rows)


@lru_cache(maxsize=41)
def benchmark(cutoff):
    samples = holdout()
    tp = sum(k!="normal" and v>=cutoff for k,v in samples)
    fp = sum(k=="normal" and v>=cutoff for k,v in samples)
    fn = sum(k!="normal" and v<cutoff for k,v in samples)
    tn = len(samples)-tp-fp-fn
    comparison = {}
    for group in ("normal", "size"):
        subset = [(v,large) for k,v,large in size_validation() if k==group]
        comparison[group] = dict(count=len(subset), forest=sum(v>=cutoff for v,_ in subset),
                                 combined=sum(v>=cutoff or large for v,large in subset))
    return dict(tp=tp, fp=fp, tn=tn, fn=fn, cutoff=cutoff, samples=len(samples),
                size_check=comparison,
                precision=round(100*tp/(tp+fp), 1) if tp+fp else None,
                recall=round(100*tp/(tp+fn), 1),
                groups={k:sum(t==k and s>=cutoff for t,s in samples)
                        for k in ("normal","burst","rejects","reversals","size")})


def drift(samples):
    """Smoothed population stability index for the last 100 scores."""
    if len(samples) < 32:
        return None
    def bins(values):
        counts = Counter(sum(x>=v for v in (40,45,50,55,60,65)) for x in values)
        return [(counts[i]+1)/(len(values)+7) for i in range(7)]
    a = bins([v for k,v in holdout() if k=="normal"])
    b = bins(samples)
    return round(sum((x-y)*log(x/y) for x,y in zip(a,b)), 3)


def observe(profile, event, policy):
    """Update one rolling profile after scoring. Never use future trades."""
    cmd = event["command"]
    if (cmd["action"] not in ("order","exchange") or cmd.get("flow") or cmd.get("parent_id")
            or not cmd.get("symbol") or not cmd.get("qty")):
        return None
    history = profile.setdefault("history", [])
    row = dict(revision=event["revision"], at=event["at"], time=event["time"],
               symbol=cmd["symbol"], side=cmd["side"], qty=cmd["qty"],
               accepted=event["accepted"], order_id=event["receipt"].get("order_id"))
    sample = None
    if len(history) >= WARMUP:
        x, graph = vector(history, row)
        value = score(x)
        sample = dict(row, score=value, cutoff=policy["cutoff"], model=MODEL, graph=graph,
                      large=large_order(row["qty"], graph["median_qty"]),
                      features=dict(zip(NAMES,x)), hit=value>=policy["cutoff"])
        scores = profile.setdefault("scores", [])
        scores.append(value)
        del scores[:-100]
        latest = profile.setdefault("latest", [])
        latest.append(sample)
        del latest[:-12]
        profile["scored"] = profile.get("scored", 0)+1
        profile["hits"] = profile.get("hits", 0)+int(sample["hit"])
        if sample["hit"]:
            sample["reasons"] = explain(x, value)
    history.append(row)
    del history[:-32]
    return sample


def summary(profile, cutoff):
    history = profile.get("history", [])
    # Directed transitions between instrument-side nodes, no counterparty inference.
    nodes = [h["symbol"]+" "+h["side"] for h in history if h["accepted"]]
    graph = Counter(zip(nodes, nodes[1:]))
    links = [dict(source=a, target=b, count=n, reverse=graph[b,a] if a!=b else 0)
             for (a,b),n in graph.most_common(8)]
    return dict(model=MODEL, trees=TREES, seed=SEED, training=320, cutoff=cutoff,
                observed=len(history), warmup=WARMUP, scored=profile.get("scored",0),
                hits=profile.get("hits",0), latest=profile.get("latest",[])[::-1],
                scores=profile.get("scores",[]), drift=drift(profile.get("scores",[])),
                edges=links, benchmark=benchmark(cutoff),
                sweep={str(c): benchmark(c) for c in range(45,86)})
