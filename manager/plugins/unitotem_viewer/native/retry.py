"""Retry of a web page that failed to load or loaded blank: exponential backoff (1 s doubling to 30 s) and an immediate retry when the
network comes back.

RetryLogic is pure (injectable scheduler). classify() decides which load errors are retried (network errors and HTTP 4xx/5xx; 408, 429 and 5xx on the fast backoff, other 4xx on the slow
schedule 60/120/300 s);
retry_after() reads a Retry-After header (RFC 9110 section 10.2.3). BlankCheck decides, after a settle time, whether a loaded page is
blank (PROBE_JS is the measurement); BlankWatch exposes it to WebView.qml. NetworkSource is the network
event abstraction; QtNetworkSource is QNetworkInformation's `networkmanager` backend (Debian's network stack, events over D-Bus,
shipped in the Qt packages). LoadRetry exposes the logic to WebView.qml: failed(domain, code), succeeded(), reset(), the signal retry().
"""
import logging
import random
import re
import time
from email.utils import parsedate_to_datetime
from typing import Callable, Optional

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement

log = logging.getLogger(__name__)
QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

FIRST_DELAY_S = 1.0
MAX_DELAY_S = 30.0
SLOW_DELAYS_S = (60.0, 120.0, 300.0)     # other 4xx: content may appear later, a permanent error is not hammered
JITTER = 0.15                            # every delay varies by +-15 % so a fleet does not retry in lockstep

# QWebEngineLoadingInfo::ErrorDomain (Qt docs)
NO_ERROR, INTERNAL, CONNECTION, CERTIFICATE, HTTP, FTP, DNS, HTTP_STATUS = range(8)
RETRY_DOMAINS = (INTERNAL, CONNECTION, CERTIFICATE, DNS)
ERR_ABORTED = -3          # net::ERR_ABORTED (Chromium net_error_list.h): navigation cancelled or replaced


def retryable_status(code: int) -> bool:
    """HTTP statuses retried on the fast backoff: 408 Request Timeout (RFC 9110 15.5.9), 429 Too Many Requests (RFC 6585 4) and every
    5xx server error (RFC 9110 15.6)."""
    return code in (408, 429) or 500 <= code <= 599


def slow_status(code: int) -> bool:
    """Every other 4xx client error (RFC 9110 15.5): retried on the slow schedule."""
    return 400 <= code <= 499 and not retryable_status(code)


def classify(domain: int, code: int) -> bool:
    """Whether a failed load is retried (on either schedule): network errors and HTTP 4xx/5xx; not a cancelled navigation, not the
    legacy HTTP/FTP domains."""
    if domain == INTERNAL and code == ERR_ABORTED:
        return False
    if domain == HTTP_STATUS:
        return retryable_status(code) or slow_status(code)
    return domain in RETRY_DOMAINS


def is_slow(domain: int, code: int) -> bool:
    """Whether the failure uses the slow schedule (60 s, 120 s, 300 s)."""
    return domain == HTTP_STATUS and slow_status(code)


def reason(domain: int, code: int, text: str = '') -> str:
    """The reason string reported for a failed load: `http 503`, `http 404 (slow retry)` for a status error, else Qt's error string."""
    if domain == HTTP_STATUS:
        return f'http {code} (slow retry)' if slow_status(code) else f'http {code}'
    return text


def retry_after(headers, now: Optional[float] = None) -> Optional[float]:
    """Seconds of the Retry-After header (delta-seconds or HTTP-date, RFC 9110 10.2.3) in a header mapping (names and values str or
    bytes, a value or a list of values); None when absent or malformed."""
    if not headers:
        return None
    for name, value in headers.items():
        label = name if isinstance(name, str) else bytes(name).decode('latin-1')
        if label.lower() != 'retry-after':
            continue
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ''
        text = (bytes(value).decode('latin-1') if not isinstance(value, str) else value).strip()
        if re.fullmatch(r'[0-9]{1,9}', text):
            return float(text)
        try:
            when = parsedate_to_datetime(text).timestamp()
        except (TypeError, ValueError, IndexError):
            return None
        return max(0.0, when - (time.time() if now is None else now))
    return None


