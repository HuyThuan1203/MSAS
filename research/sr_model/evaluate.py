"""Zone quality, placebo controls, M15 entries, trades with costs, and block-bootstrap intervals."""
import numpy as np

from data import H4, M15, MINUTE
from model import KINDS, band, mirror

E = {
    "react": 1.0,       # reaction: price moves 1 ATR away from the near edge before 1 ATR beyond the far edge
    "horizon": 30,      # bars of the zone's timeframe allowed for that race and for measuring the reach
    "wait": 32,         # M15 bars after the first touch in which a confirmation may appear (8 h = 2 H4 bars)
    "fail": 0.5,        # M15 close more than 0.5 ATR(H4) beyond the far edge: the idea is dead
    "buffer": 0.1,      # stop: this far (ATR H4) under the lowest low since the touch ...
    "risk_min": 0.5,    # ... but never closer than this to the entry
    "rr_min": 1.0,      # skip when target distance / stop distance is smaller
    "hold_min": 6,      # shortest time stop, H4 bars (normally = formation time of the leg)
}
ENTRIES = ("touch", "cisd", "spring", "mss")
EXITS = ("reach", "2R")  # target at the projected effect of the zone, or simply at twice the risk
WEEK4 = 28 * 24 * 60 * MINUTE


def placebo(z, legs, draws, rng, how):
    """`draws` fake zones per real one: same leg, birth, expiry, width and labels; only the price is changed.

    uniform   any price of the leg, equally likely
    permuted  the relative position (measured from the start of the leg) of ANOTHER leg's real zone of the same kind
    """
    n = len(z["lo"])
    x0, x1, up = (np.array([lg[k] for lg in legs])[z["leg"]] for k in ("x0", "x1", "up"))
    w = z["hi"] - z["lo"]
    room = np.maximum(x1 - x0 - w, 0)
    if how == "permuted":
        u = np.where(room > 0, (z["lo"] - x0) / np.where(room > 0, room, 1), 0.5).clip(0, 1)
        u = np.where(up, u, 1 - u)
    out = {k: np.repeat(v, draws) for k, v in z.items()}
    pos = np.empty((n, draws))
    for d in range(draws):
        if how == "uniform":
            pos[:, d] = rng.random(n)
        else:
            for kind in np.unique(z["kind"]):
                q = np.flatnonzero(z["kind"] == kind)
                pos[q, d] = u[rng.permutation(q)]
            pos[:, d] = np.where(up, pos[:, d], 1 - pos[:, d])
    out["lo"] = np.repeat(x0, draws) + pos.ravel() * np.repeat(room, draws)
    out["hi"] = out["lo"] + np.repeat(w, draws)
    out["draw"] = np.tile(np.arange(draws), n)
    out["src"] = np.repeat(np.arange(n), draws)
    return out


def first_touch(ex, z, tf, arm):
    """For every zone: exec bar of the first touch (-1 = none) and side (+1 = came from above, tested as support)."""
    h, l = ex["h"], ex["l"]
    s = np.searchsorted(ex["t"], z["known"])
    e = np.searchsorted(ex["t"], z["until"])
    n = len(z["lo"])
    bar, side = np.full(n, -1), np.zeros(n, np.int64)
    for i, (a, b, lo, hi, u) in enumerate(zip(s.tolist(), e.tolist(), z["lo"].tolist(), z["hi"].tolist(), (arm * z["atr"]).tolist())):
        if a >= b:
            continue
        sl, sh = l[a:b], h[a:b]
        up, dn = sl > hi + u, sh < lo - u
        iu, id_ = int(up.argmax()), int(dn.argmax())
        iu = iu if up[iu] else b
        id_ = id_ if dn[id_] else b
        if iu == id_:
            continue
        k = min(iu, id_)
        t = sl[k:] <= hi if iu < id_ else sh[k:] >= lo
        j = int(t.argmax())
        if t[j]:
            bar[i], side[i] = a + k + j, 1 if iu < id_ else -1
    return bar, side


def race(ex, z, bar, side, tf, e=E):
    """After the first touch: outcome 1 = reaction, 0 = break, nan = undecided; end time; reach in ATR.

    The touch bar can break the zone but cannot count as a reaction (its high may be older than the touch).
    A bar that does both counts as a break.
    """
    h, l, t = ex["h"], ex["l"], ex["t"]
    span = e["horizon"] * int(round(tf / (t[1] - t[0])))
    n = len(bar)
    res, reach, end = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.iinfo(np.int64).max)
    for i in np.flatnonzero(bar >= 0).tolist():
        a, b = bar[i], bar[i] + span
        u = z["atr"][i]
        if b > len(t):
            continue
        if side[i] > 0:
            near, away, against = z["hi"][i], h[a:b], l[a:b]
            broke = against <= z["lo"][i] - e["react"] * u
            fav = away - near
        else:
            near, away, against = z["lo"][i], l[a:b], h[a:b]
            broke = against >= z["hi"][i] + e["react"] * u
            fav = near - away
        j = int(broke.argmax()) if broke.any() else span
        win = fav[1:] >= e["react"] * u
        k = int(win.argmax()) + 1 if win.any() else span
        if min(j, k) < span:
            res[i] = float(k < j)
        reach[i] = max(0.0, fav[1:j].max()) / u if j > 1 else 0.0
        end[i] = t[b - 1]
    return res, end, reach


