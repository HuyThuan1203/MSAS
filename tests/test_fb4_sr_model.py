"""Feedback 4 lane E: top-down S/R research model (research/sr_model). Synthetic data only, a few seconds."""
import json
import sys
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:  # the app itself has no numpy dependency
    raise unittest.SkipTest("numpy is not installed")

HERE = str(Path(__file__).resolve().parents[1] / "research" / "sr_model")
sys.path.insert(0, HERE)
import data  # noqa: E402
import evaluate as ev  # noqa: E402
import model  # noqa: E402
import run as sr_run  # noqa: E402
from data import H4, M15, MINUTE  # noqa: E402
sys.path.remove(HERE)  # its run.py must not shadow the application's run.py for other test modules
del sys.modules["run"]


def market(days, seed=5):
    rng = np.random.default_rng(seed)
    n = days * 1440
    c = 100 * np.exp(np.cumsum(rng.normal(0, 6e-4, n)))
    o = np.r_[100.0, c[:-1]]
    w = np.abs(rng.normal(0, 3e-4, (2, n))) * c
    return {"t": 1_700_006_400_000 // H4 * H4 + np.arange(n, dtype=np.int64) * MINUTE, "o": o, "c": c, "h": np.maximum(o, c) + w[0],
            "l": np.minimum(o, c) - w[1], "v": rng.gamma(1.0, 10.0, n)}


def cut(b, n):
    return {k: v[:n] for k, v in b.items()}


def bars(rows, tf=M15):
    o, h, l, c = np.array(rows, float).T
    return {"t": np.arange(len(o), dtype=np.int64) * tf, "o": o, "h": h, "l": l, "c": c, "v": np.ones(len(o))}


class Data(unittest.TestCase):
    def test_resample_is_exact_and_drops_the_open_bar(self):
        m1 = market(2)
        b = data.resample(m1, M15)
        s = slice(15 * 7, 15 * 8)
        self.assertEqual((b["o"][7], b["h"][7], b["l"][7], b["c"][7]), (m1["o"][s][0], m1["h"][s].max(), m1["l"][s].min(), m1["c"][s][-1]))
        self.assertAlmostEqual(b["v"].sum(), m1["v"].sum(), places=6)
        self.assertEqual(len(data.resample(cut(m1, 15 * 8 - 1), M15)["t"]), 7)

    def test_recent_minutes_page_forward_and_drop_the_open_one(self):
        t0, asked = 1_700_000_040_000, []

        def get(url):
            start = int(url.rsplit("=", 1)[1])
            asked.append(start)
            stop = min(start + 1000 * MINUTE, t0 + 1500 * MINUTE)
            return json.dumps([[t, "1", "2", "0.5", "1.5", "7", t + 59_999, "0"] for t in range(start, stop, MINUTE)])
        a = data.recent("BTCUSDT", t0, get)
        self.assertEqual(asked, [t0, t0 + 1000 * MINUTE])
        np.testing.assert_array_equal(a[:, 0], np.arange(1499) * float(MINUTE) + t0)
        self.assertEqual(a[0].tolist(), [t0, 1, 2, 0.5, 1.5, 7])

    def test_symbol_is_checked_before_any_request(self):
        for bad in ("btcusdt", "BTC/USDT", "../X", "A&limit=1"):
            with self.assertRaises(ValueError):
                data.current(bad, "2021-12", "unused")

    def test_months_cross_the_year(self):
        self.assertEqual(data.months("2021-11", "2022-02"), ["2021-11", "2021-12", "2022-01", "2022-02"])


