"""
The outputs (monitors) of the native viewer, from Qt's screens (`QScreen`, one per Wayland output): which ones are real, their
numbers, the `WebviewInfo` description, waiting for an output that is not complete yet, and turning an output through the compositor.

Screens are duck typed (`name()` and `geometry()` with `x() y() width() height() isEmpty()`), so the rules are tested without a display.
"""
from typing import Callable, Iterable, Optional

from loguru import logger

DISPLAY_WAIT_MS, DISPLAY_WAIT_TRIES = 150, 40     # up to 6 s for a new output to have a name and a geometry


def is_placeholder(screen) -> bool:
    """Whether this is a stand-in for "no screen at all" rather than a real output: Qt can keep a screen with an empty geometry
    (or a name that is not an output's) while every output is disconnected. The node must keep running with zero screens."""
    name = screen.name()
    return not name or name.startswith(':') or screen.geometry().isEmpty()


def real_screens(screens: Iterable) -> list:
    """Connected outputs only, with Qt's placeholder filtered out."""
    return [s for s in screens if not is_placeholder(s)]


def screen_number(screens: Iterable, screen) -> Optional[int]:
    """The 1-based number of a connected screen, in the order WebviewInfo reports them; None if it is not connected."""
    for i, s in enumerate(real_screens(screens)):
        if s.name() == screen.name():
            return i + 1
    return None


def screens_info(screens: Iterable) -> list[dict]:
    """The `screens` of WebviewInfo."""
    result = []
    for i, s in enumerate(real_screens(screens)):
        g = s.geometry()
        result.append({'index': i, 'name': s.name(), 'x': g.x(), 'y': g.y(), 'width': g.width(), 'height': g.height()})
    return result


def window_info(window_id: int, screen_name: Optional[str], x: int, y: int, width: int, height: int,
                orientation: int, flip: int, turned_by_output: bool) -> dict:
    """One entry of the `windows` of WebviewInfo. `screen_name` lets the web UI label a window by its output; `turned_by_output`
    says the compositor turned the screen, so width and height are already the turned ones."""
    return {'window_id': window_id, 'screen_name': screen_name, 'x': x, 'y': y, 'width': width, 'height': height,
            'orientation': orientation, 'flip': flip, 'turned_by_output': turned_by_output}


def pick_screen(screens: Iterable, index) -> Optional[object]:
    """The screen of an `AddWindow` (`display` is an index; one past the end means the last), None with no screen at all."""
    real = real_screens(screens)
    if not real:
        return None
    try:
        index = int(index)
    except (TypeError, ValueError):
        index = 0
    return real[min(max(index, 0), len(real) - 1)]


class OutputTracker:
    """Reports outputs as they come and go. A new output reaches Qt before its name and geometry are complete on a slow board:
    it is retried every DISPLAY_WAIT_MS for up to DISPLAY_WAIT_TRIES and opened as soon as it is real."""

    def __init__(self, app, on_added: Callable, on_removed: Callable):
        self._app = app
        self._on_added = on_added
        self._on_removed = on_removed
        self._attempts: dict[int, int] = {}
        app.screenAdded.connect(self._added)
        app.screenRemoved.connect(self._removed)

    def screens(self) -> list:
        return real_screens(self._app.screens())

    def _added(self, screen):
        self._attempts.pop(id(screen), None)
        self._try(screen)

    def _try(self, screen):
        if not is_placeholder(screen):
            self._attempts.pop(id(screen), None)
            self._on_added(screen)
            return
        tries = self._attempts.get(id(screen), 0)
        if tries >= DISPLAY_WAIT_TRIES:
            logger.warning('Output {!r} never became usable', screen.name())
            self._attempts.pop(id(screen), None)
            return
        self._attempts[id(screen)] = tries + 1
        from PySide6.QtCore import QTimer
        QTimer.singleShot(DISPLAY_WAIT_MS, lambda s=screen: self._try(s) if s in self._app.screens() else None)

    def _removed(self, screen):
        self._attempts.pop(id(screen), None)
        self._on_removed(screen)


async def turn_output(screen: str, orientation: int, flip: int) -> bool:
    """Asks the compositor to turn and mirror one output the way the window's content is turned (the whole chain, the boot
    splash included, is then turned the same way), and records the turn for the next boot. True when the compositor did it;
    False when it cannot (the window then turns its content itself)."""
    try:
        from unitotem_node.system.screens import wayland as compositor
        transform = compositor.transform_for(orientation, flip)
        current = next((o for o in await compositor.outputs() if o.name == screen), None)
        if current is None:
            raise RuntimeError(f'{screen} is not an output of the compositor')
        if current.transform != transform:       # the compositor was already started turned: nothing to do
            await compositor.set_transform(screen, transform)
        try:
            from unitotem_node.system import boot_orientation
            await boot_orientation.set_turn(screen, orientation)
        except (ImportError, RuntimeError, ValueError, OSError) as e:
            logger.warning('Cannot record the turn of {} for the next boot ({})', screen, e)
        return True
    except (ImportError, RuntimeError, ValueError, OSError) as e:
        logger.warning('Cannot turn the output {} ({}): the window turns its content instead', screen, e)
        return False
