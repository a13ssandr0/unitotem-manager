from loguru import logger

import asyncio
import sys

from utils import release
from utils._logging import install_journal_sink

install_journal_sink()

logger.info('Starting UniTotem Manager {} (Python {})', release.version(), sys.version)

logger.info('Creating event loop')
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
logger.success('Event loop (id: {}) ready', id(loop))

# Initialization of environment variables

# noinspection PyUnresolvedReferences
from utils import environment

# Migration of old configuration files to newer versions
from utils.migration import run_advancement
run_advancement()

try:
    # noinspection PyUnresolvedReferences
    import main
except KeyboardInterrupt:
    pass

logger.info('Terminating')
import os
import signal

# afer main exited all important threads already stopped running
# some hypercorn threads still keep running preventing the program from exiting
# it's safe to kill them since no one of them is any more needed for UniTotem
os.kill(os.getpid(), signal.SIGKILL)