def block_diff(blk_a, num_a, blk_b=None, num_b=None, reps=4000, seed=7):
    """mean(a) [- mean(b)] with a 95 % interval from resampling whole 4-week blocks (both samples together)."""
    if not len(num_a) or (blk_b is not None and not len(num_b)):
        return {"n": len(num_a), "est": None, "lo": None, "hi": None, "se": None}
    ids = np.unique(blk_a if blk_b is None else np.r_[blk_a, blk_b])

    def sums(blk, x):
        j = np.searchsorted(ids, blk)
        return np.bincount(j, x, len(ids)), np.bincount(j, minlength=len(ids)).astype(float)
    w = np.random.default_rng(seed).multinomial(len(ids), np.full(len(ids), 1 / len(ids)), reps).astype(float)
    sa, na = sums(blk_a, num_a)
    est, sim = sa.sum() / na.sum(), (w @ sa) / np.maximum(w @ na, 1e-9)
    if blk_b is not None:
        sb, nb = sums(blk_b, num_b)
        est, sim = est - sb.sum() / nb.sum(), sim - (w @ sb) / np.maximum(w @ nb, 1e-9)
    lo, hi = np.percentile(sim, [2.5, 97.5])
    return {"n": len(num_a), "est": float(est), "lo": float(lo), "hi": float(hi), "se": float(sim.std())}


def block_rank_corr(blk, x, y, reps=4000, seed=7):
    """Spearman rank correlation with the same 4-week block interval."""
    x, y = (np.argsort(np.argsort(v)).astype(float) / len(v) for v in (x, y))
    ids, j = np.unique(blk, return_inverse=True)
    s = np.array([np.bincount(j, v, len(ids)) for v in (np.ones(len(x)), x, y, x * x, y * y, x * y)])

    def corr(m):
        n, a, b, aa, bb, ab = m
        return (n * ab - a * b) / np.sqrt((n * aa - a * a) * (n * bb - b * b))
    w = np.random.default_rng(seed).multinomial(len(ids), np.full(len(ids), 1 / len(ids)), reps).astype(float)
    lo, hi = np.percentile(corr(s @ w.T), [2.5, 97.5])
    return {"n": len(x), "est": float(corr(s.sum(axis=1))), "lo": float(lo), "hi": float(hi)}


def pick(events, mask):
    return {k: v[mask] for k, v in events.items() if isinstance(v, np.ndarray)}


def quality(m1_ex, z, legs, tf, draws, rng, arm, e=E):
    """Events table for real zones and both placebo families (one row per zone that was touched and decided)."""
    out = {}
    for name in ("real", "uniform", "permuted"):
        q = z if name == "real" else placebo(z, legs, draws, rng, name)
        bar, side = first_touch(m1_ex, q, tf, arm)
        res, end, reach = race(m1_ex, q, bar, side, tf, e)
        ok = res == res
        t = m1_ex["t"][np.maximum(bar, 0)]
        ev = {"t": t[ok], "end": end[ok], "res": res[ok], "reach": reach[ok], "kind": q["kind"][ok], "score": q["score"][ok],
              "bars": q["bars"][ok], "age": ((t - q["known"]) / tf)[ok], "leg": q["leg"][ok], "side": side[ok],
              "width": ((q["hi"] - q["lo"]) / q["atr"])[ok], "lo": q["lo"][ok], "hi": q["hi"][ok],
              # a fake zone keeps the leg of its real one, so it can cover part of the same prices
              "over": np.zeros(ok.sum(), bool) if name == "real" else ((q["lo"] < z["hi"][q["src"]]) & (q["hi"] > z["lo"][q["src"]]))[ok],
              "zones": len(q["lo"]), "touched": int((bar >= 0).sum())}
        ev["cause_v"], ev["cause_t"], ev["dens"] = np.array(
            [band(legs[j], a, b) for j, a, b in zip(ev["leg"], ev["lo"], ev["hi"])]).reshape(-1, 3).T
        out[name] = ev
    return out


def _exit(m1, i, stop, target, last, after):
    """Walk the minutes from i: stop first when a minute holds both; a gap through the stop fills at the open."""
    lo, hi = m1["l"][i:last], m1["h"][i:last]
    s = lo <= stop
    g = hi > target
    if after:  # limit fill inside minute i: its high may precede the fill
        g = g.copy()
        g[0] = False
    a = int(s.argmax()) if s.any() else len(s)
    b = int(g.argmax()) if g.any() else len(g)
    if a == b == len(s):
        return m1["c"][last - 1], last - 1, "time"
    if a <= b:
        return min(stop, m1["o"][i + a]) if a or not after else stop, i + a, "stop"
    return target, i + b, "target"