class RetryLogic:
    """Backoff state. `schedule(delay_s, fn)` returns a handle for `cancel(handle)`; `retry()` re-requests the page."""

    def __init__(self, retry: Callable[[], None], schedule: Callable, cancel: Callable, first: float = FIRST_DELAY_S,
                 cap: float = MAX_DELAY_S, rand: Optional[Callable[[], float]] = None, slow: tuple = SLOW_DELAYS_S):
        """`rand()` returns a float in [0, 1): every delay is multiplied by 1 +- JITTER (none without `rand`)."""
        self._retry, self._schedule, self._cancel = retry, schedule, cancel
        self.first, self.cap = first, cap
        self._rand, self._slow = rand, tuple(slow)
        self._next = first
        self._slow_n = 0
        self._handle = None
        self.attempts = 0          # failures since the last success or reset

    @property
    def pending(self) -> bool:
        return self._handle is not None

    def failed(self, after: float = 0.0, slow: bool = False) -> float:
        """A load failed: schedules the next retry, returns its delay in seconds. `after` is a server's Retry-After: it
        lengthens the fast delay up to the cap and never shortens the backoff. `slow` takes the next delay of the slow schedule
        (60 s, 120 s, 300 s, then 300 s)."""
        self._cancel_pending()
        if slow:
            delay = self._slow[min(self._slow_n, len(self._slow) - 1)]
            self._slow_n += 1
        else:
            delay = min(self.cap, max(self._next, after))
            self._next = min(self.cap, self._next * 2)
        if self._rand is not None:
            delay *= 1 + JITTER * (2 * self._rand() - 1)
        self.attempts += 1
        self._handle = self._schedule(delay, self._fire)
        return delay

    def succeeded(self) -> None:
        self.reset()

    def reset(self) -> None:
        """A new page, a manual reload or a success: no retry pending, backoff restarts."""
        self._cancel_pending()
        self._next = self.first
        self._slow_n = 0
        self.attempts = 0

    def network_up(self) -> bool:
        """The network came back: a pending retry runs now and the backoff restarts. True when it ran."""
        if self._handle is None:
            return False
        self._cancel_pending()
        self._next = self.first
        self._slow_n = 0
        self._retry()
        return True

    def _cancel_pending(self) -> None:
        if self._handle is not None:
            handle, self._handle = self._handle, None
            self._cancel(handle)

    def _fire(self) -> None:
        self._handle = None
        self._retry()


SETTLE_S = 2.0

# Blank page: the main document is HTML and its body has no text and no element of non-zero size (script, style, template, noscript
# ignored). Any canvas, video, img, iframe, svg, input or sized element, or any text, makes it not blank. Returns true when blank.
PROBE_JS = """(function () {
  var b = document.body, d = document.documentElement;
  if (!d || d.localName !== 'html' || !b) return false;
  if ((b.innerText || '').trim() !== '') return false;
  var all = b.getElementsByTagName('*');
  for (var i = 0; i < all.length; i++) {
    var n = all[i].localName;
    if (n === 'script' || n === 'style' || n === 'template' || n === 'noscript' || n === 'link' || n === 'meta') continue;
    var r = all[i].getBoundingClientRect();
    if (r.width > 0 && r.height > 0) return false;
  }
  return true;
})()"""


class BlankCheck:
    """After a page loaded and `settle` seconds passed, runs `probe(cb)` (cb(blank: bool) may come later); calls `on_blank()` or
    `on_filled()`. A new load, `cancel()` or a stop drops a pending timer and any late probe answer."""

    def __init__(self, probe: Callable[[Callable[[bool], None]], None], schedule: Callable, cancel: Callable,
                 on_blank: Callable[[], None], on_filled: Callable[[], None], settle: float = SETTLE_S):
        self._probe, self._schedule, self._cancel = probe, schedule, cancel
        self._on_blank, self._on_filled = on_blank, on_filled
        self.settle = settle
        self._handle = None
        self._gen = 0

    @property
    def pending(self) -> bool:
        return self._handle is not None

    def loaded(self) -> None:
        """The main document finished loading: the check runs after the settle time."""
        self.cancel()
        self._handle = self._schedule(self.settle, self._fire)

    def cancel(self) -> None:
        self._gen += 1
        if self._handle is not None:
            handle, self._handle = self._handle, None
            self._cancel(handle)

    def _fire(self) -> None:
        self._handle = None
        gen = self._gen
        self._probe(lambda blank: self._answer(gen, bool(blank)))

    def _answer(self, gen: int, blank: bool) -> None:
        if gen != self._gen:
            return
        self._gen += 1
        (self._on_blank if blank else self._on_filled)()


