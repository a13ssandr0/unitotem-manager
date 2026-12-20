from platform import freedesktop_os_release as os_release
from socket import gethostname     # not platform.node(): it is cached and would keep the old name after a change

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from starlette import status
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse

import utils.plugins as plugins
from routers.login import LOGMAN
from templates import get_vite_assets, is_vite_dev, load_vite_manifest, templates
from utils import constants as const, release
from utils.models.user import User
from utils.storage.uploadmanager import upload_manager
from utils.system.ip import reachable_ipv4

router = APIRouter()


@router.post("/api/scheduler/upload", status_code=status.HTTP_201_CREATED)
async def media_upload(files: list[UploadFile], user: User = Depends(LOGMAN)):
    if not user.has_perm.scheduler:
        raise HTTPException(status_code=403)

    for infile in files:
        await upload_manager.save(infile)


# @router.get("/", response_class=HTMLResponse)
# async def scheduler(request: Request, user: User = Depends(LOGMAN)):
#     template = 'index.html.j2' if user.has_perm.scheduler else 'common/html/base.html.j2'
#
#     return templates.TemplateResponse(request, template, dict(
#             logged_user=user,
#             disp_size=Controller.get_instance().bounds,
#             disk_used=upload_manager.disk_usedh,  # type: ignore
#             disk_total=upload_manager.disk_totalh  # type: ignore
#     ))




@router.get('/favicon.ico', include_in_schema=False)
async def favicon():
    """The page icon: public, the login page needs it too."""
    icon = const.static_folder.joinpath('favicon.ico')
    if not icon.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    return FileResponse(icon, media_type='image/x-icon')


def _page_path(path: str):
    """The pages of the web UI have no file extension: a path that names a file is not one of them, whoever asks."""
    if '.' in path.rsplit('/', 1)[-1]:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


@router.get("/{path:path}", response_class=HTMLResponse)
async def home(request: Request, path: str, _page: None = Depends(_page_path), user: User = Depends(LOGMAN)):
    ## USE ONLY IN DEBUG
    load_vite_manifest.cache_clear()
    get_vite_assets.cache_clear()
    ##
    assets = get_vite_assets("src/main.js", is_vite_dev(request))
    return templates.TemplateResponse(request, "base.html", {
        "assets": assets,
        "state": {
            "user": user.name,
            "ut_vers": release.version(),
            "os_vers": os_release()['PRETTY_NAME'],
            "ip_addr": reachable_ipv4(),
            "hostname": gethostname(),
            "plugins": [p.name for p in plugins.loaded],
        },
    })
