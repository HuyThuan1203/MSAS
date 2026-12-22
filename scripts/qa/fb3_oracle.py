"""Independent oracle for the Feedback 3 rules (docs/v7/FEEDBACK3_SPEC.md).

Written ONLY from the documents (FEEDBACK3_SPEC.md, MAJOR_PIVOT_SELECTION.md V5.5,
MSS_CISD_RULEBOOK.md) and the trusted static/engine.js (swings, Inside-Bar zones).
It does not know the implementation in static/advanced_engine.js.

Stdlib only (Python 3.10).  Prices are compared as the floats given; the pullback
delta is computed with exact rational arithmetic on the shortest decimal repr of
the inputs, so "exact bound is excluded" (B6) is decided without any epsilon.

Public API
    run(candles, accepted, policy=None) -> {"states": [...], "stats": {...}, "notes": [...]}
    inside_tracking(candles)            -> {"inside": [...], "active_before": [...], "zones": [...]}
    select_opposing(path, k, s, pmin, pmax) -> (pivot|None, verdict)    # the B filter alone

candles   : list of dicts with open/high/low/close (floats).
accepted  : causal accepted-swing log of engine.js analyzePrefix().accepted, each
            {id,index,type('SH'|'SL'),price,structConfirmedAt,supersededAt}.
policy    : {"deltaMin":0.2,"deltaMax":0.4} as fractions (None/missing -> default).

Per-candle state (index = candle index):
    trend      'unknown' | 'up' | 'down'
    mh, ml     (id, price) | None
    pending    {"majorPivotId","level","since","mother"} | None   (state AFTER the candle)
    splus      [{"at","direction","level","majorLevel","confirmation","pendingSince","motherIndex"}]
    pending_started : bool    (mss_pending emitted on this candle)
    cancelled  [reason]       ('range_broken_opposite' | 'major_changed')
    verdicts   [{"kind":'init'|'roll',"verdict":..., "selected": id|None, "delta": Fraction|None}]

Order inside one candle (as requested): (1) S+ / pending judged against the levels
known BEFORE the candle; (2) swings of this candle applied (new / superseded),
(3) roll per accepted swing, same-leg replacement follows, (4) initialisation,
(5) pending ends with 'major_changed' if the opposing Major pivot id changed.

AMBIGUITIES (decided from the documents, written down on purpose)
  Q1  Init edge/opposing: the opposing level is the swing PRECEDING the edge in the
      accepted path (level1 = path[k-1]); with fewer than four swings up to and
      including the edge, delta is undefined and the opposing = level1 (B5).
  Q2  Init happens once, while trend is unknown, when the last two SH and the last two
      SL of the current path both rise (up) or both fall (down), strict.  The trend never
      returns to 'unknown' afterwards; only S+ flips it.
  Q3  A roll is evaluated only for a swing accepted ON the candle (not for older ones).
      Several swings on one candle are processed sequentially in log order.
  Q4  'Broken level' after S+ = the S+ level (confirm level for an Inside-Bar S+).
  Q5  A6(b) 'the ML itself is replaced': pending ends when the opposing Major pivot id
      differs from the pending majorPivotId after the candle (roll, or same-leg
      replacement following).
  Q6  (spec rev 2) Held test.  Close < ML: inside candle -> held by its mother.  Not inside:
      held (A3) iff a range was just left and Close >= its mother low (any wicks); else, with
      a pending MSS, held iff Close >= confirm level; else A1/A8 S+ at ML (no pending) or
      A4 S+ at the confirm level (pending).  AMBIGUOUS: a candle that leaves a range R, closes
      inside R (Close >= R.low) but below the pending confirm level satisfies A3 and A4.
      Decided A3 first (specific rule; 'only a Close beyond the mother low resolves the range
      downward'; A5 'union of the ranges'): held, confirm moves to R.low.  The coordinator
      summary ('held iff not below the confirm level') would give S+ here.
  Q7  A6(a) cancels only when the candle is not inside, high > pending range high AND
      Close >= ML.  A Close still below ML never cancels.
  Q8  A5: a held Close in range R moves the confirm level to R.low only if R.low < confirm
      (R = the inside mother, or for a non-inside held candle the range it just left, if
      any).  The pending range high becomes max(range highs) (union) and `motherIndex` is
      the range that defines the confirm level (AMBIGUOUS: the document does not say which
      index the union reports).  A range with a higher low is not merged.  Each move is one
      more mss_pending event.
  Q9  B2 'level2' = the swing path[k-3]; B4 needs level1>level2, HH2>HH1, HH1>level1 and
      x1+x2>0, else delta undefined and ML = level1.
  Q10 Same-leg replacement of a Major pivot of the OPPOSING type follows the
      replacement; of the EDGE type it is always a roll (the replacement is strictly
      more extreme than the pivot it replaces).
"""
from __future__ import annotations

