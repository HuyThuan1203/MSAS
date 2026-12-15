"""Notification contract: schema, catalog freshness, generator determinism, corrections."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'docs/notify/notification.schema.json').read_text(encoding='utf-8'))
SAMPLES = sorted((ROOT / 'samples/normalized').glob('*.json'))
SAMPLES = [p for p in SAMPLES if 'manifest' not in p.name]
GEN = ROOT / 'scripts/notify/extract_signals.js'


def validate(value, schema, root, path='$'):
    """Small stdlib validator for the draft 2020-12 subset used by notification.schema.json."""
    errs = []
    if '$ref' in schema:
        return validate(value, root['$defs'][schema['$ref'].split('/')[-1]], root, path)
    if 'const' in schema and value != schema['const']:
        errs.append(f'{path}: != const {schema["const"]!r}')
    if 'enum' in schema and value not in schema['enum']:
        errs.append(f'{path}: {value!r} not in enum')
    if 'type' in schema:
        types = schema['type'] if isinstance(schema['type'], list) else [schema['type']]
        ok = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
              'string': lambda v: isinstance(v, str), 'null': lambda v: v is None,
              'boolean': lambda v: isinstance(v, bool),
              'integer': lambda v: isinstance(v, int) and not isinstance(v, bool),
              'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)}
        if not any(ok[t](value) for t in types):
            return errs + [f'{path}: type {type(value).__name__} not {types}']
    if isinstance(value, str):
        if 'minLength' in schema and len(value) < schema['minLength']:
            errs.append(f'{path}: too short')
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            errs.append(f'{path}: too long ({len(value)})')
        if 'pattern' in schema and not re.search(schema['pattern'], value):
            errs.append(f'{path}: pattern {schema["pattern"]}')
        if schema.get('format') == 'date-time' and not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z', value):
            errs.append(f'{path}: not UTC date-time')
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 'minimum' in schema and value < schema['minimum']:
        errs.append(f'{path}: below minimum')
    if isinstance(value, dict):
        props = schema.get('properties', {})
        for k in schema.get('required', []):
            if k not in value:
                errs.append(f'{path}: missing {k}')
        if schema.get('additionalProperties') is False:
            errs += [f'{path}: unexpected {k}' for k in value if k not in props]
        for k, v in value.items():
            if k in props:
                errs += validate(v, props[k], root, f'{path}.{k}')
    if isinstance(value, list) and 'items' in schema:
        for i, v in enumerate(value):
            errs += validate(v, schema['items'], root, f'{path}[{i}]')
    return errs


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class NotifyContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='msas_notify_'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_gen(self, sample, name, *extra):
        out = self.tmp / name
        r = subprocess.run(['node', str(GEN), str(sample), '--out', str(out), *extra], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [json.loads(x) for x in out.read_text(encoding='utf-8').splitlines()], out

    def test_catalog_is_generated_from_code(self):
        r = subprocess.run([sys.executable, str(ROOT / 'scripts/notify/build_catalog.py'), '--check'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, 'docs/notify/catalog.json is stale: run scripts/notify/build_catalog.py')
        cat = json.loads((ROOT / 'docs/notify/catalog.json').read_text(encoding='utf-8'))
        ids = {p['id'] for p in cat['providers']}
        self.assertTrue({'binance', 'bybit', 'okx', 'coinbase', 'kraken', 'binance_usdm', 'bybit_linear'} <= ids)
        self.assertIn('BTC/USDT', [s['display'] for p in cat['providers'] if p['id'] == 'binance' for s in p['symbols']])
        self.assertTrue(all(p['badge'].startswith('[') for p in cat['providers']))

    def test_records_validate_and_are_causal(self):
        self.assertTrue(SAMPLES)
        for sample in SAMPLES:
            recs, _ = self.run_gen(sample, sample.stem + '.jsonl')
            n = len(json.loads(sample.read_text(encoding='utf-8'))['candles'])
            self.assertTrue(recs)
            keys = set()
            for r in recs:
                self.assertEqual(validate(r, SCHEMA, SCHEMA), [], r['id'])
                self.assertLess(r['candle']['index'], n)
                self.assertGreaterEqual(r['timestamps']['finalized'], r['candle']['close_utc'])
                self.assertIsNone(r['timestamps']['emitted'])
                self.assertNotIn((r['dedupe_key'], r['status']), keys)
                keys.add((r['dedupe_key'], r['status']))
                self.assertLessEqual(len(r['text']['en']['long']), 1000)
                self.assertLessEqual(len(r['text']['vi']['long']), 1000)
            self.assertTrue({r['signal']['label'] for r in recs} & {'S+', 'C', 'B'})

    def test_deterministic(self):
        a, fa = self.run_gen(SAMPLES[0], 'a.jsonl')
        b, fb = self.run_gen(SAMPLES[0], 'b.jsonl')
        self.assertEqual(fa.read_bytes(), fb.read_bytes())

    def test_correction_retracts_s_plus(self):
        xau = next(p for p in SAMPLES if p.name.startswith('XAUUSD'))
        base, _ = self.run_gen(xau, 'base.jsonl')
        sp = next(r for r in base if r['kind'] == 'mss_reversal')
        corr = self.tmp / 'corr.json'
        # Pull the S+ candle's Close back to (not beyond) the broken Major level: equality is no breach.
        corr.write_text(json.dumps([{'index': sp['candle']['index'], 'candle': {'close': sp['signal']['level_broken']}}]))
        recs, _ = self.run_gen(xau, 'corr.jsonl', '--corrections', str(corr))
        ret = [r for r in recs if r['status'] == 'retract']
        self.assertTrue(ret, 'correction must retract the S+')
        self.assertIn(sp['id'], [r['supersedes'] for r in ret])
        for r in recs:
            self.assertEqual(validate(r, SCHEMA, SCHEMA), [], r['id'])
        self.assertTrue(any('RETRACTED' in r['text']['en']['short'] and 'THU HỒI' in r['text']['vi']['short'] for r in ret))

    def test_image_block_validates(self):
        recs, _ = self.run_gen(SAMPLES[0], 'img.jsonl')
        r = dict(recs[0], image={'path': 'x.png', 'width': 1280, 'height': 720, 'sha256': 'a' * 64})
        self.assertEqual(validate(r, SCHEMA, SCHEMA), [])
        r['image']['sha256'] = 'zz'
        self.assertTrue(validate(r, SCHEMA, SCHEMA))


if __name__ == '__main__':
    unittest.main()
