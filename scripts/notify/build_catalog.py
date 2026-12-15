#!/usr/bin/env python3
"""Generate docs/notify/catalog.json from market_gateway.adapters (never hand-edited).

Usage: python scripts/notify/build_catalog.py [--out docs/notify/catalog.json] [--check]
--check exits 1 when the file on disk differs from the generated catalog.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from market_gateway import adapters, timeframes as T  # noqa: E402

QUOTES = ('USDT', 'USDC', 'USD')  # longest first; same rule as extract_signals.js
CATALOG_VERSION = 1
GLYPHS = {
    'note': 'Plain Unicode and text badges only. No exchange logos or brand images (trademarks).',
    'direction': {'up': '↑', 'down': '↓', 'unknown': '↔'},
    'direction_word': {'up': 'UP', 'down': 'DOWN', 'unknown': 'UNKNOWN'},
    'signal': {'S+': 'S+', 'C': 'C', 'B': 'B', 'FVG_up_strong': 'FVG↑', 'FVG_down_strong': 'FVG↓',
               'FVG_strong': 'FVG+', 'FVG_weak': 'FVG−', 'MH': 'MH', 'ML': 'ML', 'iSH': 'iSH', 'iSL': 'iSL'},
    'status': {'live': '\U0001F7E2', 'outage': '\U0001F534', 'gap': '\U0001F7E1', 'stale': '⏳'},
    'status_words': {'live': 'LIVE', 'outage': 'OUTAGE', 'gap': 'GAP', 'stale': 'STALE'},
    'record_status': {'new': '', 'update': '✎', 'retract': '↩'},
    'priority': {'high': '▲▲', 'medium': '▲', 'low': '·'},
}


def split_symbol(symbol: str) -> dict:
    for quote in QUOTES:
        if symbol.endswith(quote) and len(symbol) > len(quote):
            base = symbol[:-len(quote)]
            return {'id': symbol, 'base': base, 'quote': quote, 'display': f'{base}/{quote}'}
    return {'id': symbol, 'base': symbol, 'quote': None, 'display': symbol}


def provider_entry(cls) -> dict:
    cap = cls().capabilities()
    synthetic = bool(cap.get('synthetic'))
    symbols = [split_symbol(s) for s in cls.symbols]
    quotes = sorted({s['quote'] for s in symbols if s['quote']})
    tfs = [{'id': tf, 'label': T.LABELS[tf], 'minutes': (T.FIXED_MS[tf] // T.MINUTE) if tf in T.FIXED_MS else None}
           for tf in cap['timeframes']]
    return {
        'id': cls.id, 'name': cls.name, 'venue': cls.venue, 'badge': f'[{cls.venue}]',
        'feed': 'synthetic' if synthetic else cls.feed,
        'feed_label': {'spot': 'Spot', 'linear_perpetual': 'Perpetual (linear)', 'synthetic': 'Synthetic'}[
            'synthetic' if synthetic else cls.feed],
        'quote_currency': quotes[0] if len(quotes) == 1 else (quotes or None),
        'transport': cap['transport'], 'finality_settle_ms': cls.finality_settle_ms,
        'notifiable': not synthetic, 'synthetic': synthetic,
        'symbols_open': not cls.symbols,  # empty allow-list = any [A-Z0-9]{2,20} symbol accepted by the venue
        'symbols': symbols, 'timeframes': tfs,
    }


def build() -> dict:
    providers = [provider_entry(cls) for cls in adapters.PROVIDERS.values()]
    watch = [split_symbol(s) for s in adapters._USDT]
    for p in providers:
        if p['symbols_open'] and p['notifiable']:
            p['symbols'] = watch  # default watchlist for open-symbol providers (the soak symbols)
            quotes = sorted({x['quote'] for x in watch if x['quote']})
            p['quote_currency'] = quotes[0] if len(quotes) == 1 else quotes
    return {'catalog_version': CATALOG_VERSION, 'generated_by': 'scripts/notify/build_catalog.py',
            'source': 'market_gateway.adapters.PROVIDERS', 'quote_suffixes': list(QUOTES),
            'timeframe_order': T.TIMEFRAMES, 'providers': providers, 'glyphs': GLYPHS}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(ROOT / 'docs' / 'notify' / 'catalog.json'))
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    text = json.dumps(build(), indent=2, ensure_ascii=False) + '\n'
    out = Path(a.out)
    if a.check:
        return 0 if out.exists() and out.read_text(encoding='utf-8') == text else 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding='utf-8', newline='\n')
    print(f'Wrote {out} ({len(adapters.PROVIDERS)} providers)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
