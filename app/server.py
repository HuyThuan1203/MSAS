"""Local-first web server for replaying OHLC datasets and (optionally) live market data.

Standard-library only. Real-time data is OFF unless enabled in msas.config.json,
MSAS_REALTIME=true or ``python run.py --realtime true``; replay of samples and
imported files never needs the network.
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import json
import time
import mimetypes
import os
import queue
import re
import socket
import sys
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse, urlencode

from importer import DataError, MAX_UPLOAD_BYTES, SUPPORTED, normalize
import news_calendar

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
try:
    from market_gateway import config as gateway_config  # noqa: E402
except ImportError:  # image/package without the optional gateway: replay only
    gateway_config = None


def _default_config() -> dict:
    if gateway_config:
        return gateway_config.load()
    return {'server': {'host': os.environ.get('HOST', '127.0.0.1'), 'port': int(os.environ.get('PORT', '8080'))},
            'realtime': {'enabled': False}, 'storage': {'retention_days': 30}}


def _uploads_dir(cfg: dict) -> Path:
    if os.environ.get('DATA_DIR'):
        return Path(os.environ['DATA_DIR']).resolve()
    if gateway_config:
        return (gateway_config.data_dir(cfg) / 'uploads').resolve()
    return (BASE / 'data').resolve()


STATIC = BASE / 'static'
SAMPLES = BASE / 'samples'
CONFIG = _default_config()
# Imported files: DATA_DIR (Docker) or <market_data>/uploads. The legacy
# <repo>/data folder stays readable so earlier imports keep working.
DATA = _uploads_dir(CONFIG)
DATA.mkdir(parents=True, exist_ok=True)
LEGACY_DATA = (BASE / 'data').resolve()
PORT = int(CONFIG['server']['port'])
HOST = CONFIG['server']['host']
LIVE = None  # market_gateway.manager.LiveManager when real-time is enabled
NEWS = None  # news_calendar.NewsCalendar once services have started
NOTIFIER = None  # notifications.Notifier when notifications.enabled
DESKTOP_ENGINE = None  # engine_worker.native_session.NativeEngine in desktop builds only (else /api/desktop/* is 404)
DESKTOP_MAX_BODY = 32 * 1024 * 1024
try:
    APP_VERSION = (BASE / 'VERSION').read_text(encoding='utf-8').strip()  # packaged desktops set this from the bundled copy
except OSError:
    APP_VERSION = 'unknown'
BUILD_INFO: dict = {}  # {commit, dirty, arch, built_utc}; written by the desktop builders, absent in a plain checkout


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128   # V7 load test: the default 5 refused bursts of SSE clients


def configure(cfg: dict) -> None:
    """Apply a configuration loaded by run.py (flags already merged)."""
    global CONFIG, DATA, PORT, HOST
    CONFIG = cfg
    DATA = _uploads_dir(cfg)
    DATA.mkdir(parents=True, exist_ok=True)
    PORT, HOST = int(cfg['server']['port']), cfg['server']['host']


def data_dirs() -> list[Path]:
    return [DATA] + ([LEGACY_DATA] if LEGACY_DATA != DATA and LEGACY_DATA.is_dir() else [])

BUILTIN = {
    'btcusd-sample': ('BTCUSD · M15 (mẫu)', SAMPLES/'BTCUSD_M15_sample.csv'),
    'xauusd-sample': ('XAUUSD · M15 (mẫu)', SAMPLES/'XAUUSD_M15_10Hours.csv'),
    'btcusd-20250618': ('BTCUSD · M15 · 18/06/2025', SAMPLES/'raw/BTCUSD_M15_12h_2025-06-18_UTC.csv'),
    'xauusd-20250618': ('XAUUSD · M15 · 18/06/2025', SAMPLES/'raw/XAUUSD_M15_12h_2025-06-18_UTC.csv'),
}
ID_PATTERN = re.compile(r'^[a-f0-9]{32}$')


def safe_name(name: str) -> str:
    # Filename only, never allow paths and control characters.
    name = name.replace('\\','/').split('/')[-1].strip()
    name = ''.join(ch for ch in name if ch.isprintable() and ch not in '\r\n\x00')
    return name[:160] or 'uploaded.csv'


def dataset_meta(dataset_id: str):
    if dataset_id in BUILTIN:
        title, path = BUILTIN[dataset_id]
        return {'id':dataset_id,'name':title,'filename':path.name,'builtin':True,'path':path,'mapping':None,'date_order':'auto'}
    if not ID_PATTERN.fullmatch(dataset_id):
        return None
    folder = next((d for d in data_dirs() if (d / (dataset_id + '.json')).exists()), None)
    if folder is None:
        return None
    file = folder / (dataset_id + '.json')
    try:
        info=json.loads(file.read_text('utf-8'))
        ext=info.get('extension','')
        if ext not in SUPPORTED: return None
        raw=folder/(dataset_id+ext)
        if not raw.is_file(): return None
        return {'id':dataset_id,'name':info['name'],'filename':info['filename'],'builtin':False,'path':raw,'meta_file':file,'mapping':info.get('mapping'),'date_order':info.get('date_order','auto'),'created_at':info.get('created_at')}
    except (ValueError,KeyError,TypeError):
        return None


_DATASET_CACHE=OrderedDict()   # content + reading options -> encoded answer; the newest few, so reopening a file does not parse it again
_DATASET_LOCK=threading.Lock()
DATASET_CACHE_MAX=6
_DATASET_EPOCH=0     # +1 per delete: an answer that was being built meanwhile is not kept


def _dataset_key(m: dict, raw: bytes):
    return hashlib.sha256(raw).digest(),json.dumps([public(m),m.get('mapping'),m.get('date_order')],sort_keys=True,default=str)


def _dataset_put(key, output: dict, epoch: int):
    payload=json.dumps(output,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
    entry=(payload,gzip.compress(payload,1,mtime=0))
    with _DATASET_LOCK:
        if epoch!=_DATASET_EPOCH: return entry
        _DATASET_CACHE[key]=entry;_DATASET_CACHE.move_to_end(key)
        while len(_DATASET_CACHE)>DATASET_CACHE_MAX: _DATASET_CACHE.popitem(last=False)
    return entry


def forget_datasets():
    """Deleted data does not stay in memory, not even when another request is reading it right now."""
    global _DATASET_EPOCH
    with _DATASET_LOCK: _DATASET_EPOCH+=1;_DATASET_CACHE.clear()


def dataset_answer(m: dict):
    """(JSON bytes, gzip bytes) of one dataset. The key is the SHA-256 of the stored file, so changed content is always read again."""
    epoch=_DATASET_EPOCH;raw=m['path'].read_bytes();key=_dataset_key(m,raw)
    with _DATASET_LOCK:
        hit=_DATASET_CACHE.get(key)
        if hit: _DATASET_CACHE.move_to_end(key);return hit
    output=normalize(raw,m['filename'],mapping=m.get('mapping'),date_order=m.get('date_order','auto'))
    output['dataset']=public(m)
    return _dataset_put(key,output,epoch)


def public(m: dict) -> dict:
    return {k:v for k,v in m.items() if k not in ('path','mapping','meta_file')}


def datasets():
    results=[]
    for name in BUILTIN:
        results.append(public(dataset_meta(name)))
    seen=set()
    for folder in data_dirs():
        for file in folder.glob('*.json'):
            m=dataset_meta(file.stem)
            if m and m['id'] not in seen:
                seen.add(m['id']);results.append(public(m))
    return results


# V7 private API (docs/v7/SECURITY_AND_DATA_RIGHTS.md). Token from env only, never from a
# repo file. Unset = V6 behaviour (loopback desktop/replay use). MSAS_REQUIRE_TOKEN=1 makes
# a missing token a startup error (the private always-on service sets it).
API_TOKEN=os.environ.get('MSAS_API_TOKEN','')
_FAILS={}            # ip -> [count, window_start]
FAIL_LIMIT,FAIL_WINDOW=10,60.0
FAIL_TABLE_MAX=1024  # bounded: a scan from many addresses cannot grow the table without limit
LOOPBACK_HOSTS=('127.0.0.1','localhost','[::1]')
_SECRET_QS=re.compile(r'(?i)(?<![A-Za-z0-9])([A-Za-z0-9_.-]*(?:token|key|secret|passw|signature|auth|credential)[A-Za-z0-9_.-]*=)[^&\s"]+')


def _loopback_bind(host: str) -> bool:
    return host in ('127.0.0.1','localhost','::1')


def check_bind(host: str, token: str, env=None) -> None:
    """Startup policy. Loopback needs nothing. A non-loopback bind needs MSAS_API_TOKEN, or the explicit
    MSAS_ALLOW_INSECURE_BIND=1 (set by the Docker image, whose compose file publishes on 127.0.0.1 only)."""
    env=os.environ if env is None else env
    if not token and env.get('MSAS_REQUIRE_TOKEN')=='1':
        raise SystemExit('MSAS_REQUIRE_TOKEN=1 but MSAS_API_TOKEN is not set; refusing to start.')
    if not token and not _loopback_bind(host) and env.get('MSAS_ALLOW_INSECURE_BIND')!='1':
        raise SystemExit(f'Refusing to listen on {host!r} without MSAS_API_TOKEN (anyone who can reach the port could use the API). '
                         'Bind 127.0.0.1, set MSAS_API_TOKEN, or set MSAS_ALLOW_INSECURE_BIND=1 if the port is published to loopback only.')


def _host_name(value: str):
    """'Host' header -> lowercase host name without port, or None when malformed."""
    v=(value or '').strip().lower()
    if not v or any(c in v for c in ' /\\@?#%\x00'): return None
    if v.startswith('['):
        end=v.find(']')
        name,rest=(v[:end+1],v[end+1:]) if end>0 else (None,'')
    else:
        name,_,port=v.partition(':');rest=':'+port if port else ''
    if not name or (rest and not (rest[0]==':' and rest[1:].isdigit())): return None
    return name


def token_ok(value: str) -> bool:
    return bool(API_TOKEN) and bool(value) and hmac.compare_digest(value.encode(),API_TOKEN.encode())


GZIP_MIN=1024        # smaller bodies gain nothing
_STATIC_CACHE={}     # file -> (ETag, gzip bytes or None); one entry per file that exists under static/


def accepts_gzip(value: str) -> bool:
    """Accept-Encoding allows gzip: named, or covered by '*', with q > 0 (an explicit gzip entry wins over '*')."""
    q={}
    for part in (value or '').lower().split(','):
        name,*params=[x.strip() for x in part.split(';')]
        weight=next((x[2:] for x in params if x.startswith('q=')),'1')
        try: q[name]=float(weight)
        except ValueError: q[name]=0.0
    return q.get('gzip',q.get('*',0.0))>0


def static_entry(target: Path, compressible: bool):
    """(raw, gzip or None, ETag) of a static file. It is read every time (well under a millisecond): time and size alone do not prove that the
    content is the same. Only the compression is kept, by content."""
    raw=target.read_bytes()
    etag='W/"'+hashlib.sha256(raw).hexdigest()[:32]+'"'   # weak: one validator for the plain and the gzip form
    hit=_STATIC_CACHE.get(target)
    if hit is None or hit[0]!=etag:
        packed=gzip.compress(raw,6,mtime=0) if compressible and len(raw)>=GZIP_MIN else None
        hit=_STATIC_CACHE[target]=(etag,packed if packed and len(packed)<len(raw) else None)
    return raw,hit[1],etag


class Handler(BaseHTTPRequestHandler):
    server_version='MarketStructureStudio/5.0'
    timeout=60   # socket timeout: a stalled or slow-loris client cannot hold a thread forever

    def finish(self):
        """Lingering close. Every reply is HTTP/1.0 and closes the connection; an early 401/403/413 leaves request-body bytes
        unread, and closing a socket with unread data sends RST (Windows: WinError 10053) so the client loses the reply.
        Stop writing, drain a bounded amount, then close."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(0.25)
            left=1<<20
            while left>0:
                chunk=self.connection.recv(65536)
                if not chunk: break
                left-=len(chunk)
        except (OSError,ValueError):
            pass
        super().finish()

    def request_allowed(self, parsed) -> bool:
        """DNS-rebinding and CSRF guard. Host must be a loopback name (or listed in MSAS_ALLOWED_HOSTS) whenever the
        server is loopback-bound, tokenless, or the allow-list is set; for /api/* and every state-changing method a
        browser Origin must equal Host and Sec-Fetch-Site must not be cross-site/same-site. Clients that send
        neither header (curl, the Node tests, the desktop webview) are unaffected and still need the token."""
        extra={h.strip().lower() for h in os.environ.get('MSAS_ALLOWED_HOSTS','').split(',') if h.strip()}
        bound=self.server.server_address[0] if getattr(self,'server',None) else '127.0.0.1'
        if _loopback_bind(bound) or not API_TOKEN or extra:
            if _host_name(self.headers.get('Host')) not in set(LOOPBACK_HOSTS)|extra:
                return self._forbidden('HOST_NOT_ALLOWED')
        if parsed.path.startswith('/api/') or self.command not in ('GET','HEAD'):
            origin=self.headers.get('Origin')
            if origin is not None:
                o=urlparse(origin)
                if o.scheme not in ('http','https') or o.netloc.lower()!=(self.headers.get('Host') or '').strip().lower():
                    return self._forbidden('ORIGIN_NOT_ALLOWED')
            if self.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
                return self._forbidden('ORIGIN_NOT_ALLOWED')
        return True

    def _forbidden(self, code: str) -> bool:
        self.reply_json(403,{'error':'Local same-origin requests only.','code':code})
        return False

    def authorized(self, parsed) -> bool:
        """Every /api/* except /api/health needs the token when one is configured:
        'Authorization: Bearer <t>', the HttpOnly cookie set by /?token=<t>, or ?token= (EventSource)."""
        if not API_TOKEN or not parsed.path.startswith('/api/') or parsed.path=='/api/health':
            return True
        ip=self.client_address[0];now=time.monotonic()
        if len(_FAILS)>=FAIL_TABLE_MAX and ip not in _FAILS:
            for k in [k for k,(c,t) in _FAILS.items() if now-t>FAIL_WINDOW] or [next(iter(_FAILS))]:
                _FAILS.pop(k,None)
        count,start=_FAILS.get(ip,(0,now))
        if now-start>FAIL_WINDOW: count,start=0,now
        if count>=FAIL_LIMIT:
            self.reply_json(429,{'error':'Too many failed authentication attempts.','code':'AUTH_RATE_LIMIT'});return False
        auth=self.headers.get('Authorization','')
        cookie=next((c.split('=',1)[1] for c in self.headers.get('Cookie','').split('; ') if c.startswith('msas_token=')),'')
        query=(parse_qs(parsed.query).get('token') or [''])[0]
        if token_ok(auth[7:] if auth.startswith('Bearer ') else '') or token_ok(cookie) or token_ok(query):
            return True
        _FAILS[ip]=(count+1,start)
        self.reply_json(401,{'error':'Authentication required.','code':'AUTH_REQUIRED'});return False

    def token_login(self, parsed) -> bool:
        """/?token=<t>: set an HttpOnly cookie and drop the token from the address bar."""
        q=parse_qs(parsed.query)
        if parsed.path.startswith('/api/') or 'token' not in q or not token_ok(q['token'][0]):
            return False
        rest=urlencode([(k,v) for k,vs in q.items() if k!='token' for v in vs])   # re-encoded: no CR/LF in the header
        self.send_response(303)
        self.send_header('Set-Cookie',f'msas_token={API_TOKEN}; HttpOnly; SameSite=Strict; Path=/')
        self.send_header('Location',parsed.path+('?'+rest if rest else ''))
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        return True
    def log_message(self, fmt, *args):
        line=_SECRET_QS.sub(r'\1***',fmt%args)     # never log the API token or any other credential-looking query value
        print('%s %s' % (self.address_string(),line),file=sys.stderr,flush=True)

    def reply_json(self, status: int, data, compress: bool = False):
        """`compress` is opted in per route, for candle data only: a body that could hold a credential is never compressed
        next to request-controlled text (BREACH)."""
        payload=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
        self.reply(status,payload,'application/json; charset=utf-8',compress)

    def reply(self, status: int, payload: bytes, ctype: str, compress: bool = False, gz: bytes | None = None):
        packed=compress and len(payload)>=GZIP_MIN and accepts_gzip(self.headers.get('Accept-Encoding'))
        if packed: payload=gz or gzip.compress(payload,1,mtime=0)   # level 1: most of the gain for a few ms of CPU
        self.send_response(status)
        if packed: self.send_header('Content-Encoding','gzip')
        if compress: self.send_header('Vary','Accept-Encoding')
        self.send_header('Content-Type',ctype)
        self.send_header('Content-Length',str(len(payload)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.end_headers()
        self.wfile.write(payload)

    # ---- live market data (optional) -------------------------------------
    def live_series(self, qs, live):
        key=(qs.get('subscription_id') or [''])[0]
        s=live.get(key)
        if not s: self.reply_json(404,{'error':'Unknown live subscription.','code':'NO_SUBSCRIPTION'})
        return s

    def live_get(self, path, qs):
        live=LIVE   # one reference for the whole request: stop_services() clears the global while streams are open
        if path=='/api/live/config':
            if not live:
                return self.reply_json(200,{'enabled':False,'reason':'Real-time data is disabled (realtime.enabled=false). Start with: python run.py --realtime true'})
            return self.reply_json(200,live.public_config())
        if not live:
            return self.reply_json(503,{'error':'Real-time data is disabled.','code':'REALTIME_DISABLED'})
        if path=='/api/live/series':
            return self.reply_json(200,{'series':[s.status_view() for s in list(live.series.values())]})
        if path=='/api/live/history':
            s=self.live_series(qs,live)
            return s and self.reply_json(200,s.snapshot(),compress=True)
        if path=='/api/live/companion':
            from market_gateway.manager import COMPANION_GRID,COMPANION_PAST
            end=(qs.get('end') or [''])[0]
            if end and not (end.isascii() and end.isdigit() and len(end)<15 and int(end)>0 and int(end)%COMPANION_GRID==0
                            and -COMPANION_PAST<int(end)-time.time()*1000<COMPANION_GRID):
                return self.reply_json(422,{'error':'end must lie on the block grid, in the last 400 days.','code':'BAD_REQUEST'})
            s=self.live_series(qs,live);found=s and live.companion(s.id,int(end) if end else None)
            if s and not found: return self.reply_json(404,{'error':'Unknown live subscription.','code':'NO_SUBSCRIPTION'})
            return found and self.reply_json(200,found,compress=True)
        if path=='/api/live/status':
            s=self.live_series(qs,live)
            return s and self.reply_json(200,s.status_view())
        if path=='/api/live/events':
            s=self.live_series(qs,live)
            return s and self.stream_events(s,qs,live)
        if path=='/api/live/signals':
            # V7: notification records from the server-side canonical engine (closed candles only)
            key=(qs.get('subscription_id') or [None])[0]
            try: limit=int((qs.get('limit') or ['100'])[0])
            except ValueError: limit=100
            return self.reply_json(200,{'engine':live.engine.status() if live.engine else None,
                                        'signals':live.recent_signals(key,limit)})
        if path=='/api/diagnostics/snapshot':
            from market_gateway import diagnostics
            return self.reply_json(200,diagnostics.snapshot(live,live.plugin_host))
        if path=='/api/diagnostics/metrics':
            from market_gateway import diagnostics
            return self.reply(200,diagnostics.metrics(live,live.plugin_host).encode('utf-8'),'text/plain; version=0.0.4; charset=utf-8')
        return self.reply_json(404,{'error':'API không tồn tại.'})

    def stream_events(self, s, qs, live):
        """Server-Sent Events from a cursor: `after` (query) or Last-Event-ID
        (browser reconnect). Missed events are replayed from the series ring;
        if they are no longer available a `resync` event tells the client to
        reload the snapshot. Ends when the series is released."""
        cursor=self.headers.get('Last-Event-ID') or (qs.get('after') or [''])[0]
        try: after=int(cursor) if cursor!='' else None
        except ValueError: after=None
        try:
            lst=s.listen(after)
        except OverflowError as exc:
            return self.reply_json(429,{'error':str(exc),'code':'TOO_MANY_LISTENERS'})
        except KeyError:
            return self.reply_json(404,{'error':'Unknown live subscription.','code':'NO_SUBSCRIPTION'})
        try:
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Connection','keep-alive')
            self.end_headers()
            self.close_connection=True   # that header made http.server wait 60 s for another request after the stream has ended
            self.wfile.write(b'retry: 3000\n\n');self.wfile.flush()
            while not live.stopped.is_set() and not s.stopped.is_set():
                if lst.overflow:
                    self.wfile.write(b'event: resync\ndata: {"type":"resync","reason":"events not replayable"}\n\n');self.wfile.flush()
                    return
                try:
                    ev=lst.queue.get(timeout=15)
                    msg='id: %d\nevent: %s\ndata: %s\n\n'%(ev['id'],ev['type'],json.dumps(ev,ensure_ascii=False,allow_nan=False))
                except queue.Empty:
                    msg=': keep-alive\n\n'
                self.wfile.write(msg.encode('utf-8'));self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError,OSError):
            pass
        finally:
            s.unlisten(lst)

    def do_GET(self):
        parsed=urlparse(self.path);path=parsed.path
        if not self.request_allowed(parsed): return
        if self.token_login(parsed) or not self.authorized(parsed): return
        try:
            if path.startswith('/api/live/') or path.startswith('/api/diagnostics/'):
                return self.live_get(path,parse_qs(parsed.query))
            if path=='/api/news':
                return self.reply_json(*news_calendar.respond(NEWS,parse_qs(parsed.query)))
            if path.startswith('/api/notify/'):
                return self.reply_json(*notify_answer('GET',path,None))
            if path=='/api/health':
                return self.reply_json(200,{'ok':True,'service':'market-structure','version':APP_VERSION,'schema_version':'1.0.0','datasets':len(datasets()),
                                            'realtime':bool(LIVE),'live_series':len(LIVE.series) if LIVE else 0,
                                            **({'build':BUILD_INFO} if BUILD_INFO else {})})
            if path=='/api/datasets':
                return self.reply_json(200,{'datasets':datasets()})
            if path.startswith('/api/datasets/'):
                dataset_id=path.removeprefix('/api/datasets/')
                m=dataset_meta(dataset_id)
                if not m: return self.reply_json(404,{'error':'Không tìm thấy bộ dữ liệu.'})
                payload,gz=dataset_answer(m)
                return self.reply(200,payload,'application/json; charset=utf-8',compress=True,gz=gz)
            if path.startswith('/api/'):
                return self.reply_json(404,{'error':'API không tồn tại.'})
            return self.send_static(path)
        except DataError as exc:
            return self.reply_json(422,exc.as_payload())
        except Exception as exc:
            print('SERVER GET ERROR:',repr(exc),file=sys.stderr,flush=True)
            return self.reply_json(500,{'error':'Lỗi máy chủ khi đọc dữ liệu.'})

    def desktop_analyze(self):
        """Desktop only: asynchronous persistent native engine session (engine_worker/native_session.py)."""
        from engine_worker.native_session import handle_request
        try:
            size=int(self.headers.get('Content-Length','0'))
        except ValueError:
            size=-1
        if not 0<size<=DESKTOP_MAX_BODY or self.headers.get_content_type()!='application/json':
            return self.reply_json(413,{'ok':False,'code':'BAD_REQUEST','error':'Invalid analysis request'})
        try:
            body=json.loads(self.rfile.read(size))
        except (ValueError,RecursionError):
            return self.reply_json(422,{'ok':False,'code':'BAD_JSON'})
        status,payload=handle_request(DESKTOP_ENGINE,body)
        return self.reply(status,payload,'application/json; charset=utf-8')

    def notify_post(self, path):
        try: size=int(self.headers.get('Content-Length','0'))
        except ValueError: size=-1
        if not 0<size<=16384 or self.headers.get_content_type()!='application/json':
            return self.reply_json(413 if size>16384 else 415,{'error':'A JSON body of at most 16 KB is required.','code':'BAD_REQUEST'})
        try:
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict): raise ValueError
        except (ValueError,RecursionError):
            return self.reply_json(422,{'error':'The body must be a JSON object.','code':'BAD_JSON'})
        try:
            return self.reply_json(*notify_answer('POST',path,body))
        except Exception as exc:   # the type only: a message could quote an address
            print('NOTIFY API ERROR:',type(exc).__name__,file=sys.stderr,flush=True)
            return self.reply_json(500,{'error':'Internal error.','code':'INTERNAL'})

    def do_POST(self):
        parsed=urlparse(self.path)
        if not self.request_allowed(parsed) or not self.authorized(parsed): return
        if parsed.path=='/api/desktop/analyze':
            if DESKTOP_ENGINE is None:
                return self.reply_json(404,{'error':'API không tồn tại.'})
            return self.desktop_analyze()
        if parsed.path.startswith('/api/notify/'):
            return self.notify_post(parsed.path)
        if parsed.path=='/api/live/subscriptions':
            if not LIVE:
                return self.reply_json(503,{'error':'Real-time data is disabled.','code':'REALTIME_DISABLED'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=4096: raise ValueError('body required (max 4 KB)')
                body=json.loads(self.rfile.read(n))
                s=LIVE.subscribe(str(body.get('provider') or ''),str(body.get('symbol') or ''),str(body.get('timeframe') or ''))
                return self.reply_json(201,s.status_view())
            except Exception as exc:  # ValueError / ProviderError / JSON errors: client input
                return self.reply_json(422,{'error':str(exc),'code':'BAD_SUBSCRIPTION'})
        if parsed.path!='/api/import':
            return self.reply_json(404,{'error':'API không tồn tại.'})
        try:
            declared=int(self.headers.get('Content-Length','-1'))
            if declared<0 or declared>MAX_UPLOAD_BYTES:
                return self.reply_json(413,{'error':'File quá lớn hoặc thiếu Content-Length (giới hạn 12 MB).','code':'TOO_LARGE'})
            raw=self.rfile.read(declared)
            qs=parse_qs(parsed.query)
            name=safe_name(qs.get('filename',['uploaded.csv'])[0])
            if Path(name).suffix.lower() not in SUPPORTED:
                return self.reply_json(422,{'error':'Chỉ hỗ trợ CSV, TXT, TSV, JSON, JSONL hoặc XLSX.','code':'UNSUPPORTED'})
            map_str=qs.get('mapping',[''])[0]
            mapping=json.loads(map_str) if map_str else None
            if mapping is not None and not isinstance(mapping,dict):
                raise DataError('Ánh xạ cột phải là JSON object.')
            date_order=qs.get('date_order',['auto'])[0]
            if date_order not in ('auto','DMY','MDY'):
                raise DataError('date_order không hợp lệ.')
            result=normalize(raw,name,mapping=mapping,date_order=date_order)
            identifier=uuid.uuid4().hex
            ext=Path(name).suffix.lower()
            label=qs.get('label',[''])[0].strip()[:90] or Path(name).stem[:90]
            metadata={'name':label,'filename':name,'extension':ext,'mapping':mapping,'date_order':date_order,
                      'created_at':datetime.now(timezone.utc).isoformat()}
            raw_file=DATA/(identifier+ext)
            meta_file=DATA/(identifier+'.json')
            raw_file.write_bytes(raw)
            try:
                meta_file.write_text(json.dumps(metadata,ensure_ascii=False),encoding='utf-8')
            except Exception:
                raw_file.unlink(missing_ok=True)
                raise
            result['dataset']={'id':identifier,'name':label,'filename':name,'builtin':False}
            return self.reply_json(201,result,compress=True)
        except DataError as exc:
            return self.reply_json(422,exc.as_payload())
        except (ValueError,TypeError) as exc:
            return self.reply_json(422,{'error':'Dữ liệu yêu cầu không hợp lệ: '+str(exc),'code':'BAD_REQUEST'})
        except Exception as exc:
            print('SERVER POST ERROR:',repr(exc),file=sys.stderr,flush=True)
            return self.reply_json(500,{'error':'Lỗi máy chủ trong quá trình nhập tệp.'})

    def do_DELETE(self):
        if not self.request_allowed(urlparse(self.path)) or not self.authorized(urlparse(self.path)): return
        path=urlparse(self.path).path
        if path.startswith('/api/live/subscriptions/'):
            key=unquote(path.removeprefix('/api/live/subscriptions/'))
            if not LIVE or not LIVE.get(key): return self.reply_json(404,{'error':'Unknown live subscription.'})
            if key in LIVE.pinned: return self.reply_json(403,{'error':'This series is needed by a notification rule.','code':'NEEDED_BY_ALERTS'})
            if LIVE.get(key).autostart: return self.reply_json(403,{'error':'Autostart subscriptions are managed in msas.config.json.'})
            LIVE.release(key)
            return self.reply_json(200,{'released':key})
        if not path.startswith('/api/datasets/'):
            return self.reply_json(404,{'error':'API không tồn tại.'})
        identifier=path.removeprefix('/api/datasets/')
        m=dataset_meta(identifier)
        if not m: return self.reply_json(404,{'error':'Không tìm thấy bộ dữ liệu.'})
        if m['builtin']: return self.reply_json(403,{'error':'Không thể xóa dữ liệu mẫu tích hợp.'})
        try:
            m['path'].unlink(missing_ok=True)
            m['meta_file'].unlink(missing_ok=True)
            forget_datasets()
            return self.reply_json(200,{'deleted':identifier})
        except OSError:
            return self.reply_json(500,{'error':'Không thể xóa tệp đã lưu.'})

    def send_static(self,path):
        relative = 'index.html' if path in ('/','') else path.lstrip('/')
        target=(STATIC/relative).resolve()
        if not target.is_relative_to(STATIC.resolve()) or not target.is_file():
            return self.reply_json(404,{'error':'Không tìm thấy trang.'})
        mime = 'text/javascript' if target.suffix.lower()=='.js' else mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
        if mime.startswith('text/') or target.suffix.lower() in ('.js','.json'):
            mime += '; charset=utf-8'
        raw,packed,etag=static_entry(target,'charset=' in mime or mime=='image/svg+xml')
        known=[x.strip().removeprefix('W/') for x in self.headers.get('If-None-Match','').split(',')]
        fresh='*' in known or etag.removeprefix('W/') in known
        content=packed if packed and accepts_gzip(self.headers.get('Accept-Encoding')) else raw
        self.protocol_version='HTTP/1.1'   # browsers keep an ETag only from an HTTP/1.1 reply; the connection still closes after it
        self.send_response(304 if fresh else 200)
        self.send_header('Connection','close')
        if not fresh:
            self.send_header('Content-Type',mime)
            self.send_header('Content-Length',str(len(content)))
            if content is packed: self.send_header('Content-Encoding','gzip')
        self.send_header('ETag',etag)
        self.send_header('Vary','Accept-Encoding')
        self.send_header('Cache-Control','no-cache')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.end_headers()
        if not fresh: self.wfile.write(content)

def serve(cfg: dict | None = None, on_ready=None) -> None:
    """Start the HTTP server; start the live gateway when realtime.enabled."""
    global LIVE, NOTIFIER
    if cfg is not None:
        configure(cfg)
    check_bind(HOST,API_TOKEN)
    if not API_TOKEN and not _loopback_bind(HOST):
        print(f'WARNING: listening on {HOST} without MSAS_API_TOKEN (MSAS_ALLOW_INSECURE_BIND=1); publish the port to loopback only.',flush=True)
    server=Server((HOST,PORT),Handler)
    url=f'http://{HOST}:{PORT}'
    print(f'Market Structure available at {url}',flush=True)
    start_services(CONFIG)
    if on_ready: on_ready(url)
    try: server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt: pass
    finally:
        stop_services()
        server.server_close()


def start_services(cfg: dict, notifications: bool = True) -> None:
    """Gateway, storage, trusted plugins (when enabled) and, if allowed, notifications. Shared by the web
    server and the desktop lifecycle (app/desktop_service.py, which passes notifications=False)."""
    global LIVE, NOTIFIER, NEWS
    if LIVE is not None:
        raise RuntimeError('services already started')
    NEWS=_news(cfg)
    if not cfg['realtime']['enabled']:
        print('Real-time data OFF (replay/import only). Enable: python run.py --realtime true',flush=True)
        return
    from market_gateway.manager import LiveManager
    LIVE=LiveManager(cfg)
    try:
        LIVE.start()
        if notifications and (cfg.get('notifications') or {}).get('enabled'):
            from notifications import attach
            from market_gateway.db import open_db
            db=LIVE.db or open_db(LIVE.root/str(cfg['storage'].get('db_file','msas.sqlite3')))
            NOTIFIER=attach(LIVE,cfg,db)
            NOTIFIER.own_db=db if db is not LIVE.db else None
            ready=[c for c,ch in NOTIFIER.channels.items() if ch.transport]
            print('Notifications ON (channels: %s)'%(', '.join(ready) or 'none ready - alerts wait and expire; see Settings > Notifications'),flush=True)
            for p in NOTIFIER.keeper.problems: print('Notifications: %s: %s'%(p['series'],p['error']),flush=True)
        plug=cfg.get('plugins') or {}
        if plug.get('enabled'):
            from plugins.runtime import PluginHost  # a bad id@version raises here: fail closed
            LIVE.plugin_host=PluginHost(enabled=plug['enabled'],config=plug.get('config'),data_dir=LIVE.root/'plugins',event_log=LIVE.event_log)   # no fetch transport: plugins cannot send anything
            LIVE.signal_listeners.append(LIVE.plugin_host.on_signal)
            print('Plugins ON: %s'%(', '.join(LIVE.plugin_host.slots) or 'none accepted'),flush=True)
    except BaseException:
        stop_services()
        raise
    print(f'Real-time data ON  -> {LIVE.root} (retention {cfg["storage"]["retention_days"]} days)',flush=True)
    NEWS.start()


def notify_answer(method: str, path: str, body):
    """/api/notify/*: (status, JSON). `reason` says why alerts do not run here."""
    reason='desktop' if DESKTOP_ENGINE is not None else None
    if reason is None:
        try: from notifications import api
        except ImportError: reason='not_in_build'       # the replay-only Docker image
    if reason:
        off={'available':False,'running':False,'reason':reason}
        return (200,off) if method=='GET' else (409,{**off,'error':'Alerts need the MSAS server version.','code':'NOT_AVAILABLE'})
    if NOTIFIER is None:
        reason='off' if not (CONFIG.get('notifications') or {}).get('enabled') else 'realtime_off' if not CONFIG['realtime']['enabled'] else 'not_started'
    return api.respond(method,path.removeprefix('/api/notify/'),body,CONFIG,NOTIFIER,reason)


def _news(cfg: dict):
    """Forex Factory calendar. It reaches the network only with real-time on; the simulator is an offline feed."""
    rt=cfg['realtime']
    folder=DATA if os.environ.get('DATA_DIR') or not gateway_config else gateway_config.data_dir(cfg)
    return news_calendar.NewsCalendar(folder/'news',enabled=bool((cfg.get('news') or {}).get('enabled',True)),
                                      fetch=bool(rt['enabled']) and not rt.get('simulator'))


def stop_services() -> None:
    """Idempotent: notifier, then gateway (its threads, hubs, engine worker and storage)."""
    global LIVE, NOTIFIER, NEWS
    news,NEWS=NEWS,None
    if news: news.stop()
    notifier,NOTIFIER=NOTIFIER,None
    live,LIVE=LIVE,None
    if notifier: notifier.stop()
    if live: live.stop()
    if notifier and notifier.own_db: notifier.own_db.close()


if __name__=='__main__':
    serve()
