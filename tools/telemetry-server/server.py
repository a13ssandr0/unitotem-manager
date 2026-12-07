#!/usr/bin/env python3
"""
Reference receiver of the UniTotem usage report. Standard library only.

    server.py --db /var/lib/unitotem-telemetry/counters.sqlite3 --port 8090

POST /v1/report   one report (the allow-list of schema.py; anything else is refused with 400)
GET  /v1/stats    ?week=YYYY-Www: the published counters of a week (cells below K requests are merged into "other")

What it keeps: counters per (week, version, architecture, hardware class), counters per (week, version, hardware class,
error class, error location hash), and sum and count per (week, hardware class, benchmark field). No request is stored,
no address, no timestamp finer than the ISO week, no field of the report beyond those. The build date, the system version
and the kernel are validated and dropped.

It never sees a client address worth keeping: run it on 127.0.0.1 behind a reverse proxy that terminates TLS, turns the
access log off (`access_log off;` in nginx, no `CustomLog` in Apache) and limits requests per address itself
(`limit_req_zone $binary_remote_addr ...`). This program cannot rate limit per address because it does not receive one;
it applies one global limit, and it writes no access log.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlsplit

import schema

K = 10                      # a cell is published only when at least this many reports fell in it
RATE = 20.0                 # global requests per second
BURST = 100
OTHER = 'other'

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS cells (week TEXT, version TEXT, arch TEXT, hardware TEXT, n INTEGER,
                                  PRIMARY KEY (week, version, arch, hardware));
CREATE TABLE IF NOT EXISTS errors (week TEXT, version TEXT, hardware TEXT, class TEXT, place TEXT, n INTEGER,
                                   PRIMARY KEY (week, version, hardware, class, place));
CREATE TABLE IF NOT EXISTS bench (week TEXT, hardware TEXT, field TEXT, n INTEGER, total REAL,
                                  PRIMARY KEY (week, hardware, field));
"""


class Bucket:
    """One global token bucket: no address exists to key on."""

    def __init__(self, rate: float = RATE, burst: int = BURST, clock: Callable[[], float] = time.monotonic):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens, self.last = float(burst), clock()
        self.lock = threading.Lock()

    def allow(self) -> bool:
        with self.lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens < 1:
                return False
            self.tokens -= 1
            return True


class Store:
    def __init__(self, path: str, clock: Callable[[], float] = time.time):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA_SQL)
        self.lock = threading.Lock()
        self.clock = clock

    def week_ok(self, week: str) -> bool:
        """Only the current ISO week and its neighbours: a clock that is a little off still counts, junk does not."""
        now = self.clock()
        return week in {schema.iso_week(now + d * 604800) for d in (-1, 0, 1)}

    def add(self, report: dict) -> None:
        """Count one validated report. Raises ValueError for a week that is not near the present."""
        week, version, hardware = report['week'], report['version'], report['hardware']
        if not self.week_ok(week):
            raise ValueError('The week is not acceptable')
        with self.lock, self.db:
            self.db.execute('INSERT INTO cells VALUES (?,?,?,?,1) ON CONFLICT(week, version, arch, hardware) '
                            'DO UPDATE SET n = n + 1', (week, version, report['arch'], hardware))
            for entry in report.get('errors', []):
                self.db.execute('INSERT INTO errors VALUES (?,?,?,?,?,1) ON CONFLICT(week, version, hardware, class, place) '
                                'DO UPDATE SET n = n + 1', (week, version, hardware, entry['class'], entry['where']))
            for field, value in report.get('benchmark', {}).items():
                self.db.execute('INSERT INTO bench VALUES (?,?,?,1,?) ON CONFLICT(week, hardware, field) '
                                'DO UPDATE SET n = n + 1, total = total + excluded.total', (week, hardware, field, value))

    def stats(self, week: str) -> dict:
        """The published counters of `week`: small cells merged into 'other', which is itself published only at K."""
        with self.lock:
            cells = self.db.execute('SELECT version, arch, hardware, n FROM cells WHERE week=?', (week,)).fetchall()
            errs = self.db.execute('SELECT version, hardware, class, place, n FROM errors WHERE week=?', (week,)).fetchall()
            bench = self.db.execute('SELECT hardware, field, n, total FROM bench WHERE week=?', (week,)).fetchall()
        return {
            'week': week, 'k': K,
            'reports': merge(cells, 3, ('version', 'arch', 'hardware')),
            'errors': merge(errs, 4, ('version', 'hardware', 'class', 'where')),
            'benchmark': [{'hardware': h, 'field': f, 'n': n, 'mean': round(t / n, 2)} for h, f, n, t in bench if n >= K],
        }


def merge(rows, count_at: int, names: tuple) -> list[dict]:
    """Rows with n >= K as they are; the rest summed into one 'other' row, published only when it reaches K."""
    published, other = [], 0
    for row in rows:
        if row[count_at] >= K:
            published.append({**dict(zip(names, row)), 'n': row[count_at]})
        else:
            other += row[count_at]
    if other >= K:
        published.append({**{name: OTHER for name in names}, 'n': other})
    return sorted(published, key=lambda cell: (-cell['n'], json.dumps(cell, sort_keys=True)))


def make_handler(store: Store, bucket: Bucket):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'unitotem-telemetry'
        sys_version = ''
        timeout = 10

        def log_message(self, *args):               # no access log: the address is not recorded anywhere
            pass

        def _send(self, status: int, body: Optional[dict] = None):
            data = b'' if body is None else json.dumps(body, sort_keys=True).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if urlsplit(self.path).path != '/v1/report':
                return self._send(404)
            if not bucket.allow():
                return self._send(429)
            if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
                return self._send(415)
            try:
                length = int(self.headers.get('Content-Length', ''))
            except ValueError:
                return self._send(411)
            if not 0 < length <= schema.MAX_BYTES:
                return self._send(413)
            try:
                store.add(schema.loads(self.rfile.read(length)))
            except ValueError:
                return self._send(400)
            self._send(204)

        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path != '/v1/stats':
                return self._send(404)
            week = (parse_qs(parts.query).get('week') or [''])[0]
            if not schema.WEEK_RE.fullmatch(week):
                return self._send(400)
            self._send(200, store.stats(week))

    return Handler


def serve(db: str, bind: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((bind, port), make_handler(Store(db), Bucket()))
    server.daemon_threads = True
    return server


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--port', default=8090, type=int)
    args = parser.parse_args(argv)
    serve(str(args.db), args.bind, args.port).serve_forever()


if __name__ == '__main__':
    main()
