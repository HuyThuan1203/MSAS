"""Plugin discovery and manifest validation. Bundled local manifests only.

Discovery reads `plugins/builtin/*/plugin.json` next to this file and nothing else: no remote
download, no caller-supplied path, no entry point outside `plugins.builtin.<id>`. Every plugin
is DISABLED unless `plugins.enabled` lists its exact "id@version"."""
from __future__ import annotations

import importlib
import json
import re
from pathlib import Path

CONTRACT_SUPPORTED = 'msas.live/7.0'
CATEGORIES = ('provider_adapter', 'output_channel', 'chart_overlay', 'analytics', 'storage_export', 'diagnostics')
EVENT_KINDS = ('signal', 'candle.closed', 'candle.corrected', 'candle.partial', 'feed.status')
BUILTIN = Path(__file__).resolve().parent / 'builtin'
_ID = re.compile(r'^[a-z][a-z0-9_]{2,40}$')
_VER = re.compile(r'^\d+\.\d+\.\d+$')
_CON = re.compile(r'^msas\.live/(\d+)\.(\d+)$')
_ENV = re.compile(r'^[A-Z][A-Z0-9_]{2,63}$')
_ENTRY = re.compile(r'^plugins\.builtin\.([a-z0-9_]+)(\.[a-z0-9_]+)*:([A-Za-z_][A-Za-z0-9_]*)$')
_REQUIRED = ('id', 'version', 'contract_version', 'category', 'entrypoint', 'license', 'capabilities',
             'permissions', 'budget', 'tests', 'rollback')
ISOLATION_MODES = ('inprocess', 'process')
_ALLOWED = set(_REQUIRED) | {'description', 'subscribes', 'config_schema', 'isolation'}


class PluginError(Exception):
    pass


def contract_compatible(value: str) -> bool:
    """Same major as the host, minor not newer than the host (a plugin cannot require a newer contract)."""
    m, h = _CON.match(value or ''), _CON.match(CONTRACT_SUPPORTED)
    return bool(m) and int(m.group(1)) == int(h.group(1)) and int(m.group(2)) <= int(h.group(2))


def validate_manifest(m) -> list[str]:
    """Return a list of error strings (empty = valid). Never raises."""
    if not isinstance(m, dict):
        return ['manifest must be an object']
    e = []
    e += [f'missing field: {k}' for k in _REQUIRED if k not in m]
    e += [f'unknown field: {k}' for k in m if k not in _ALLOWED]
    if 'id' in m and not (isinstance(m['id'], str) and _ID.match(m['id'])):
        e.append('id must match ^[a-z][a-z0-9_]{2,40}$')
    if 'version' in m and not (isinstance(m['version'], str) and _VER.match(m['version'])):
        e.append('version must be MAJOR.MINOR.PATCH')
    if 'contract_version' in m:
        if not (isinstance(m['contract_version'], str) and _CON.match(m['contract_version'])):
            e.append('contract_version must look like msas.live/7.0')
        elif not contract_compatible(m['contract_version']):
            e.append(f'contract_version {m["contract_version"]} not supported (host {CONTRACT_SUPPORTED})')
    if 'category' in m and m['category'] not in CATEGORIES:
        e.append('category must be one of ' + ', '.join(CATEGORIES))
    for k in ('license', 'rollback'):
        if k in m and not (isinstance(m[k], str) and m[k].strip()):
            e.append(f'{k} must be a non-empty string')
    if 'entrypoint' in m and not (isinstance(m['entrypoint'], str) and _ENTRY.match(m['entrypoint'])):
        e.append('entrypoint must be plugins.builtin.<pkg>[.mod]:attr')
    for k in ('capabilities', 'tests'):
        if k in m and not (isinstance(m[k], list) and all(isinstance(x, str) for x in m[k])):
            e.append(f'{k} must be a list of strings')
    if 'tests' in m and isinstance(m['tests'], list) and not m['tests']:
        e.append('tests must not be empty')
    if 'subscribes' in m and not (isinstance(m['subscribes'], list) and all(x in EVENT_KINDS for x in m['subscribes'])):
        e.append('subscribes must be a subset of ' + ', '.join(EVENT_KINDS))
    p = m.get('permissions')
    if 'permissions' in m:
        if not isinstance(p, dict):
            e.append('permissions must be an object')
        else:
            hosts = (p.get('network') or {}).get('hosts') if isinstance(p.get('network'), dict) else None
            if not (isinstance(hosts, list) and all(isinstance(h, str) and h and '/' not in h and '*' not in h for h in hosts)):
                e.append('permissions.network.hosts must be a list of bare host names (no wildcard, no path)')
            fs = p.get('filesystem')
            if not (isinstance(fs, dict) and fs.get('scope') in ('none', 'plugin_data')):
                e.append('permissions.filesystem.scope must be none|plugin_data')
            sec = p.get('secrets')
            if not (isinstance(sec, list) and all(isinstance(s, str) and _ENV.match(s) for s in sec)):
                e.append('permissions.secrets must be a list of ENV_NAMES')
            e += [f'unknown permission: {k}' for k in p if k not in ('network', 'filesystem', 'secrets')]
    b = m.get('budget')
    if 'budget' in m:
        if not isinstance(b, dict):
            e.append('budget must be an object')
        else:
            for k, lo, hi in (('max_queue', 1, 10000), ('max_ms_per_call', 0, 5000), ('max_calls_per_sec', 0, 10000)):
                v = b.get(k)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not (lo < v <= hi if lo == 0 else lo <= v <= hi):
                    e.append(f'budget.{k} out of range')
    iso = m.get('isolation', 'inprocess')
    if iso not in ISOLATION_MODES:
        e.append('isolation must be one of ' + ', '.join(ISOLATION_MODES))
    elif iso == 'process' and isinstance(p, dict):
        # a child process gets no secrets and no network capability: asking for them is a manifest error
        if p.get('secrets'):
            e.append('isolation=process: permissions.secrets must be empty (no secrets are passed to a child process)')
        if isinstance(p.get('network'), dict) and p['network'].get('hosts'):
            e.append('isolation=process: permissions.network.hosts must be empty (no network capability in a child process)')
    cs = m.get('config_schema')
    if cs is not None:
        if not isinstance(cs, dict):
            e.append('config_schema must be an object')
        else:
            for k, spec in cs.items():
                if not (isinstance(spec, dict) and spec.get('type') in ('string', 'integer', 'number', 'boolean')):
                    e.append(f'config_schema.{k}.type must be string|integer|number|boolean')
    return e


