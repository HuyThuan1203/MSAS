"""Feedback 3 differential test: independent Python oracle vs the JS engine.

    python -m unittest tests.test_fb3_oracle -v          (default size, < 60 s)
    python tests/test_fb3_oracle.py --campaign 5000      (offline campaign + real files)

The oracle (scripts/qa/fb3_oracle.py) was written from docs/v7/FEEDBACK3_SPEC.md only.
The engine side runs through scripts/qa/fb3_engine_dump.js (public API of
static/advanced_engine.js) and is compared at EVERY candle.  Skipped without node.
Env: FB3_SERIES (random series in the default run), FB3_DATA_DIR (real kline files).
"""
from __future__ import annotations

import csv
import json
import os
import random
import shutil
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "qa"))
import fb3_oracle as O  # noqa: E402

NODE = shutil.which("node")
DUMP = ROOT / "scripts" / "qa" / "fb3_engine_dump.js"
DATA_DIR = Path(os.environ["FB3_DATA_DIR"]) if os.environ.get("FB3_DATA_DIR") else None  # optional extra real files
OWNER_FIXTURE = ROOT / "fixtures" / "feedback3" / "bybit_btcusdt_d1.json"

VERDICT_MAP = {"accepted": "accepted", "not_a_staircase": "not_a_staircase",
               "degenerate": "not_a_staircase", "fewer_than_four": "not_enough_swings",
               "no_level1": "not_enough_swings", "mut_level1": "mut_level1", "too_deep": "pullback_too_deep",
               "too_small": "pullback_too_small"}


# ------------------------------------------------------------------ engine plumbing
def dump(jobs, chunk=25, workers=4):
    """Run jobs ({candles, policy}) through the JS engine; returns one result per job."""
    parts = [jobs[i:i + chunk] for i in range(0, len(jobs), chunk)]

    def one(part):
        inp = "\n".join(json.dumps(j) for j in part) + "\n"
        r = subprocess.run([NODE, str(DUMP)], input=inp, capture_output=True, text=True,
                           encoding="utf-8", timeout=600)
        if r.returncode != 0:
            raise RuntimeError("engine dump failed: " + r.stderr[:500])
        return [json.loads(x) for x in r.stdout.strip().split("\n")]

    with ThreadPoolExecutor(workers) as ex:
        out = []
        for res in ex.map(one, parts):
            out.extend(res)
    return out


def ncandle(c, i):
    return {"time": i, "open": c["open"], "high": c["high"], "low": c["low"],
            "close": c["close"], "volume": None}


def norm_engine(st):
    pe = st["pending"]
    ver = []
    for e in st["majorEvents"]:
        if e["kind"] in ("major_established", "major_updated") and e["pullback"]:
            pb = e["pullback"]
            ver.append(("init" if e["kind"] == "major_established" else "roll", pb["verdict"], pb["delta"]))
    return {
        "trend": st["trend"],
        "mh": (st["mh"]["id"], st["mh"]["price"]) if st["mh"] else None,
        "ml": (st["ml"]["id"], st["ml"]["price"]) if st["ml"] else None,
        "pending": (pe["majorPivotId"], pe["edge"], pe["at"], pe["motherIndex"]) if pe else None,
        "splus": [(d["direction"], d["brokenLevel"], d["majorLevel"], d["confirmation"],
                   d["pendingSince"], d["motherIndex"]) for d in st["splus"]],
        "pend_events": len(st["pendingEvents"]),
        "cancelled": [c.get("reason") for c in st["cancelled"]],
        "verdicts": ver,
    }


def norm_oracle(st):
    pe = st["pending"]
    return {
        "trend": st["trend"], "mh": st["mh"], "ml": st["ml"],
        "pending": (pe["majorPivotId"], pe["level"], pe["since"], pe["mother"]) if pe else None,
        "splus": [(d["direction"], d["level"], d["majorLevel"], d["confirmation"],
                   d["pendingSince"], d["motherIndex"]) for d in st["splus"]],
        "pend_events": int(st["pending_started"]) + st["pending_moved"],
        "cancelled": list(st["cancelled"]),
        "verdicts": [(v["kind"], VERDICT_MAP[v["verdict"]],
                      None if v["delta"] is None else float(v["delta"])) for v in st["verdicts"]],
    }


def verdicts_equal(a, b):
    if len(a) != len(b):
        return False
    for (k1, v1, d1), (k2, v2, d2) in zip(a, b):
        if k1 != k2 or v1 != v2 or (d1 is None) != (d2 is None):
            return False
        if d1 is not None and abs(d1 - d2) > 1e-9:
            return False
    return True


def diff_states(e, o):
    out = []
    for k in e:
        if k == "verdicts":
            if not verdicts_equal(e[k], o[k]):
                out.append((k, e[k], o[k]))
        elif e[k] != o[k]:
            out.append((k, e[k], o[k]))
    return out


class Totals(dict):
    def add(self, k, v=1):
        self[k] = self.get(k, 0) + v


