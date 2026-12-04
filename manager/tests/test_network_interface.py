"""The settings of a wired interface: its own profile, created or updated, and the default profile that nobody edits.
NetworkManager is never reached: the bus and its proxies are replaced."""
import asyncio
import contextlib

import pytest

from api.ws.responses import WSBroadcast, WSResponse
from unitotem_node.api.network import Network
from unitotem_node.system.network import networkmanager as nm


def run(coro):
    return asyncio.run(coro)


# ── what is built ────────────────────────────────────────────────────────────

def test_a_manual_profile_is_bound_to_its_interface_and_carries_the_addresses():
    s = nm.wired_profile_settings('end0', 'manual', '192.0.2.10', 24, '192.0.2.1', ['192.0.2.53'], 'u-1')
    c = s['connection']
    assert c['id'] == ('s', 'Wired end0') and c['interface-name'] == ('s', 'end0') and c['type'] == ('s', '802-3-ethernet')
    assert c['uuid'] == ('s', 'u-1') and c['autoconnect'] == ('b', True)
    assert s['ipv4']['method'] == ('s', 'manual') and s['ipv4']['gateway'] == ('s', '192.0.2.1')
    assert s['ipv6']['method'] == ('s', 'auto')


def test_an_automatic_profile_keeps_the_link_without_a_dhcp_server():
    s = nm.wired_profile_settings('end0', 'auto', None, 24, None, None, 'u-1')
    assert s['ipv4'] == {'method': ('s', 'auto'), 'may-fail': ('b', True)}


def test_the_summary_reads_back_what_was_built():
    built = nm.wired_profile_settings('end0', 'manual', '192.0.2.10', 25, '192.0.2.1', ['192.0.2.53', '198.51.100.7'], 'u')
    assert nm.ipv4_summary(built) == {'method': 'manual', 'address': '192.0.2.10', 'prefix': 25, 'gateway': '192.0.2.1',
                                      'dns': ['192.0.2.53', '198.51.100.7']}
    assert nm.ipv4_summary({'ipv4': {'method': ('s', 'auto')}})['method'] == 'auto'
    assert nm.ipv4_summary({'ipv4': {'method': ('s', 'link-local')}})['method'] == 'auto'      # the dialog offers two methods
    assert nm.ipv4_summary({})['method'] == 'auto'


# ── what is refused before anything is written ───────────────────────────────

@pytest.fixture
def no_bus(monkeypatch):
    def forbidden():
        raise AssertionError('the bus must not be touched')

    async def no_devices():
        raise AssertionError('the devices must not be listed')

    monkeypatch.setattr(nm, 'open_system_bus', forbidden)
    monkeypatch.setattr(nm, 'get_devices', no_devices)


@pytest.mark.parametrize('name', ['', 'x' * 16, 'end 0', 'end0;rm', '../x', None, 5])
def test_an_interface_name_must_be_a_name(no_bus, name):
    with pytest.raises(nm.InvalidInterface):
        run(nm.configure_interface(name))
    with pytest.raises(nm.InvalidInterface):
        run(nm.interface_config(name))


@pytest.mark.parametrize('kwargs', [
    {'ip_method': 'link-local'}, {'ip_method': 'disabled'}, {'ip_method': 'x'},
    {'ip_method': 'manual'},                                                            # no address
    {'ip_method': 'manual', 'ip_address': '300.1.1.1'},
    {'ip_method': 'manual', 'ip_address': '192.0.2.10', 'prefix_len': 33},
    {'ip_method': 'manual', 'ip_address': '192.0.2.10', 'gateway': 'gw'},
    {'ip_method': 'manual', 'ip_address': '192.0.2.10', 'dns': ['no']},
])
def test_invalid_ip_settings_are_refused_first(no_bus, kwargs):
    with pytest.raises(nm.InvalidIPSettings):
        run(nm.configure_interface('end0', **kwargs))


def test_only_a_wired_interface_of_the_system_is_configured(monkeypatch):
    async def devices():
        return [{'interface': 'wlan0', 'type': 2}, {'interface': 'lo', 'type': 14}, {'interface': 'end0', 'type': nm.ETHERNET}]

    monkeypatch.setattr(nm, 'get_devices', devices)
    monkeypatch.setattr(nm, 'open_system_bus', lambda: (_ for _ in ()).throw(AssertionError('bus')))
    for name in ('wlan0', 'lo', 'eth9'):
        with pytest.raises(nm.InvalidInterface):
            run(nm.configure_interface(name))


# ── created or updated ───────────────────────────────────────────────────────

class Fake:
    """The NetworkManager side: the profiles that exist and what is done to them."""
    def __init__(self, profiles=None):
        self.profiles = dict(profiles or {})            # path -> raw settings
        self.added, self.updated, self.activated = [], [], []


