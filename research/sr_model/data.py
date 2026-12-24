"""Binance public archive (data.binance.vision): download, verify, parse and resample 1-minute klines.

No API key. Every monthly zip is checked against the archive's own .CHECKSUM (SHA-256) file. Nothing is written
inside the repository: the cache folder is an argument of run.py.
"""
import csv
import hashlib
import io
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

RECENT = "https://data-api.binance.vision/api/v3/klines"
BASE = "https://data.binance.vision/data/spot/monthly/klines/{s}/1m/{s}-1m-{m}.zip"
MINUTE = 60_000
M15 = 15 * MINUTE
H4 = 240 * MINUTE
FIELDS = ("t", "o", "h", "l", "c", "v")


def months(first, last):
    """'2021-12', '2022-02' -> ['2021-12', '2022-01', '2022-02']."""
    y, m = map(int, first.split("-"))
    out = []
    while (key := f"{y:04d}-{m:02d}") <= last:
        out.append(key)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _get(url, tries=4):
    for k in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except OSError as error:
            if k == tries - 1 or getattr(error, "code", 0) in (400, 404):
                raise
            time.sleep(2 * (k + 1))


def fetch(symbol, month, cache):
    """Path and SHA-256 of one verified monthly archive (downloaded once)."""
    url = BASE.format(s=symbol, m=month)
    path = Path(cache) / url.rsplit("/", 1)[1]
    note = path.with_suffix(".zip.CHECKSUM")
    if not note.exists():
        note.write_bytes(_get(url + ".CHECKSUM"))
    want = re.match(rb"[0-9a-f]{64}", note.read_bytes()).group().decode()
    if not path.exists():
        path.write_bytes(_get(url))
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    if got != want:
        raise ValueError(f"{path.name}: SHA-256 {got} differs from the archive's checksum {want}")
    return path, got


def parse(path):
    """One archive -> columns t (open time, ms UTC), o, h, l, c, v (base-asset volume)."""
    with zipfile.ZipFile(path) as z:
        text = io.TextIOWrapper(z.open(z.namelist()[0]), "ascii")
        rows = [r[:6] for r in csv.reader(text) if r and r[0].isdigit()]
    a = np.array(rows, dtype=np.float64)
    a[a[:, 0] > 1e14, 0] //= 1000  # the spot archive switched from ms to us on 2025-01-01
    return a


def load(symbol, first, last, cache):
    """All months as one dict of columns, plus a provenance record (files, checksums, gaps)."""
    keys = months(first, last)
    files = [fetch(symbol, m, cache) for m in keys]
    digest = hashlib.sha256("".join(h for _, h in files).encode()).hexdigest()
    npz = Path(cache) / f"{symbol}_{first}_{last}_{digest[:12]}.npz"
    if npz.exists():
        a = np.load(npz)["a"]
    else:
        a = np.concatenate([parse(p) for p, _ in files])
        np.savez_compressed(npz, a=a)
    t, o, h, l, c, v = a.T
    if not (np.diff(t) > 0).all():
        raise ValueError(f"{symbol}: open times are not strictly increasing")
    if not ((h >= np.maximum(o, c)) & (l <= np.minimum(o, c)) & (l > 0) & (v >= 0)).all():
        raise ValueError(f"{symbol}: inconsistent OHLCV row")
    step = np.diff(t)
    expected = int((t[-1] - t[0]) / MINUTE) + 1
    info = {"symbol": symbol, "first": first, "last": last, "files": len(files), "rows": len(t),
            "missing_minutes": expected - len(t), "longest_gap_minutes": int(step.max() / MINUTE) - 1,
            "zero_volume_minutes": int((v == 0).sum()),
            "quote_volume_musd_per_day": round(float((v * c).sum() / 1e6 / (expected / 1440)), 2),
            "sha256_of_sha256": digest, "sha256": {p.name: s for p, s in files}}
    return dict(zip(FIELDS, (t.astype(np.int64), o, h, l, c, v))), info


def recent(symbol, start, get=_get):
    """Minutes from `start` (ms) to now from Binance's public market-data endpoint, no key. The newest row may still be
    open, so it is always dropped."""
    rows = []
    while True:
        page = json.loads(get(f"{RECENT}?symbol={symbol}&interval=1m&limit=1000&startTime={start}"))
        rows += [[float(x) for x in r[:6]] for r in page]
        if len(page) < 1000:
            return np.array(rows[:-1], float).reshape(-1, 6)
        start = int(page[-1][0]) + MINUTE


def current(symbol, first, cache):
    """Verified monthly archives up to the newest published month, then `recent` minutes up to now."""
    if not re.fullmatch(r"[A-Z0-9]{5,20}", symbol):
        raise ValueError(f"not a Binance spot symbol: {symbol!r}")
    month = np.datetime64("today", "M") - 1
    try:
        fetch(symbol, str(month), cache)
    except urllib.error.HTTPError as error:  # last month's file appears a few days late
        if error.code != 404:
            raise
        month -= 1
    m1, _ = load(symbol, first, str(month), cache)
    new = recent(symbol, int(m1["t"][-1]) + MINUTE)
    return {k: np.r_[m1[k], new[:, i].astype(m1[k].dtype)] for i, k in enumerate(FIELDS)}


def resample(m1, tf):
    """UTC-aligned bars of `tf` ms. The last bucket is dropped unless its final minute is present: never a half bar."""
    key = m1["t"] // tf
    start = np.flatnonzero(np.r_[True, key[1:] != key[:-1]])
    end = np.r_[start[1:], len(key)] - 1
    out = {"t": key[start] * tf, "o": m1["o"][start], "c": m1["c"][end], "h": np.maximum.reduceat(m1["h"], start),
           "l": np.minimum.reduceat(m1["l"], start), "v": np.add.reduceat(m1["v"], start)}
    if m1["t"][-1] + MINUTE < (key[-1] + 1) * tf:
        out = {k: x[:-1] for k, x in out.items()}
    return out


if __name__ == "__main__":  # python data.py CACHE FIRST LAST SYMBOL...
    import sys
    for sym in sys.argv[4:]:
        rec = load(sym, sys.argv[2], sys.argv[3], sys.argv[1])[1]
        rec.pop("sha256")
        print(json.dumps(rec), flush=True)