def compare(job, eng, tot=None, mutation=None, label=""):
    """Oracle vs engine at every candle.  Returns a list of failure strings (first only)."""
    if "error" in eng:
        return ["%s engine error: %s" % (label, eng["error"][:200])]
    fails = []
    if eng["accepted"] != eng["streamAccepted"]:
        fails.append("%s accepted log of analyzePrefix != stream accepted" % label)
    cs = job["candles"]
    ora = O.run(cs, eng["accepted"], job.get("policy"), mutation)
    ib = O.inside_tracking(cs)
    for j in range(len(cs)):
        zi = eng["insideByIndex"][j]
        want = None if zi is None else eng["zones"][zi]["mother"]
        if want != ib["inside"][j]:
            fails.append("%s inside tracking differs at %d" % (label, j))
            break
    if ora["notes"]:
        fails.append("%s oracle input notes %s" % (label, ora["notes"][:2]))
    if tot is not None:
        tot.add("series")
        tot.add("candles", len(cs))
        for k, v in ora["stats"].items():
            if k == "verdicts":
                for a, b in v.items():
                    tot.add("verdict " + a, b)
            else:
                tot.add("oracle " + k, v)
        for st in eng["states"]:
            tot.add("engine splus", len(st["splus"]))
            tot.add("engine mss_pending events", len(st["pendingEvents"]))
            tot.add("engine mss_cancelled", len(st["cancelled"]))
            tot.add("engine major_established/updated", sum(
                1 for x in st["majorEvents"] if x["kind"] in ("major_established", "major_updated")))
        tot.add("oracle splus", sum(len(s["splus"]) for s in ora["states"]))
        tot.add("oracle cancelled", sum(len(s["cancelled"]) for s in ora["states"]))
        tot.add("oracle verdict evaluations", sum(len(s["verdicts"]) for s in ora["states"]))
    for j, (a, b) in enumerate(zip(eng["states"], ora["states"])):
        d = diff_states(norm_engine(a), norm_oracle(b))
        if d:
            c = cs[j]
            fails.append("%s candle %d (O%s H%s L%s C%s): %s" % (
                label, j, c["open"], c["high"], c["low"], c["close"],
                "; ".join("%s engine=%r oracle=%r" % x for x in d)))
            break
    return fails


# ------------------------------------------------------------------ generators
# name: (vol, tick, p_inside, p_outside, drift, nest, base[, p_gap])
REGIMES = {
    "fine_calm": (0.3, 0.01, 0.15, 0.05, 0.0, False, 100.0),
    "coarse": (1.0, 0.5, 0.20, 0.10, 0.0, False, 100.0),
    "integer": (1.5, 1.0, 0.20, 0.10, 0.0, False, 100.0),
    "tiny_integer": (0.8, 1.0, 0.25, 0.10, 0.0, False, 100.0),
    "ib_nested": (1.0, 0.5, 0.45, 0.10, 0.0, True, 100.0),
    "volatile": (4.0, 0.5, 0.15, 0.15, 0.0, False, 100.0),
    "trend_up": (1.0, 0.5, 0.20, 0.10, 0.25, False, 100.0),
    "trend_down": (1.0, 0.5, 0.20, 0.10, -0.25, False, 300.0),
    "outside_heavy": (1.0, 0.5, 0.10, 0.35, 0.0, False, 100.0),
    "ib_trend": (1.2, 0.5, 0.35, 0.10, 0.15, True, 100.0),
    "equal_grid": (0.7, 1.0, 0.30, 0.10, 0.0, False, 100.0),
    "ib_extreme": (1.0, 0.5, 0.60, 0.10, 0.0, True, 100.0),
    "gappy": (1.0, 0.5, 0.20, 0.10, 0.1, False, 100.0, 0.25),
}
POLICIES = [None, {"deltaMin": 0, "deltaMax": 2}, {"deltaMin": 0, "deltaMax": 0.4},
            {"deltaMin": 0.2, "deltaMax": 2}, {"deltaMin": 0.3, "deltaMax": 0.32},
            {"deltaMin": 0.1, "deltaMax": 0.5}, {}]


def gen_candles(seed, n, regime):
    vol, tick, p_in, p_out, drift, nest, base, *g = REGIMES[regime]
    p_gap = g[0] if g else 0.0
    r = random.Random(seed)
    rnd = lambda x: round(round(x / tick) * tick, 10)  # noqa: E731
    cs, px, mother, last_inside = [], rnd(base), None, False
    for i in range(n):
        o, u = px, r.random()
        if p_gap and r.random() < p_gap:
            o = rnd(px + r.gauss(0, vol * 2))
        if cs and u < p_in:
            ref = cs[mother] if (nest and last_inside and mother is not None) else cs[-1]
            a, b = rnd(r.uniform(ref["low"], ref["high"])), rnd(r.uniform(ref["low"], ref["high"]))
            l, h = min(a, b), max(a, b)
            o = min(max(o, l), h)
            c = rnd(r.uniform(l, h))
            h, l = max(h, o, c), min(l, o, c)
            if not (nest and last_inside and mother is not None):
                mother = i - 1
            last_inside = True
        elif cs and u < p_in + p_out:
            p = cs[-1]
            h, l = rnd(p["high"] + abs(r.gauss(0, vol))), rnd(p["low"] - abs(r.gauss(0, vol)))
            o = min(max(o, l), h)
            c = rnd(r.uniform(l, h))
            last_inside = False
        else:
            c = rnd(o + r.gauss(drift, vol))
            h = rnd(max(o, c) + abs(r.gauss(0, vol * 0.6)))
            l = rnd(min(o, c) - abs(r.gauss(0, vol * 0.6)))
            last_inside = False
        cs.append({"time": i, "open": o, "high": max(h, o, c), "low": min(l, o, c), "close": c, "volume": None})
        px = c
    return cs


