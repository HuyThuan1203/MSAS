# Telegram notifications (V7, lane G5A)

> Owner guide for all channels (Vietnamese, step by step): `docs/notify/SETUP_CHANNELS_VI.md`. Channel rules (holds, expiry, isolation):
> `docs/notify/NOTIFICATION_CONTRACT.md` section 7. This file keeps the Telegram details.

Package `notifications/`. Everything is OFF by default. No token is stored in the repo, config or logs.

## 1. Create the bot (owner steps)
1. In Telegram open `@BotFather`, send `/newbot`, choose a name and a username ending in `bot`.
2. Copy the token BotFather returns. Treat it as a password. If it leaks, `/revoke` it in BotFather.
3. Export it in the environment of the MSAS server only: `MSAS_TELEGRAM_BOT_TOKEN=<token>`. Never put it in `msas.config.json`.
4. Enable in config:

```json
"notifications": {
  "enabled": true,
  "telegram": {"enabled": true, "chat_allowlist": [], "rate_per_chat_per_sec": 1, "poll_commands": true},
  "max_age_timeframes": 2,
  "rules": [{"kinds": ["mss_reversal"], "language": "en",
             "quiet_hours": {"utc_offset_minutes": 420, "start": "22:00", "end": "07:00", "low": "drop"}}]
}
```

The real transport is constructed only when the env token is set AND `notifications.telegram.enabled` is true.
`rules[0]` is the default rule set for newly paired chats. Integrator: `notifications.attach(manager, cfg, db)` appends
`notifier.on_signal` to `manager.signal_listeners` and starts a stoppable daemon worker; `notifier.stop()` ends it.
It returns `None` when disabled.

## 2. Pairing and allowlist
- Settings > Notifications (or `python scripts/notify/channels.py pair telegram`) shows an 8-character code once. Only its sha256 is stored; it expires after 10 minutes and works once.
- The user sends `/start <code>` to the bot; the chat is linked to that user (`notify_destinations`).
- `chat_allowlist`: empty = any chat holding a valid code; non-empty = only those chat ids can pair (a refused chat does not burn the code).
- Revoke: *Unlink* in the same place. A 403 "bot was blocked" from Telegram unlinks automatically and dead-letters queued items.
- Unknown chats get no reply and no data (except a generic answer to `/start`).

## 3. Commands (no trading commands exist)
`/start <code>`, `/status`, `/watchlist`, `/pause`, `/resume`. They are read through a `getUpdates` long-poll loop
(`bot_commands.poll_loop`), on with the channel unless `telegram.poll_commands` is `false` (then no chat can be linked). Watchlist, kinds and quiet
hours are set per destination in Settings > Notifications; the commands only read them.

## 4. Rules
Default: only `mss_reversal` (S+). Opt-in: `main_trend_flip`, `cisd_wick` (C), `cisd_delivery` (B), `major_levels`, `feed_status`.
Watchlist entries `{provider, symbol, timeframe}`, `*` or missing = any. Empty list = the `realtime.autostart` series (every series when nothing is
started automatically). Named series are subscribed at start and never released for being idle.
Quiet hours (UTC offset, `start`/`end` HH:MM, may wrap midnight): `low` priority is DROPPED, everything else is QUEUED
and sent when quiet hours end (the text carries the candle time). Language `en` (default) or `vi`. `parse_mode` null (plain, default) or `MarkdownV2` (escaped).
Records are refused when the candle close is older than `max_age_timeframes` x timeframe (default 2), so a restart or bootstrap cannot spam history.

## 5. Corrections
`update` / `retract` records whose `supersedes` points at an alert we enqueued are ALWAYS delivered: they bypass kind filters,
watchlist, quiet hours and pause, and reply (`reply_to_message_id`) to the stored original message id. If the original is
still queued the correction waits (order kept). A retract with no original sent is dropped. Editing the original message
text is not implemented (reply only).

## 6. Delivery semantics
- `on_signal` only inserts into `notification_outbox` (unique on destination + record id; replays never duplicate).
- Worker: claims due rows, sends, stores Telegram `message_id` in `message_ref`. Telegram API `ok` means Telegram accepted
  the message, NOT that the user read or even received it on a device.
- Retry: 5xx -> exponential backoff (2 s x 2^n, cap 300 s, +-20 % jitter), dead-letter after `max_attempts` (6). No connection (DNS, refused, timeout,
  TLS) or a refused token (401) -> the channel is on hold, rows stay pending and no attempt is counted, until they expire (contract section 7).
  429 -> wait `retry_after` (the whole chat is held). 400 chat not found -> dead. 403 -> dead + unlink.
- Rate limits: 1 msg/s per chat, 20/min per group chat (id < 0); `sendPhoto` uploads up to 10 MB with a caption of at most 1024 characters. Deferrals for rate limits do not use up attempts.
- **At-least-once is not guaranteed and exactly-once is NOT promised.** If a request may have reached Telegram (timeout,
  reset, or the process dying between the send and the DB mark) the row becomes `uncertain` and is NEVER resent
  automatically. Recovery: `notifier.uncertain_items()`, check the chat, then `resolve_uncertain(id, 'sent'|'resend'|'dead')`.
  Rows left in `sending` by a crash are moved to `uncertain` at start (`recover`).
- The optional `image_hook` runs after the text was delivered; its failure never affects the text alert (no hook is configured by default, so alerts are text only).
- Priority ordering and digest coalescing from the contract are not implemented (FIFO per due time).

## 7. APNs (BLOCKED)
`notifications/apns.py` has the interface, a device registry (only the sha256 of the token in `devices`) and `FakeAPNs`.
Real APNs is blocked: it needs an Apple Developer account, an APNs auth key (.p8) with key id and team id, and the app bundle id
(topic). Owner steps: create the key in the Apple Developer portal, store it outside the repo, provide the ids, then a real
`APNsTransport` (HTTP/2 + JWT, not stdlib-only) must be added and tested on a device. APNs acceptance != the device displayed it;
`Unregistered` / `BadDeviceToken` responses remove the device.

## 8. Real test send (opt-in, never run by tests)
`python scripts/notify/channels.py test telegram --to <chat id> --i-confirm-real-send` (all channels), or the older
`python scripts/v7_telegram_test_send.py --chat <id> --i-confirm-real-send`.
Refuses without both the env token and the flag. Output never contains the token.

## 9. Schema note
Tables `notify_destinations` and `notify_pairing` are created idempotently from `notifications/notify_schema.sql` when
`Destinations` is built. They are not a numbered migration because `tests/test_v7_db.py` pins `migrations == [1]`; the integrator
may promote the file to `market_gateway/db/migrations/0002_notify.sql` and update that test. Everything else uses the existing
`notification_outbox`, `notification_deliveries`, `users`, `devices` tables.
