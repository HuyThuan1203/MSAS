"""V7 ops checks (stdlib only): private compose, service Dockerfile, SQLite backup, config example."""
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT / 'ops'
sys.path.insert(0, str(ROOT))


def text(p):
    return p.read_text(encoding='utf-8')


class ComposeTests(unittest.TestCase):
    def setUp(self):
        self.t = text(OPS / 'compose.private.yaml')

    def test_binds_loopback_only(self):
        ports = re.findall(r'^\s*-\s*"?([^"\n]*:\d+:\d+)"?\s*$', self.t, re.M)
        self.assertTrue(ports)
        for p in ports:
            self.assertTrue(p.startswith('127.0.0.1:'), p)
        self.assertNotIn('0.0.0.0:', self.t)

    def test_hardening_and_env_file(self):
        for needle in ('no-new-privileges:true', 'read_only: true', 'restart: unless-stopped',
                       'env_file:', '.env.private', 'cap_drop'):
            self.assertIn(needle, self.t)

    def test_no_secrets_committed(self):
        self.assertFalse(re.search(r'(?im)^\s*MSAS_API_TOKEN\s*:\s*\S', self.t))
        self.assertFalse(re.search(r'\b\d{8,}:[A-Za-z0-9_-]{30,}\b', self.t))   # telegram bot token shape
        self.assertFalse((OPS / '.env.private').exists())
        ex = text(OPS / 'env.private.example')
        self.assertIn('CHANGE_ME', ex)
        self.assertIn('.env.private', text(OPS / '.gitignore'))
        for line in ex.splitlines():
            if '=' in line and not line.startswith('#'):
                self.assertIn('CHANGE_ME', line)


class DockerfileTests(unittest.TestCase):
    def setUp(self):
        self.t = text(OPS / 'Dockerfile.service')

    def test_copies_every_runtime_package(self):
        for src in ('app/', 'static/', 'samples/', 'market_gateway/', 'engine_worker/', 'notifications/',
                    'scripts/notify/', 'docs/notify/', 'run.py'):
            self.assertRegex(self.t, r'(?m)^COPY\s+(?:--from=\S+\s+)?.*\b' + re.escape(src), src)
            self.assertTrue((ROOT / src).exists(), src)

    def test_imports_covered(self):
        # every top-level package the server imports must be copied
        server = text(ROOT / 'app' / 'server.py')
        for pkg in set(re.findall(r'^\s*from (market_gateway|notifications|engine_worker)\b', server, re.M)):
            self.assertIn('COPY %s/' % pkg, self.t)

    def test_token_required_and_nonroot(self):
        self.assertRegex(self.t, r'MSAS_REQUIRE_TOKEN=1')
        m = re.search(r'(?m)^USER\s+(\S+)', self.t)
        self.assertTrue(m)
        self.assertNotIn(m.group(1).split(':')[0], ('root', '0'))
        self.assertIn('HEALTHCHECK', self.t)
        self.assertIn('/api/health', self.t)


class BackupTests(unittest.TestCase):
    def test_backup_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            data, out = tmp / 'data', tmp / 'out'
            (data / 'binance' / 'BTCUSDT').mkdir(parents=True)
            (data / 'binance' / 'BTCUSDT' / 'M15.csv').write_text('open_ms,open\n1,2\n')
            db = data / 'msas.sqlite3'
            con = sqlite3.connect(db)
            con.execute('PRAGMA journal_mode=WAL')
            con.execute('CREATE TABLE t(a INTEGER)')
            con.executemany('INSERT INTO t VALUES(?)', [(i,) for i in range(100)])
            con.commit()
            r = subprocess.run([sys.executable, str(OPS / 'sqlite_backup.py'), '--data-dir', str(data),
                                '--out-dir', str(out), '--stamp', 'T1'], capture_output=True, text=True)
            con.close()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            bk = sqlite3.connect(out / 'T1' / 'msas.sqlite3')
            self.assertEqual(bk.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(bk.execute('SELECT count(*) FROM t').fetchone()[0], 100)
            bk.close()
            import tarfile
            with tarfile.open(out / 'T1' / 'csv_tree.tar.gz') as tar:
                names = tar.getnames()
            self.assertEqual(names, ['binance/BTCUSDT/M15.csv'])

    def test_missing_data_dir(self):
        r = subprocess.run([sys.executable, str(OPS / 'sqlite_backup.py'), '--data-dir', str(ROOT / 'nope'),
                            '--out-dir', str(ROOT / 'nope_out')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


class RollbackTests(unittest.TestCase):
    def test_rollback_rewrites_and_keeps_backup(self):
        from market_gateway import config
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'c.json'
            f.write_text(text(OPS / 'msas.config.private.example.json'))
            r = subprocess.run([sys.executable, str(OPS / 'rollback_config.py'), str(f), '--storage', 'csv',
                                '--transport', 'rest'], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            cfg = config.load(f, env={})
            self.assertEqual((cfg['storage']['backend'], cfg['realtime']['transport']), ('csv', 'rest'))
            self.assertTrue((Path(tmp) / 'c.json.bak').exists())


class IosScaffoldTests(unittest.TestCase):
    def test_workflow_and_project_have_no_signing_material(self):
        wf = text(ROOT / '.github' / 'workflows' / 'ios.yml')
        self.assertIn('CODE_SIGNING_ALLOWED=NO', wf)
        self.assertIn('workflow_dispatch', wf)
        for p in list((ROOT / 'clients' / 'ios').rglob('*.yml')) + list((ROOT / 'clients' / 'ios').rglob('*.swift')):
            t = text(p)
            self.assertNotRegex(t, r'DEVELOPMENT_TEAM\s*[:=]\s*\S')
            self.assertNotRegex(t, r'(?i)(?:[A-Z]:\\Users|/Users/\w+)')

    def test_palette_matches_theme_js(self):
        js = text(ROOT / 'static' / 'chart-theme.js').lower()
        sw = text(ROOT / 'clients' / 'ios' / 'MSAS' / 'ChartTheme.swift').lower()
        for hexv in ('c6d2df', '66bb6a'):
            self.assertIn(hexv, js)
            self.assertIn(hexv, sw)


class ConfigExampleTests(unittest.TestCase):
    def test_loads_with_gateway_config(self):
        from market_gateway import config
        cfg = config.load(OPS / 'msas.config.private.example.json', env={})
        self.assertTrue(cfg['realtime']['enabled'])
        self.assertEqual(cfg['realtime']['transport'], 'auto')
        self.assertEqual(cfg['realtime']['engine_worker'], 'auto')
        self.assertEqual(cfg['storage']['backend'], 'shadow')
        self.assertFalse(cfg['notifications']['enabled'])
        json.loads(text(OPS / 'msas.config.private.example.json'))


if __name__ == '__main__':
    unittest.main()