def make_job(seed):
    names = list(REGIMES)
    reg = names[seed % len(names)]
    pol = POLICIES[(seed // len(names)) % len(POLICIES)]
    n = 150 + (seed * 37) % 151
    return {"candles": gen_candles(seed, n, reg), "policy": pol, "label": "seed=%d %s %s n=%d" % (seed, reg, pol, n)}


# ------------------------------------------------------------------ real data
def load_bybit_objects(path):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    return [{"time": i, "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
             "close": float(r["close"]), "volume": None, "t": r.get("time")} for i, r in enumerate(rows)]


def load_owner_fixture():
    d = json.loads(OWNER_FIXTURE.read_text(encoding="utf-8"))
    rows = next(v for v in d.values() if isinstance(v, list) and v and isinstance(v[0], list))
    return [{"time": i, "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": None, "t": r[0]}
            for i, r in enumerate(rows)]


def load_bybit_kline(path):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))["result"]["list"]
    rows = sorted(rows, key=lambda r: int(r[0]))
    return [{"time": i, "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
             "close": float(r[4]), "volume": None, "t": int(r[0])} for i, r in enumerate(rows)]


def load_sample_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        rows = [{k.lower(): v for k, v in row.items()} for row in rd]
    return [{"time": i, "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
             "close": float(r["close"]), "volume": None} for i, r in enumerate(rows)]


def sample_series():
    out = {}
    for name in ("BTCUSD_M15_12h_2025-06-18_UTC", "XAUUSD_M15_12h_2025-06-18_UTC"):
        d = json.loads((ROOT / "samples" / "normalized" / (name + ".json")).read_text(encoding="utf-8"))
        out[name] = [{"time": i, "open": c["open"], "high": c["high"], "low": c["low"],
                      "close": c["close"], "volume": None} for i, c in enumerate(d["candles"])]
    out["BTCUSD_M15_sample"] = load_sample_csv(ROOT / "samples" / "BTCUSD_M15_sample.csv")
    out["XAUUSD_M15_10Hours"] = load_sample_csv(ROOT / "samples" / "XAUUSD_M15_10Hours.csv")
    return out


def real_series():
    out = {}
    out["owner_btcusdt_d1"] = load_owner_fixture()
    if DATA_DIR and (DATA_DIR / "bybit_d1_all.json").exists():
        out["bybit_d1_all"] = load_bybit_objects(DATA_DIR / "bybit_d1_all.json")
    for p in sorted(DATA_DIR.glob("k_*.json")) if DATA_DIR else []:
        out[p.stem] = load_bybit_kline(p)
    return out


# ------------------------------------------------------------------ hand-written cases
K = 300.0  # mirror constant (multiples of 0.5 stay exact)


def prelude(La, Ha, Lb, Hb):
    """12 bars: SL La -> SH Ha -> SL Lb -> SH Hb.  Swings confirmed at 3, 6, 8, 11."""
    return [
        (La + 10, La + 11, La + 7, La + 8), (La + 8, La + 9, La + 3, La + 4),
        (La + 4, La + 5, La, La + 1), (La + 1, La + 6, La + 1.5, La + 5),
        (La + 5, Ha - 2, La + 4, Ha - 3), (Ha - 3, Ha, Lb + 1, Ha - 2),
        (Ha - 2, Ha - 1, Lb + 0.5, Lb + 1), (Lb + 1, Lb + 2, Lb, Lb + 1.5),
        (Lb + 1.5, Lb + 3.5, Lb + 0.8, Lb + 3), (Lb + 3, Hb - 5, Lb + 2.5, Hb - 5.5),
        (Hb - 5.5, Hb, Hb - 6, Hb - 3), (Hb - 3, Hb - 1, Hb - 7, Hb - 6)]


# SH 110 -> SL 100 -> SH 116 -> SL 104, all rising; confirmed at 4, 6, 10, 12
PRELUDE_HLHL = [(100, 101, 99, 100.5), (100.5, 104, 100, 103.5), (103.5, 108, 103, 107),
                (107, 110, 106.5, 108), (108, 109, 102, 103), (103, 105, 100, 101),
                (101, 104, 100.5, 103.5), (103.5, 108, 103, 107.5), (107.5, 112, 106, 111),
                (111, 116, 110, 114), (114, 115, 106, 107), (107, 108, 104, 105), (105, 109, 104.5, 108)]

