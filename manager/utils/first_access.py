"""
The first administrator of a device, and the end of the first-access window.

The web /setup page and the setup script both create the first administrator through create_first_admin(), under one
lock, so two of them cannot both succeed.
"""
import contextlib
import fcntl
import os
import time
from typing import Iterator

from loguru import logger

from utils import osusers, passwords

LOCK_PATH = '/run/unitotem/first-admin.lock'   # read at call time: tests override it
LOCK_TIMEOUT = 30.0
LOCK_RETRY = 0.1


class FirstAccessDone(Exception):
    """An administrator already exists."""


class FirstAccessBusy(Exception):
    """Another process holds the lock for too long."""


@contextlib.contextmanager
def first_admin_lock() -> Iterator[None]:
    os.makedirs(os.path.dirname(LOCK_PATH), mode=0o700, exist_ok=True)
    fd = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise FirstAccessBusy('Another setup is running') from None
                time.sleep(LOCK_RETRY)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


MIN_UID = 1000      # below it: system accounts, never adopted


def create_first_admin(name: str, password: str):
    """Makes `name` the first administrator and closes the first-access window; raises FirstAccessDone if an administrator
    that can log in exists. Converges from any state, so a repeat or a half-done earlier run finishes the job: a missing
    account is created; an existing one (not root, uid >= 1000) gets the password, the group `users` (web access), the
    group `sudo` and a login shell. The password is checked before anything changes."""
    with first_admin_lock():
        if osusers.admin_exists():
            raise FirstAccessDone()
        if osusers.exists(name):
            if name == 'root' or osusers.pwd.getpwnam(name).pw_uid < MIN_UID:
                raise osusers.OSUserError('This account cannot be used as the administrator')
            problems = passwords.validate_password(password, name)
            if problems:
                raise osusers.OSUserError('; '.join(problems))
            osusers.set_password(name, password)
            osusers.adopt_admin(name)
        else:
            osusers.create_user(name, password, admin=True)
        osusers.close_first_access()
    logger.info('First administrator {} created', name)


def reconcile():
    """Closes the first-access window when an administrator exists but the window is still open."""
    with first_admin_lock():
        if osusers.admin_exists() and osusers.first_access_open():
            osusers.close_first_access()
