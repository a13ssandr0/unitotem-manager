import asyncio
from typing import Optional, Union

import requests
from loguru import logger

from utils.browser import user_agent

from pydantic import FutureDatetime
from pydantic_extra_types.color import Color

from api.ws.endpoints import WSAPIBase
from api.ws.responses import WSBroadcast, WSResponse
from api.ws.wsmanager import WSManager
from utils.models.assets import AssetsManager, FitEnum, MediaType
from utils.models.playlists import playlists_manager
from utils.models.user import UserPerms
from utils.storage.uploadmanager import upload_manager
from utils.system.media_limits import board_class, limits


def _make_asset_broadcast(am: AssetsManager) -> WSBroadcast:
    return WSBroadcast(
        playlist_id=am.playlist_id,
        items=am.serialize_assets(),
        current=am.current.uuid
    )


async def _output_pixels() -> Optional[int]:
    """Pixels of the largest connected output of this node, None when the node has no screen control or no output."""
    try:
        from unitotem_node.system.screens import control
        screens = await control.screens()
    except Exception as exc:
        logger.debug(f'output size unknown: {exc}')
        return None
    sizes = [s['geometry']['width'] * s['geometry']['height'] for s in screens if s.get('geometry')]
    return max(sizes) if sizes else None


def probe_media_type(url: str) -> MediaType:
    """
    Ask the server what a URL actually serves, so an address pointing straight
    at a picture or a video is shown as one instead of in an iframe.

    This probe belongs here rather than in the viewer page, even though the
    pre-Qt implementation did it in the browser: that page is loaded over
    file://, so a cross-origin HEAD is refused before it is even sent and every
    URL would come back looking like a web page. The manager has no such limit.

    Returns MediaType.undefined when the answer cannot be obtained, which the
    viewer treats as "decide for yourself" and ultimately renders as a page -
    the same outcome the old implementation had on error.
    """
    if not url.lower().startswith(('http://', 'https://')):
        return MediaType.undefined
    # Identify ourselves: several large sites (Wikimedia among them) answer a
    # default python-requests User-Agent with 403 and an HTML or text/plain
    # error body, which is exactly the kind of answer that must not be mistaken
    # for the asset's own type.
    headers = {'User-Agent': user_agent()}
    mime = ''
    try:
        resp = requests.head(url, timeout=5, allow_redirects=True, headers=headers)
        # Plenty of servers refuse HEAD, or refuse an unfamiliar client
        # outright (Wikimedia answers 400 unless the User-Agent carries a
        # contact address). Any unsuccessful answer is retried as a one-byte
        # ranged GET, which is cheap and is what such servers do accept.
        if not resp.ok:
            resp = requests.get(url, timeout=5, allow_redirects=True,
                                headers={**headers, 'Range': 'bytes=0-0'}, stream=True)
            resp.close()
        if resp.ok:
            mime = resp.headers.get('Content-Type', '')
        else:
            logger.warning('Media type probe for {} returned HTTP {}', url, resp.status_code)
    except requests.RequestException as exc:
        logger.warning('Cannot determine the media type of {}: {}', url, exc)
        return MediaType.undefined
    for kind in ('image', 'video', 'audio'):
        if kind in mime:
            return MediaType[kind]
    # An empty mime means the probe gave no usable answer: leave it undefined
    # so the viewer decides, instead of asserting it is a web page.
    return MediaType.web if mime else MediaType.undefined