@pytest.fixture
def fake(monkeypatch):
    f = Fake()

    async def devices():
        return [{'interface': 'end0', 'type': nm.ETHERNET}]

    @contextlib.contextmanager
    def bus():
        yield object()

    class Settings:
        def __init__(self, b): pass
        async def list_connections(self): return list(f.profiles)
        async def add_connection(self, settings):
            f.added.append(settings)
            f.profiles['/new'] = settings
            return '/new'

    class Conn:
        def __init__(self, path, b): self.path = path
        async def get_settings(self): return f.profiles[self.path]
        async def update(self, settings): f.updated.append((self.path, settings))
        async def delete(self): f.updated.append((self.path, 'deleted'))

    class Manager:
        def __init__(self, b): pass
        async def get_device_by_ip_iface(self, iface): return f'/dev/{iface}'
        async def activate_connection(self, conn, dev, spec): f.activated.append((conn, dev, spec))

    monkeypatch.setattr(nm, 'get_devices', devices)
    monkeypatch.setattr(nm, 'open_system_bus', bus)
    monkeypatch.setattr(nm, 'NetworkManagerSettings', Settings)
    monkeypatch.setattr(nm, 'NetworkConnectionSettings', Conn)
    monkeypatch.setattr(nm, 'NetworkManager', Manager)
    return f


def fallback_profile():
    return {'connection': {'id': ('s', nm.FALLBACK_ID), 'type': ('s', '802-3-ethernet'), 'uuid': ('s', 'fb')},
            'ipv4': {'method': ('s', 'auto')}}


def test_an_interface_with_only_the_default_profile_gets_a_profile_of_its_own(fake):
    fake.profiles['/fb'] = fallback_profile()
    uid = run(nm.configure_interface('end0', 'manual', '192.0.2.10', 24, '192.0.2.1', ['192.0.2.53']))
    assert len(fake.added) == 1 and fake.updated == []
    assert fake.added[0]['connection']['id'] == ('s', 'Wired end0') and fake.added[0]['connection']['uuid'] == ('s', uid)
    assert fake.activated == [('/new', '/dev/end0', '/')]
    assert fake.profiles['/fb'] == fallback_profile()                              # untouched


def test_the_own_profile_is_updated_not_duplicated(fake):
    run(nm.configure_interface('end0', 'manual', '192.0.2.10'))
    fake.added.clear()
    uid = run(nm.configure_interface('end0', 'auto'))
    assert fake.added == [] and len(fake.updated) == 1
    path, new = fake.updated[0]
    assert path == '/new' and new['ipv4']['method'] == ('s', 'auto')
    assert new['connection']['id'] == ('s', 'Wired end0') and new['connection']['autoconnect'] == ('b', True)
    assert uid == new['connection']['uuid'][1]
    assert fake.activated[-1] == ('/new', '/dev/end0', '/')


def test_the_current_setting_comes_from_the_own_profile_or_is_automatic(fake):
    fake.profiles['/fb'] = fallback_profile()
    assert run(nm.interface_config('end0')) == {'profile': None, 'method': 'auto', 'address': '', 'prefix': 24,
                                                'gateway': '', 'dns': []}
    run(nm.configure_interface('end0', 'manual', '192.0.2.10', 26, '192.0.2.1', ['192.0.2.53']))
    assert run(nm.interface_config('end0')) == {'profile': 'Wired end0', 'method': 'manual', 'address': '192.0.2.10',
                                                'prefix': 26, 'gateway': '192.0.2.1', 'dns': ['192.0.2.53']}


def test_the_profile_of_another_interface_is_not_used(fake):
    run(nm.configure_interface('end0', 'manual', '192.0.2.10'))
    other = fake.profiles['/new']
    other['connection'] = {**other['connection'], 'interface-name': ('s', 'end1')}
    assert run(nm.interface_config('end0'))['profile'] is None


# ── the default profile ──────────────────────────────────────────────────────

def test_the_default_profile_cannot_be_edited_or_deleted(fake):
    fake.profiles['/fb'] = fallback_profile()
    with pytest.raises(nm.ProtectedProfile):
        run(nm.edit_connection('/fb', ip_method='manual', ip_address='192.0.2.10'))
    with pytest.raises(nm.ProtectedProfile):
        run(nm.delete_connection('/fb'))
    assert fake.updated == []