P1 = prelude(100, 110, 106, 118)       # delta 8/22 = 36.4 %  -> accepted, ML 106, MH 118
M2 = [(111, 112, 103, 107.5), (107, 107.5, 104, 105)]      # mother [103,112] + child closing below ML 106
SW = "SL"  # readability


def mirror_bars(bars):
    return [(K - o, K - l, K - h, K - c) for (o, h, l, c) in bars]


def mirror_exp(exp):
    out = {}
    for j, e in exp.items():
        m = dict(e)
        if "trend" in m:
            m["trend"] = {"up": "down", "down": "up", "unknown": "unknown"}[m["trend"]]
        mh, ml = e.get("mh", "-"), e.get("ml", "-")
        m.pop("mh", None)
        m.pop("ml", None)
        f = lambda x: x if x is None else K - x  # noqa: E731
        if ml != "-":
            m["mh"] = f(ml)
        if mh != "-":
            m["ml"] = f(mh)
        if e.get("pending") is not None:
            lv, since, mo = e["pending"]
            m["pending"] = (K - lv, since, mo)
        if "splus" in e:
            m["splus"] = [({"up": "down", "down": "up"}[s[0]], K - s[1], K - s[2]) + tuple(s[3:]) for s in e["splus"]]
        out[j] = m
    return out


def check_exp(state, exp, label):
    """Compare a normalised state with literal expectations; returns failure strings."""
    f = []
    for k, v in exp.items():
        if k in ("mh", "ml"):
            got = state[k][1] if state[k] else None
        elif k == "pending":
            p = state["pending"]
            got = (p[1], p[2], p[3]) if p else None
        elif k == "splus":
            got = [tuple(s[:len(w)]) for s, w in zip(state["splus"], v)] if len(state["splus"]) == len(v) else state["splus"]
        else:
            got = state[k]
        if got != v:
            f.append("%s %s expected %r got %r" % (label, k, v, got))
    return f


def pad(bars):
    return [{"time": i, "open": float(o), "high": float(h), "low": float(l), "close": float(c), "volume": None}
            for i, (o, h, l, c) in enumerate(bars)]


CASES = []  # (name, bars, policy, expectations{index:{...}}, accepted_check|None)


def case(name, bars, exp, policy=None, swings=None):
    CASES.append((name, bars, policy, exp, swings))


UP11 = {"trend": "up", "mh": 118, "ml": 106}
SW4 = [("SL", 100), ("SH", 110), ("SL", 106), ("SH", 118)]
# --- B (pullback filter) at initialisation, index 11
case("B1 accepted 36.4%", P1, {11: {"trend": "up", "mh": 118, "ml": 106}}, swings=SW4)
case("B2 too deep 50% -> level2", prelude(100, 110, 104, 118), {11: {"mh": 118, "ml": 100}})
case("B2 too small 18.2% -> level2", prelude(100, 130, 124, 160), {11: {"mh": 160, "ml": 100}})
case("B6 delta exactly 40% excluded", prelude(100, 110, 106, 116), {11: {"mh": 116, "ml": 100}})
case("B6 delta exactly 20% excluded", prelude(100, 130, 124, 154), {11: {"mh": 154, "ml": 100}})
case("B6 39.02% inside", prelude(100, 110, 106, 116.5), {11: {"mh": 116.5, "ml": 106}})
case("B6 20.34% inside", prelude(100, 130, 124, 153), {11: {"mh": 153, "ml": 124}})
case("B6 19.83% outside", prelude(100, 130, 124, 154.5), {11: {"mh": 154.5, "ml": 100}})
case("B3 policy 0-200% accepts 50%", prelude(100, 110, 104, 118), {11: {"mh": 118, "ml": 104}},
     policy={"deltaMin": 0, "deltaMax": 2})
case("B3 policy exact max 50% excluded", prelude(100, 110, 104, 118), {11: {"ml": 100}},
     policy={"deltaMin": 0, "deltaMax": 0.5})
case("B3 policy exact min 50% excluded", prelude(100, 110, 104, 118), {11: {"ml": 100}},
     policy={"deltaMin": 0.5, "deltaMax": 2})
case("B3 policy 0-60% accepts 50%", prelude(100, 110, 104, 118), {11: {"ml": 104}},
     policy={"deltaMin": 0, "deltaMax": 0.6})
case("B5 fewer than four: edge is 3rd swing, ML = level1 not the latest SL",
     PRELUDE_HLHL, {12: {"trend": "up", "mh": 116, "ml": 100}},
     swings=[("SH", 110), ("SL", 100), ("SH", 116), ("SL", 104)])
