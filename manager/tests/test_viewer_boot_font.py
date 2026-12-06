"""The boot page reports its first frame only after its web font is there: the wordmark is text, its ring is plain CSS, and a frame
reported earlier made the viewer drop its splash while the page showed the ring alone."""
from pathlib import Path

PAGE = Path(__file__).parent.parent / 'plugins' / 'unitotem_viewer' / 'static' / 'boot-screen.html'


def test_font_is_preloaded():
    html = PAGE.read_text()
    assert '<link rel="preload" href="NotoSans.ttf" as="font" type="font/ttf" crossorigin>' in html


def test_first_frame_waits_for_the_font_with_a_limit():
    html = PAGE.read_text()
    start = html.index('window.__utFramed = false;')
    block = html[start:html.index('</script>', start)]
    assert "document.fonts.load('1em \"Noto Sans\"')" in block
    assert 'FONT_WAIT_MS' in block and 'setTimeout(resolve, FONT_WAIT_MS)' in block
    assert block.index('document.fonts.load') < block.index("utFrame('{}')")
