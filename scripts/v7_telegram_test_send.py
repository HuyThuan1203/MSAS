"""Opt-in REAL Telegram test send. Refuses unless env MSAS_TELEGRAM_BOT_TOKEN is set AND
`--chat <id> --i-confirm-real-send` are given. Prints nothing secret."""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from notifications.telegram import TelegramTransport, TransportError, redact  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--chat', help='numeric chat id to send to')
    ap.add_argument('--i-confirm-real-send', action='store_true', help='required: really call api.telegram.org')
    a = ap.parse_args(argv)
    token = os.environ.get('MSAS_TELEGRAM_BOT_TOKEN')
    if not token:
        print('refused: env MSAS_TELEGRAM_BOT_TOKEN is not set')
        return 2
    if not a.chat or not a.i_confirm_real_send:
        print('refused: pass --chat <id> and --i-confirm-real-send')
        return 2
    try:
        ref = TelegramTransport(token).send(a.chat, 'MSAS test message (structural replay only, no trading advice).')
    except TransportError as exc:
        print('send failed:', exc.kind, redact(exc.detail, token))
        return 1
    print('sent, message_id =', ref)
    return 0


if __name__ == '__main__':
    sys.exit(main())
