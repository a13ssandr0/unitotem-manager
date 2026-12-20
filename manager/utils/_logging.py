import os
import sys
from typing import Any

import hypercorn.logging
import loguru
from hypercorn.config import Config
from hypercorn.typing import ResponseSummary, WWWScope
from loguru import logger


def get_patcher(logger_name: str):
    def patcher(record: 'loguru.Record'):
        # noinspection PyTypedDict
        record.update(name=logger_name, function='', line='')

    return patcher


# Customized implementation of Loguru logger used for Hypercorn
class Logger(hypercorn.logging.Logger):
    def __init__(self, config: "Config") -> None:
        self.access_log_format = '{h} {l} "{r}" {s} {b} "{f}" "{a}"'

        self.access_logger = logger.patch(get_patcher("hypercorn.access"))
        self.error_logger = logger.patch(get_patcher("hypercorn.error"))

    async def access(self, request: "WWWScope", response: "ResponseSummary", request_time: float) -> None:
        if self.access_logger is not None:
            self.access_logger.info(
                    self.access_log_format, **self.atoms(request, response, request_time)
            )

    async def info(self, message: str, *args: Any, **kwargs: Any) -> None:
        if self.error_logger is not None:
            if message.startswith('Running on'):
                self.error_logger.patch(lambda r: r.update(name='')).success(message, *args, **kwargs)
            else:
                self.error_logger.info(message, *args, **kwargs)


# sd-daemon priorities (journald reads the "<N>" line prefix of a service's stderr; without one every line is INFO)
JOURNAL_PRIORITY = {'TRACE': 7, 'DEBUG': 7, 'INFO': 6, 'SUCCESS': 6, 'WARNING': 4, 'ERROR': 3, 'CRITICAL': 2}


def journal_sink(message, stream=None):
    """Writes a formatted log record to stderr with its sd-daemon priority on every line, so journald can keep warnings and errors only."""
    prio = JOURNAL_PRIORITY.get(message.record['level'].name, 6)
    lines = str(message).rstrip('\n').split('\n')
    (stream or sys.stderr).write(''.join(f'<{prio}>{line}\n' for line in lines))


def install_journal_sink(environ=None):
    """Under journald, replaces the default stderr sink by one that carries priorities. Returns whether it did."""
    if not (os.environ if environ is None else environ).get('JOURNAL_STREAM'):
        return False
    logger.remove()
    logger.add(journal_sink, format='{name}:{function}:{line} - {message}\n{exception}', colorize=False)
    return True