B4 = P1 + [(111, 112, 103, 107), (107, 113, 105, 112), (112, 122, 110, 121), (121, 130, 120, 127), (127, 129, 119, 121)]
case("B4 level1 below level2 (example 2 shape): ML = level1 103, not 106",
     B4, {13: {"mh": 118, "ml": 106}, 16: {"trend": "up", "mh": 130, "ml": 103, "splus": []}})
B7 = P1 + [(112, 113, 110, 111), (111, 121, 111.5, 120), (120, 139, 119, 137), (137, 138, 118, 119),
           (119, 150, 119.5, 148), (148, 195, 147, 190), (190, 194, 146, 150)]
case("B7 every higher HH is a new roll (14: SL 110 + HH 139 accepted; 17: HH 195 accepted)",
     B7, {14: {"mh": 118, "ml": 106}, 15: {"mh": 139, "ml": 110}, 16: {"mh": 139, "ml": 110},
          18: {"mh": 195, "ml": 118}})
# --- A (Inside Bar gate), prelude P1, ML 106, MH 118
S_DIRECT = lambda lv=106: [("down", lv, 106, "direct_close", None, None)]  # noqa: E731
case("A1 direct close below ML", P1 + [(111, 111.5, 104.5, 105)],
     {12: {"trend": "down", "mh": 118, "ml": None, "pending": None, "splus": S_DIRECT()}})
case("A1 equality never crosses", P1 + [(111, 111.5, 104.5, 106)],
     {12: {"trend": "up", "ml": 106, "splus": [], "pending": None}})
case("A2 inside child closes below ML: pending, nothing changes", P1 + M2,
     {12: {"trend": "up", "pending": None}, 13: {"trend": "up", "mh": 118, "ml": 106, "pending": (103, 13, 12),
                                                  "splus": [], "pend_events": 1}})
case("A7 close back above ML inside the range keeps pending", P1 + M2 + [(105, 108, 104, 107)],
     {14: {"trend": "up", "pending": (103, 13, 12), "splus": [], "cancelled": []}})
case("A4 close below confirm level -> S+ inside_bar_breakout", P1 + M2 + [(105, 107, 102, 102.5)],
     {14: {"trend": "down", "mh": 118, "ml": None, "pending": None,
           "splus": [("down", 103, 106, "inside_bar_breakout", 13, 12)]}})
case("A4 equality at confirm level is not a breakout", P1 + M2 + [(105, 107, 102, 103)],
     {14: {"trend": "up", "pending": (103, 13, 12), "splus": []}})
CH = [(111, 112, 103, 107.5), (107, 108, 104, 107)]       # mother [103,112], child closes above ML
case("A3 wick below the range, Close inside -> held", P1 + CH + [(107, 108, 102, 103.5)],
     {13: {"pending": None}, 14: {"trend": "up", "pending": (103, 14, 12), "splus": [], "pend_events": 1}})
case("A3 Close == mother low -> held", P1 + CH + [(107, 108, 102, 103)],
     {14: {"trend": "up", "pending": (103, 14, 12), "splus": []}})
case("A3 wicks on both sides, Close inside -> held", P1 + CH + [(107, 113, 102, 104)],
     {14: {"trend": "up", "pending": (103, 14, 12), "splus": []}})
case("A3 wick above only, Close inside -> held", P1 + CH + [(107, 113, 104, 105)],
     {14: {"trend": "up", "pending": (103, 14, 12), "splus": []}})
case("A8 never held, closes below ML and mother low -> direct S+ at ML", P1 + CH + [(107, 108, 101, 102)],
     {14: {"trend": "down", "mh": 118, "ml": None, "splus": S_DIRECT()}})
case("A6a opposite break, Close back above ML -> cancel", P1 + M2 + [(105, 113, 104, 107)],
     {14: {"trend": "up", "pending": None, "cancelled": ["range_broken_opposite"], "splus": []}})
case("A6a opposite break but Close still below ML (held) -> stays pending", P1 + M2 + [(105, 113, 104, 105.5)],
     {14: {"trend": "up", "pending": (103, 13, 12), "cancelled": [], "splus": []}})
case("A6a vs A4: break above and Close below confirm -> S+ (A4 first)", P1 + M2 + [(105, 113, 101, 102)],
     {14: {"trend": "down", "cancelled": [], "splus": [("down", 103, 106, "inside_bar_breakout", 13, 12)]}})
A5A = P1 + M2 + [(105, 106, 102, 104), (104, 105, 98, 104.5), (104.5, 104.8, 99, 104.2)]
case("A5 second range with a lower low moves the confirm level away from ML",
     A5A + [(104, 104, 96, 97)],
     {14: {"pending": (103, 13, 12)}, 15: {"pending": (103, 13, 12)},
      16: {"pending": (98, 13, 15), "pend_events": 1, "splus": []},
      17: {"trend": "down", "splus": [("down", 98, 106, "inside_bar_breakout", 13, 15)]}})
A5B = P1 + M2 + [(105, 106, 102, 104), (105, 106.5, 104, 105.5), (105.2, 106, 104.5, 105),
                 (105, 105.5, 103.5, 103.8), (103.8, 104, 102, 102.5)]