class NetworkSource:
    """Network events: `subscribe(callback)` calls callback() each time the network becomes reachable."""

    def subscribe(self, callback: Callable[[], None]) -> None:
        raise NotImplementedError

    def unsubscribe(self, callback: Callable[[], None]) -> None:
        raise NotImplementedError


class QtNetworkSource(NetworkSource, QObject):
    """QNetworkInformation with the `networkmanager` backend. Without the backend there are no events: the backoff alone retries."""
    up = Signal()

    def __init__(self):
        super().__init__()
        self._info = None
        self._last = None
        try:
            from PySide6.QtNetwork import QNetworkInformation
            self._enum = QNetworkInformation.Reachability
            if QNetworkInformation.loadBackendByName('networkmanager') or QNetworkInformation.loadDefaultBackend():
                self._info = QNetworkInformation.instance()
        except ImportError:
            pass
        if self._info is None:
            log.warning('no network reachability backend: page retries follow the backoff only')
            return
        self._last = self._info.reachability()
        self._info.reachabilityChanged.connect(self._changed)
        log.info('network reachability backend %s', self._info.backendName())

    def _changed(self, value) -> None:
        was, self._last = self._last, value
        reachable = (self._enum.Local, self._enum.Site, self._enum.Online)
        if value in reachable and was not in reachable:
            log.info('network reachable (%s)', value.name)
            self.up.emit()

    def subscribe(self, callback) -> None:
        self.up.connect(callback)

    def unsubscribe(self, callback) -> None:
        try:
            self.up.disconnect(callback)
        except (RuntimeError, TypeError):
            pass


_source: Optional[NetworkSource] = None


def network_source() -> NetworkSource:
    """The process-wide network source (created on first use)."""
    global _source
    if _source is None:
        _source = QtNetworkSource()
    return _source


def set_network_source(source: Optional[NetworkSource]) -> None:
    """Replaces the process-wide source (tests)."""
    global _source
    _source = source


def _headers(value):
    return value if isinstance(value, dict) else None


@QmlElement
class BlankWatch(QObject):
    """QML side of BlankCheck: `loaded()` after a main-document load, `cancel()` on a new navigation, reload or deactivation.
    After the settle time the signal probe(id) asks QML to run `source` in the page and answer `answer(id, blank)`; blank() and
    filled() report the verdict. `settleMs` defaults to the product value."""
    probe = Signal(int)
    blank = Signal()
    filled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)
        self._fn = None
        self._ids = {}
        self._n = 0
        self._check = BlankCheck(self._ask, self._start, self._stop, self.blank.emit, self.filled.emit)

    def _start(self, delay, fn):
        self._fn = fn
        self._timer.start(int(delay * 1000))
        return fn

    def _stop(self, fn):
        self._timer.stop()

    def _timeout(self):
        fn, self._fn = self._fn, None
        if fn is not None:
            fn()

    def _ask(self, cb):
        self._n += 1
        self._ids = {self._n: cb}
        self.probe.emit(self._n)

    @Slot()
    def loaded(self) -> None:
        self._check.loaded()

    @Slot()
    def cancel(self) -> None:
        self._ids = {}
        self._check.cancel()

    @Slot(int, bool)
    def answer(self, ident: int, blank: bool) -> None:
        cb = self._ids.pop(ident, None)
        if cb is not None:
            cb(blank)

    def _get_source(self) -> str:
        return PROBE_JS
    source = Property(str, _get_source, constant=True)

    def _get_settle(self) -> int:
        return int(self._check.settle * 1000)

    def _set_settle(self, ms: int) -> None:
        self._check.settle = max(1, ms) / 1000
    settleMs = Property(int, _get_settle, _set_settle)