from fractions import Fraction

DEFAULT_MIN = 0.2
DEFAULT_MAX = 0.4


def _frac(x) -> Fraction:
    return Fraction(repr(float(x)))


def norm_policy(policy):
    p = policy or {}
    lo = p.get("deltaMin")
    hi = p.get("deltaMax")
    lo = DEFAULT_MIN if lo is None else lo
    hi = DEFAULT_MAX if hi is None else hi
    if not (0 <= lo < hi <= 2):
        raise ValueError("policy needs 0 <= min < max <= 2")
    return _frac(lo), _frac(hi)


# --------------------------------------------------------------------------- Inside Bar
def inside_tracking(candles):
    """Inside-Bar zones of static/engine.js (mother never replaced by children)."""
    n = len(candles)
    inside = [None] * n          # mother index of the range holding candle j
    active_before = [None] * n   # active mother before candle j is processed
    zones = []
    active = None
    for j in range(1, n):
        active_before[j] = active
        now, prev = candles[j], candles[j - 1]
        if active is not None:
            m = candles[active]
            if now["high"] <= m["high"] and now["low"] >= m["low"]:
                inside[j] = active
                zones[-1]["last"] = j
                continue
            zones[-1]["brokenAt"] = j
            active = None
        if now["high"] <= prev["high"] and now["low"] >= prev["low"]:
            active = j - 1
            inside[j] = j - 1
            zones.append({"mother": j - 1, "first": j, "last": j, "brokenAt": None})
    return {"inside": inside, "active_before": active_before, "zones": zones}


# --------------------------------------------------------------------------- B filter
def select_opposing(path, k, s, pmin, pmax, b4=True):
    """Pullback filter for the edge pivot path[k] (mirrored by s = +1 up / -1 down).

    Up: level2(SL) -> HH1(SH) -> level1(SL) -> HH2(SH=edge).  Returns (pivot, verdict, delta).
    verdict: no_level1 | fewer_than_four | not_a_staircase | degenerate |
             accepted | too_small | too_deep
    """
    if k < 1:
        return None, "no_level1", None
    level1 = path[k - 1]
    if k < 3:
        return level1, "fewer_than_four", None
    hh2, hh1 = path[k], path[k - 2]
    level2 = path[k - 3]
    v = lambda q: s * _frac(q["price"])
    h2, h1, l1, l2 = v(hh2), v(hh1), v(level1), v(level2)
    if b4 and not (l1 > l2 and h2 > h1 and h1 > l1):
        return level1, "not_a_staircase", None
    x1, y, x2 = h1 - l2, h1 - l1, h2 - l1
    if x1 + x2 <= 0:
        return level1, "degenerate", None
    delta = 2 * y / (x1 + x2)
    if pmin < delta < pmax:
        return level1, "accepted", delta
    return level2, ("too_small" if delta <= pmin else "too_deep"), delta


# --------------------------------------------------------------------------- oracle
def _idp(p):
    return None if p is None else (p["id"], p["price"])


