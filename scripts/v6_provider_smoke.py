"""Explicit public REST probe. Outputs counts only. No fallback, trading, or persisted rows."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from market_gateway.adapters import EXTRA_PROVIDERS, ProviderError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('venues', nargs='+', choices=sorted(EXTRA_PROVIDERS))
    args = parser.parse_args()
    failures = 0
    for venue in dict.fromkeys(args.venues):
        provider = EXTRA_PROVIDERS[venue]()
        symbol = provider.symbols[0]
        try:
            rows = provider.klines(symbol, 'M1', 5)
            if len(rows) != 5 or not all(b.closed for b in rows[:4]) or any(
                    b.open_ms - a.open_ms != 60_000 for a, b in zip(rows, rows[1:])):
                raise ProviderError('Unexpected continuity, sample count or finality')
            page = provider.klines(symbol, 'M1', 2, start_ms=rows[0].open_ms)
            if page != rows[:2]:
                raise ProviderError('First page mismatch')
            print(venue, symbol, 'M1 rows', len(rows), 'closed', sum(b.closed for b in rows), 'page matched')
        except ProviderError as exc:
            failures += 1
            print(venue, 'FAIL', str(exc))
    return int(bool(failures))


if __name__ == '__main__':
    sys.exit(main())