@QmlElement
class LoadRetry(QObject):
    """QML side: `failed(url, domain, code, headers)` after a LoadFailedStatus, `blank(url)` after a blank page, `succeeded()` once a page is
    shown for good, `reset()` on a new page or reload.
    The signal retry() asks for a reload. firstDelayMs and maxDelayMs default to the product values."""
    retry = Signal()
    retryScheduled = Signal(int, int)      # attempt number, delay in ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer_fn = None
        self._timer.timeout.connect(self._timer_fired)
        self._logic = RetryLogic(self._emit_retry, self._start_timer, self._stop_timer, rand=random.random)
        self._source = None
        self._url = ''

    def _start_timer(self, delay, fn):
        self._timer_fn = fn
        self._timer.start(int(delay * 1000))
        return fn

    def _stop_timer(self, fn):
        self._timer.stop()

    def _timer_fired(self):
        fn, self._timer_fn = self._timer_fn, None
        if fn is not None:
            fn()

    def _emit_retry(self):
        log.info('retrying page load %s (attempt %d)', self._url, self._logic.attempts + 1)
        self.retry.emit()

    def _on_network_up(self):
        if self._logic.pending:
            log.info('network back, retrying page load %s now', self._url)
        self._logic.network_up()

    def _ensure_source(self):
        if self._source is None:
            self._source = network_source()
            self._source.subscribe(self._on_network_up)
            self.destroyed.connect(self._drop_source)

    def _drop_source(self, *_):
        # A Qt signal drops a destroyed receiver by itself; other sources need the explicit call
        try:
            self._source.unsubscribe(self._on_network_up)
        except (RuntimeError, TypeError, ValueError, SystemError):
            pass

    @Slot(str, int, int, 'QVariant', result=bool)
    def failed(self, url: str, domain: int, code: int, headers=None) -> bool:
        """A load failed (`headers`: the response headers of a status error); True when a retry was scheduled."""
        if not classify(domain, code):
            return False
        return self._schedule_retry(url, f'domain {domain}, code {code}', retry_after(_headers(headers)) or 0.0,
                                    is_slow(domain, code))

    @Slot(str, result=bool)
    def blank(self, url: str) -> bool:
        """A loaded page stayed blank: schedules a retry."""
        return self._schedule_retry(url, 'blank page', 0.0, False)

    def _schedule_retry(self, url: str, what: str, after: float, slow: bool) -> bool:
        self._ensure_source()
        self._url = url
        delay = self._logic.failed(after, slow)
        log.info('page load failed %s (%s), retry in %.1f s', url, what, delay)
        self.retryScheduled.emit(self._logic.attempts, int(delay * 1000))
        return True

    @Slot(int, int, str, result=str)
    def reason(self, domain: int, code: int, text: str) -> str:
        return reason(domain, code, text)

    @Slot()
    def succeeded(self) -> None:
        self._logic.succeeded()

    @Slot()
    def reset(self) -> None:
        self._logic.reset()

    def _get_first(self) -> int:
        return int(self._logic.first * 1000)

    def _set_first(self, ms: int) -> None:
        self._logic.first = max(1, ms) / 1000
        self._logic.reset()
    firstDelayMs = Property(int, _get_first, _set_first)

    def _get_max(self) -> int:
        return int(self._logic.cap * 1000)

    def _set_max(self, ms: int) -> None:
        self._logic.cap = max(1, ms) / 1000
    maxDelayMs = Property(int, _get_max, _set_max)

    def _get_jitter(self) -> bool:
        return self._logic._rand is not None

    def _set_jitter(self, on: bool) -> None:
        self._logic._rand = random.random if on else None
    jitter = Property(bool, _get_jitter, _set_jitter)       # false only in tests that measure exact delays

    def _get_pending(self) -> bool:
        return self._logic.pending
    pending = Property(bool, _get_pending, notify=retryScheduled)

    def _get_attempts(self) -> int:
        return self._logic.attempts
    attempts = Property(int, _get_attempts, notify=retryScheduled)
