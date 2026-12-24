"""Top-down support/resistance model: detector, zones, score and M15 confirmation. Pure functions, numpy only.

Everything is measured in two units, so one parameter set serves every timeframe (the fractal assumption):
price in ATR of the timeframe, time in bars of the timeframe. All outputs carry the bar at which they become
KNOWN; nothing computed at bar k reads data after the close of bar k.
"""
import numpy as np

from data import MINUTE

KINDS = ("POC", "HVN", "LVN", "VAE")
P = {
    "atr_n": 14,        # bars in the average true range
    "bin": 0.1,         # profile bin, ATR
    "core": 0.7,        # a node extends while its density >= core x peak density
    "hvn_min": 1.2,     # a secondary node needs a peak >= 1.2 x mean density of the leg
    "lvn_max": 0.5,     # a low-volume node is where density <= 0.5 x mean density, between two nodes
    "va": 0.70,         # value area share of volume ...
    "va_out": 0.80,     # ... and the outer share: the zone at the value edge spans 70 % -> 80 %
    "w_max": 1.5,       # widest zone, ATR
    "arm": 1.0,         # price must first stand this far (ATR) outside a zone; its return is the "first touch"
    "ttl": 5.0,         # a zone stays valid for ttl x its formation time (bars of its leg)
    "vol_n": 100,       # bars in the median volume that makes "cause" dimensionless
    "rank_n": 500,      # score components are ranked against at most this many earlier zones
}


def atr(b, n):
    """Simple mean of the last n true ranges, usable at the close of each bar (nan before)."""
    pc = np.r_[b["c"][0], b["c"][:-1]]
    tr = np.maximum(b["h"], pc) - np.minimum(b["l"], pc)
    s = np.cumsum(np.r_[0.0, tr])
    out = np.full(len(tr), np.nan)
    out[n - 1:] = (s[n:] - s[:-n]) / n
    return out


def pivots(b, a, theta):
    """Major swings: rows (pivot bar, +1 high / -1 low, bar whose CLOSE confirmed it).

    An extreme becomes a pivot only when a later bar closes theta x ATR away from it.
    """
    h, l, c = b["h"].tolist(), b["l"].tolist(), b["c"].tolist()
    a = a.tolist()
    out, up = [], None
    hi = lo = 0
    for i in range(len(c)):
        if h[i] > h[hi]:
            hi = i
        if l[i] < l[lo]:
            lo = i
        if a[i] != a[i]:
            continue
        if up is not False and hi < i and c[i] <= h[hi] - theta * a[i]:
            out.append((hi, 1, i))
            up, lo = False, hi + 1 + int(np.argmin(l[hi + 1:i + 1]))
            hi = i
        elif up is not True and lo < i and c[i] >= l[lo] + theta * a[i]:
            out.append((lo, -1, i))
            up, hi = True, lo + 1 + int(np.argmax(h[lo + 1:i + 1]))
            lo = i
    return np.array(out, dtype=np.int64).reshape(-1, 3)


def cum_profile(l, h, w, x0, dx, n):
    """Cumulative weight traded below each of the n+1 edges x0 + k*dx.

    ASSUMPTION: inside one minute the volume is spread evenly between its low and high (klines do not say where).
    """
    l = l - x0
    h = np.maximum(h - x0, l + 0.01 * dx)
    s = w / (h - l)
    k = np.arange(n + 1)
    x = k * dx

    def ramp(p):  # sum of s * max(x - p, 0) for every edge x
        i = np.clip(np.ceil(p / dx).astype(np.int64), 0, n + 1)
        return x * np.cumsum(np.bincount(i, s, n + 2))[:-1] - np.cumsum(np.bincount(i, s * p, n + 2))[:-1]
    return np.clip(np.maximum.accumulate(ramp(l) - ramp(h)), 0, w.sum())