class Scheduler(WSAPIBase):
    def __init__(self, ws: WSManager, remote_ws: WSManager):
        super().__init__(ws, remote_ws)
        # The push callbacks of every playlist, also of those loaded or restored after this object exists
        playlists_manager.set_binder(self._bind_playlist_callbacks)

    def _bind_playlist_callbacks(self, am: AssetsManager):
        pid = am.playlist_id
        _ws = self.ws
        am.set_on_assets_update(
            lambda assets, current, _pid=pid: _ws.broadcast(
                'Scheduler/assets', playlist_id=_pid, items=assets, current=current
            )
        )
        am.set_on_current_update(
            lambda current, _pid=pid: _ws.broadcast(
                'Scheduler/current', playlist_id=_pid, current=current
            )
        )

    @UserPerms.requires.scheduler
    async def media_limits(self):
        """What video this board plays without dropping frames: the rules of the upload check in the web UI."""
        return WSResponse(**limits(board_class(), await _output_pixels()))

    @UserPerms.requires.scheduler
    def playlists(self):
        return WSBroadcast(self.playlists, playlists=playlists_manager.serialize())

    @UserPerms.requires.scheduler
    def create_playlist(self, name: str = 'New Playlist'):
        am = playlists_manager.create(name)
        self._bind_playlist_callbacks(am)
        # Also start a loop for the new playlist in WebviewManager
        try:
            from webview.controller import WebviewManager
            WebviewManager.get_instance().add_playlist_loop(am)
        except RuntimeError:
            pass
        return WSBroadcast(self.playlists, playlists=playlists_manager.serialize())

    @UserPerms.requires.scheduler
    async def delete_playlist(self, playlist_id: str):
        try:
            playlists_manager.delete(playlist_id)
            try:
                from webview.controller import WebviewManager
                WebviewManager.get_instance().remove_playlist_loop(playlist_id)
                # Panes that fell back to the default show it on Viewers/list at once
                await WebviewManager.get_instance()._publish_viewers()
            except RuntimeError:
                pass
        except ValueError as e:
            return WSResponse(error=str(e))
        return WSBroadcast(self.playlists, playlists=playlists_manager.serialize())

    @UserPerms.requires.scheduler
    def rename_playlist(self, playlist_id: str, name: str):
        try:
            playlists_manager.rename(playlist_id, name)
        except (KeyError, ValueError) as e:
            return WSResponse(error=str(e))
        return WSBroadcast(self.playlists, playlists=playlists_manager.serialize())

    @UserPerms.requires.scheduler
    async def set_default_playlist(self, playlist_id: str):
        try:
            playlists_manager.set_default(playlist_id)
        except KeyError as e:
            return WSResponse(error=str(e))
        try:
            from webview.controller import WebviewManager
            WebviewManager.get_instance().default_changed()
            # Panes without a playlist show the default: every page gets Viewers/list now
            await WebviewManager.get_instance()._publish_viewers()
        except RuntimeError:
            pass        # no viewer manager yet: the windows read the default when they start
        return WSBroadcast(self.playlists, playlists=playlists_manager.serialize())

    @UserPerms.requires.scheduler
    def copy_assets(self, uuids: list[str], playlist_id: str, target_playlist_id: str):
        """Copy assets of a playlist to another one."""
        return self._transfer(uuids, playlist_id, target_playlist_id, move=False)

    @UserPerms.requires.scheduler
    def move_assets(self, uuids: list[str], playlist_id: str, target_playlist_id: str):
        """Move assets of a playlist to another one."""
        return self._transfer(uuids, playlist_id, target_playlist_id, move=True)

    @staticmethod
    def _transfer(uuids, source_id, target_id, move):
        try:
            playlists_manager.transfer_assets(uuids, source_id, target_id, move)
        except (KeyError, ValueError) as e:
            return WSResponse(error=str(e))
        return WSBroadcast(playlists=playlists_manager.serialize())

    @UserPerms.requires.scheduler
    def assets(self, playlist_id: Optional[str] = None):
        am = playlists_manager.get(playlist_id)
        return _make_asset_broadcast(am)

    @UserPerms.requires.scheduler
    def files(self):
        return WSBroadcast(files=upload_manager.serialize(), disk_used=upload_manager.disk_usedh,
                           disk_total=upload_manager.disk_totalh, used_in=playlists_manager.referenced_files())

    @UserPerms.requires.scheduler
    async def add_url_assets(self, items: list, playlist_id: Optional[str] = None):
        am = playlists_manager.get(playlist_id)
        for element in items:
            if isinstance(element, str):
                element = {'url': element}
            element.pop('uuid', None)
            # A cleared date field arrives as an empty string: that is "no date", not an invalid datetime
            for key in ('ena_date', 'dis_date'):
                if element.get(key) == '':
                    element[key] = None
            if 'media_type' not in element:
                # The probe is blocking network I/O (up to 10 s): in a thread, or every client's websocket stalls with it
                element['media_type'] = await asyncio.to_thread(probe_media_type, element['url'])
            am.append(element)
        # An asset that arrives already enabled must be able to restart a
        # playlist that had nothing to play.
        am.revalidate_current()
        am.save()

    @UserPerms.requires.scheduler
    def add_file_assets(self, items: list, playlist_id: Optional[str] = None, position: Optional[int] = None):
        """Adds uploaded files as assets, at the end or, with `position`, from that index on (clamped to the list)."""
        am = playlists_manager.get(playlist_id)
        invalid = []
        at = position
        for element in items:
            if isinstance(element, str):
                element = {'url': element}
            if element['url'] in upload_manager.filenames:  # type: ignore
                asset = {
                    'url'       : 'file:' + element['url'],
                    'name'      : element['url'],
                    'duration'  : element.get('duration', upload_manager.files_info[element['url']].duration_s),
                    'enabled'   : element.get('enabled', False),
                    'media_type': element.get('media_type', upload_manager.files_info[element['url']].mime),
                    'pages'     : upload_manager.files_info[element['url']].pages or 1,
                }
                if at is None:
                    am.append(asset)
                else:
                    am.insert(at, asset)
                    at += 1
            else:
                invalid.append(element)
        # Same reason as add_url(): a newly added enabled asset must be able to
        # wake a playlist that was parked with nothing to show.
        am.revalidate_current()
        am.save()
        if invalid:
            return WSResponse(error='Invalid elements', extra=invalid)
        return None

    # noinspection PyTypeHints
    @UserPerms.requires.scheduler
    async def edit_asset(self,
             uuid: str,
             playlist_id: Optional[str] = None,
             name: Optional[str] = None,
             url: Optional[str] = None,
             duration: Optional[Union[int, float]] = None,
             fit: Optional[FitEnum] = None,
             bg_color: Optional[Color] = None,
             ena_date: Optional[FutureDatetime] = None,
             dis_date: Optional[FutureDatetime] = None,
             enabled: Optional[bool] = None,
             volume: Optional[float] = None,
             muted: Optional[bool] = None,
             zoom: Optional[float] = None,
             allow_pinch_zoom: Optional[bool] = None):
        am = playlists_manager.get(playlist_id)
        asset = am[uuid]
        view_changed = False                    # what the window shows of the asset: not its name, dates or duration

        if name is not None and asset.name != name:
            asset.name = name
        if url is not None and asset.url != url:
            asset.url = url
            view_changed = True
            # Re-derive from the upload manager when the file is known;
            # otherwise leave it undefined on purpose, which tells the viewer
            # to probe the URL and choose the container itself.
            filename = url.removeprefix('file:')
            info = upload_manager.files_info.get(filename) if url.startswith('file:') else None
            # The probe is blocking network I/O (up to 10 s): in a thread, or every client's websocket stalls with it
            asset.media_type = info.mime if info is not None else await asyncio.to_thread(probe_media_type, url)
        if duration is not None and asset.duration != duration:
            asset.update_duration(duration)
        if fit is not None and asset.fit != fit:
            asset.fit = fit
            view_changed = True
        if bg_color is not None and asset.bg_color != bg_color:
            asset.bg_color = bg_color
            view_changed = True
        if ena_date is not None and asset.ena_date != ena_date:
            asset.ena_date = ena_date
        if dis_date is not None and asset.dis_date != dis_date:
            asset.dis_date = dis_date
        audio_changed = False
        if volume is not None and asset.volume != volume:
            asset.volume = volume
            audio_changed = True
        if muted is not None and asset.muted != muted:
            asset.muted = muted
            audio_changed = True
        if zoom is not None and asset.zoom != zoom:
            asset.zoom = zoom
            view_changed = True
        if allow_pinch_zoom is not None and asset.allow_pinch_zoom != allow_pinch_zoom:
            asset.allow_pinch_zoom = allow_pinch_zoom
            view_changed = True
        if enabled is not None and asset.enabled != enabled:
            asset.enabled = enabled
            # Enabling or disabling changes what should be on screen right now,
            # and the playback loop cannot notice a flag on its own.
            am.revalidate_current()
        am.save()
        if view_changed:
            # The window on screen follows the new fit, background, zoom or address now, not at its next showing
            try:
                from webview.controller import WebviewManager
                WebviewManager.get_instance().asset_view_changed(am.playlist_id, asset)
            except RuntimeError:
                pass
        if audio_changed:
            # What is playing follows the new volume/mute now, not at its next showing
            try:
                from webview.controller import WebviewManager
                WebviewManager.get_instance().asset_audio_changed(am.playlist_id, asset)
            except RuntimeError:
                pass

    @UserPerms.requires.scheduler
    def current(self, playlist_id: Optional[str] = None):
        am = playlists_manager.get(playlist_id)
        if am.count_enabled():
            return WSBroadcast(playlist_id=am.playlist_id,
                               current=am.current.model_dump(mode='json'))
        return None

    @UserPerms.requires.scheduler
    def delete_asset(self, uuid: str, playlist_id: Optional[str] = None):
        am = playlists_manager.get(playlist_id)
        del am[uuid]
        # Deleting what was playing, or the last enabled asset, has to move the
        # playlist on rather than leave it pointing at something that is gone.
        am.revalidate_current()
        am.save()

    @UserPerms.requires.scheduler
    def delete_files(self, files: list[str]):
        for file in files:
            upload_manager.remove(file)
        playlists_manager.default.save()

    @UserPerms.requires.scheduler
    def goto_asset(self, index: Union[None, int, str] = None, playlist_id: Optional[str] = None):
        playlists_manager.get(playlist_id).goto_a(index)

    @UserPerms.requires.scheduler
    async def reload_pages(self, playlist_id: str):
        """Reloads the web page that every viewer pane playing this playlist shows; answers how many panes were asked."""
        try:
            playlists_manager.get(playlist_id)
            from webview.controller import WebviewManager
            count = await WebviewManager.get_instance().reload_pages(playlist_id)
        except (KeyError, RuntimeError) as e:
            return WSResponse(error=str(e), count=0)
        return WSResponse(playlist_id=playlist_id, count=count)

    @UserPerms.requires.scheduler
    def previous_asset(self, playlist_id: Optional[str] = None):
        playlists_manager.get(playlist_id).prev_a()

    @UserPerms.requires.scheduler
    def next_asset(self, playlist_id: Optional[str] = None):
        playlists_manager.get(playlist_id).next_a()

    @UserPerms.requires.scheduler
    def reorder_assets(self, from_i: int, to_i: int, playlist_id: Optional[str] = None):
        am = playlists_manager.get(playlist_id)
        am.move(from_i, to_i)
        am.save()

    @UserPerms.requires.scheduler
    def default_duration(self, playlist_id: Optional[str] = None):
        """Seconds an asset without an intrinsic duration is shown for."""
        am = playlists_manager.get(playlist_id)
        return WSBroadcast(playlist_id=am.playlist_id, duration=am.default_duration)

    @UserPerms.requires.scheduler
    def set_default_duration(self, duration: int, playlist_id: Optional[str] = None):
        am = playlists_manager.get(playlist_id)
        am.default_duration = duration
        am.save()
        return self.default_duration(playlist_id)
