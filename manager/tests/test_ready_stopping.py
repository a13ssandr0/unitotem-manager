"""`ready.stopping()` tells systemd `STOPPING=1` once (Type=notify services announce the start of their shutdown)."""
import utils.ready as ready


class Notifier:
    def __init__(self):
        self.sent = []

    def notify(self, message):
        self.sent.append(message)


def test_stopping_is_sent_once(monkeypatch):
    notifier = Notifier()
    monkeypatch.setattr(ready, '_notifier', notifier)
    monkeypatch.setattr(ready, '_stopping', False)
    ready.stopping()
    ready.stopping()
    assert notifier.sent == ['STOPPING=1']