def nodes(cum, p=P):
    """Zones of one profile as (kind, first bin, last bin + 1), all read from the shape of the profile itself."""
    d = np.diff(cum)
    n = len(d)
    if n < 5 or cum[-1] <= 0:
        return []
    d = np.convolve(np.pad(d, 2, mode="edge"), [1 / 9, 2 / 9, 3 / 9, 2 / 9, 1 / 9], "valid")
    mean, half = d.mean(), int(p["w_max"] / p["bin"] / 2)
    out, free = [], np.ones(n, bool)
    for r in range(3):  # POC, then at most two more nodes
        m = int(np.argmax(np.where(free, d, -1)))
        peak = d[m]
        if r and (not free[m] or peak < p["hvn_min"] * mean):
            break
        a = z = m
        while a > max(0, m - half) and d[a - 1] >= p["core"] * peak:
            a -= 1
        while z < min(n - 1, m + half) and d[z + 1] >= p["core"] * peak:
            z += 1
        local = d[m] >= d[max(0, m - 1)] and d[m] >= d[min(n - 1, m + 1)]
        if local and free[a:z + 1].all():
            out.append(("HVN" if r else "POC", a, z + 1))
        free[max(0, a - 1):z + 2] = False
        while a > 0 and d[a - 1] <= d[a]:  # the slopes of a node are not a new node
            a -= 1
            free[a] = False
        while z < n - 1 and d[z + 1] <= d[z]:
            z += 1
            free[z] = False
    lows = np.flatnonzero(d <= p["lvn_max"] * mean)
    tall = np.flatnonzero(d >= mean)
    runs = np.split(lows, np.flatnonzero(np.diff(lows) > 1) + 1) if len(lows) else []
    runs = [r for r in runs if tall[0] < r[0] and r[-1] < tall[-1]]
    if runs:
        r = min(runs, key=lambda q: d[q].min())
        m = int(np.argmin(d[r]))  # a wide gap is cut to the widest allowed zone around its emptiest price
        r = r[max(0, min(m - half, len(r) - 2 * half)):][:2 * half]
        out.append(("LVN", int(r[0]), int(r[-1]) + 1))
    a = z = int(np.argmax(d))
    tot, got, edge = d.sum(), d[a], None
    while got < p["va_out"] * tot:
        if edge is None and got >= p["va"] * tot:
            edge = (a, z)
        below, above = d[a - 1] if a else -1.0, d[z + 1] if z < n - 1 else -1.0
        if above >= below:
            z += 1
            got += above
        else:
            a -= 1
            got += below
    if edge:
        if a < edge[0]:
            out.append(("VAE", max(a, edge[0] - 2 * half), edge[0]))
        if z > edge[1]:
            out.append(("VAE", edge[1] + 1, min(z, edge[1] + 2 * half) + 1))
    return out


def rank_before(x, n):
    """Share of the previous (at most n) values that are <= x[i]: a percentile that never sees the future."""
    out = np.full(len(x), 0.5)
    for i in range(20, len(x)):
        w = x[max(0, i - n):i]
        out[i] = np.mean(w <= x[i])
    return out


def zones(m1, b, tf, theta, p=P):
    """All zones of one timeframe as a dict of equal-length arrays, plus the legs they come from.

    known   ms, close of the bar that confirmed the leg: the zone does not exist before this instant
    lo, hi  prices; atr = ATR at the confirming bar (frozen)
    cause_v volume traded inside the zone, in median bar volumes; cause_t time spent inside it, in bars
    dens    volume density of the zone / mean density of its leg
    bars    formation time of the leg (bars); the zone expires after ttl x bars
    """
    a = atr(b, p["atr_n"])
    pv = pivots(b, a, theta)
    rows, legs = [], []
    for (i0, s0, _), (i1, _, k) in zip(pv[:-1], pv[1:]):
        t0, t1 = b["t"][i0], b["t"][i1] + tf
        q0, q1 = np.searchsorted(m1["t"], (t0, t1))
        l, h, v = m1["l"][q0:q1], m1["h"][q0:q1], m1["v"][q0:q1]
        x0, x1, dx = l.min(), h.max(), p["bin"] * a[k]
        n = int(np.ceil((x1 - x0) / dx - 1e-9))
        cv, ct = cum_profile(l, h, v, x0, dx, n), cum_profile(l, h, np.ones(len(l)), x0, dx, n)
        unit = np.median(b["v"][max(0, k - p["vol_n"] + 1):k + 1])
        if not (n >= 5 and unit > 0):
            continue
        j = len(legs)
        bars = int(i1 - i0 + 1)
        known = b["t"][k] + tf
        legs.append({"i0": int(i0), "i1": int(i1), "k": int(k), "up": s0 < 0, "x0": x0, "x1": x1, "atr": a[k],
                     "known": known, "bars": bars, "dx": dx, "cv": cv / unit, "ct": ct * MINUTE / tf})
        for kind, u, w in nodes(cv, p):
            rows.append((KINDS.index(kind), j, known, x0 + u * dx, x0 + w * dx, a[k], bars, *band(legs[j], x0 + u * dx, x0 + w * dx)))
    names = ("kind", "leg", "known", "lo", "hi", "atr", "bars", "cause_v", "cause_t", "dens")
    cols = np.array(rows, dtype=np.float64).reshape(-1, len(names)).T
    z = dict(zip(names, cols))
    for k in ("kind", "leg", "known", "bars"):
        z[k] = z[k].astype(np.int64)
    z["until"] = z["known"] + (p["ttl"] * z["bars"] * tf).astype(np.int64)
    z["conf"] = np.zeros(len(rows))
    z["score"] = np.zeros(len(rows))
    for kind in range(len(KINDS)):
        q = np.flatnonzero(z["kind"] == kind)
        for n, i in enumerate(q):  # confluence: cause of OLDER, still valid zones of any kind-mate at the same price
            o = q[max(0, n - 60):n]
            o = o[(z["until"][o] > z["known"][i]) & (z["leg"][o] < z["leg"][i]) & (z["lo"][o] < z["hi"][i]) & (z["hi"][o] > z["lo"][i])]
            z["conf"][i] = z["cause_v"][o].sum()
        parts = [rank_before(z[c][q], p["rank_n"]) for c in ("cause_v", "cause_t", "dens", "conf")]
        z["score"][q] = 100 * np.mean(parts, axis=0) if len(q) else 0
    return z, legs