def run(candles, accepted, policy=None, mutation=None):
    """mutation (negative controls only): set of flags
       'no_gate' (S+ always direct), 'nonstrict_bound' (B accepts bounds),
       'level1_always', 'confirm_is_ml', 'no_b4'."""
    mut = set(mutation or ())
    pmin, pmax = norm_policy(policy)
    n = len(candles)
    ib = inside_tracking(candles)
    by_conf = {}
    for p in accepted:
        by_conf.setdefault(p["structConfirmedAt"], []).append(p)

    stats = {"splus_direct": 0, "splus_ib": 0, "pending_started": 0, "cancelled_opposite": 0,
             "cancelled_major": 0, "held": 0, "A3_held": 0, "A5_moves": 0, "rolls": 0,
             "inits": 0, "followed": 0, "rolls_via_broken": 0, "delta_eq_min": 0, "delta_eq_max": 0, "followed_opposing": 0, "verdicts": {}}
    notes = []
    path = []
    trend = "unknown"
    MH = ML = None
    broken = None
    pending = None
    states = []

    def count(kind, verdict):
        key = kind + ":" + verdict
        stats["verdicts"][key] = stats["verdicts"].get(key, 0) + 1

    def sel(k, s):
        if "level1_always" in mut:
            return (path[k - 1] if k >= 1 else None), "mut_level1", None
        pv, verdict, delta = select_opposing(path, k, s, pmin, pmax, "no_b4" not in mut)
        if delta is not None and delta == pmin:
            stats["delta_eq_min"] += 1
        if delta is not None and delta == pmax:
            stats["delta_eq_max"] += 1
        if "nonstrict_bound" in mut and delta is not None and (delta == pmin or delta == pmax):
            pv, verdict = path[k - 1], "accepted"
        return pv, verdict, delta

    for j in range(n):
        c = candles[j]
        rec = {"splus": [], "pending_started": False, "pending_moved": 0, "cancelled": [], "verdicts": []}

        # ---- (1) S+ / pending against the levels known BEFORE this candle
        if j >= 1 and trend in ("up", "down"):
            s = 1 if trend == "up" else -1
            opp = ML if trend == "up" else MH
            if opp is not None:
                lo = lambda x: x["low"] if s == 1 else -x["high"]
                hi = lambda x: x["high"] if s == 1 else -x["low"]
                clo = s * c["close"]
                L = s * opp["price"]
                inside_m = ib["inside"][j]
                inside = inside_m is not None
                act = ib["active_before"][j]
                held, held_m = False, None
                if clo < L:
                    if inside:
                        held, held_m = True, inside_m
                    elif act is not None and lo(candles[act]) <= clo:
                        # A3: a Close not below the low of the range just left is held by it
                        held, held_m = True, act
                        stats["A3_held"] += 1
                    elif pending is not None and clo >= s * pending["level"]:
                        # pending: a Close not below the confirm level is held (wicks irrelevant)
                        held = True
                if "no_gate" in mut:
                    held, inside, pending = False, False, None
                flipped = False

                def splus(level, conf):
                    nonlocal trend, MH, ML, broken, pending, flipped
                    rec["splus"].append({"at": j, "direction": "down" if s == 1 else "up",
                                         "level": level, "majorLevel": opp["price"],
                                         "confirmation": conf,
                                         "pendingSince": pending["since"] if pending else None,
                                         "motherIndex": pending["mother"] if pending else None})
                    stats["splus_ib" if conf == "inside_bar_breakout" else "splus_direct"] += 1
                    if s == 1:
                        trend, ML = "down", None
                    else:
                        trend, MH = "up", None
                    broken = level
                    pending = None
                    flipped = True

                if pending is not None and not inside and not held and clo < s * pending["level"]:
                    splus(pending["level"], "inside_bar_breakout")                         # A4
                else:
                    if pending is not None and not inside and clo >= L and \
                            hi(c) > s * pending["rhigh"]:
                        rec["cancelled"].append("range_broken_opposite")                  # A6a
                        stats["cancelled_opposite"] += 1
                        pending = None
                    if clo < L:
                        if held:
                            stats["held"] += 1
                            if pending is None:                                           # A2 / A3
                                m = candles[held_m]
                                lvl = opp["price"] if "confirm_is_ml" in mut else s * lo(m)
                                pending = {"majorPivotId": opp["id"], "level": lvl, "since": j,
                                           "mother": held_m, "rhigh": s * hi(m)}
                                rec["pending_started"] = True
                                stats["pending_started"] += 1
                            elif held_m is not None and "confirm_is_ml" not in mut \
                                    and lo(candles[held_m]) < s * pending["level"]:       # A5
                                m = candles[held_m]
                                rec["pending_moved"] += 1
                                pending["level"] = s * lo(m)
                                pending["mother"] = held_m
                                pending["rhigh"] = s * max(hi(m), s * pending["rhigh"])   # union
                                stats["A5_moves"] += 1
                        elif pending is None and not inside:
                            splus(opp["price"], "direct_close")                           # A1 / A8

        # ---- (2)+(3) swings of this candle, roll, same-leg follow
        for p in by_conf.get(j, []):
            old = None
            if path and path[-1]["type"] == p["type"]:
                old = path[-1]
                path[-1] = p
                if old.get("supersededAt") != j:
                    notes.append("log inconsistency: %s replaced at %d but supersededAt=%r" % (old["id"], j, old.get("supersededAt")))
            else:
                path.append(p)
            k = len(path) - 1
            rolled = False
            if trend in ("up", "down"):
                s = 1 if trend == "up" else -1
                edge_type = "SH" if s == 1 else "SL"
                if p["type"] == edge_type:
                    cur = MH if s == 1 else ML
                    thr = cur["price"] if cur is not None else broken
                    if thr is not None and s * p["price"] > s * thr:
                        if cur is None:
                            stats["rolls_via_broken"] += 1
                        pv, verdict, delta = sel(k, s)
                        if s == 1:
                            MH, ML = p, pv
                        else:
                            ML, MH = p, pv
                        broken = None
                        rolled = True
                        stats["rolls"] += 1
                        count("roll", verdict)
                        rec["verdicts"].append({"kind": "roll", "verdict": verdict,
                                                "selected": pv["id"] if pv else None, "delta": delta})
            if old is not None and not rolled:
                if MH is not None and MH["id"] == old["id"]:
                    MH = p
                    stats["followed"] += 1
                    stats["followed_opposing"] += trend == "down"
                if ML is not None and ML["id"] == old["id"]:
                    ML = p
                    stats["followed"] += 1
                    stats["followed_opposing"] += trend == "up"

        # ---- (4) initialisation
        if trend == "unknown":
            shs = [q for q in path if q["type"] == "SH"][-2:]
            sls = [q for q in path if q["type"] == "SL"][-2:]
            if len(shs) == 2 and len(sls) == 2:
                new = None
                if shs[1]["price"] > shs[0]["price"] and sls[1]["price"] > sls[0]["price"]:
                    new = 1
                elif shs[1]["price"] < shs[0]["price"] and sls[1]["price"] < sls[0]["price"]:
                    new = -1
                if new is not None:
                    et = "SH" if new == 1 else "SL"
                    k = max(i for i, q in enumerate(path) if q["type"] == et)
                    pv, verdict, delta = sel(k, new)
                    trend = "up" if new == 1 else "down"
                    if new == 1:
                        MH, ML = path[k], pv
                    else:
                        ML, MH = path[k], pv
                    stats["inits"] += 1
                    count("init", verdict)
                    rec["verdicts"].append({"kind": "init", "verdict": verdict,
                                            "selected": pv["id"] if pv else None, "delta": delta})

        # ---- (5) pending ends when the opposing Major pivot changed
        if pending is not None:
            opp = ML if trend == "up" else MH
            if opp is None or opp["id"] != pending["majorPivotId"]:
                rec["cancelled"].append("major_changed")
                stats["cancelled_major"] += 1
                pending = None

        rec.update({"trend": trend, "mh": _idp(MH), "ml": _idp(ML),
                    "pending": dict(pending) if pending else None})
        states.append(rec)
    return {"states": states, "stats": stats, "notes": notes}
