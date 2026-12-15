"""APNs interface + FakeAPNs ONLY. Real APNs is BLOCKED: no Apple developer credentials (see docs/v7/TELEGRAM_SETUP.md).

Push acceptance by APNs is NOT proof the device received or showed the notification."""
from __future__ import annotations

import hashlib


class APNsResult:
    def __init__(self, accepted: bool, reason: str = ''):
        self.accepted, self.reason = accepted, reason  # reason 'Unregistered'/'BadDeviceToken' => token invalid


class APNsTransport:
    def send(self, device_token: str, payload: dict) -> APNsResult:
        raise NotImplementedError('real APNs is blocked: no Apple credentials')


class FakeAPNs(APNsTransport):
    def __init__(self, invalid_tokens=()):
        self.invalid = set(invalid_tokens)
        self.sent: list = []

    def send(self, device_token, payload) -> APNsResult:
        if device_token in self.invalid:
            return APNsResult(False, 'Unregistered')
        self.sent.append((device_token, payload))
        return APNsResult(True)


class DeviceRegistry:
    """devices table stores only sha256(token); raw tokens live in `secret_store` (dict-like, external in production)."""

    def __init__(self, db, apns: APNsTransport, secret_store=None, clock=None):
        import time
        self.db, self.apns = db, apns
        self.secrets = secret_store if secret_store is not None else {}
        self.clock = clock or (lambda: int(time.time() * 1000))

    def register(self, user_id, device_id, token, platform='ios'):
        h, ts = hashlib.sha256(token.encode()).hexdigest(), self.clock()
        with self.db.transaction('apns.reg') as c:
            c.execute('INSERT OR IGNORE INTO users(user_id, created_ms) VALUES (?, ?)', (user_id, ts))
            c.execute('INSERT INTO devices(device_id, user_id, platform, push_token_hash, token_ref, created_ms) '
                      'VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET push_token_hash = excluded.push_token_hash, '
                      'token_ref = excluded.token_ref, last_seen_ms = excluded.created_ms',
                      (device_id, user_id, platform, h, h, ts))
        self.secrets[h] = token

    def remove(self, device_id):
        rows = self.db.query('SELECT token_ref FROM devices WHERE device_id = ?', (device_id,))
        with self.db.transaction('apns.rm') as c:
            c.execute('DELETE FROM devices WHERE device_id = ?', (device_id,))
        for (ref,) in rows:
            self.secrets.pop(ref, None)

    def push(self, user_id, payload) -> dict:
        """Returns {device_id: 'accepted'|'removed_invalid'|'rejected'}; 'accepted' != delivered to the device."""
        out = {}
        for device_id, ref in self.db.query('SELECT device_id, token_ref FROM devices WHERE user_id = ?', (user_id,)):
            res = self.apns.send(self.secrets.get(ref, ''), payload)
            if res.accepted:
                out[device_id] = 'accepted'
            elif res.reason in ('Unregistered', 'BadDeviceToken', 'DeviceTokenNotForTopic'):
                self.remove(device_id)
                out[device_id] = 'removed_invalid'
            else:
                out[device_id] = 'rejected'
        return out