class Profile(unittest.TestCase):
    def test_volume_is_spread_evenly_and_conserved(self):
        cum = model.cum_profile(np.array([0.0, 2.0]), np.array([4.0, 2.0]), np.array([8.0, 5.0]), 0.0, 1.0, 5)
        np.testing.assert_allclose(np.diff(cum), [2, 2, 7, 2, 0], atol=1e-6)
        m1 = market(1)
        lo, hi = m1["l"].min(), m1["h"].max()
        self.assertAlmostEqual(model.cum_profile(m1["l"], m1["h"], m1["v"], lo, (hi - lo) / 50, 51)[-1], m1["v"].sum(), places=5)

    def test_nodes_find_the_two_humps_the_gap_and_the_value_edges(self):
        x = np.arange(60)
        d = 10 * np.exp(-((x - 15) / 4) ** 2) + 6 * np.exp(-((x - 42) / 4) ** 2) + 0.05
        found = {}
        for kind, a, b in model.nodes(np.r_[0, np.cumsum(d)]):
            found.setdefault(kind, []).append((a, b))
        (a, b), = found["POC"]
        self.assertTrue(a <= 15 < b and b - a <= 8)
        (a, b), = found["HVN"]
        self.assertTrue(a <= 42 < b)
        (a, b), = found["LVN"]
        self.assertTrue(22 <= a < b <= 38)
        self.assertTrue(found["VAE"])

    def test_band_share(self):
        leg = {"x0": 0.0, "dx": 1.0, "cv": np.array([0, 1, 4, 5.0]), "ct": np.array([0, 2, 4, 6.0])}
        v, t, dens = model.band(leg, 1.0, 2.0)
        self.assertEqual((v, t), (3, 2))
        self.assertAlmostEqual(dens, 1.8)


class Causality(unittest.TestCase):
    """A zone, a signal and a trade computed on a prefix must be exactly those of the full series known by then."""

    def test_prefix_invariance(self):
        full = market(60)
        h4 = data.resample(full, H4)
        z, _ = model.zones(full, h4, H4, 2.0)
        self.assertGreater(len(z["lo"]), 40)
        for n in (1440 * 25 + 7, 1440 * 41 + 239, 1440 * 52):
            m1 = cut(full, n)
            now = m1["t"][-1] + MINUTE
            p, _ = model.zones(m1, data.resample(m1, H4), H4, 2.0)
            known = z["known"] <= now
            for k in z:
                np.testing.assert_array_equal(p[k], z[k][known], err_msg=k)
            ex, exf = data.resample(m1, M15), data.resample(full, M15)
            for f in (lambda b: b, model.mirror):
                s, sf = model.signals(f(ex), 2.0), model.signals(f(exf), 2.0)
                for k in s:
                    np.testing.assert_array_equal(s[k], sf[k][:len(s[k])], err_msg=k)

    def test_live_zones_are_the_backtest_zones_known_and_untouched_at_that_minute(self):
        full = market(60)
        n = 1440 * 47 + 133
        now, price, rows = sr_run.live_zones(cut(full, n), 2.0)
        self.assertEqual((now, price), (full["t"][n], full["c"][n - 1]))
        ex = data.resample(full, M15)
        for name, tf, b, fine in (("H4", H4, data.resample(full, H4), ex), ("M15", M15, ex, full)):
            z, _ = model.zones(full, b, tf, 2.0)  # computed with 13 more days of future
            bar, _ = ev.first_touch(fine, z, tf, 1.0)
            closed = np.searchsorted(fine["t"] + fine["t"][1] - fine["t"][0], now, side="right")  # bars closed by now
            want = (z["known"] <= now) & (z["until"] > now) & ((bar < 0) | (bar >= closed))
            got = {(r["kind"], r["low"], r["high"], r["known"], r["until"], r["score"]) for r in rows if r["tf"] == name}
            self.assertEqual(got, {(model.KINDS[z["kind"][i]], z["lo"][i], z["hi"][i], z["known"][i], z["until"][i], round(z["score"][i], 1))
                                   for i in np.flatnonzero(want)})
            self.assertGreater(len(got), 2)
        for r in rows:
            if r["side"] != "not armed":
                self.assertEqual(r["side"], "support" if price > r["low"] else "resistance", r)

    def test_trades_opened_and_closed_in_a_prefix_do_not_change(self):
        full = market(60)
        out = []
        for m1 in (full, cut(full, 1440 * 45)):
            ex = data.resample(m1, M15)
            z, _ = model.zones(m1, data.resample(m1, H4), H4, 2.0)
            ctx = ev.context(m1, ex, model.signals, 2.0)
            bar, side = ev.first_touch(ex, z, H4, 1.0)
            out.append([{k: v for k, v in t.items()} for n in ev.ENTRIES for t in ev.trades(ctx, z, bar, side, lambda c: 2.0, n)])
        closed = [t for t in out[0] if t["end"] <= full["t"][1440 * 45 - 1] and t["t"] + 60 * H4 < full["t"][1440 * 45]]
        self.assertGreater(len(closed), 20)
        for t in closed:
            self.assertIn(t, out[1])
        for t in out[0]:
            self.assertGreaterEqual(t["signal"] + (0 if t["signal"] == t["touch"] else M15), t["touch"])
            self.assertGreaterEqual(t["touch"], z["known"][0])

    def test_pivot_needs_a_later_close(self):
        b = bars([(10, 11, 9, 10)] * 3 + [(10, 20, 10, 11), (11, 12, 10, 11)])
        pv = model.pivots(b, np.ones(5), 2.0)
        self.assertEqual(pv.tolist(), [[0, -1, 3], [3, 1, 4]])  # the bar of the high closes far below it but does not confirm itself


