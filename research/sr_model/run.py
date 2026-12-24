"""One command: download (once), select on BTCUSDT in-sample only, freeze, then score every instrument in and out of sample.

    python research/sr_model/run.py --cache CACHE_DIR --out RESULT_DIR
    python research/sr_model/run.py zones --symbol BTCUSDT --cache CACHE_DIR [--csv FILE]     (zones valid right now)

Needs Python 3.10+ and numpy. Research only: nothing here is imported by the MSAS app.

Stage 1 (12 trials): swing size theta x zone kind, by z-score of reaction rate minus the "permuted" placebo.
Stage 2 (16 trials): entry x exit x score filter, by mean net R. Both stages see BTCUSDT events that ENDED before SPLIT.
--stage is stops after the selection, so the out-of-sample period is never even computed while the code is being written.
"""
import argparse
import csv
import json
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

import data
import evaluate as ev
import model
from data import H4, M15, MINUTE

FIRST, LAST = "2021-12", "2026-11"
SPLIT = int(np.datetime64("2024-12-01", "ms").astype(np.int64))
COST = {"BTCUSDT": 0.0012, "ETHUSDT": 0.0012, "PAXGUSDT": 0.0015}  # per side: 0.10 % spot taker fee + slippage 0.02 / 0.05 %
THETAS = (2.0, 3.0, 4.0)
SCORE_MIN = (0, 50)
RULES = [(n, x) for x in ev.EXITS for n in ev.ENTRIES]
DRAWS = 20        # placebo zones per real zone (zone quality)
BOOKS = 40        # placebo trading books


# What select() froze, for the `zones` command, and how often FAKE zones of the same shape reacted out of sample (%, POC).
RULE = {"theta": 3.0, "kind": "POC", "score_min": 50}
FAKE_RATE = {"BTCUSDT": (62, 62), "ETHUSDT": (65, 64), "PAXGUSDT": (59, 56)}  # (H4, M15)


def when(x, period):
    """In-sample = everything finished before SPLIT; out-of-sample = touched / opened at or after it. The rest is purged."""
    return x["end"] <= SPLIT if period == "is" else x["t"] >= SPLIT


