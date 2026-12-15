"""C0 contract tests: schemas/live_event.v7.schema.json (msas.live/7.0).

A tiny stdlib validator covers the keywords the schema uses (type, const, enum,
required, properties, minimum, minLength, allOf/if/then), so no jsonschema
package is needed. Static fixtures pin the contract; test_v7_stream.py
validates every event the real gateway emits against the same schema.
"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas' / 'live_event.v7.schema.json').read_text(encoding='utf-8'))
TYPES = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'null': type(None)}


def _is(value, name):
    if name == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if name == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, TYPES[name])


def errors(value, schema, path='$'):
    out = []
    if 'type' in schema:
        names = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
        if not any(_is(value, n) for n in names):
            return [f'{path}: expected {names}, got {type(value).__name__}']
    if 'const' in schema and value != schema['const']:
        out.append(f'{path}: expected const {schema["const"]!r}')
    if 'enum' in schema and value not in schema['enum']:
        out.append(f'{path}: {value!r} not in enum')
    if 'minimum' in schema and _is(value, 'number') and value < schema['minimum']:
        out.append(f'{path}: below minimum')
    if 'minLength' in schema and isinstance(value, str) and len(value) < schema['minLength']:
        out.append(f'{path}: too short')
    if isinstance(value, dict):
        for key in schema.get('required', []):
            if key not in value:
                out.append(f'{path}: missing {key}')
        for key, sub in schema.get('properties', {}).items():
            if key in value:
                out += errors(value[key], sub, f'{path}.{key}')
    for sub in schema.get('allOf', []):
        if 'if' in sub and not errors(value, sub['if'], path):
            out += errors(value, sub['then'], path)
        elif 'if' not in sub:
            out += errors(value, sub, path)
    return out


def validate(event):
    return errors(event, SCHEMA)


BASE = {
    'event_schema': 'msas.live.v1', 'contract': 'msas.live/7.0', 'id': 7, 'boot': 'abc123def456',
    'subscription_id': 'binance:BTCUSDT:M1', 'lineage_id': 'k#abc.1', 'series_key': 'k', 'gaps': 0,
    'emit_ms': 1797316800112, 'received_at_utc': '2026-12-15T06:40:00+00:00',
    'source': {'provider': 'binance', 'venue': 'BINANCE', 'feed': 'spot', 'symbol': 'BTCUSDT', 'timeframe': 'M1',
               'price_basis': 'last_trade', 'volume_kind': 'base_asset_traded'},
    'cursor': None, 'transport': 'ws', 'source_event_ms': 1797316800010,
    'trace': {'receive_ms': 1797316800100, 'normalize_ms': 1797316800101, 'commit_ms': 1797316800110,
              'publish_ms': 1797316800112},
}
CANDLE = {'time': '2026-12-15 06:39:00+00:00', 'open_ms': 1797316740000, 'close_ms': 1797316800000,
          'open': 1.0, 'high': 2.0, 'low': 0.5, 'close': 1.5, 'volume': 3.0, 'revision': 1, 'index': 499}


def ev(**kw):
    out = copy.deepcopy(BASE)
    out.update(kw)
    return out


class TestContractFixtures(unittest.TestCase):
    def test_valid_examples(self):
        good = [
            ev(type='candle.closed', event_id='k|1797316740000|r1', finality='final_native', closed=True, revision=1,
               candle=CANDLE),
            ev(type='candle.closed', event_id='k|1797316740000|r1', finality='final_settled', closed=True, revision=1,
               candle=CANDLE, transport='rest', source_event_ms=None),
            ev(type='candle.partial', event_id='k#abc.1|p|1797316800000|8', finality='forming', closed=False,
               revision=1, candle={**CANDLE, 'volume': None}),
            ev(type='candle.corrected', event_id='k|1797316740000|r2', finality='corrected', closed=True, revision=2,
               candle={**CANDLE, 'revision': 2}),
            ev(type='feed.status', event_id='k#abc.1|feed.status|7', status='market_closed'),
            ev(type='history.reset', event_id='k#abc.1|history.reset|7', rows=500),
        ]
        for e in good:
            self.assertEqual(validate(e), [], e['type'])

    def test_negative_examples(self):
        bad = {
            'partial must never be final': ev(type='candle.partial', event_id='x', finality='final_native',
                                              closed=False, revision=1, candle=CANDLE),
            'closed must be closed': ev(type='candle.closed', event_id='x', finality='final_native', closed=False,
                                        revision=1, candle=CANDLE),
            'closed cannot be forming': ev(type='candle.closed', event_id='x', finality='forming', closed=True,
                                           revision=1, candle=CANDLE),
            'corrected needs corrected finality': ev(type='candle.corrected', event_id='x', finality='final_settled',
                                                     closed=True, revision=2, candle=CANDLE),
            'candle event needs finality': ev(type='candle.closed', event_id='x', closed=True, revision=1,
                                              candle=CANDLE),
            'unknown status': ev(type='feed.status', event_id='x', status='LIVE-ish'),
            'unknown transport': ev(type='feed.status', event_id='x', status='live', transport='udp'),
            'missing event_id': {k: v for k, v in ev(type='feed.status', status='live').items() if k != 'event_id'},
            'wrong contract': ev(type='feed.status', event_id='x', status='live', contract='msas.live/6'),
            'revision 0': ev(type='candle.closed', event_id='x', finality='final_native', closed=True, revision=0,
                             candle=CANDLE),
            'NaN-ish price type': ev(type='candle.closed', event_id='x', finality='final_native', closed=True,
                                     revision=1, candle={**CANDLE, 'close': '1.5'}),
        }
        for name, e in bad.items():
            self.assertNotEqual(validate(e), [], name)


if __name__ == '__main__':
    unittest.main()