def _trade(m1, i, entry, stop, target, hold, after, atr, e):
    """`target` None means twice the risk."""
    risk = max(entry - stop, e["risk_min"] * atr)
    target = entry + 2 * risk if target is None else target
    if target - entry < e["rr_min"] * risk or i >= len(m1["t"]):
        return None
    stop = entry - risk
    last = int(np.searchsorted(m1["t"], m1["t"][i] + hold))
    if last >= len(m1["t"]):
        return None
    px, j, why = _exit(m1, i, stop, target, last, after)
    return {"t": int(m1["t"][i]), "end": int(m1["t"][j]) + MINUTE, "entry": entry, "stop": stop, "target": target, "exit": px,
            "risk": risk, "R": (px - entry) / risk, "costR": (abs(entry) + abs(px)) / risk, "why": why, "rr": (target - entry) / risk,
            "risk_atr": risk / atr}


def trades(ctx, z, bar, side, reach, entry_kind, exit_kind="reach", e=E):
    """One candidate trade per first touch. `costR` x cost-per-side = the cost in R.

    reach(cause_t) gives the projected effect in ATR, measured from the near edge.
    """
    out = []
    for i in np.flatnonzero(bar >= 0).tolist():
        m1, ex, sig = ctx[side[i]]
        lo, hi = (z["lo"][i], z["hi"][i]) if side[i] > 0 else (-z["hi"][i], -z["lo"][i])
        a, t0 = z["atr"][i], int(bar[i])
        target = hi + reach(z["cause_t"][i]) * a if exit_kind == "reach" else None
        hold = max(e["hold_min"], z["bars"][i]) * H4
        if entry_kind == "touch":
            j = int(np.searchsorted(m1["t"], ex["t"][t0]))
            hit = np.flatnonzero(m1["l"][j:j + 15] <= hi)
            if not len(hit):
                continue
            j += int(hit[0])
            tr = _trade(m1, j, min(hi, m1["o"][j]), lo - e["fail"] * a, target, hold, True, a, e)
            sig_t = t0
        else:
            s = slice(t0, min(t0 + e["wait"], len(ex["t"])))
            c = ex["c"][s]
            dead = c < lo - e["fail"] * a
            if entry_kind == "spring":
                b = sig["sl_bar"][s]
                lvl = np.where(b >= t0, ex["l"][np.maximum(b, 0)], np.nan)
                ok = (ex["l"][s] < lvl) & (c > lvl)
            else:
                ok = sig[entry_kind][s]
            if not ok.any():
                continue
            k = int(ok.argmax())
            if dead[:k + 1].any():
                continue
            sig_t = t0 + k
            j = int(np.searchsorted(m1["t"], ex["t"][sig_t] + M15))
            if j >= len(m1["t"]):
                continue
            tr = _trade(m1, j, m1["o"][j], ex["l"][t0:sig_t + 1].min() - e["buffer"] * a, target, hold, False, a, e)
        if tr:
            tr.update(zone=i, side=int(side[i]), touch=int(ex["t"][t0]), signal=int(ex["t"][sig_t]), score=float(z["score"][i]),
                      draw=int(z["draw"][i]) if "draw" in z else 0)
            out.append(tr)
    return out


def one_at_a_time(tr):
    """Keep a trade only when the previous one is closed; at the same minute the higher score goes first."""
    keep, busy = [], -1
    for x in sorted(tr, key=lambda x: (x["t"], -x["score"])):
        if x["t"] >= busy:
            keep.append(x)
            busy = x["end"]
    return keep


def no_zone(ctx, atr_h4, entry_kind, exit_kind, dist, hold, rng, e=E):
    """The same M15 confirmation taken anywhere, without zones: stop under the lowest low of the previous 4 hours,
    target at the median distance (ATR H4) and time stop of the real trades. For "touch": random times and sides."""
    out = []
    for sd in (1, -1):
        m1, ex, sig = ctx[sd]
        n = len(ex["t"])
        if entry_kind == "touch":
            q = np.sort(rng.choice(n - 1, 4000, replace=False))
        elif entry_kind == "spring":
            b = sig["sl_bar"]
            lvl = np.where(b >= np.arange(n) - 16, ex["l"][np.maximum(b, 0)], np.nan)
            q = np.flatnonzero((ex["l"] < lvl) & (ex["c"] > lvl))
        else:
            q = np.flatnonzero(sig[entry_kind])
        for t in q.tolist():
            a = atr_h4[t]
            j = int(np.searchsorted(m1["t"], ex["t"][t] + M15))
            if t < 16 or a != a or j >= len(m1["t"]):
                continue
            entry = m1["o"][j]
            tr = _trade(m1, j, entry, ex["l"][t - 15:t + 1].min() - e["buffer"] * a, entry + dist * a if exit_kind == "reach" else None, hold, False, a, e)
            if tr:
                tr.update(side=sd, score=float(rng.random()), draw=0)
                out.append(tr)
    return out


def context(m1, ex, signals, theta):
    """Per side: minutes, M15 bars and their confirmations (the short side is the mirrored market)."""
    mx, m1m = mirror(ex), mirror(m1)
    return {1: (m1, ex, signals(ex, theta)), -1: (m1m, mx, signals(mx, theta))}