case("A5 a range with a higher low never moves the confirm level closer",
     A5B, {16: {"pending": (103, 13, 12), "pend_events": 0}, 17: {"pending": (103, 13, 12), "splus": []},
           18: {"trend": "down", "splus": [("down", 103, 106, "inside_bar_breakout", 13, 12)]}})
case("AMBIGUOUS Q6: leaves range 2 and closes inside it below the confirm level -> held, level moves (A3 text)",
     P1 + M2 + [(105, 106, 102, 104), (104, 107, 98, 104.5), (105, 106.5, 99, 106.2), (106, 106, 97, 98.2)],
     {17: {"trend": "up", "pending": (98, 13, 15), "splus": []}})
MC = lambda hh: P1 + [(111, hh, 103, 110), (110, 120, 104, 105), (105, 108, 102, 104)]  # noqa: E731
case("A6b ML replaced by a roll (HH 145, delta 16.3% -> level2) -> major_changed",
     MC(145), {13: {"pending": (103, 13, 12)},
               14: {"trend": "up", "mh": 145, "ml": 100, "pending": None, "cancelled": ["major_changed"]}})
case("A6b roll keeps the same ML (HH 126, delta 26.7%) -> pending stays",
     MC(126), {14: {"trend": "up", "mh": 126, "ml": 106, "pending": (103, 13, 12), "cancelled": []}})


def expectations_for(direction, exp):
    return exp if direction == "up" else mirror_exp(exp)


_HAND = {}


def hand_dump(c, direction):
    """Engine output of every hand case/direction, computed once in one batch."""
    if not _HAND:
        keys, jobs = [], []
        for cc in CASES:
            for d in ("up", "down"):
                b = cc[1] if d == "up" else mirror_bars(cc[1])
                keys.append((cc[0], d))
                jobs.append({"candles": pad(b), "policy": cc[2]})
        _HAND.update(zip(keys, dump(jobs)))
    return _HAND[(c[0], direction)]


def run_case(c, direction, mutation=None, engine=True):
    """Returns (failures, engine_failures)."""
    name, bars, pol, exp, swings = c
    b = bars if direction == "up" else mirror_bars(bars)
    candles = pad(b)
    ex = expectations_for(direction, exp)
    job = {"candles": candles, "policy": pol}
    eng = hand_dump(c, direction) if engine else None
    if engine and "error" in eng:
        return ["%s engine error %s" % (name, eng["error"][:200])], []
    accepted = eng["accepted"] if engine else None
    fails = []
    if swings is not None and engine:
        want = swings if direction == "up" else [({"SH": "SL", "SL": "SH"}[t], K - p) for t, p in swings]
        got = [(a["type"], a["price"]) for a in accepted][:len(want)]
        if got != want:
            fails.append("%s [%s] prelude swings %r != designed %r" % (name, direction, got, want))
    ora = O.run(candles, accepted, pol, mutation)
    for j, e in ex.items():
        fails += check_exp(norm_oracle(ora["states"][j]), e, "%s [%s] oracle@%d" % (name, direction, j))
    efails = []
    if engine:
        for j, e in ex.items():
            efails += check_exp(norm_engine(eng["states"][j]), e, "%s [%s] engine@%d" % (name, direction, j))
    return fails, efails


