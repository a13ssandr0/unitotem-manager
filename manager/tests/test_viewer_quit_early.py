"""A stop that arrives while the native windows are still being built must not leave the viewer running until systemd's stop timeout:
`run_gui` ends the event loop as soon as it starts."""
import plugins.unitotem_viewer as viewer
import plugins.unitotem_viewer.native.app as native_app


class Signal:
    def connect(self, _callable):
        pass


class Qt:
    aboutToQuit = Signal()


class FakeApp:
    """Stands for the native viewer: building it takes the time in which the stop request arrives."""
    quits = 0

    def __init__(self, **_kwargs):
        viewer.request_quit()               # SIGTERM while `_app` is still unset
        self.qt_app = Qt()

    @staticmethod
    def available():
        return True

    @staticmethod
    def display_available():
        return True

    def request_quit(self):
        FakeApp.quits += 1

    def run(self):
        pass


def test_quit_requested_while_building_the_windows_is_not_lost(monkeypatch):
    monkeypatch.setattr(native_app, 'NativeViewerApp', FakeApp)
    monkeypatch.setattr(viewer, 'selected_backend', lambda: 'native')
    monkeypatch.setattr(viewer, '_app', None)
    monkeypatch.setattr(viewer, '_quit_requested', False)
    assert viewer.run_gui(lambda **kwargs: None) is True
    assert FakeApp.quits == 1
