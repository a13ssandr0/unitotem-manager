"""Retry of a web page that failed to load: exponential backoff (1 s doubling to 30 s) and an immediate retry when the network comes back.

RetryLogic is pure (injectable scheduler). classify() decides which load errors are retried. NetworkSource is the network
event abstraction; QtNetworkSource is QNetworkInformation's `networkmanager` backend (Debian's network stack, events over D-Bus,
shipped in the Qt packages). LoadRetry exposes the logic to WebView.qml: failed(domain, code), succeeded(), reset(), the signal retry().
"""
import logging
from typing import Callable, Optional

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtQml import QmlElement

log = logging.getLogger(__name__)
QML_IMPORT_NAME = 'UniTotem.Native'
QML_IMPORT_MAJOR_VERSION = 1

FIRST_DELAY_S = 1.0
MAX_DELAY_S = 30.0

# QWebEngineLoadingInfo::ErrorDomain (Qt docs)
NO_ERROR, INTERNAL, CONNECTION, CERTIFICATE, HTTP, FTP, DNS, HTTP_STATUS = range(8)
RETRY_DOMAINS = (INTERNAL, CONNECTION, CERTIFICATE, DNS)
ERR_ABORTED = -3          # net::ERR_ABORTED (Chromium net_error_list.h): navigation cancelled or replaced


def classify(domain: int, code: int) -> bool:
    """Whether a failed load is a load failure worth retrying: not a cancelled navigation, not an HTTP/FTP status."""
    if domain == INTERNAL and code == ERR_ABORTED:
        return False
    return domain in RETRY_DOMAINS


class RetryLogic:
    """Backoff state. `schedule(delay_s, fn)` returns a handle for `cancel(handle)`; `retry()` re-requests the page."""

    def __init__(self, retry: Callable[[], None], schedule: Callable, cancel: Callable, first: float = FIRST_DELAY_S,
                 cap: float = MAX_DELAY_S):
        self._retry, self._schedule, self._cancel = retry, schedule, cancel
        self.first, self.cap = first, cap
        self._next = first
        self._handle = None
        self.attempts = 0          # failures since the last success or reset

    @property
    def pending(self) -> bool:
        return self._handle is not None

    def failed(self) -> float:
        """A load failed: schedules the next retry, returns its delay in seconds."""
        self._cancel_pending()
        delay = self._next
        self._next = min(self.cap, delay * 2)
        self.attempts += 1
        self._handle = self._schedule(delay, self._fire)
        return delay

    def succeeded(self) -> None:
        self.reset()

    def reset(self) -> None:
        """A new page, a manual reload or a success: no retry pending, backoff restarts."""
        self._cancel_pending()
        self._next = self.first
        self.attempts = 0

    def network_up(self) -> bool:
        """The network came back: a pending retry runs now and the backoff restarts. True when it ran."""
        if self._handle is None:
            return False
        self._cancel_pending()
        self._next = self.first
        self._retry()
        return True

    def _cancel_pending(self) -> None:
        if self._handle is not None:
            handle, self._handle = self._handle, None
            self._cancel(handle)

    def _fire(self) -> None:
        self._handle = None
        self._retry()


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


@QmlElement
class LoadRetry(QObject):
    """QML side: `failed(domain, code)` after a LoadFailedStatus, `succeeded()` after a load, `reset()` on a new page or reload.
    The signal retry() asks for a reload. firstDelayMs and maxDelayMs default to the product values."""
    retry = Signal()
    retryScheduled = Signal(int, int)      # attempt number, delay in ms

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer_fn = None
        self._timer.timeout.connect(self._timer_fired)
        self._logic = RetryLogic(self._emit_retry, self._start_timer, self._stop_timer)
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

    @Slot(str, int, int, result=bool)
    def failed(self, url: str, domain: int, code: int) -> bool:
        """A load failed; True when a retry was scheduled."""
        if not classify(domain, code):
            return False
        self._ensure_source()
        self._url = url
        delay = self._logic.failed()
        log.info('page load failed %s (domain %d, code %d), retry in %.1f s', url, domain, code, delay)
        self.retryScheduled.emit(self._logic.attempts, int(delay * 1000))
        return True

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

    def _get_pending(self) -> bool:
        return self._logic.pending
    pending = Property(bool, _get_pending, notify=retryScheduled)

    def _get_attempts(self) -> int:
        return self._logic.attempts
    attempts = Property(int, _get_attempts, notify=retryScheduled)
