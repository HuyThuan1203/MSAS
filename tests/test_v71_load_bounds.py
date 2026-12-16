"""G5 I18: bounded in-flight work under load, nothing dropped.

* EngineHost keeps at most `capacity` requests in memory; the rest waits, in order, in a disk-backed
  spool. Records are identical to an unbounded run, also across a worker crash while spooling.
* A series' stream inbox has an explicit capacity (manager.INBOX_MAX). A final that does not fit is not
  queued; the REST path commits it (same path as a missed close), in order, exactly once.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from engine_worker.host import EngineHost  # noqa: E402
from market_gateway import manager as MG  # noqa: E402
from test_live_gateway import M1, T0, drain  # noqa: E402
from test_v7_engine_worker import SAMPLES, candles_of, meta  # noqa: E402
from test_v7_stream import StreamCase  # noqa: E402

NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node required (qa_gate --require-node fails without it)')
class EngineSpoolTest(unittest.TestCase):
    def run_host(self, capacity, history=None):
        got = []
        host = EngineHost(on_records=lambda key, recs, reply: got.extend(recs), history=history, capacity=capacity).start()
        self.addCleanup(host.stop)
        return host, got

    def feed(self, host, rows, keys=('a', 'b', 'c')):
        path = SAMPLES[0]
        peak = 0
        for k in keys:
            host.submit_open(k, meta(path, 'XAUUSDT'), rows[:5])
        for c in rows[5:]:
            for k in keys:
                host.submit_append(k, c)
                peak = max(peak, len(host.queue))
        return peak

    def test_bounded_memory_same_records_in_order(self):
        rows = candles_of(SAMPLES[0])
        ref, want = self.run_host(capacity=100000)
        self.feed(ref, rows)
        self.assertTrue(ref.drain(60))
        host, got = self.run_host(capacity=8)
        peak = self.feed(host, rows)
        self.assertLessEqual(peak, 8 + 1)                  # +1: a reopen may be put in front after a refusal
        self.assertGreater(host.spool_peak, 0, 'the spool was never used: the test proves nothing')
        self.assertTrue(host.drain(60))
        self.assertEqual(got, want)                          # nothing dropped, coalesced or reordered
        st = host.status()
        self.assertEqual((st['spooled'], st['errors']), (0, 0))
        self.assertEqual(st['appended'], 3 * (len(rows) - 5))
        self.assertEqual(host.acked['b'], len(rows))

    def test_crash_while_spooling_loses_nothing(self):
        rows = candles_of(SAMPLES[0])
        ref, want = self.run_host(capacity=100000)
        self.feed(ref, rows, keys=('a',))
        self.assertTrue(ref.drain(60))
        host, got = self.run_host(capacity=4)
        self.feed(host, rows, keys=('a',))
        deadline = time.monotonic() + 30
        while host.appended < 10 and time.monotonic() < deadline:
            time.sleep(0.005)
        host.proc.kill()                                     # dies with requests still spooled
        self.assertTrue(host.drain(60))
        self.assertEqual([r['id'] for r in got], [r['id'] for r in want])
        self.assertGreaterEqual(host.restarts, 1)
        self.assertEqual(host.acked['a'], len(rows))

    def test_metrics_report_depth_and_age(self):
        host, _ = self.run_host(capacity=2)
        self.assertEqual(host.metrics(), {'queued': 0, 'memory': 0, 'spooled': 0, 'oldest_ms': 0.0})
        st = host.status()
        self.assertEqual((st['capacity'], st['spool_peak'], st['oldest_ms']), (2, 0, 0.0))


class InboxBoundTest(StreamCase):
    def test_full_inbox_sheds_to_rest_and_commits_every_final_once(self):
        old = MG.INBOX_MAX
        MG.INBOX_MAX = 3
        self.addCleanup(setattr, MG, 'INBOX_MAX', old)
        self.take()
        for i in range(5, 11):                                # the venue has them; the stream delivers all six
            self.fake.add(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 2.0)
        self.fake.now = T0 + 11 * M1
        for i in range(5, 11):
            self.final(i, 100 + i, 101 + i, 99 + i, 100.5 + i, 2.0)
        self.assertEqual(len(self.s._inbox), 3)                # bounded
        self.assertEqual(self.s.inbox_shed, 3)
        self.assertLessEqual(self.s.next_due, time.monotonic())  # REST repair is due now
        self.s.pump()                                         # stream thread catches up on the three it holds
        self.s.next_due = 0
        self.s.step()                                         # REST commits the three that were not queued
        self.s.pump()
        closed = [e['candle']['index'] for e in self.take() if e['type'] == 'candle.closed']
        self.assertEqual(closed, list(range(5, 11)))           # every final once, in order
        self.assertEqual([r['open_ms'] for r in self.s.candles][-6:], [T0 + i * M1 for i in range(5, 11)])
        q = self.s.status_view()['queues']
        self.assertEqual((q['inbox'], q['inbox_shed'], q['inbox_capacity']), (0, 3, 3))


if __name__ == '__main__':
    unittest.main()
