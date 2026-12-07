"""
Error signatures: the class of an unhandled exception and a hash of where in the product's code it was raised.

The message, the arguments, the file path, the local variables and the stack are never read. Only exceptions raised in the
product's own code count; the hash is computed here, on the node.
"""
from __future__ import annotations

import hashlib
import sys
import threading
from pathlib import Path
from types import TracebackType
from typing import Optional

from loguru import logger

ROOT = Path(__file__).resolve().parents[2]          # the manager directory: its files are the product's code


def signature(exc_type: type, tb: Optional[TracebackType], root: Path = ROOT) -> Optional[tuple[str, str]]:
    """(class name, 16-hex location hash) of the innermost frame inside `root`; None when no frame belongs to it."""
    name = getattr(exc_type, '__name__', '')
    where = None
    while tb is not None:
        try:
            relative = Path(tb.tb_frame.f_code.co_filename).resolve().relative_to(root)
            where = (relative.as_posix(), tb.tb_lineno)
        except (ValueError, OSError):
            pass
        tb = tb.tb_next
    if where is None or not name:
        return None
    digest = hashlib.sha256(f'{name}\0{where[0]}\0{where[1]}'.encode()).hexdigest()[:16]
    return name, digest


def install(service):
    """Feed `service.record_error` from logged exceptions and from the hooks of unhandled ones; returns the function that undoes it."""
    def record(exc_type, tb):
        try:
            if (sig := signature(exc_type, tb)) is not None:
                service.record_error(*sig)
        except Exception:
            pass                        # reporting must never fail the program

    def sink(message):
        exc = message.record['exception']
        if exc is not None:
            record(exc.type, exc.traceback)

    sink_id = logger.add(sink, level='ERROR', format='{message}', catch=False)

    previous_hook = sys.excepthook

    def excepthook(exc_type, exc, tb):
        record(exc_type, tb)
        previous_hook(exc_type, exc, tb)

    sys.excepthook = excepthook

    previous_thread_hook = threading.excepthook

    def thread_hook(args):
        record(args.exc_type, args.exc_traceback)
        previous_thread_hook(args)

    threading.excepthook = thread_hook

    def undo():
        logger.remove(sink_id)
        sys.excepthook = previous_hook
        threading.excepthook = previous_thread_hook

    return undo
