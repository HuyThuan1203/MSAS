"""provider_adapter template. Copy, rename, point `base` at the venue, then have the integrator add the class to
market_gateway.adapters.PROVIDERS (a deliberate code change, review and tests required; enabling this plugin never does it)."""
from market_gateway.adapters import Provider, ProviderError


class TemplateProvider(Provider):
    id, name, venue, base = 'template_rest', 'Template REST', 'TEMPLATE', 'https://klines.example.invalid'
    intervals = {'M1': '1m', 'M5': '5m', 'H1': '1h'}
    finality_settle_ms = 2000
    # Optional V7 WebSocket hooks (omit ws_url to stay REST-only):
    #   ws_url, ws_native_final, ws_streams(symbol, tf), ws_subscribe(streams, req_id), ws_unsubscribe(...),
    #   ws_parse(text) -> (stream, 'kline', (Bar, event_ms)) | (stream, 'trade', (ms, price, event_ms)) | None

    def server_time_ms(self):
        try:
            return int(self._get('/time', {})['serverTime'])
        except (TypeError, KeyError, ValueError, OverflowError):
            raise ProviderError('Malformed time payload') from None

    def klines(self, symbol, tf, limit, start_ms=None, now_ms=None):
        params = {'symbol': self.check_symbol(symbol), 'interval': self.interval(tf),
                  'limit': max(1, min(self.max_limit, int(limit)))}
        if start_ms is not None:
            params['startTime'] = int(start_ms)
        now = self.server_time_ms() if now_ms is None else int(now_ms)   # clock sampled BEFORE the rows
        rows = self._get('/klines', params)    # [openTime, o, h, l, c, volume] oldest first
        return self._parse(rows if isinstance(rows, list) else None, tf, now)


def create(ctx):
    """Return a provider instance whose HTTP goes through the host-enforced allowlist."""
    return TemplateProvider(fetch=lambda url, timeout: ctx.fetch(url, timeout))
