"""G8 I27: deterministic secret scan (scripts/v71_secret_scan.py) and diagnostics redaction. Offline."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts'), str(ROOT / 'tests')]
import v71_secret_scan as S  # noqa: E402
from market_gateway import diagnostics as D  # noqa: E402

# built at run time so this file never contains a literal key-like string
FAKE_KEY = '-----BEGIN ' + 'RSA PRIVATE KEY-----'
FAKE_BOT = '123456789' + ':' + 'AAEhBP0abcdefghijklmnopqrstuvwxyz12'
FAKE_GH = 'ghp' + '_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'
FAKE_PATH = 'C:' + '\\Users\\' + 'somebody' + '\\project'


def git(cwd, *args):
    subprocess.run(['git', '-C', str(cwd), '-c', 'user.name=t', '-c', 'user.email=t@t.invalid', '-c', 'commit.gpgsign=false', *args],
                   check=True, capture_output=True)


class ScannerBehaviour(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        git(self.dir, 'init', '-q')

    def run_scan(self, *extra):
        out = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts' / 'v71_secret_scan.py'), '--root', str(self.dir), '--json', *extra],
                             capture_output=True, text=True)
        return out.returncode, out.stdout, json.loads(out.stdout)

    def test_findings_are_detected_and_output_is_redacted(self):
        (self.dir / 'a.txt').write_text(f'{FAKE_KEY}\nbot={FAKE_BOT}\ngh: {FAKE_GH}\nroot={FAKE_PATH}\n', encoding='utf-8')
        (self.dir / '.env').write_text('X=1\n', encoding='utf-8')
        (self.dir / '.env.example').write_text('X=\n', encoding='utf-8')
        git(self.dir, 'add', '-A')
        code, raw, data = self.run_scan()
        rules = {f['rule'] for f in data['findings']}
        self.assertEqual(rules, {'private_key', 'telegram_bot_token', 'github_token', 'windows_user_path', 'tracked_env_file'})
        self.assertEqual(code, 1)
        for secret in (FAKE_KEY, FAKE_BOT, FAKE_GH, 'somebody', 'AAEhBP0'):
            self.assertNotIn(secret, raw)                       # the report never prints a match
        self.assertEqual([f['file'] for f in data['findings'] if f['rule'] == 'tracked_env_file'], ['.env'])

    def test_placeholders_are_counted_not_hidden(self):
        (self.dir / 'b.txt').write_text(f'token example: {FAKE_BOT}\n', encoding='utf-8')
        git(self.dir, 'add', '-A')
        code, _, data = self.run_scan()
        self.assertEqual((code, data['open_high'], data['allowlisted']), (0, 0, 1))

    def test_history_finds_a_key_that_was_removed_later(self):
        f = self.dir / 'c.txt'
        f.write_text(f'k={FAKE_GH}\n', encoding='utf-8')
        git(self.dir, 'add', '-A')
        git(self.dir, 'commit', '-q', '-m', 'add')
        f.write_text('clean\n', encoding='utf-8')
        git(self.dir, 'commit', '-q', '-am', 'remove')
        code, raw, data = self.run_scan()
        self.assertEqual((code, data['open_high']), (0, 0))        # tree is clean
        code, raw, data = self.run_scan('--history')
        self.assertEqual(code, 1)
        self.assertTrue(any(x['source'].startswith('history:') and x['rule'] == 'github_token' for x in data['findings']))
        self.assertNotIn(FAKE_GH, raw)

    def test_output_is_deterministic(self):
        (self.dir / 'a.txt').write_text(f'{FAKE_KEY}\n{FAKE_GH}\n', encoding='utf-8')
        git(self.dir, 'add', '-A')
        self.assertEqual(self.run_scan()[1], self.run_scan()[1])


class RepositoryIsClean(unittest.TestCase):
    def test_tracked_files_and_history_have_no_open_findings(self):
        out = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts' / 'v71_secret_scan.py'), '--history', '--json'],
                             capture_output=True, text=True)
        data = json.loads(out.stdout)
        self.assertEqual((data['open_high'], data['open_medium']), (0, 0), [(f['file'], f['line'], f['rule']) for f in data['findings']][:10])
        self.assertEqual(out.returncode, 0)


class DiagnosticsRedaction(unittest.TestCase):
    def test_redact_masks_credential_shapes(self):
        with mock.patch.dict(os.environ, {'MSAS_API_TOKEN': 'sup3r-secret-token-value'}):
            text = ('GET /x?token=abc123456&api_key=zzzzzzzz Authorization: Bearer abcdefghijklmnop '
                    f'https://user:pw12345@host.invalid/p bot={FAKE_BOT} env=sup3r-secret-token-value')
            out = D.redact({'detail': text, 'n': [1, text], 'ok': True})
        flat = json.dumps(out)
        for needle in ('abc123456', 'zzzzzzzz', 'abcdefghijklmnop', 'pw12345', 'AAEhBP0', 'sup3r-secret-token-value'):
            self.assertNotIn(needle, flat)
        self.assertIn('host.invalid', flat)                  # structure survives
        self.assertTrue(out['ok'] is True)

    def test_snapshot_never_carries_environment_secrets_or_repo_paths(self):
        from test_live_gateway import FakeExchange, manager
        canary = 'MSAS-API-TOKEN-0123456789abcdef'
        with mock.patch.dict(os.environ, {'MSAS_API_TOKEN': canary, 'MSAS_TELEGRAM_BOT_TOKEN': FAKE_BOT}), \
                tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            fake = FakeExchange()
            for i in range(4):
                fake.add(i, 1, 2, .5, 1.5)
            fake.now = fake.now + 4 * 60000
            mgr = manager(t, fake)
            mgr.subscribe('binance', 'BTCUSDT', 'M1')
            mgr.series[next(iter(mgr.series))].detail = f'poll failed https://x.invalid/k?token={canary}&a=1'
            snap = json.dumps(D.snapshot(mgr))
            prom = D.metrics(mgr)
            mgr.stop()
        for blob in (snap, prom):
            self.assertNotIn(canary, blob)
            self.assertNotIn(FAKE_BOT, blob)
            self.assertNotIn(t, blob)                          # no absolute storage path
        self.assertNotIn('token=' + canary, snap)


if __name__ == '__main__':
    unittest.main()
