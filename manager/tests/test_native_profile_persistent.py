"""The shared web profile of the native viewer is a disk profile: a profile made without a storage name is off-the-record and
keeps nothing (logins, cookies, Local Storage) across a restart, so `shared_profile` must switch that off. Fake engine classes."""
import sys
import types

from plugins.unitotem_viewer.native import webengine


class FakeProfile:
    class HttpCacheType:
        DiskHttpCache = 'disk'

    class PersistentCookiesPolicy:
        ForcePersistentCookies = 'force'

    def __init__(self):
        self.otr = True                 # what a profile created without a storage name is
        self.calls = []
        self.downloadRequested = types.SimpleNamespace(connect=lambda f: None)

    def setStorageName(self, name):
        self.calls.append(('storage', name))

    def setOffTheRecord(self, value):
        self.otr = value
        self.calls.append(('otr', value))

    def setPersistentStoragePath(self, path):
        self.calls.append(('path', path))

    def setCachePath(self, path):
        self.calls.append(('cache', path))

    def setHttpCacheType(self, kind):
        self.calls.append(('cachetype', kind))

    def setPersistentCookiesPolicy(self, policy):
        self.calls.append(('cookies', policy))


def test_shared_profile_is_not_off_the_record(monkeypatch, tmp_path):
    fake = types.ModuleType('PySide6.QtWebEngineQuick')
    fake.QQuickWebEngineProfile = FakeProfile
    monkeypatch.setitem(sys.modules, 'PySide6.QtWebEngineQuick', fake)
    monkeypatch.setattr(webengine, '_shared', {})
    profile = webengine.shared_profile(str(tmp_path / 'p'), str(tmp_path / 'c'))
    assert profile.otr is False
    assert ('path', str(tmp_path / 'p')) in profile.calls and ('cookies', 'force') in profile.calls
    assert webengine.shared_profile() is profile