_TYPES = {'string': str, 'integer': int, 'number': (int, float), 'boolean': bool}


def check_config(manifest: dict, cfg: dict) -> dict:
    """Apply defaults and type-check `cfg` against manifest.config_schema; unknown keys are refused."""
    schema, out = manifest.get('config_schema') or {}, {}
    cfg = dict(cfg or {})
    for k in cfg:
        if k not in schema:
            raise PluginError(f'{manifest["id"]}: unknown config key {k}')
    for k, spec in schema.items():
        if k in cfg:
            v = cfg[k]
            if isinstance(v, bool) and spec['type'] != 'boolean' or not isinstance(v, _TYPES[spec['type']]):
                raise PluginError(f'{manifest["id"]}: config {k} must be {spec["type"]}')
            out[k] = v
        elif 'default' in spec:
            out[k] = spec['default']
        elif spec.get('required'):
            raise PluginError(f'{manifest["id"]}: config {k} is required')
    return out


class Registry:
    """Discovered manifests. `discover()` never imports plugin code; only `load()` does, and only
    for exact `id@version` entries listed in `enabled`."""

    def __init__(self, base: Path | None = None):
        self.base = Path(base) if base else BUILTIN
        self.manifests: dict[str, dict] = {}
        self.invalid: dict[str, list[str]] = {}

    def discover(self) -> 'Registry':
        self.manifests.clear()
        self.invalid.clear()
        for f in sorted(self.base.glob('*/plugin.json')):
            name = f.parent.name
            try:
                m = json.loads(f.read_text(encoding='utf-8'))
            except (OSError, ValueError) as exc:
                self.invalid[name] = [f'unreadable manifest: {type(exc).__name__}']
                continue
            errs = validate_manifest(m)
            if not errs and m['id'] != name:
                errs.append('id must equal the directory name')
            if not errs and not m['entrypoint'].startswith(f'plugins.builtin.{name}'):
                errs.append('entrypoint must live in the plugin own package')
            if errs:
                self.invalid[name] = errs
            else:
                self.manifests[m['id']] = m
        return self

    def listing(self, enabled=()) -> list[dict]:
        on = set(enabled or ())
        return [{'id': m['id'], 'version': m['version'], 'category': m['category'],
                 'enabled': f'{m["id"]}@{m["version"]}' in on} for m in self.manifests.values()]

    def resolve(self, enabled) -> list[dict]:
        """Manifests selected by `id@version` entries. Bare ids, wrong versions or unknown ids raise."""
        out = []
        for item in enabled or ():
            pid, sep, ver = str(item).partition('@')
            m = self.manifests.get(pid)
            if not sep or m is None:
                raise PluginError(f'cannot enable {item!r}: use id@version of a bundled valid plugin')
            if m['version'] != ver:
                raise PluginError(f'cannot enable {item!r}: bundled version is {m["version"]}')
            out.append(m)
        return out

    def load(self, manifest: dict):
        """Import the entry point (module under plugins.builtin only) and return the factory."""
        mod, _, attr = manifest['entrypoint'].partition(':')
        if not mod.startswith('plugins.builtin.'):
            raise PluginError('entrypoint outside plugins.builtin')
        try:
            return getattr(importlib.import_module(mod), attr)
        except (ImportError, AttributeError) as exc:
            raise PluginError(f'{manifest["id"]}: entrypoint failed: {type(exc).__name__}') from None
