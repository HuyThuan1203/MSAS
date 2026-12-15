"""chart_overlay example: SMA per series from closed candles, exposed via snapshot() (host returns a copy)."""
from collections import OrderedDict


class SmaOverlay:
    def __init__(self, ctx):
        self.period = max(1, int(ctx.config['period']))
        self.keep = max(self.period, int(ctx.config['keep']))
        self.rows: dict[str, OrderedDict] = {}     # series_key -> {open_ms: close}

    def handle(self, kind, payload):
        c = payload.get('candle') or {}
        if 'open_ms' not in c or 'close' not in c:
            return
        rows = self.rows.setdefault(payload.get('series_key', ''), OrderedDict())
        rows[c['open_ms']] = float(c['close'])      # corrected candles overwrite their own slot
        while len(rows) > self.keep + self.period:
            rows.popitem(last=False)

    def snapshot(self):
        out = {}
        for key, rows in self.rows.items():
            ks, vs = list(rows), list(rows.values())
            pts = [{'open_ms': ks[i], 'sma': round(sum(vs[i - self.period + 1:i + 1]) / self.period, 8)}
                   for i in range(self.period - 1, len(vs))]
            out[key] = pts[-self.keep:]
        return {'period': self.period, 'series': out, 'presentation_only': True}


def create(ctx):
    return SmaOverlay(ctx)
