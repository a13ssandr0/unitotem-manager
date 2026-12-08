"""
The identity the viewer's browser presents to the outside world.

Both the viewer and anything in the backend that fetches an asset on its
behalf - the media type probe in api/scheduler.py above all - have to introduce
themselves the same way. A probe that says something different is not answering
the question that matters, which is "what will the viewer get when it loads
this?": plenty of sites vary, or outright refuse, their answer by User-Agent.
Wikimedia returns 400 to a client it does not recognise, which was enough to
make an ordinary PNG look like an unclassifiable resource.
"""
import platform
from functools import lru_cache

# Chromium major version of the own QtWebEngine (Qt 6.12: 140.0.7339.x); QtWebEngine reports only the major version too
CHROMIUM_MAJOR = 140


@lru_cache(maxsize=1)
def user_agent() -> str:
    """The viewer's User-Agent: Chrome with the major version of the own QtWebEngine and the rest zeroed, as Chrome itself reports it."""
    return (f'Mozilla/5.0 (X11; Linux {platform.machine()}) AppleWebKit/537.36 '
            f'(KHTML, like Gecko) Chrome/{CHROMIUM_MAJOR}.0.0.0 Safari/537.36')
