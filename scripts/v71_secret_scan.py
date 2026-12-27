"""Deterministic secret / user-path scan of this repository (V7.1 G8, I27). Standard library only.

    python scripts/v71_secret_scan.py [--history] [--json] [--root DIR]

Scans the TRACKED files of the git work tree (or every file under --root when it is not a git checkout);
--history also scans every line ever added in the local git history. Output is REDACTED: only class, file,
line number and the length of the match are printed, never the matched text. Exit code 1 when a non-allowlisted
finding of severity "high" exists (private keys, provider tokens, tracked .env), else 0. "medium" findings
(absolute user paths) are reported but do not fail. Findings whose text carries an obvious placeholder marker
(see ALLOW_MARKERS) are counted as `allowlisted`, never hidden. Does not read anything outside --root."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HIGH = 'high'
MEDIUM = 'medium'
RULES = [
    ('private_key', HIGH, re.compile(r'-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----')),
    ('aws_access_key', HIGH, re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b')),
    ('github_token', HIGH, re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b')),
    ('telegram_bot_token', HIGH, re.compile(r'\b\d{8,10}:[A-Za-z0-9_-]{35}\b')),
    # Zalo publishes no token format: the longer numeric form that telegram_bot_token does not cover, and any token in an API address
    ('zalo_bot_token', HIGH, re.compile(r'\b\d{11,25}:[A-Za-z0-9_-]{20,}\b|bot-api\.zaloplatforms\.com/bot[A-Za-z0-9:_.~-]{10,}')),
    ('gmail_app_password', HIGH, re.compile(r'''["'][a-z]{4} [a-z]{4} [a-z]{4} [a-z]{4}["']|GMAIL_APP_PASSWORD\W{1,8}[a-z]{4} ?[a-z]{4} ?[a-z]{4} ?[a-z]{4}\b''')),
    ('msas_env_secret', HIGH, re.compile(r'\bMSAS_(?:ZALO|TELEGRAM)_BOT_TOKEN["\']?\s*[=:]\s*["\']?(?=[A-Za-z:_.~-]*\d)[A-Za-z0-9:_.~-]{16,}')),
    ('slack_token', HIGH, re.compile(r'\bxox[abprs]-[A-Za-z0-9-]{10,}\b')),
    ('google_api_key', HIGH, re.compile(r'\bAIza[0-9A-Za-z_-]{35}\b')),
    ('jwt', HIGH, re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b')),
    ('url_credentials', HIGH, re.compile(r'\b[a-z][a-z0-9+.-]*://[^/\s:@"\']+:[^/\s@"\']{3,}@[^/\s"\']+')),
    ('assigned_secret', HIGH, re.compile(
        r'''(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|auth[_-]?token|bot[_-]?token|password|passwd)\b["']?\s*[:=]\s*["'][A-Za-z0-9/+_=.-]{20,}["']''')),
    ('windows_user_path', MEDIUM, re.compile(r'\b[A-Za-z]:[\\/]+Users[\\/]+(?!Public\b|Default\b|<|\{|%|\$|USERNAME\b|user\b|name\b|runner\b|runneradmin\b)[A-Za-z0-9._-]+')),
    ('posix_user_path', MEDIUM, re.compile(r'(?<![A-Za-z0-9_.-])/(?:home|Users)/(?!runner\b|user\b|username\b|name\b|<|\{|\$|\.\.\.)[A-Za-z0-9._-]{2,}/')),
]
ALLOW_MARKERS = re.compile(r'(?i)not[-_ ]a[-_ ]?(?:real[-_ ])?secret|placeholder|example|dummy|fake|change_?me|xxxx|test[-_]token|\.invalid\b|your[-_ ]|<[^>]+>|\$\{?\w+\}?|unit-test')
SKIP_SUFFIX = {'.png', '.jpg', '.jpeg', '.gif', '.ico', '.pdf', '.zip', '.xlsx', '.woff', '.woff2', '.ttf', '.sqlite3', '.db',
               '.pptx', '.mp4', '.webm', '.gz', '.dmg', '.exe', '.bin'}
MAX_BYTES = 2 << 20
ENV_FILE = re.compile(r'(?:^|/)\.env(?:\.[A-Za-z0-9_-]+)?$')
ENV_OK = re.compile(r'\.(?:example|sample|template)$|(?:example|sample|template)$')
SELF = 'scripts/v71_secret_scan.py'


def git(root: Path, *args: str) -> subprocess.Popen:
    return subprocess.Popen(['git', '-C', str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def tracked_files(root: Path) -> list[str]:
    p = git(root, 'ls-files', '-z')
    out = p.communicate()[0]
    if p.returncode == 0 and out:
        return sorted(x for x in out.decode('utf-8', 'replace').split('\0') if x)
    return sorted(str(f.relative_to(root)).replace('\\', '/') for f in root.rglob('*')
                  if f.is_file() and '.git' not in f.parts and 'node_modules' not in f.parts)


def scan_line(text: str):
    for name, sev, rx in RULES:
        for m in rx.finditer(text):
            yield name, sev, len(m.group(0)), bool(ALLOW_MARKERS.search(text))


class Report:
    def __init__(self):
        self.findings: list[dict] = []
        self.files = self.lines = 0

    def add(self, where: str, line: int, rule: str, sev: str, n: int, allow: bool, src: str) -> None:
        if where == SELF:
            return                                              # the rule table itself is not data
        self.findings.append({'source': src, 'file': where, 'line': line, 'rule': rule, 'severity': sev, 'length': n,
                              'allowlisted': allow})


def scan_tree(root: Path, rep: Report) -> None:
    for rel in tracked_files(root):
        p = root / rel
        if ENV_FILE.search(rel) and not ENV_OK.search(rel):
            rep.add(rel, 0, 'tracked_env_file', HIGH, 0, False, 'tree')
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file():
            continue
        try:
            if p.stat().st_size > MAX_BYTES:
                continue
            data = p.read_bytes()
        except OSError:
            continue
        if b'\0' in data[:4096]:
            continue
        rep.files += 1
        for i, line in enumerate(data.decode('utf-8', 'replace').splitlines(), 1):
            rep.lines += 1
            for name, sev, n, allow in scan_line(line):
                rep.add(rel, i, name, sev, n, allow, 'tree')


def scan_history(root: Path, rep: Report) -> None:
    p = git(root, 'log', '--all', '-p', '-U0', '--no-color', '--no-ext-diff', '--format=commit %h', '--diff-filter=AM')
    commit, where, line_no = '', '', 0
    for raw in p.stdout:
        line = raw.decode('utf-8', 'replace').rstrip('\r\n')
        if line.startswith('commit '):
            commit = line[7:]
        elif line.startswith('+++ b/'):
            where = line[6:]
        elif line.startswith('@@'):
            m = re.search(r'\+(\d+)', line)
            line_no = int(m.group(1)) - 1 if m else 0
        elif line.startswith('+') and not line.startswith('+++'):
            line_no += 1
            if Path(where).suffix.lower() in SKIP_SUFFIX or len(line) > 4000:
                continue
            for name, sev, n, allow in scan_line(line[1:]):
                rep.add(where, line_no, name, sev, n, allow, 'history:' + commit)
    p.wait()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--root', default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument('--history', action='store_true')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    root = Path(a.root).resolve()
    rep = Report()
    scan_tree(root, rep)
    if a.history:
        scan_history(root, rep)
    live = [f for f in rep.findings if not f['allowlisted']]
    counts = Counter((f['source'].split(':')[0], f['rule'], f['severity'], 'allowlisted' if f['allowlisted'] else 'open')
                     for f in rep.findings)
    summary = {'root_files_scanned': rep.files, 'lines_scanned': rep.lines, 'history': a.history,
               'open_high': sum(1 for f in live if f['severity'] == HIGH), 'open_medium': sum(1 for f in live if f['severity'] == MEDIUM),
               'allowlisted': sum(1 for f in rep.findings if f['allowlisted']),
               'by_rule': [{'scope': k[0], 'rule': k[1], 'severity': k[2], 'status': k[3], 'count': v} for k, v in sorted(counts.items())],
               'findings': sorted(rep.findings, key=lambda f: (f['severity'] != HIGH, f['rule'], f['file'], f['line'], f['source']))}
    if a.json:
        sys.stdout.write(json.dumps(summary, indent=1) + '\n')
    else:
        print(f"files={summary['root_files_scanned']} lines={summary['lines_scanned']} history={a.history} "
              f"open_high={summary['open_high']} open_medium={summary['open_medium']} allowlisted={summary['allowlisted']}")
        for row in summary['by_rule']:
            print('  %-8s %-20s %-6s %-11s %d' % (row['scope'], row['rule'], row['severity'], row['status'], row['count']))
        for f in summary['findings'][:200]:
            print('  %s %s:%d %s len=%d%s' % (f['severity'].upper(), f['file'], f['line'], f['rule'], f['length'],
                                             ' (allowlisted)' if f['allowlisted'] else ''))
    return 1 if summary['open_high'] else 0


if __name__ == '__main__':
    sys.exit(main())
