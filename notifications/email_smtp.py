"""E-mail transport: Gmail over SMTP (465 implicit TLS by default, or 587 STARTTLS). The certificate check is always on.

One connection per message: alerts are rare and an idle SMTP session would be closed by the server anyway.
Until the end of the DATA block nothing has been handed over, so every earlier failure is certain. Afterwards only a reply is certain:
no reply = uncertain, never sent again automatically."""
from __future__ import annotations

import re
import smtplib
import ssl
import uuid
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate

from .telegram import TransportError, check_photo, redact

ADDRESS_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+'-]{0,63}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})\.)+[A-Za-z]{2,24}")
MESSAGE_ID_RE = re.compile(r'<[A-Za-z0-9._-]+@[A-Za-z0-9.-]+>')
ENHANCED_RE = re.compile(r'\b([245]\.\d{1,3}\.\d{1,3})\b')


def clean_address(value) -> str:
    """Lower-case plain ASCII address, or ValueError. No display names, no control characters: this text goes into a mail header."""
    text = str(value or '').strip().lower()
    if len(text) > 254 or not ADDRESS_RE.fullmatch(text):
        raise ValueError('not a valid e-mail address')
    return text


def classify_smtp(code: int, text, stage: str) -> TransportError:
    """An SMTP reply -> what to do. The enhanced code is read first: Gmail reports the daily limit as `550 5.4.5`, not as a bad recipient."""
    text = text.decode('utf-8', 'replace') if isinstance(text, bytes) else str(text)
    detail = redact(f'{code} {" ".join(text.split())}')
    m = ENHANCED_RE.search(text)
    enh = m.group(1) if m else ''
    if enh == '5.4.5' or enh.startswith('4.5.'):
        return TransportError('hold', detail, reason='quota')
    if code in (530, 534, 535) or (stage == 'login' and code >= 500):
        return TransportError('hold', detail, reason='auth')
    if code == 421 or (enh.startswith('4.7.') and stage != 'rcpt') or (stage in ('connect', 'login') and code < 600):
        return TransportError('hold', detail, reason='unreachable')   # service closing / slow down / not ready: try the channel later
    return TransportError('retry' if 400 <= code < 500 else 'dead', detail)


class SmtpTransport:
    wants_subject = True

    def __init__(self, address: str, password: str, host='smtp.gmail.com', port: int | None = None, security='ssl', timeout: float = 15.0,
                 data_timeout: float = 60.0, connect=None):
        """`connect() -> smtplib.SMTP` replaces the TLS connection in tests; there is no setting that turns TLS off."""
        self.address, self._password = clean_address(address), password
        self.host, self.port, self.security = host, int(port or (465 if security == 'ssl' else 587)), security
        self.timeout, self.data_timeout = timeout, data_timeout
        self._connect = connect or self._connect_tls

    def _connect_tls(self):
        ctx, name = ssl.create_default_context(), 'localhost'   # local_hostname: do not tell the server this computer's name
        if self.security == 'ssl':
            return smtplib.SMTP_SSL(self.host, self.port, local_hostname=name, timeout=self.timeout, context=ctx)
        s = smtplib.SMTP(self.host, self.port, local_hostname=name, timeout=self.timeout)
        try:
            s.starttls(context=ctx)          # raises when the server does not offer it: never continue in clear text
        except BaseException:
            s.close()
            raise
        return s

    def message(self, to, text, subject='', reply_to=None, image: bytes | None = None) -> EmailMessage:
        m = EmailMessage(policy=SMTP_POLICY)
        m['From'], m['To'] = f'MSAS <{self.address}>', clean_address(to)
        m['Subject'] = ' '.join(''.join(c if c.isprintable() else ' ' for c in str(subject)).split())[:200] or 'MSAS'
        m['Date'] = formatdate()
        m['Message-ID'] = f'<{uuid.uuid4().hex}@{self.address.split("@")[1]}>'
        m['Auto-Submitted'] = 'auto-generated'
        if reply_to and MESSAGE_ID_RE.fullmatch(str(reply_to)):
            m['In-Reply-To'] = m['References'] = str(reply_to)
        m.set_content(str(text), charset='utf-8', cte='quoted-printable')
        if image:
            m.add_attachment(image, 'image', 'png', filename='chart.png', disposition='inline')
        return m

    def send(self, address, text, reply_to=None, parse_mode=None, subject='', image=None) -> str:
        """Returns the Message-ID: the reference a later correction answers to."""
        try:
            msg = self.message(address, text, subject, reply_to, image)
        except ValueError as exc:
            raise TransportError('dead', redact(exc)) from None
        smtp, stage = None, 'connect'
        try:
            smtp = self._connect()
            stage = 'login'
            smtp.login(self.address, self._password)
            stage = 'mail'
            reply = smtp.mail(self.address)
            if 200 <= reply[0] < 300:
                stage = 'rcpt'                                 # from here a refusal is about this address
                reply = smtp.rcpt(msg['To'])
            if not 200 <= reply[0] < 300:
                raise classify_smtp(*reply, stage)
            code, answer = smtp.docmd('DATA')
            if code != 354:
                raise classify_smtp(code, answer, stage)
            stage = 'data'
            smtp.sock.settimeout(self.data_timeout)      # the server may scan the mail before it answers
            smtp.send(re.sub(rb'(?m)^\.', b'..', msg.as_bytes()).rstrip(b'\r\n') + b'\r\n.\r\n')
            code, answer = smtp.getreply()
            if not 200 <= code < 300:
                if code < 400:
                    raise TransportError('uncertain', f'unexpected SMTP answer {code}')
                raise classify_smtp(code, answer, stage)
            return msg['Message-ID']
        except TransportError:
            raise
        except smtplib.SMTPResponseException as exc:     # greeting, EHLO, AUTH
            raise classify_smtp(exc.smtp_code, exc.smtp_error, stage) from None
        except Exception as exc:  # noqa: BLE001
            detail = redact(f'{type(exc).__name__}: {exc}', self._password)
            if stage == 'data':
                raise TransportError('uncertain', detail) from None
            # nothing was handed over. No AUTH offered, or a password that cannot be encoded: a setting is wrong.
            wrong = stage == 'login' and isinstance(exc, (smtplib.SMTPNotSupportedError, ValueError))
            raise TransportError('hold', detail, reason='auth' if wrong else 'unreachable') from None
        finally:
            if smtp is not None:
                try:
                    if stage == 'data':
                        smtp.sock.settimeout(2)
                    smtp.quit()
                except Exception:  # noqa: BLE001 - the mail is already accepted or refused
                    smtp.close()

    def send_photo(self, address, image: bytes, caption='', reply_to=None) -> str:
        check_photo(image)
        return self.send(address, caption or 'MSAS chart', reply_to, subject=caption.split('\n')[0] or 'MSAS chart', image=image)
