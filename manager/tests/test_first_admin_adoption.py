"""create_first_admin converges from any state: a missing account is created, an existing non-system account that is
not a web administrator is adopted, and a repeat ends in the same state."""
import pytest

from test_osusers import FakeSystem, FIRST_ACCESS_GID, OTHER_GID, SUDO_GID, USERS_GID  # noqa: F401
from test_osusers import system  # noqa: F401  (the fake accounts and groups)
from utils import first_access, osusers

PASSWORD = 'Correct-Horse-4711-battery'


@pytest.fixture(autouse=True)
def setup_state(system, monkeypatch, tmp_path):
    monkeypatch.setattr(first_access, 'LOCK_PATH', str(tmp_path / 'run' / 'first-admin.lock'))
    system.groups['sudo'].gr_mem.remove('alice')       # no administrator yet
    system.groups['unitotem-first-admin'].gr_mem.append('root')
    # dave: the state found on a device, in sudo with a login shell but not in users (ssh works, the web does not)
    system.put_account('dave', 1200, OTHER_GID)
    system.groups['sudo'].gr_mem.append('dave')
    system.put_account('svc', 500, OTHER_GID, shell='/usr/sbin/nologin')
    return system


def changes(system):
    return [args for args, _ in system.calls if args[0] in ('gpasswd', 'usermod', 'chpasswd', 'adduser')]


def test_create_from_scratch(system):
    first_access.create_first_admin('newadmin', PASSWORD)
    assert 'newadmin' in system.members('sudo') and osusers.may_login('newadmin')
    assert system.passwords['newadmin'] == PASSWORD
    assert osusers.admin_exists() and not osusers.first_access_open()


def test_adopt_a_non_admin_account(system):
    first_access.create_first_admin('bob', PASSWORD)
    assert 'bob' in system.members('sudo') and 'bob' in system.members('users')
    assert system.accounts['bob'].pw_shell == osusers.SHELL
    assert system.passwords['bob'] == PASSWORD
    assert 'adduser' not in system.programs()
    assert osusers.may_login('bob') and osusers.admin_exists() and not osusers.first_access_open()


def test_adopt_an_account_in_sudo_but_not_in_users(system):
    assert not osusers.admin_exists()               # it cannot log in to the web: setup stays open
    first_access.create_first_admin('dave', PASSWORD)
    assert 'dave' in system.members('users') and system.members('sudo').count('dave') == 1
    assert osusers.may_login('dave') and osusers.admin_exists() and not osusers.first_access_open()


@pytest.mark.parametrize('name', ['root', 'svc'])
def test_root_and_system_accounts_are_refused(system, name):
    with pytest.raises(osusers.OSUserError):
        first_access.create_first_admin(name, PASSWORD)
    assert changes(system) == [] and osusers.first_access_open()


def test_an_existing_administrator_ends_the_setup(system):
    system.groups['sudo'].gr_mem.append('alice')
    with pytest.raises(first_access.FirstAccessDone):
        first_access.create_first_admin('bob', PASSWORD)
    assert changes(system) == []


def test_a_weak_password_changes_nothing(system):
    with pytest.raises(osusers.OSUserError):
        first_access.create_first_admin('bob', 'a')
    assert changes(system) == [] and osusers.first_access_open()


def test_a_repeat_after_an_interrupted_run_converges(system):
    system.fail.add('usermod')                      # fails after the groups changed
    with pytest.raises(osusers.OSUserError):
        first_access.create_first_admin('bob', PASSWORD)
    assert osusers.first_access_open()
    system.fail.clear()
    first_access.create_first_admin('bob', PASSWORD)
    assert system.members('sudo').count('bob') == 1 and system.members('users').count('bob') == 1
    assert osusers.admin_exists() and not osusers.first_access_open()