def contrast(q, period, against, extra=lambda e: True):
    """Reaction rate of real zones minus a placebo family, in one period."""
    a, b = (ev.pick(q[k], when(q[k], period) & extra(q[k])) for k in ("real", against))
    r = ev.block_diff(a["t"] // ev.WEEK4, a["res"], b["t"] // ev.WEEK4, b["res"])
    r.update(rate=float(a["res"].mean()) if len(a["res"]) else None, placebo=float(b["res"].mean()) if len(b["res"]) else None,
             n_placebo=len(b["res"]))
    return r


BY_AGE = ((0, 0.5), (0.5, 1), (1, 2), (2, 5.01))  # age of the zone at the first touch, in formation times


def by_age(q, period, kind):
    return [contrast(q, period, "permuted", lambda e: (e["kind"] == kind) & (e["age"] >= a * e["bars"]) & (e["age"] < b * e["bars"])) for a, b in BY_AGE]


def fit_reach(q):
    """Effect law on in-sample real zones: log(reach / ATR) = log k + beta log(time cause); beta with a block interval."""
    a = ev.pick(q["real"], when(q["real"], "is"))
    x, y, blk = np.log(np.maximum(a["cause_t"], 0.05)), np.log(np.maximum(a["reach"], 0.1)), a["t"] // ev.WEEK4
    def slope(w):
        mx, my = np.average(x, weights=w), np.average(y, weights=w)
        b = np.sum(w * (x - mx) * (y - my)) / np.sum(w * (x - mx) ** 2)
        return my - b * mx, b
    ids, inv = np.unique(blk, return_inverse=True)
    rng = np.random.default_rng(3)
    sim = [slope(rng.multinomial(len(ids), np.full(len(ids), 1 / len(ids)))[inv] + 1e-9)[1] for _ in range(1000)]
    a0, b = slope(np.ones(len(x)))
    return {"k": float(np.exp(a0)), "beta": float(b), "beta_lo": float(np.percentile(sim, 2.5)), "beta_hi": float(np.percentile(sim, 97.5)), "n": len(x)}


def reach_of(fit):
    return lambda cause_t: float(np.clip(fit["k"] * max(cause_t, 0.05) ** fit["beta"], 1.0, 6.0))


def kind_view(z, kind, score_min):
    m = (z["kind"] == kind) & (z["score"] >= score_min)
    return {k: v[m] for k, v in z.items()}


def net(tr, cost):
    return np.array([x["R"] - cost * x["costR"] for x in tr])


def book(tr, period, cost):
    """Expectancy of a one-position-at-a-time book in one period."""
    tr = ev.one_at_a_time([x for x in tr if when(x, period)])
    if not tr:
        return {"n": 0}, tr
    r, g = net(tr, cost), np.array([x["R"] for x in tr])
    s = ev.block_diff(np.array([x["t"] for x in tr]) // ev.WEEK4, r)
    eq = np.cumsum(r)
    gb = ev.block_diff(np.array([x["t"] for x in tr]) // ev.WEEK4, g)
    return {"n": len(tr), "net": s["est"], "lo": s["lo"], "hi": s["hi"], "gross": float(g.mean()), "gross_lo": gb["lo"], "gross_hi": gb["hi"],
            "win": float((r > 0).mean()), "total": float(r.sum()), "max_dd": float((np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max()),
            "costR": float(cost * np.mean([x["costR"] for x in tr])), "rr": float(np.median([x["rr"] for x in tr])),
            "breakeven_cost": float(g.sum() / sum(x["costR"] for x in tr)), "target": float(np.mean([x["why"] == "target" for x in tr])),
            "stop": float(np.mean([x["why"] == "stop" for x in tr])), "hours": float(np.median([(x["end"] - x["t"]) / 3.6e6 for x in tr]))}, tr


def load(symbol, cache, until=None):
    m1, info = data.load(symbol, FIRST, LAST, cache)
    if until:
        n = np.searchsorted(m1["t"], until)
        m1 = {k: v[:n] for k, v in m1.items()}
    return m1, data.resample(m1, M15), data.resample(m1, H4), info


def select(cache):
    """Both selection stages, on BTCUSDT data cut at SPLIT (later minutes are not even in memory)."""
    m1, ex, h4, _ = load("BTCUSDT", cache, SPLIT)
    rng = np.random.default_rng(1)
    grid, kept = [], {}
    for th in THETAS:
        z, legs = model.zones(m1, h4, H4, th)
        q = ev.quality(ex, z, legs, H4, DRAWS, rng, model.P["arm"])
        kept[th] = z, legs, q
        for k, name in enumerate(model.KINDS):
            r = contrast(q, "is", "permuted", lambda e: e["kind"] == k)
            u = contrast(q, "is", "uniform", lambda e: e["kind"] == k)
            grid.append({"theta": th, "kind": name, **r, "z": r["est"] / r["se"], "uniform_est": u["est"], "uniform_lo": u["lo"], "uniform_hi": u["hi"]})
    best = max((g for g in grid if g["n"] >= 100), key=lambda g: g["z"])
    th, kind = best["theta"], model.KINDS.index(best["kind"])
    z, legs, q = kept[th]
    fit = fit_reach({"real": ev.pick(q["real"], q["real"]["kind"] == kind)})
    ctx = ev.context(m1, ex, model.signals, th)
    entries = []
    for s in SCORE_MIN:
        v = kind_view(z, kind, s)
        bar, side = ev.first_touch(ex, v, H4, model.P["arm"])
        for name, out in RULES:
            entries.append({"entry": name, "exit": out, "score_min": s,
                            **book(ev.trades(ctx, v, bar, side, reach_of(fit), name, out), "is", COST["BTCUSDT"])[0]})
    win = max((x for x in entries if x["n"] >= 40), key=lambda x: x["net"])
    return {"theta": th, "kind": best["kind"], "entry": win["entry"], "exit": win["exit"], "score_min": win["score_min"], "fit": fit,
            "stage1": grid, "stage2": entries, "trials": len(grid) + len(entries)}


def quantile_table(e, period, key, res="res", bins=5):
    """Mean outcome per quantile of `key` among bands of EQUAL WIDTH (edges from in-sample events of the same table).

    A wider band holds more volume and time and is also harder to break by construction, so quantiles are taken
    inside each width (0.1 ATR steps); widths with fewer than 100 in-sample events are left out.
    """
    m, g = when(e, period), np.full(len(e[key]), -1)
    past, wide = when(e, "is"), np.round(e["width"], 1)
    for w in np.unique(wide):
        q = wide == w
        if (q & past).sum() >= 100:
            g[q] = np.searchsorted(np.quantile(e[key][q & past], np.linspace(0, 1, bins + 1)[1:-1]), e[key][q], side="right")
    m &= g >= 0
    g = g[m]
    rows = []
    for k in range(bins):
        r = ev.block_diff(e["t"][m][g == k] // ev.WEEK4, e[res][m][g == k])
        rows.append(r)
    a, b = g == bins - 1, g == 0
    t = e["t"][m] // ev.WEEK4
    return {"rows": rows, "top_minus_bottom": ev.block_diff(t[a], e[res][m][a], t[b], e[res][m][b])}


def score_instrument(args):
    symbol, cache, cfg = args
    m1, ex, h4, info = load(symbol, cache)
    out = {"data": info, "bars_h4": len(h4["t"]), "bars_m15": len(ex["t"])}
    rng = np.random.default_rng(11)
    th, kind, cost = cfg["theta"], model.KINDS.index(cfg["kind"]), COST[symbol]
    z, legs = model.zones(m1, h4, H4, th)
    q = ev.quality(ex, z, legs, H4, DRAWS, rng, model.P["arm"])
    out["zones"] = {n: int((z["kind"] == k).sum()) for k, n in enumerate(model.KINDS)}
    out["legs"] = len(legs)
    out["quality"] = {p: {n: {a: contrast(q, p, a, lambda e: e["kind"] == k) for a in ("permuted", "uniform")}
                          for k, n in enumerate(model.KINDS)} for p in ("is", "oos")}
    mine = lambda e: e["kind"] == kind
    out["score"] = {p: [contrast(q, p, "permuted", lambda e: mine(e) & (e["score"] >= a) & (e["score"] < b))
                        for a, b in ((0, 33.3), (33.3, 66.7), (66.7, 101))] for p in ("is", "oos")}
    out["age"] = {p: by_age(q, p, kind) for p in ("is", "oos")}
    # dose-response: ANY price band of a leg, by how much was traded there (this is the direct test of "volume makes S/R")
    out["dose"] = {p: {"react_by_density": quantile_table(q["uniform"], p, "dens"), "react_by_time": quantile_table(q["uniform"], p, "cause_t"),
                       "reach_by_volume": quantile_table(q["uniform"], p, "cause_v", "reach"), "reach_by_time": quantile_table(q["uniform"], p, "cause_t", "reach")}
                   for p in ("is", "oos")}
    out["fit_here"] = fit_reach({"real": ev.pick(q["real"], mine(q["real"]))})
    out["fractal"] = fractal(m1, ex, z, legs, q, th, rng)
    out["split"] = split_sensitivity(m1, h4, z, th)

    ctx = ev.context(m1, ex, model.signals, th)
    reach, rule = reach_of(cfg["fit"]), (cfg["entry"], cfg["exit"])
    a4 = model.atr(h4, model.P["atr_n"])
    j = np.searchsorted(h4["t"] + H4, ex["t"] + M15, side="right") - 1  # last H4 bar closed when the M15 bar closes
    atr_h4 = np.where(j >= 0, a4[np.maximum(j, 0)], np.nan)
    v = kind_view(z, kind, cfg["score_min"])
    bar, side = ev.first_touch(ex, v, H4, model.P["arm"])
    out["trades"], out["all_entries"], out["minus_touch"], log = {}, {}, {}, {}
    fake = {}
    for how in ("uniform", "permuted"):
        w = ev.placebo(v, legs, BOOKS, rng, how)
        fake[how] = ev.trades(ctx, w, *ev.first_touch(ex, w, H4, model.P["arm"]), reach, *rule)
    real = {k: ev.trades(ctx, v, bar, side, reach, *k) for k in RULES}
    for p in ("is", "oos"):
        s, tr = book(real[rule], p, cost)
        log[p] = tr
        s["touches"] = int(((ex["t"][bar[bar >= 0]] >= SPLIT) == (p == "oos")).sum())
        s["long"], s["short"] = (book([x for x in real[rule] if x["side"] == d], p, cost)[0] for d in (1, -1))
        for how, trf in fake.items():
            books = [book([x for x in trf if x["draw"] == d], p, cost)[1] for d in range(BOOKS)]
            pool = [x for b in books for x in b]
            means = np.array([net(b, cost).mean() for b in books if b])
            d = ev.block_diff(np.array([x["t"] for x in tr]) // ev.WEEK4, net(tr, cost), np.array([x["t"] for x in pool]) // ev.WEEK4, net(pool, cost)) if tr else {}
            s[how] = {"n": len(pool), "net": float(net(pool, cost).mean()), "gross": float(np.mean([x["R"] for x in pool])), "diff": d,
                      "book_p05": float(np.percentile(means, 5)), "book_p95": float(np.percentile(means, 95)),
                      "p_value": float((1 + (means >= s["net"]).sum()) / (1 + len(means)))} if pool and tr else {}
        dist = float(np.median([x["rr"] * x["risk_atr"] for x in tr])) if tr else 1.5
        hold = int(np.median(v["bars"])) * H4
        s["no_zone"] = book(ev.no_zone(ctx, atr_h4, *rule, dist, hold, rng), p, cost)[0]
        out["trades"][p] = s
        books = {k: book(real[k], p, cost) for k in RULES}
        out["all_entries"][p] = {"/".join(k): b[0] for k, b in books.items()}
        blk = lambda k: np.array([x["t"] for x in books[k][1]], np.int64) // ev.WEEK4
        out["minus_touch"][p] = {"/".join(k): ev.block_diff(blk(k), net(books[k][1], cost), blk(("touch", k[1])), net(books["touch", k[1]][1], cost))
                                 for k in RULES if k[0] != "touch"}
    out["walk_forward"] = walk_forward(ctx, z, kind, ex, reach, cost)
    return symbol, out, log


def walk_forward(ctx, z, kind, ex, reach, cost):
    """Every 6 months re-pick entry x exit x score on all closed trades so far, trade the next 6 months with it."""
    cells = {}
    for s in SCORE_MIN:
        v = kind_view(z, kind, s)
        bar, side = ev.first_touch(ex, v, H4, model.P["arm"])
        for k in RULES:
            cells[(*k, s)] = ev.trades(ctx, v, bar, side, reach, *k)
    edges = [int(np.datetime64(d, "ms").astype(np.int64)) for d in
             ("2023-12-01", "2024-06-01", "2024-12-01", "2025-06-01", "2025-12-01", "2026-06-01", "2026-12-01")]
    joined, picks = [], []
    for a, b in zip(edges[:-1], edges[1:]):
        past = {k: net(ev.one_at_a_time([x for x in t if x["end"] <= a]), cost) for k, t in cells.items()}
        past = {k: r.mean() for k, r in past.items() if len(r) >= 40}
        if not past:
            picks.append(None)
            continue
        k = max(past, key=past.get)
        part = ev.one_at_a_time([x for x in cells[k] if a <= x["t"] < b])
        joined += part
        picks.append({"from": str(np.datetime64(a, "ms"))[:7], "entry": k[0], "exit": k[1], "score_min": k[2], "n": len(part), "net": float(net(part, cost).mean()) if part else None})
    r = net(joined, cost)
    return {"windows": picks, "n": len(r), "total": ev.block_diff(np.array([x["t"] for x in joined]) // ev.WEEK4, r) if len(r) else None}


def scales(m1, th):
    """Size and duration of the legs on five timeframes, in the model's own units."""
    rows = []
    for name, mins in (("M5", 5), ("M15", 15), ("H1", 60), ("H4", 240), ("D1", 1440)):
        b = data.resample(m1, mins * MINUTE)
        a = model.atr(b, model.P["atr_n"])
        pv = model.pivots(b, a, th)
        pv = pv[a[pv[:, 2]] > 0]  # minutes without any trade can give a zero ATR on M5
        i0, i1, k = pv[:-1, 0], pv[1:, 0], pv[1:, 2]
        amp = np.abs(np.where(pv[1:, 1] == 1, b["h"][i1] - b["l"][i0], b["h"][i0] - b["l"][i1])) / a[k]
        n = i1 - i0 + 1
        rows.append({"tf": name, "minutes": mins, "atr_pct": float(np.nanmedian(a / b["c"]) * 100), "legs": len(n),
                     "bars": [float(x) for x in np.percentile(n, [25, 50, 75])], "amp": [float(x) for x in np.percentile(amp, [25, 50, 75])]})
    x, y = np.log([r["minutes"] for r in rows]), np.log([r["atr_pct"] for r in rows])
    return {"rows": rows, "atr_exponent": float(np.polyfit(x, y, 1)[0])}


def shuffled(m1, seed=5):
    """The same minutes in random order: identical moves, no memory at all. What still scales here proves nothing."""
    q = np.random.default_rng(seed).permutation(np.arange(1, len(m1["t"])))
    c0 = m1["c"][q - 1]
    step = m1["c"][q] / c0
    c = m1["c"][0] * np.r_[1.0, np.cumprod(step)]
    out = {k: np.r_[m1["c"][0], c[:-1] * (m1[k][q] / c0)] for k in "ohl"}
    return {"t": m1["t"], **out, "c": c, "v": np.r_[0.0, m1["v"][q]]}


def cause_effect(z, legs):
    """Wyckoff's law, asked directly: does more accumulation at a leg's POC precede a longer NEXT leg (in ATR, in bars)?"""
    cause = {int(j): (v, t) for j, k, v, t in zip(z["leg"], z["kind"], z["cause_v"], z["cause_t"]) if k == 0}
    rows = np.array([(a["known"], *cause[j], a["bars"], (b["x1"] - b["x0"]) / a["atr"], b["bars"])
                     for j, (a, b) in enumerate(zip(legs[:-1], legs[1:])) if j in cause and b["i0"] == a["i1"]])
    blk, v, t, n, size, dur = rows[:, 0] // ev.WEEK4, *rows[:, 1:].T
    return {"volume_to_size": ev.block_rank_corr(blk, v, size), "time_to_size": ev.block_rank_corr(blk, t, size),
            "time_to_duration": ev.block_rank_corr(blk, t, dur), "formation_to_duration": ev.block_rank_corr(blk, n, dur)}


def split_sensitivity(m1, h4, z, th):
    """Move every minute's whole volume to its close: how far does the POC of each leg move (ATR)?"""
    z2, _ = model.zones({**m1, "l": m1["c"], "h": m1["c"]}, h4, H4, th)
    a, b = ({int(j): (lo + hi) / 2 / u for j, k, lo, hi, u in zip(q["leg"], q["kind"], q["lo"], q["hi"], q["atr"]) if k == 0} for q in (z, z2))
    d = np.array([abs(a[j] - b[j]) for j in a if j in b])
    return {"median_shift_atr": float(np.median(d)), "within_quarter_atr": float((d <= 0.25).mean())}


def overlap(q, period):
    """POC: share of touched fake zones that cover part of their own real zone, and the contrast without those fakes."""
    f = q["permuted"]
    m = when(f, period) & (f["kind"] == 0)
    return {"share": float(f["over"][m].mean()), "without": contrast(q, period, "permuted", lambda e: (e["kind"] == 0) & ~e["over"])}


def fractal(m1, ex, z4, legs4, q4, th, rng):
    """How far one parameter set (ATR and bars as units) really describes several timeframes."""
    z, legs = model.zones(m1, ex, M15, th)
    q = ev.quality(m1, z, legs, M15, 2, rng, model.P["arm"])
    both = {}
    for name, zz, qq in (("H4", z4, q4), ("M15", z, q)):
        both[name] = {"zones": len(zz["lo"]), "touched": qq["real"]["touched"] / len(zz["lo"]),
                      "width_atr": float(np.median((zz["hi"] - zz["lo"]) / zz["atr"])),
                      "wait_bars": [float(v) for v in np.percentile(qq["real"]["age"], [25, 50, 75])],
                      "kinds": {p: {n: contrast(qq, p, "permuted", lambda e: e["kind"] == k) for k, n in enumerate(model.KINDS)} for p in ("is", "oos")},
                      "dose": {p: quantile_table(qq["uniform"], p, "dens") for p in ("is", "oos")},
                      "age": {p: by_age(qq, p, 0) for p in ("is", "oos")},
                      "fakes_per_zone": len(qq["permuted"]["res"]) and qq["permuted"]["zones"] // len(zz["lo"]),
                      "overlap": {p: overlap(qq, p) for p in ("is", "oos")}}
    fake = shuffled(m1)
    law = {"real": {"H4": cause_effect(z4, legs4), "M15": cause_effect(z, legs)},
           "shuffled": {n: cause_effect(*model.zones(fake, data.resample(fake, tf), tf, th)) for n, tf in (("H4", H4), ("M15", M15))}}
    return {"scales": scales(m1, th), "shuffled": scales(fake, th), "detector": both, "cause_effect": law}


def live_zones(m1, theta=RULE["theta"]):
    """Zones still waiting for their first touch at the end of m1: same detector, same clock, same touch rule as the test."""
    ex, h4 = data.resample(m1, M15), data.resample(m1, H4)
    now, price, rows = int(m1["t"][-1]) + MINUTE, float(m1["c"][-1]), []
    for name, tf, bars, fine in (("H4", H4, h4, ex), ("M15", M15, ex, m1)):
        z, _ = model.zones(m1, bars, tf, theta)
        z = {k: v[z["until"] > now] for k, v in z.items()}
        bar, _ = ev.first_touch(fine, z, tf, model.P["arm"])
        for i in np.flatnonzero(bar < 0):
            lo, hi, u = z["lo"][i], z["hi"][i], z["atr"][i]
            s = np.searchsorted(fine["t"], z["known"][i])
            side = "support" if (fine["l"][s:] > hi + model.P["arm"] * u).any() else "resistance" if (fine["h"][s:] < lo - model.P["arm"] * u).any() else "not armed"
            kind, score = model.KINDS[z["kind"][i]], float(z["score"][i])
            rows.append({"tf": name, "kind": kind, "low": float(lo), "high": float(hi), "known": int(z["known"][i]), "until": int(z["until"][i]), "score": round(score, 1),
                         "side": side, "distance_atr": round(float(max(lo - price, price - hi, 0) / u), 2),
                         "tested_rule": name == "H4" and kind == RULE["kind"] and score >= RULE["score_min"]})
    return now, price, sorted(rows, key=lambda r: (r["tf"], r["distance_atr"]))


def print_zones(symbol, cache, path):
    now, price, rows = live_zones(data.current(symbol, FIRST, cache))
    utc = lambda ms: str(np.datetime64(ms, "ms"))[:16].replace("T", " ")
    print(f"{symbol} {price:g}, closed minutes up to {utc(now)} UTC, {len(rows)} zones waiting for a first touch")
    if symbol in FAKE_RATE:
        print("Reference: zones placed at random prices turned price away in {} % (H4) and {} % (M15) of first touches.".format(*FAKE_RATE[symbol]))
    print("No usable advantage over that was found for volume zones. Observation only, not a signal.")
    for r in rows:
        print(f"{r['tf']:>3} {r['kind']} {r['low']:>12.6g} - {r['high']:<12.6g} born {utc(r['known'])}  expires {utc(r['until'])}  score {r['score']:5.1f}"
              f"  {r['side']:<10} {r['distance_atr']:6.2f} ATR{'  *' if r['tested_rule'] else ''}")
    print("* = the zones the back-test traded (H4 POC, score 50 or more). 'not armed' = price has not yet stood 1 ATR away.")
    if path and rows:
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, rows[0])
            w.writeheader()
            w.writerows({**r, "known": utc(r["known"]), "until": utc(r["until"])} for r in rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", choices=("backtest", "zones"), default="backtest")
    ap.add_argument("--cache", required=True, help="folder for downloaded data, outside the repository")
    ap.add_argument("--out", help="folder for the results (backtest)")
    ap.add_argument("--symbol", default="BTCUSDT", help="one Binance spot symbol (zones)")
    ap.add_argument("--csv", help="also write the zones to this file")
    ap.add_argument("--stage", choices=("is", "all"), default="all")
    a = ap.parse_args()
    if a.command == "zones":
        Path(a.cache).mkdir(parents=True, exist_ok=True)
        return print_zones(a.symbol, a.cache, a.csv)
    if not a.out:
        ap.error("backtest needs --out")
    for d in (a.cache, a.out):
        Path(d).mkdir(parents=True, exist_ok=True)
    t = time.time()
    cfg = select(a.cache)
    Path(a.out, "frozen.json").write_text(json.dumps(cfg, indent=1))
    print("selected on BTCUSDT before", np.datetime64(SPLIT, "ms"), {k: cfg[k] for k in ("theta", "kind", "entry", "exit", "score_min", "fit", "trials")}, f"{time.time() - t:.0f}s", flush=True)
    if a.stage == "is":
        return
    with Pool(3) as pool:
        done = pool.map(score_instrument, [(s, a.cache, cfg) for s in COST])
    res = {"config": cfg, "model": model.P, "evaluate": ev.E, "cost_per_side": COST, "split": "2024-12-01", "first": FIRST, "last": LAST,
           "instruments": {s: o for s, o, _ in done}}
    Path(a.out, "results.json").write_text(json.dumps(res, indent=1))
    Path(a.out, "trades.json").write_text(json.dumps({s: g for s, _, g in done}))
    print(f"done in {time.time() - t:.0f}s ->", Path(a.out, "results.json"))


if __name__ == "__main__":
    main()
