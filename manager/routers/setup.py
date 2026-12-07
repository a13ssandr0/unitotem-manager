"""
First access: the setup page that gives a node without an administrator its first one.

`/setup` exists only while no administrator can log in, and is a 404 from then on. The account is a system account like
every other one (utils/osusers.py): the user name and password chosen here are the ones PAM checks. Everything else the
node serves is unreachable meanwhile: the login redirect points here (routers/login.py).
"""
import asyncio
from platform import freedesktop_os_release as os_release
from socket import gethostname     # not platform.node(): it is cached and would keep the old name after a change

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from routers.login import LOGMAN, require_perm, session_cookie
from templates import get_vite_assets, is_vite_dev, load_vite_manifest, templates
from utils import first_access, osusers, passwords, release
from utils.models.user import user_manager
from utils.system.ip import reachable_ipv4
from webview.controller import WebviewManager

router = APIRouter()
_lock = asyncio.Lock()        # two simultaneous setups: one wins, the other finds the node already set up


class SetupRequest(BaseModel):
    """Everything is bounded: whoever can reach this page can send anything to it."""
    username: str = Field(max_length=64)
    password: str = Field(max_length=passwords.POLICY['max_length'] * 4)


@router.get('/setup')
async def setup_page(request: Request):
    if user_manager.has_admin():
        raise HTTPException(status_code=404)
    load_vite_manifest.cache_clear()
    get_vite_assets.cache_clear()
    assets = get_vite_assets('src/pages/setup.vue', is_vite_dev(request))
    if not assets['js']:
        # a blank page tells the person nothing: the build lacks the page (it must be a route of the web UI)
        logger.error('The web UI build has no setup page (src/pages/setup.vue is not in manifest.json)')
        raise HTTPException(status_code=500, detail='The setup page is missing from this build')
    return templates.TemplateResponse(request, 'base.html', {
        'assets': assets,
        'state': {
            'ut_vers': release.version(),
            'os_vers': os_release()['PRETTY_NAME'],
            'ip_addr': reachable_ipv4(),
            'hostname': gethostname(),
            'rules': passwords.rules_spec(),
        },
    })


@router.post('/setup')
async def setup(data: SetupRequest):
    async with _lock:
        if user_manager.has_admin():
            raise HTTPException(status_code=404)
        problems = passwords.validate_username(data.username) + passwords.validate_password(data.password, data.username)
        if problems:
            return JSONResponse({'detail': problems}, status_code=422)
        try:
            # useradd and chpasswd take a moment: not on the event loop
            await asyncio.to_thread(first_access.create_first_admin, data.username, data.password)
        except first_access.FirstAccessDone:
            raise HTTPException(status_code=404)
        except first_access.FirstAccessBusy:
            return JSONResponse({'detail': ['Another first-access setup is running, try again']}, status_code=409)
        except osusers.OSUserError as e:
            return JSONResponse({'detail': [str(e)]}, status_code=409)
    logger.info('First access completed: administrator {} created', data.username)
    if WebviewManager._instance is not None:
        WebviewManager._instance.refresh_idle()     # the welcome screen of the totem gives way to the placeholder
    response = JSONResponse({'ok': True})
    session_cookie(response, data.username, remember=True)
    return response


class TelemetryChoice(BaseModel):
    share: bool


@router.post('/setup/telemetry')
async def setup_telemetry(data: TelemetryChoice, _user=Depends(require_perm('admin'))):
    """The usage-statistics answer of the first-access page, given by the administrator just created."""
    from api.telemetry import telemetry
    await telemetry.set_choice(data.share)
    logger.info('Usage statistics {} (first access)', 'shared' if data.share else 'not shared')
    return JSONResponse({'ok': True})