# ------------------------------------------------------------------ tests
@unittest.skipUnless(NODE, "node is not installed: the JS engine cannot be run for the differential test")
class TestFb3Oracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t0 = time.time()
        n = int(os.environ.get("FB3_SERIES", "800"))
        cls.jobs = [make_job(s) for s in range(n)]
        cls.dumps = dump(cls.jobs)
        cls.tot = Totals()

    @classmethod
    def tearDownClass(cls):
        print("\n[fb3 oracle] differential totals: " + json.dumps(dict(sorted(cls.tot.items()))))

    # -- hand-written, literal expectations (both oracle and engine, both directions)
    def test_hand_written_cases_both_directions(self):
        bad = []
        for c in CASES:
            for d in ("up", "down"):
                f, e = run_case(c, d)
                bad += f + e
        self.assertEqual(bad, [], "\n".join(bad[:20]))

    def test_filter_unit_examples(self):
        mk = lambda *pr: [{"id": "%s%d" % (t, i), "type": t, "price": p} for i, (t, p) in enumerate(pr)]  # noqa: E731
        lo, hi = O.norm_policy(None)
        # owner example 1: delta 25.5 % accepted -> level1
        p = mk(("SL", 74961.2), ("SH", 81950), ("SL", 80129.3), ("SH", 87401.9))
        pv, v, d = O.select_opposing(p, 3, 1, lo, hi)
        self.assertEqual((pv["price"], v, round(float(d), 3)), (80129.3, "accepted", 0.255))
        # owner example 2: level1 < level2 -> B4 -> level1 (blind delta would be 72.8 %)
        p = mk(("SL", 109958.2), ("SH", 117911.7), ("SL", 108611.9), ("SH", 126195.5))
        pv, v, d = O.select_opposing(p, 3, 1, lo, hi)
        self.assertEqual((pv["price"], v, d), (108611.9, "not_a_staircase", None))
        pv, v, d = O.select_opposing(p, 3, 1, lo, hi, b4=False)
        self.assertEqual((pv["price"], v, round(float(d), 3)), (109958.2, "too_deep", 0.728))
        # B4 HH2 <= HH1 ; B4 HH1 <= level1 ; B5 fewer than four ; B2 mirrored (down)
        p = mk(("SL", 100), ("SH", 130), ("SL", 110), ("SH", 125))
        self.assertEqual(O.select_opposing(p, 3, 1, lo, hi)[:2][1], "not_a_staircase")
        p = mk(("SL", 100), ("SH", 105), ("SL", 106), ("SH", 130))
        self.assertEqual(O.select_opposing(p, 3, 1, lo, hi)[0]["price"], 106)
        self.assertEqual(O.select_opposing(p, 3, 1, lo, hi)[1], "not_a_staircase")
        p = mk(("SH", 110), ("SL", 100), ("SH", 116))
        self.assertEqual(O.select_opposing(p, 2, 1, lo, hi)[:2][1], "fewer_than_four")
        p = mk(("SH", 200 - 100), ("SL", 200 - 110), ("SH", 200 - 104), ("SL", 200 - 118))   # mirror of too-deep 50 %
        pv, v, d = O.select_opposing(p, 3, -1, lo, hi)
        self.assertEqual((pv["price"], v, float(d)), (100.0, "too_deep", 0.5))
        # exact decimal bounds: 0.2 and 0.4 are not binary-exact but must be excluded
        p = mk(("SL", 100), ("SH", 110), ("SL", 106), ("SH", 116))
        self.assertEqual(O.select_opposing(p, 3, 1, lo, hi)[1], "too_deep")
        # invalid policies
        for bad in ({"deltaMin": 0.4, "deltaMax": 0.4}, {"deltaMin": -0.1, "deltaMax": 0.4},
                    {"deltaMin": 0.1, "deltaMax": 2.5}, {"deltaMin": 0.5, "deltaMax": 0.3}):
            with self.assertRaises(ValueError):
                O.norm_policy(bad)
            r = dump([{"candles": pad(P1), "policy": bad}])[0]
            self.assertIn("error", r, "engine accepted an invalid policy %r" % bad)

    # -- differential, every candle
    def test_random_walks_every_candle(self):
        bad = []
        for job, eng in zip(self.jobs, self.dumps):
            bad += compare(job, eng, self.tot, label=job["label"])
        self.assertGreater(self.tot["oracle pending_started"], 20, "vacuous: few pending MSS")
        self.assertGreater(self.tot["oracle splus_ib"], 10, "vacuous: few Inside-Bar S+")
        self.assertGreater(self.tot["oracle splus_direct"], 50)
        self.assertGreater(self.tot["oracle cancelled_opposite"], 5)
        self.assertGreater(self.tot["oracle A5_moves"], 5)
        self.assertGreater(self.tot["oracle rolls"], 200)
        self.assertGreater(self.tot["oracle delta_eq_min"] + self.tot["oracle delta_eq_max"], 0,
                           "no exact-bound delta met")
        for v in ("roll:accepted", "roll:too_deep", "roll:too_small", "roll:not_a_staircase",
                  "init:fewer_than_four"):
            self.assertGreater(self.tot.get("verdict " + v, 0), 0, "verdict never exercised: " + v)
        self.assertEqual(bad, [], "\n".join(bad[:10]))

    def test_sample_series_and_real_files(self):
        jobs, labels = [], []
        for name, cs in sample_series().items():
            for pol in POLICIES[:5]:
                jobs.append({"candles": cs, "policy": pol})
                labels.append("sample %s %s" % (name, pol))
        real = real_series()
        for name, cs in real.items():
            for pol in (None, {"deltaMin": 0, "deltaMax": 2}):
                jobs.append({"candles": cs, "policy": pol})
                labels.append("real %s %s" % (name, pol))
        res = dump(jobs)
        bad, tot = [], Totals()
        for j, r, lb in zip(jobs, res, labels):
            bad += compare(j, r, tot, label=lb)
        print("\n[fb3 oracle] samples+real (%d series, real files present: %s): %s" % (
            len(jobs), sorted(real), json.dumps(dict(sorted(tot.items())))))
        self.assertEqual(bad, [], "\n".join(bad[:10]))

    def test_owner_examples_on_real_bybit_d1(self):
        cs = load_owner_fixture()
        eng = dump([{"candles": cs, "policy": None}])[0]
        ora = O.run(cs, eng["accepted"], None)
        en = [norm_engine(s) for s in eng["states"]]
        on = [norm_oracle(s) for s in ora["states"]]
        day = lambda i: cs[i]["t"][:10]  # noqa: E731
        at = {}
        for a in eng["accepted"]:
            at[a["price"]] = a
        for label, states in (("engine", en), ("oracle", on)):
            # example 1: HH2 87401.9 -> ML 80129.3 (delta 25.5 %, accepted)
            a = at[87401.9]
            st = states[a["structConfirmedAt"]]
            self.assertEqual((st["mh"][1], st["ml"][1]), (87401.9, 80129.3), label + " example 1")
            # example 2: HH2 126195.5 -> ML 108611.9 (B4, not 109958.2)
            a2 = at[126195.5]
            st = states[a2["structConfirmedAt"]]
            self.assertEqual((st["mh"][1], st["ml"][1]), (126195.5, 108611.9), label + " example 2")
            i16 = next(i for i in range(len(cs)) if day(i) == "2025-10-16")
            self.assertEqual(cs[i16]["close"], 108182.3)
            self.assertIsNotNone(states[i16]["pending"], label + " pending on 2025-10-16")
            self.assertEqual(states[i16]["trend"], "up")
            i03 = next(i for i in range(len(cs)) if day(i) == "2025-11-03")
            self.assertEqual(states[i03]["trend"], "up", label + " still UP on 2025-11-03")
            i04 = next(i for i in range(len(cs)) if day(i) == "2025-11-04")
            self.assertEqual(cs[i04]["close"], 101491.7)
            sp = states[i04]["splus"]
            self.assertEqual(len(sp), 1, label)
            self.assertEqual((sp[0][0], sp[0][1], sp[0][3]), ("down", 102329.5, "inside_bar_breakout"), label)
            i10 = next(i for i in range(len(cs)) if day(i) == "2025-10-10")
            self.assertEqual(cs[i10]["low"], 102329.5)
        self.assertEqual(compare({"candles": cs, "policy": None}, eng, label="bybit d1"), [])

    # -- negative controls: the comparison must FAIL when the oracle is mutated
    def test_negative_controls_mutated_oracle_is_caught(self):
        names = list(REGIMES)
        jobs = [make_job(s) for s in range(len(names) * 4)] + \
               [{"candles": gen_candles(900 + s, 220, "tiny_integer"), "policy": POLICIES[s % 4], "label": "tiny%d" % s}
                for s in range(40)]
        dm = dump(jobs)
        base = sum(1 for j, e in zip(jobs, dm) if compare(j, e))
        self.assertEqual(base, 0, "unmutated oracle must match on the control set")
        for mut in ("no_gate", "nonstrict_bound", "level1_always", "confirm_is_ml", "no_b4"):
            hit_random = sum(1 for j, e in zip(jobs, dm) if compare(j, e, mutation={mut}))
            hit_hand = 0
            for c in CASES:
                for d in ("up", "down"):
                    f, _ = run_case(c, d, mutation={mut}, engine=True)
                    hit_hand += bool(f)
            print("[fb3 oracle] negative control %-16s random series failing: %3d / %d   hand cases failing: %d"
                  % (mut, hit_random, len(jobs), hit_hand))
            self.assertGreater(hit_hand, 0, "mutation %s not caught by hand cases" % mut)
            if mut != "nonstrict_bound":
                self.assertGreater(hit_random, 0, "mutation %s not caught by random series" % mut)


