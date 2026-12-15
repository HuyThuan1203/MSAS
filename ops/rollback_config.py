#!/usr/bin/env python3
"""Roll the private config back to V6-equivalent behaviour (writes a .bak first).

    python ops/rollback_config.py ops/msas.config.private.json --storage csv --transport rest

--storage csv  : CSV store is authoritative again (SQLite file is left untouched).
--transport rest: REST polling only (V6 behaviour); engine_worker stays as configured.
Restart the container afterwards. Standard library only.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path


def apply(cfg: dict, storage=None, transport=None) -> dict:
    if storage:
        cfg.setdefault('storage', {})['backend'] = storage
    if transport:
        cfg.setdefault('realtime', {})['transport'] = transport
    return cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('config', type=Path)
    ap.add_argument('--storage', choices=['csv', 'shadow', 'sqlite'])
    ap.add_argument('--transport', choices=['rest', 'auto', 'ws'])
    a = ap.parse_args(argv)
    if not a.storage and not a.transport:
        ap.error('give --storage and/or --transport')
    cfg = json.loads(a.config.read_text(encoding='utf-8'))
    shutil.copy2(a.config, a.config.with_name(a.config.name + '.bak'))
    a.config.write_text(json.dumps(apply(cfg, a.storage, a.transport), indent=2) + '\n', encoding='utf-8')
    print(f'{a.config}: storage.backend={cfg["storage"].get("backend")} realtime.transport={cfg["realtime"].get("transport")}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
