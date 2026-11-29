"""
Upload of one signed update bundle from the browser: the raw body is streamed to a private file, which the updater installs
(`unitotem-update install-bundle`, detached, the same progress as a download). The file name from the client is only checked, never
used in a path.
"""
import asyncio
import os
import re
import secrets
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from loguru import logger
from starlette.requests import ClientDisconnect

from routers.login import require_perm
from .system import updater
from .system.update_progress import update_progress

router = APIRouter()

NAME = re.compile(r'unitotem-[0-9A-Za-z.+~-]{1,64}\.update')
MAX_SIZE = 4 * 1024 ** 3                # a bundle is an image: 4 GiB is above any of them
FREE_MARGIN = 128 * 1024 ** 2           # room kept free beyond the bundle itself
STALE_PART = 24 * 3600                  # a .part older than this was left by an upload that did not finish
CHUNK_LIMIT = 4 * 1024 ** 2             # the most a single write takes off the loop

_busy = False                           # one upload at a time; set and cleared in upload()


class Refusal(Exception):
    """A rule the upload fails: the HTTP status, the error code and the English sentence the client gets."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def response(self) -> JSONResponse:
        return JSONResponse({'error': self.message, 'error_code': self.code}, status_code=self.status)


def check_name(name: str | None) -> None:
    """The file name is only matched, never used in a path."""
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Refusal(400, 'bad-name', 'The file is not an update bundle (unitotem-<version>.update)')


def declared_size(request: Request) -> int:
    """The Content-Length of the body: required, a decimal integer, not empty, not above MAX_SIZE."""
    raw = request.headers.get('content-length')
    if raw is None:
        raise Refusal(411, 'length-required', 'The upload needs a Content-Length')
    if not re.fullmatch(r'[0-9]{1,20}', raw):
        raise Refusal(400, 'bad-length', 'The Content-Length is not a number')
    size = int(raw)
    if size == 0:
        raise Refusal(400, 'empty', 'The file is empty')
    if size > MAX_SIZE:
        raise Refusal(413, 'too-large', 'The file is larger than 4 GiB')
    return size


def _remove(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def prepare_dir(directory: str) -> None:
    """Creates the upload folder (private) and removes the partial files an interrupted upload left behind."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    cutoff = time.time() - STALE_PART
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.endswith('.part') and entry.is_file(follow_symlinks=False) \
                    and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                _remove(os.path.join(directory, entry.name))


def check_space(directory: str, size: int) -> None:
    """The bundle and a margin must fit in the free space, decided before the body is read."""
    st = os.statvfs(directory)
    if st.f_bavail * st.f_frsize <= size + FREE_MARGIN:
        raise Refusal(507, 'no-space', 'Not enough free space for the update file')


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


async def receive(request: Request, directory: str, size: int) -> str:
    """Streams the body into a new private file and returns its path, named <token>.update. Any failure leaves nothing behind."""
    token = secrets.token_hex(16)
    part = os.path.join(directory, token + '.part')
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            total = 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > size:
                    raise Refusal(400, 'incomplete', 'The file is longer than its Content-Length')
                for at in range(0, len(chunk), CHUNK_LIMIT):
                    await asyncio.to_thread(_write_all, fd, chunk[at:at + CHUNK_LIMIT])
            if total != size:
                raise Refusal(400, 'incomplete', 'The upload ended before its Content-Length')
            await asyncio.to_thread(os.fsync, fd)
        except ClientDisconnect:
            raise Refusal(400, 'incomplete', 'The upload was cut short')
        finally:
            os.close(fd)
        final = os.path.join(directory, token + '.update')
        os.rename(part, final)
        return final
    except BaseException:
        _remove(part)
        raise


async def install(request: Request, size: int, user) -> JSONResponse:
    """The upload and the installation, after the name and the size were accepted."""
    if (await updater.status()).get('op'):
        raise Refusal(409, 'busy', 'An update is already running')
    directory = updater.UPLOAD_DIR
    prepare_dir(directory)
    check_space(directory, size)
    path = await receive(request, directory, size)
    logger.info('Update bundle uploaded by {}, {} bytes', user.name, size)
    try:
        result = await updater.install_bundle(path)
    except BaseException:
        _remove(path)
        raise
    if 'error' in result or not result.get('started'):
        _remove(path)           # the updater deletes the file itself; this is for the answers where it could not
    else:
        update_progress.expect('fetch')       # a bundle refused at once (not newer) never shows as a running operation
    from api.ws.endpoints import WS
    await WS.broadcast('Settings/Update/status', status=await updater.status())
    return JSONResponse(result, status_code=200)


@router.post('/update/upload')
async def upload(request: Request, name: str | None = None, user=Depends(require_perm('admin'))):
    """One signed update bundle as the raw body (Content-Length required). The reply is the updater's answer."""
    global _busy
    try:
        check_name(name)
        size = declared_size(request)
        if _busy:
            raise Refusal(409, 'busy', 'Another upload is in progress')
        _busy = True
        try:
            return await install(request, size, user)
        finally:
            _busy = False
    except Refusal as refusal:
        return refusal.response()