def test_another_profile_is_still_edited_and_deleted(fake):
    fake.profiles['/home'] = {'connection': {'id': ('s', 'home'), 'type': ('s', '802-3-ethernet'), 'uuid': ('s', 'h')},
                              'ipv4': {'method': ('s', 'auto')}}
    run(nm.edit_connection('/home', ip_method='manual', ip_address='192.0.2.10'))
    run(nm.delete_connection('/home'))
    assert [p for p, _ in fake.updated] == ['/home', '/home'] and fake.updated[1][1] == 'deleted'


# ── the API ──────────────────────────────────────────────────────────────────

def name_the_api(monkeypatch):
    for name in ('edit_connection', 'delete_connection', 'connections', 'devices', 'active_connections',
                 'configure_interface', 'interface_config'):
        monkeypatch.setattr(getattr(Network, name), 'api_path', f'Settings/Network/{name}', raising=False)


async def collect(agen):
    return [x async for x in agen]


def test_configuring_an_interface_pushes_the_three_states_and_answers_on_its_own_target(monkeypatch):
    name_the_api(monkeypatch)
    calls = []

    async def configure(interface, **kw):
        calls.append((interface, kw))
        return 'u'

    async def conns(): return ['c']
    async def devs(): return ['d']
    async def act(): return ['a']

    monkeypatch.setattr(nm, 'configure_interface', configure)
    monkeypatch.setattr(nm, 'get_all_connections', conns)
    monkeypatch.setattr(nm, 'get_devices', devs)
    monkeypatch.setattr(nm, 'get_active_connections', act)
    out = run(collect(Network.configure_interface('end0', 'manual', '192.0.2.10', 24, '192.0.2.1', ['192.0.2.53'])))
    assert [type(x) for x in out] == [WSBroadcast] * 4
    assert [x.kwargs for x in out] == [{'connections': ['c']}, {'devices': ['d']}, {'active': ['a']},
                                       {'interface': 'end0', 'configured': True}]
    assert out[3].target == 'Settings/Network/configure_interface'
    assert calls[0][0] == 'end0' and calls[0][1]['ip_method'] == 'manual'


def test_an_invalid_request_is_an_error_reply(monkeypatch):
    name_the_api(monkeypatch)

    async def bad_ip(*a, **k): raise nm.InvalidIPSettings('nope')
    async def bad_if(*a, **k): raise nm.InvalidInterface('nope')

    monkeypatch.setattr(nm, 'configure_interface', bad_ip)
    (reply,) = run(collect(Network.configure_interface('end0', 'manual')))
    assert isinstance(reply, WSResponse) and reply.kwargs['error'] == 'Invalid IP settings'
    monkeypatch.setattr(nm, 'configure_interface', bad_if)
    (reply,) = run(collect(Network.configure_interface('x y')))
    assert reply.kwargs['error'] == 'Invalid interface'
    monkeypatch.setattr(nm, 'interface_config', bad_if)
    assert run(Network.interface_config('x y')).kwargs['error'] == 'Invalid interface'


def test_the_current_setting_is_a_reply_to_the_asker(monkeypatch):
    name_the_api(monkeypatch)

    async def cfg(interface): return {'method': 'auto'}

    monkeypatch.setattr(nm, 'interface_config', cfg)
    reply = run(Network.interface_config('end0'))
    assert isinstance(reply, WSResponse) and reply.kwargs == {'interface': 'end0', 'config': {'method': 'auto'}}


def test_the_default_profile_error_is_a_reply(monkeypatch):
    name_the_api(monkeypatch)

    async def protected(*a, **k): raise nm.ProtectedProfile('x')

    monkeypatch.setattr(nm, 'edit_connection', protected)
    monkeypatch.setattr(nm, 'delete_connection', protected)
    for reply in (run(Network.edit_connection('/fb', ip_method='auto')), run(Network.delete_connection('/fb'))):
        assert isinstance(reply, WSResponse) and reply.kwargs['error'] == 'The default profile cannot be changed'


# ── the changes NetworkManager announces ─────────────────────────────────────

def test_a_burst_of_changes_is_one_push():
    calls = []

    async def on_change():
        calls.append(1)

    async def scenario():
        c = nm.Coalescer(on_change, delay=0.05)
        for _ in range(12):
            c.poke()
            await asyncio.sleep(0.002)
        await asyncio.sleep(0.15)
        assert calls == [1]
        c.poke()                                    # a later change is a push of its own
        await asyncio.sleep(0.15)
        assert calls == [1, 1]

    asyncio.run(scenario())


def test_a_failing_callback_does_not_stop_the_next_push():
    calls = []

    async def on_change():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('bus gone for a moment')

    async def scenario():
        c = nm.Coalescer(on_change, delay=0.01)
        c.poke()
        await asyncio.sleep(0.08)
        c.poke()
        await asyncio.sleep(0.08)

    asyncio.run(scenario())
    assert calls == [1, 1]