def campaign(n, seed0=100000, workers=4):
    t0 = time.time()
    tot, bad = Totals(), []
    for start in range(0, n, 500):
        jobs = [make_job(seed0 + s) for s in range(start, min(n, start + 500))]
        res = dump(jobs, workers=workers)
        for j, r in zip(jobs, res):
            bad += compare(j, r, tot, label=j["label"])
        print("... %d/%d series, mismatches so far %d (%.0fs)" % (min(n, start + 500), n, len(bad), time.time() - t0), flush=True)
    real = real_series()
    samples = sample_series()
    jobs, labels = [], []
    for name, cs in list(real.items()) + list(samples.items()):
        for pol in POLICIES[:5]:
            jobs.append({"candles": cs, "policy": pol})
            labels.append("%s %s" % (name, pol))
        if name in real:   # rolling windows of 150-300 candles
            for w in range(0, max(0, len(cs) - 300), 150):
                for pol in (None, POLICIES[1]):
                    jobs.append({"candles": cs[w:w + 150 + (w % 151)], "policy": pol})
                    labels.append("%s window %d %s" % (name, w, pol))
    rt = Totals()
    for j, r, lb in zip(jobs, dump(jobs), labels):
        bad += compare(j, r, rt, label=lb)
        compare  # noqa
    print("RANDOM  :", json.dumps(dict(sorted(tot.items()))))
    print("REAL    : files=%s series=%d" % (sorted(real), len(jobs)), json.dumps(dict(sorted(rt.items()))))
    print("MISMATCHES: %d" % len(bad))
    for b in bad[:20]:
        print("  ", b)
    print("elapsed %.0fs" % (time.time() - t0))
    return bad


if __name__ == "__main__":
    if "--campaign" in sys.argv:
        k = int(sys.argv[sys.argv.index("--campaign") + 1])
        sys.exit(1 if campaign(k) else 0)
    unittest.main()