def band(leg, lo, hi):
    """(volume cause, time cause, relative density) of any price band inside a leg's profile."""
    e = leg["x0"] + leg["dx"] * np.arange(len(leg["cv"]))
    v, t = np.diff(np.interp((lo, hi), e, leg["cv"]))[0], np.diff(np.interp((lo, hi), e, leg["ct"]))[0]
    mean = leg["cv"][-1] / (e[-1] - e[0])
    return v, t, v / (hi - lo) / mean


def mirror(b):
    """The same bars upside down: a resistance trade is exactly a support trade on the mirror."""
    return {**b, "o": -b["o"], "h": -b["l"], "l": -b["h"], "c": -b["c"]}


def signals(b, theta, p=P):
    """Bullish M15 confirmations, each marked at the bar whose CLOSE proves it (use mirror() for bearish ones).

    cisd   green bar closing strictly above the Open of the FIRST bar of the last red group (rulebook event B);
           once per group
    mss    first strict close above the last major swing high known before the bar (rulebook event S+, simplified:
           no Inside-Bar gate, no pullback filter)
    spring price per bar of the last 3-bar swing low that was already confirmed (nan if none): a bar that trades
           below it and closes back above it is a failed break. The caller checks that the low is inside the test.
    """
    o, h, l, c = b["o"], b["h"], b["l"], b["c"]
    n = len(c)
    cisd = np.zeros(n, bool)
    ref, red = None, False
    for i, (oo, cc) in enumerate(zip(o.tolist(), c.tolist())):
        if cc < oo:
            if not red:
                ref = oo
            red = True
        else:
            red = False
            if ref is not None and cc > oo and cc > ref:
                cisd[i] = True
                ref = None
    mss = np.zeros(n, bool)
    pv = pivots(b, atr(b, p["atr_n"]), theta)
    pv = pv[pv[:, 1] == 1]
    level = np.full(n, np.nan)
    for (i, _, k), nxt in zip(pv, np.r_[pv[1:, 2], n]):  # known at the close of k -> usable from k + 1
        level[k + 1:nxt + 1] = h[i]
        hit = np.flatnonzero(c[k + 1:nxt + 1] > h[i])
        if len(hit):
            mss[k + 1 + hit[0]] = True
    sw = np.flatnonzero((l[1:-1] < l[:-2]) & (l[1:-1] < l[2:])) + 1 if n > 2 else np.zeros(0, int)
    last = np.full(n, -1)
    if len(sw):
        j = np.searchsorted(sw, np.arange(n) - 2, side="right") - 1  # centre i is confirmed at i+1, usable from i+2
        last = np.where(j >= 0, sw[np.maximum(j, 0)], -1)
    return {"cisd": cisd, "mss": mss, "sl_bar": last}
