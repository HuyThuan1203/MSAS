"""Holes in the stored history (the app was off): filled before the history is published, repaired fast
otherwise, and a candle the provider never had does not hold the series back."""
import tempfile
import time
import unittest

from test_live_gateway import M1, T0, FakeExchange, drain, manager


class GapRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.fx = tmp.name, FakeExchange()

    def extend(self, start, stop, skip=()):
        for i in range(start, stop):
            if i not in skip:
                self.fx.add(i, 10, 11, 9, 10)
        self.fx.now = T0 + stop * M1

    def series(self):
        return manager(self.root, self.fx).subscribe('binance', 'BTCUSDT', 'M1')

    def restart_after(self, stop, skip=()):
        self.extend(0, 60)
        self.series().step()
        self.extend(60, stop, skip)
        s = self.series()
        return s, s.listen(None).queue

    def test_downtime_longer_than_the_first_page_is_filled_before_publishing(self):
        s, q = self.restart_after(2600)          # three pages of hole, history_limit is 50
        s.step()
        evs = drain(q)
        self.assertEqual((s.status, s.gaps, len(s.candles)), ('live', 0, 2600 - 10))
        self.assertTrue(all(e['gaps'] == 0 for e in evs if e['type'] != 'feed.status'))
        self.assertNotIn('gap', [e.get('status') for e in evs])
        self.assertEqual(s.candles, s.store.load())

    def test_provider_error_while_filling_keeps_the_history_and_repairs_at_once(self):
        s, q = self.restart_after(300)
        real, calls = s.provider.klines, []

        def flaky(*a, **k):
            calls.append(k)
            if len(calls) == 2:
                from market_gateway.adapters import ProviderError
                raise ProviderError('down')
            return real(*a, **k)
        s.provider.klines = flaky
        s.step()
        self.assertEqual((s.status, s.gaps, s.snapshot()['live']['gaps_pending']), ('gap', 1, 1))
        s.ws_up, s.transport = True, 'ws'         # the stream is up: the next reconcile would be 30 s away
        self.assertLess(s._next_poll() - time.monotonic(), 2)
        s.step()
        self.assertEqual((s.status, s.gaps, len(s.candles)), ('live', 0, 290))

    def test_candle_the_provider_never_had_is_reported_and_does_not_block(self):
        s, q = self.restart_after(300, skip=(100, 101, 290))
        s.step()
        for _ in range(4):
            s._repair_due = 0
            s.step()
        live = s.snapshot()['live']
        self.assertEqual((s.status, s.gaps, live['gaps_pending']), ('live', 2, 0))
        self.assertIn('2 gap(s)', s.detail)
        self.assertEqual(len(s.candles), 290 - 3)
        drain(q)
        self.extend(300, 301)
        s.step()
        closed = [e for e in drain(q) if e['type'] == 'candle.closed']
        self.assertEqual([(e['gaps'], e['gaps_pending']) for e in closed], [(2, 0)])
        self.fx.add(100, 10, 11, 9, 10)           # published late after all
        s._repair_due = 0
        s.step()
        s._repair_due = 0
        s.step()
        self.assertEqual(len(s.candles), 291 - 2)

    def test_bad_old_row_does_not_stop_the_start(self):
        self.extend(0, 60)
        self.series().step()
        self.extend(60, 300)
        self.fx.add(120, 10, 5, 9, 10)            # high below low
        s = self.series()
        s.step()
        self.assertTrue(s.bootstrapped)
        self.assertEqual(s.gaps, 1)
        for _ in range(3):
            s._repair_due = 0
            s.step()
        self.assertEqual((s.status, s.gaps), ('live', 1))

    def test_failing_repair_does_not_stop_new_candles(self):
        from market_gateway.adapters import ProviderError
        s, q = self.restart_after(300)
        real = s.provider.klines

        def old_pages_fail(*a, start_ms=None, **k):
            if start_ms is not None and start_ms < T0 + 200 * M1:
                raise ProviderError('history down')
            return real(*a, start_ms=start_ms, **k)
        s.provider.klines = old_pages_fail
        s.step()
        self.assertEqual(s.gaps, 1)
        for i in range(300, 306):
            self.extend(i, i + 1)
            s._repair_due = 0
            s.step()
        self.assertEqual(s.candles[-1]['open_ms'], T0 + 305 * M1)
        s.provider.klines = real
        s._repair_due = 0
        s.step()
        self.assertEqual((s.status, s.gaps, len(s.candles)), ('live', 0, 296))

    def test_venue_with_a_fixed_window_and_an_empty_first_window(self):
        s, q = self.restart_after(4000, skip=range(60, 1500))
        real = s.provider.klines

        def windowed(*a, start_ms=None, **k):
            rows = real(*a, start_ms=start_ms, **k)
            return rows if start_ms is None else [b for b in rows if b.open_ms < start_ms + 1000 * M1]
        s.provider.klines = windowed
        s.step()
        self.assertEqual((s.status, s.gaps), ('live', 1))
        self.assertEqual(len(s.candles), 50 + 2500)


if __name__ == '__main__':
    unittest.main()
