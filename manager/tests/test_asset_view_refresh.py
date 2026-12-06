"""An edit of what the window shows of the asset on screen (fit, background, zoom, pinch, address) reaches every pane at once."""
import asyncio

from test_layout_controller import FakePlaylist, VIEWER, make_manager, settle
from utils.models.assets import FitEnum


def test_view_edit_of_the_current_asset_shows_it_again_on_every_pane(tmp_path, monkeypatch):
    async def run():
        mgr, ws = make_manager(tmp_path, monkeypatch)
        await settle()                          # the idle page shown at connect time is not what is tested
        loop = mgr._loops['A']
        loop.assigned_webviews = {(VIEWER, 0, 0)}
        asset = loop.playlist.current
        ws.sent.clear()
        asset.fit = FitEnum.cover
        mgr.asset_view_changed('A', asset)
        await settle()
        shows = ws.shows()
        assert len(shows) == 1
        assert shows[0]['fit'] == int(FitEnum.cover)
        assert shows[0]['src'] == asset.url
    asyncio.run(run())


def test_view_edit_of_another_asset_does_not_touch_the_screen(tmp_path, monkeypatch):
    async def run():
        mgr, ws = make_manager(tmp_path, monkeypatch)
        await settle()                          # the idle page shown at connect time is not what is tested
        loop = mgr._loops['A']
        loop.assigned_webviews = {(VIEWER, 0, 0)}
        other = FakePlaylist('Z').current
        ws.sent.clear()
        mgr.asset_view_changed('A', other)
        await settle()
        assert ws.shows() == []
    asyncio.run(run())