class Signals(unittest.TestCase):
    def test_cisd_needs_a_strict_close_above_the_first_open_of_the_last_red_group(self):
        rows = [(10, 10, 9, 9), (9, 9, 8, 8), (8, 9.5, 8, 9.2), (9.2, 10, 9, 10), (10, 11, 9, 10.1), (10.1, 12, 10, 11)]
        self.assertEqual(np.flatnonzero(model.signals(bars(rows), 2.0)["cisd"]).tolist(), [4])

    def test_spring_level_is_a_confirmed_swing_low(self):
        rows = [(9, 9, 8, 8.5), (8.5, 9, 7, 8), (8, 9, 7.5, 8.8), (8.8, 9, 8, 8.5), (8.5, 9, 6.5, 8.6)]
        self.assertEqual(model.signals(bars(rows), 2.0)["sl_bar"].tolist(), [-1, -1, -1, 1, 1])


class Evaluation(unittest.TestCase):
    Z = {k: np.array([v]) for k, v in dict(known=0, until=10 ** 12, lo=9.0, hi=10.0, atr=1.0).items()}

    def outcome(self, rows):
        ex = bars(rows + [rows[-1]] * 600)
        bar, side = ev.first_touch(ex, self.Z, H4, 1.0)
        return bar[0], side[0], ev.race(ex, self.Z, bar, side, H4)[0][0]

    def test_touch_and_race(self):
        away, touch = (12, 12.5, 11.5, 12), (11, 11.5, 9.5, 10)
        self.assertEqual(self.outcome([away, touch, (10, 11, 9.5, 10.5)]), (1, 1, 1.0))
        self.assertEqual(self.outcome([away, touch, (10, 11.2, 7.9, 10.5)]), (1, 1, 0.0))   # both in one bar = break
        self.assertEqual(self.outcome([(11, 11.5, 10.5, 11), touch])[0], -1)                # never armed
        self.assertEqual(self.outcome([(7, 7.5, 6, 7), (8, 9.2, 8, 9), (9, 9, 7.9, 8)]), (1, -1, 1.0))

    def test_exit_is_conservative(self):
        m1 = bars([(10, 13, 7, 10), (10, 13, 7, 10), (10, 10, 9, 10)], MINUTE)
        self.assertEqual(ev._exit(m1, 0, 8, 12, 3, False), (8, 0, "stop"))
        gap = bars([(10, 10, 10, 10), (6, 7, 5, 6), (6, 6, 6, 6)], MINUTE)
        self.assertEqual(ev._exit(gap, 0, 8, 12, 3, False), (6, 1, "stop"))
        limit = bars([(10, 13, 9, 10), (10, 11, 9, 10), (10, 11, 9, 9.5)], MINUTE)
        self.assertEqual(ev._exit(limit, 0, 8, 12, 3, True), (9.5, 2, "time"))

    def test_placebo_keeps_everything_but_the_price(self):
        m1 = market(60)
        z, legs = model.zones(m1, data.resample(m1, H4), H4, 2.0)
        for how in ("uniform", "permuted"):
            w = ev.placebo(z, legs, 3, np.random.default_rng(0), how)
            np.testing.assert_allclose(w["hi"] - w["lo"], np.repeat(z["hi"] - z["lo"], 3))
            np.testing.assert_array_equal(w["until"], np.repeat(z["until"], 3))
            x0 = np.array([lg["x0"] for lg in legs])[w["leg"]]
            x1 = np.array([lg["x1"] for lg in legs])[w["leg"]]
            self.assertTrue((w["lo"] >= x0 - 1e-9).all() and (w["hi"] <= x1 + 1e-6 + legs[0]["dx"]).all())
            self.assertGreater(np.mean(w["lo"] != np.repeat(z["lo"], 3)), 0.9)
        q = ev.quality(data.resample(m1, M15), z, legs, H4, 3, np.random.default_rng(0), 1.0)
        self.assertFalse(q["real"]["over"].any())
        self.assertTrue(0 < q["permuted"]["over"].mean() < 1)

    def test_no_edge_is_found_on_a_random_walk(self):
        """Volume carries no information here, so real zones must not beat the placebo."""
        m1 = market(240, seed=9)
        z, legs = model.zones(m1, data.resample(m1, H4), H4, 2.0)
        q = ev.quality(data.resample(m1, M15), z, legs, H4, 10, np.random.default_rng(0), 1.0)
        r = ev.block_diff(q["real"]["t"] // ev.WEEK4, q["real"]["res"], q["permuted"]["t"] // ev.WEEK4, q["permuted"]["res"])
        self.assertGreater(r["n"], 150)
        self.assertLess(abs(r["est"]), 3 * r["se"] + 0.01)

    def test_a_planted_volume_level_effect_is_found(self):
        """Positive control: heavy trading at fixed levels that nearly always turn price away must be detected."""
        rng = np.random.default_rng(4)
        n, x, side = 150 * 1440, 1.5, 0
        noise, coin = rng.normal(0, 0.012, n).tolist(), rng.random(n).tolist()
        path, near = np.empty(n), np.zeros(n, bool)
        for i in range(n):  # x in units of the level spacing
            d = x - round(x)
            if abs(d) < 0.1:
                if side == 0:
                    side = (1 if d > 0 else -1) * (1 if coin[i] < 0.995 else -1)
                x += 0.004 * side
                near[i] = True
            else:
                side = 0
            x += noise[i]
            path[i] = x
        c = 100 * np.exp(0.03 * path)
        o = np.r_[c[0], c[:-1]]
        m1 = {"t": market(1)["t"][0] + np.arange(n, dtype=np.int64) * MINUTE, "o": o, "c": c, "h": np.maximum(o, c) * 1.0002,
              "l": np.minimum(o, c) * 0.9998, "v": np.where(near, 20.0, 1.0)}
        z, legs = model.zones(m1, data.resample(m1, H4), H4, 2.0)
        q = ev.quality(data.resample(m1, M15), z, legs, H4, 10, np.random.default_rng(0), 1.0)
        a, b = (ev.pick(q[k], q[k]["kind"] <= 1) for k in ("real", "uniform"))
        r = ev.block_diff(a["t"] // ev.WEEK4, a["res"], b["t"] // ev.WEEK4, b["res"])
        self.assertGreater(r["lo"], 0, r)

    def test_block_interval_covers_and_widens_with_dependence(self):
        rng = np.random.default_rng(2)
        blk = np.repeat(np.arange(40), 25)
        iid, dep = rng.normal(0, 1, 1000), np.repeat(rng.normal(0, 1, 40), 25)
        a, b = ev.block_diff(blk, iid), ev.block_diff(blk, dep)
        self.assertTrue(a["lo"] < a["est"] < a["hi"])
        self.assertGreater(b["se"], 3 * a["se"])

    def test_one_position_at_a_time(self):
        tr = [{"t": 0, "end": 10, "score": 1}, {"t": 5, "end": 7, "score": 9}, {"t": 10, "end": 12, "score": 1}, {"t": 10, "end": 11, "score": 5}]
        self.assertEqual([(x["t"], x["score"]) for x in ev.one_at_a_time(tr)], [(0, 1), (10, 5)])


if __name__ == "__main__":
    unittest.main()
