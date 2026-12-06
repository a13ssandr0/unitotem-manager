"""Native ticker: the logic of webui/src/ticker-core.js ported to Python, with the same vectors as
webui/tests/ticker-core.test.mjs; and the page plan and renderer of the native viewer."""
import os
import time
from datetime import datetime, timezone

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unitotem_viewer.native import ticker as T  # noqa: E402


@pytest.fixture
def tz(monkeypatch):
    def set_tz(name):
        monkeypatch.setenv('TZ', name)
        time.tzset()
    yield set_tz
    monkeypatch.undo()
    time.tzset()


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc).timestamp()


def ms(*a):
    return utc(*a) * 1000


def item(**over):
    return {'time': utc(2026, 10, 5, 8, 5, 9), 'source': 'ANSA', 'title': 'Hello world', 'summary': 'Sum',
            'link': 'http://x/1', **over}


def out(tpl, it=None, locale='en-GB'):
    p = T.parse_template(tpl)
    assert p.error is None, p.error
    return T.plain_text(T.render_item(p, it if it is not None else item(), locale))


def seg(tpl, it=None):
    return T.render_item(T.parse_template(tpl), it if it is not None else item(), 'en-GB')


def local(*a):
    return datetime(*a)


# ── time ─────────────────────────────────────────────────────────────────────

def test_ldml_time_patterns(tz):
    tz('UTC')
    d = local(2026, 10, 5, 8, 5, 9)
    f = T.format_time
    assert f(d, 'HH:mm', 'en-GB') == '08:05'
    assert f(d, 'HH:mm:ss', 'en-GB') == '08:05:09'
    assert f(d, 'H:m:s', 'en-GB') == '8:5:9'
    assert f(local(2026, 10, 5, 8, 5), 'hh:mm a', 'en-US') == '08:05 AM'
    assert f(local(2026, 10, 5, 15, 0), 'h:mm a', 'en-US') == '3:00 PM'
    assert f(local(2026, 10, 5, 0, 30), 'hh:mm', 'en-GB') == '12:30'
    assert f(d, 'dd MMM', 'en-GB') == '05 Oct'
    assert f(d, 'dd MMM', 'it-IT') == '05 ott'
    assert f(d, 'd MMMM yyyy', 'en-GB') == '5 October 2026'
    assert f(d, 'dd/MM/yy', 'en-GB') == '05/10/26'
    assert f(d, 'dd/MM HH:mm', 'en-GB') == '05/10 08:05'
    assert f(d, 'EEE', 'en-GB') == 'Mon'
    assert f(d, 'EEEE', 'it-IT') == 'lunedì'
    assert f(d, "HH'h'mm", 'en-GB') == '08h05'
    assert f(d, "'it''s' HH", 'en-GB') == "it's 08"
    assert f(d, '', 'en-GB') == '08:05'


def test_strftime_time_patterns(tz):
    tz('UTC')
    d = local(2026, 10, 5, 8, 5, 9)
    f = T.format_time
    assert f(d, '%H:%M', 'en-GB') == '08:05'
    assert f(d, '%d/%m/%Y %H:%M:%S', 'en-GB') == '05/10/2026 08:05:09'
    assert f(d, '%a %d %b', 'en-GB') == 'Mon 05 Oct'
    assert f(d, '%A %-d %B', 'en-GB') == 'Monday 5 October'
    assert f(d, '%I:%M %p', 'en-US') == '08:05 AM'
    assert f(d, '100%%', 'en-GB') == '100%'
    with pytest.raises(T.MarkupError, match='unsupported strftime'):
        T.compile_time_format('%Q')


def test_time_pattern_errors_and_mm_warning():
    for spec, rx in (('HH:mm X', 'unsupported time field "X"'), ('yyyyy', 'too many'), ("HH 'oops", 'unterminated')):
        with pytest.raises(T.MarkupError, match=rx):
            T.compile_time_format(spec)
    assert T.compile_time_format('HH:mm').warnings == []
    assert T.compile_time_format('dd MMM yyyy').warnings == []
    assert 'MM is the MONTH' in T.compile_time_format('hh:MM').warnings[0]
    assert 'minutes are mm' in T.compile_time_format('HH:MM').warnings[0]
    assert T.compile_time_format("HH 'MM'").warnings == []


def test_time_is_formatted_in_the_device_time_zone(tz):
    t = utc(2026, 7, 1, 22, 30)
    tz('Europe/Rome')
    assert T.format_time(datetime.fromtimestamp(t), 'HH:mm dd/MM', 'en-GB') == '00:30 02/07'
    tz('America/New_York')
    assert T.format_time(datetime.fromtimestamp(t), 'HH:mm dd/MM', 'en-GB') == '18:30 01/07'


# ── template: fields ─────────────────────────────────────────────────────────

def test_fields_and_format_specs(tz):
    tz('UTC')
    cases = [
        ('{title}', 'Hello world'), ('{time:HH:mm} - {title}', '08:05 - Hello world'), ('{source}: {summary}', 'ANSA: Sum'),
        ('{title:.5}', 'Hell…'), ('{title:.1}', 'H'), ('{title:.0}', ''), ('[{source:>8}]', '[    ANSA]'),
        ('[{source:<8}]', '[ANSA    ]'), ('[{source:^8}]', '[  ANSA  ]'), ('[{source:*^9}]', '[**ANSA***]'),
        ('[{source:.3}]', '[AN…]'), ('[{source:>6.3s}]', '[   AN…]'), ('{title!u}', 'HELLO WORLD'),
        ('{title!l}', 'hello world'), ('{title!u:.6}', 'HELLO…'), ('{time!u:dd MMM}', '05 OCT'),
        ('{{literal}} {title}', '{literal} Hello world'),
    ]
    for tpl, want in cases:
        assert out(tpl) == want, tpl
    assert out('{title!t}', item(title='hELLO wORLD of "x"')) == 'Hello World Of "X"'
    assert out('{title!c}', item(title='hello')) == 'Hello'


@pytest.mark.parametrize('tpl,rx', [
    ('{nope}', r'unknown field \{nope\}'), ('{title', 'never closed'), ('title}', 'single "}"'),
    ('{title!x}', 'unknown conversion'), ('{title:abc}', 'invalid format spec'), ('{time:HH:mm X}', 'unsupported time field'),
    ('{title:.9999}', 'too large'), ('', 'empty'), ('   ', 'empty'), ('x' * 501, 'longer than'), ('{}', 'invalid field'),
    ('{title.upper}', 'invalid field'), ('{title[0]}', 'invalid field'),
])
def test_bad_fields_fall_back_to_the_plain_title(tpl, rx):
    p = T.parse_template(tpl)
    assert p.error and __import__('re').search(rx, p.error), (tpl, p.error)
    assert T.plain_text(T.render_item(p, item(), 'en-GB')) == 'Hello world'


def test_template_without_fields_warns():
    assert 'no {field}' in T.parse_template('breaking news').warnings[0]


# ── template: Rich markup ────────────────────────────────────────────────────

def st(segments):
    return [(s.text, s.style) for s in segments]


def test_rich_styles_and_colours():
    assert st(seg('[bold red]{title}[/]')) == [('Hello world', {'bold': True, 'color': 'red'})]
    s = seg('[b]a[/b][i]b[/i][u]c[/u][s]d[/s][dim]e[/dim]')
    assert [next(iter(x.style)) for x in s] == ['bold', 'italic', 'underline', 'strike', 'dim']
    assert seg('[on blue]x[/]')[0].style == {'bg': 'blue'}
    assert seg('[white on #112233]x')[0].style == {'color': 'white', 'bg': '#112233'}   # unclosed tags close at the end
    s = seg('[#ff8800]x[/][rgb(1,2,3)]y[/][bright_green]z[/][color(9)]w[/][color(196)]v[/]')
    assert [x.style['color'] for x in s] == ['#ff8800', 'rgb(1,2,3)', '#00ff00', '#ff0000', 'rgb(255,0,0)']
    s = seg('[bold]a[not bold]b[/not bold]c[/bold]')
    assert [bool(x.style.get('bold')) for x in s] == [True, False, True]


def test_text_of_the_same_style_is_one_segment():
    assert [x.text for x in seg('[on red] {source} - {title} [/]')] == [' ANSA - Hello world ']
    assert len(seg('a{title}b')) == 1
    assert len(seg('a[b]{title}[/b]b')) == 3


def test_nesting_and_closing():
    s = seg('[bold]a[red]b[/red]c[/bold]d')
    assert [x.style for x in s] == [{'bold': True}, {'bold': True, 'color': 'red'}, {'bold': True}, {}]
    s = seg('[bold]a[red]b[/bold]c[/red]d')
    assert [x.style for x in s] == [{'bold': True}, {'bold': True, 'color': 'red'}, {'color': 'red'}, {}]
    s = seg('[b]x[/bold]y')
    assert [x.style for x in s] == [{'bold': True}, {}]
    s = seg('[red]a[blue]b[/]c[/]d')
    assert [x.style.get('color') for x in s] == ['red', 'blue', 'red', None]


@pytest.mark.parametrize('tpl,rx', [
    ('[/]x', 'nothing is open'), ('[bold]x[/italic]', 'does not match'), ('[nonsense]x', 'unknown style or colour "nonsense"'),
    ('[on nonsense]x', 'unknown background colour'), ('[not]x', '"not" must be followed'),
    ('[link=http://x]x[/link]', 'not supported'), ('[@click=go]x', 'not supported'), ('[#12]x', 'unknown style or colour'),
    ('[rgb(300,0,0)]x', 'unknown style'), ('[red; background:url(x)]x', 'unknown style or colour'),
])
def test_markup_errors(tpl, rx):
    import re
    assert re.search(rx, T.parse_template(tpl).error or ''), tpl


def test_brackets_that_are_not_tags_stay_text():
    assert out('[1] {title} [ ] [ok') == '[1] Hello world [ ] [ok'
    assert out('a [ b ]') == 'a [ b ]'


def test_backslash_escapes_a_tag():
    assert out('\\[bold]{title}') == '[bold]Hello world'
    assert out('\\\\[bold]x[/]') == '\\x'
    assert out('a\\b {title}') == 'a\\b Hello world'
    assert out('\\\\\\[bold]x') == '\\[bold]x'


# ── feed text is data, never markup ──────────────────────────────────────────

def test_markup_fields_and_braces_in_a_headline_are_shown_as_they_are():
    hostile = item(title='[bold red]PWNED[/] {source} {{x}} \\[ [/]', source='[on red]S[/]', summary='{title}')
    s = seg('[green]{title}|{source}|{summary}[/]', hostile)
    assert T.plain_text(s) == '[bold red]PWNED[/] {source} {{x}} \\[ [/]|[on red]S[/]|{title}'
    assert all(x.style.get('color') == 'green' and not x.style.get('bold') and not x.style.get('bg') for x in s)


def test_fields_are_capped_and_missing_ones_are_empty():
    assert len(out('{title}', item(title='x' * 5000))) == 1000
    assert out('[{summary}][{link}]', {'time': 0, 'title': 't', 'source': 's'}) == '[][]'
    assert out('{time:HH}-{title}', {'title': 't'}) == '-t'


def test_colours_are_validated():
    for bad in ('red;color:blue', 'url(x)', 'expression(1)', '#ggg', 'var(--x)', 'rgb(1,2)', '', 'RED); x('):
        assert T.parse_color(bad) is None, bad
    assert T.parse_color('Red') == 'red'
    assert T.parse_color('#ABC') == '#abc'
    assert T.parse_color('bright_white') == '#ffffff'


@pytest.mark.parametrize('css,want', [
    ('#fff', (255, 255, 255, 1.0)), ('#FFAA00', (255, 170, 0, 1.0)), ('#ff880080', (255, 136, 0, 128 / 255)),
    ('rgb(255,255,255)', (255, 255, 255, 1.0)), ('rgba(0,0,0,0.85)', (0, 0, 0, 0.85)), ('rgb(1 2 3 / 50%)', (1, 2, 3, 0.5)),
    ('hsl(120, 50%, 50%)', (64, 191, 64, 1.0)), ('red', (255, 0, 0, 1.0)), ('RebeccaPurple', (102, 51, 153, 1.0)),
    ('transparent', (0, 0, 0, 0.0)), ('url(x)', (0, 0, 0, 0.0)),
])
def test_css_rgba(css, want):
    got = T.css_rgba(css)
    assert got[:3] == want[:3] and got[3] == pytest.approx(want[3])


# ── selection ────────────────────────────────────────────────────────────────

def at(*a):
    return utc(*a)


def test_selection_by_count():
    items = [{'time': t, 'title': str(t)} for t in (1, 5, 3, 4, 2)]
    assert [i['time'] for i in T.select_items(items, {'mode': 'count', 'count': 3}, 0)] == [5, 4, 3]
    assert len(T.select_items(items, {'mode': 'count', 'count': 100}, 0)) == 5
    assert len(T.select_items(items, {'mode': 'count', 'count': 0}, 0)) == 0
    assert len(T.select_items([], {'mode': 'count', 'count': 3}, 0)) == 0
    assert len(T.select_items(items, None, 0)) == 0


def test_selection_by_range():
    now = ms(2026, 10, 5, 12)
    items = [{'time': t} for t in (at(2026, 10, 5, 11, 59), at(2026, 10, 5, 10), at(2026, 10, 5, 9, 59, 59), at(2026, 10, 4, 12))]
    assert len(T.select_items(items, {'mode': 'range', 'seconds': 7200}, now)) == 2
    assert len(T.select_items(items, {'mode': 'range', 'seconds': 7201}, now)) == 3
    assert len(T.select_items(items, {'mode': 'range', 'seconds': 2 * 86400}, now)) == 4
    assert len(T.select_items(items, {'mode': 'range', 'seconds': 60}, now)) == 1


def test_selection_of_today_around_midnight(tz):
    tz('Europe/Rome')
    items = [{'time': t} for t in (at(2026, 10, 4, 21, 59, 59), at(2026, 10, 4, 22), at(2026, 10, 5, 10))]
    assert T.start_of_day(ms(2026, 10, 5, 10)) == ms(2026, 10, 4, 22)
    assert len(T.select_items(items, {'mode': 'today'}, ms(2026, 10, 5, 10))) == 2
    early = [{'time': at(2026, 10, 3, 21, 59, 59)}, {'time': at(2026, 10, 3, 22)}]
    assert len(T.select_items(early, {'mode': 'today'}, ms(2026, 10, 4, 21, 59, 59))) == 1
    assert len(T.select_items(early, {'mode': 'today'}, ms(2026, 10, 4, 22))) == 0


def test_selection_of_today_on_the_days_the_clock_changes(tz):
    tz('Europe/Rome')
    assert T.start_of_day(ms(2026, 3, 29, 12)) == ms(2026, 3, 28, 23)
    assert T.start_of_day(ms(2026, 10, 25, 12)) == ms(2026, 10, 24, 22)
    assert T.start_of_day(ms(2026, 10, 26, 12)) == ms(2026, 10, 25, 23)
    items = [{'time': at(2026, 10, 24, 22, 30)}, {'time': at(2026, 10, 24, 21, 30)}]
    assert len(T.select_items(items, {'mode': 'today'}, ms(2026, 10, 25, 9))) == 1
    tz('Asia/Beirut')
    mid = T.start_of_day(ms(2026, 3, 29, 12))
    assert datetime.fromtimestamp(mid / 1000).hour <= 1 and ms(2026, 3, 28, 12) < mid <= ms(2026, 3, 29, 12)
    tz('Europe/Rome')
    now = ms(2026, 3, 29, 10)
    it2 = [{'time': (now - 86400000 + 1000) / 1000}, {'time': (now - 86400000 - 1000) / 1000}]
    assert len(T.select_items(it2, {'mode': 'range', 'seconds': 86400}, now)) == 1


def test_items_in_the_future_are_still_shown():
    assert len(T.select_items([{'time': 5000}], {'mode': 'range', 'seconds': 60}, 1000 * 1000)) == 1


def test_next_expiry_is_one_timestamp(tz):
    tz('Europe/Rome')
    now = ms(2026, 10, 5, 10)
    assert T.next_expiry([], {'mode': 'count', 'count': 5}, now) is None
    assert T.next_expiry([], {'mode': 'today'}, now) == ms(2026, 10, 5, 22)
    items = [{'time': now / 1000 - 600}, {'time': now / 1000 - 100}, {'time': now / 1000 - 5000}]
    assert T.next_expiry(items, {'mode': 'range', 'seconds': 3600}, now) == now - 600000 + 3600000
    assert T.next_expiry([{'time': 1}], {'mode': 'range', 'seconds': 3600}, now) is None


# ── recycler support and geometry ────────────────────────────────────────────

def test_resume_index():
    lst = [{'time': n, 'source': 's', 'title': f't{n}'} for n in (1, 2, 3, 4)]
    assert T.resume_index(lst, T.item_key(lst[1])) == 2
    assert T.resume_index(lst, T.item_key(lst[3])) == 0
    assert T.resume_index(lst, T.item_key(lst[1]), 2) == 3
    assert T.resume_index(lst, 'gone') == 0
    assert T.resume_index(lst, None) == 0
    assert T.resume_index([], 'x') == 0
    grown = [{'time': 9, 'source': 's', 'title': 'new'}, *lst]
    assert grown[T.resume_index(grown, T.item_key(lst[1]))]['title'] == 't3'


def test_font_size_and_bar_height():
    assert T.font_px({'font_unit': 'percent', 'font_size': 3}, 1920, 1080) == 32
    assert T.font_px({'font_unit': 'percent', 'font_size': 3}, 1080, 1920) == 32
    assert T.font_px({'font_unit': 'px', 'font_size': 48}, 1920, 1080) == 48
    assert T.font_px({'font_unit': 'percent', 'font_size': 1}, 100, 100) == 6
    assert T.font_px({'font_unit': 'px', 'font_size': 8.5}, 1920, 1080) == 9   # half up like Math.round
    assert T.bar_height({'rows': 2}, 32) > T.bar_height({'rows': 1}, 32) > 32

    def clock(rows, date):
        return {'rows': 1, 'clock': {'enabled': True, 'rows': rows, 'date': date}}
    assert T.bar_height(clock(2, True), 32) == T.bar_height({'rows': 2}, 32)
    assert T.bar_height(clock(2, False), 32) == T.bar_height({'rows': 1}, 32)
    assert T.bar_height(clock(1, True), 32) == T.bar_height({'rows': 1}, 32)
    assert T.effective_rows({'rows': 2, 'clock': {'enabled': True, 'rows': 2, 'date': True}}) == 2


# ── clock text ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('loc,seconds,want', [
    ('en-GB', False, ('08:05', 'Mon 5 Oct')), ('en-GB', True, ('08:05:09', 'Mon 5 Oct')),
    ('it-IT', False, ('08:05', 'lun 5 ott')), ('en-US', False, ('08:05 AM', 'Mon, Oct 5')),
    ('de', False, ('08:05', 'Mo., 5. Okt.')), ('ja', False, ('08:05', '10月5日(月)')),
])
def test_clock_text_follows_the_locale(loc, seconds, want):
    d = datetime(2026, 10, 5, 8, 5, 9)
    assert T.clock_text(d, {'seconds': seconds, 'date': True}, loc) == want


def test_clock_without_date():
    assert T.clock_text(datetime(2026, 10, 5, 20, 5, 9), {'seconds': False, 'date': False}, 'it') == ('20:05', '')


# ── engine: page plan, geometry, sanitising ──────────────────────────────────

@pytest.fixture(scope='module')
def qapp():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


CFG = {'enabled': True, 'rows': 1, 'font_size': 3.0, 'speed': 2.5, 'template': '{title}', 'separator': ' | ',
       'select': {'mode': 'count', 'count': 20, 'seconds': 7200}, 'clock': {'enabled': False}, 'locale': 'en-GB'}
ITEMS = [{'time': 1000 - i, 'source': 's', 'title': f'Headline number {i} with some words', 'summary': '', 'link': ''}
         for i in range(6)]


def engine(qapp, cfg=None, width=1920.0):
    e = T.TickerEngine()
    e.sync = True
    e.nowMs = 2000 * 1000.0
    e.setItems(ITEMS)
    e.setSize(width, 1920.0, 1080.0)
    e.setConfig({**CFG, **(cfg or {})})
    return e


def test_sanitise_clamps_and_refuses_hostile_values():
    c = T.sanitise_config({'enabled': 1, 'speed': 1e9, 'font_size': -4, 'rows': 7, 'color': 'x' * 500, 'separator': 'a\nb' * 30,
                           'select': {'mode': 'evil', 'count': 10 ** 9}, 'locale': 'en_GB; rm', 'position': 'left'})
    assert c['speed'] == 10 and c['font_size'] == 1 and c['rows'] == 1 and len(c['color']) == 64
    assert len(c['separator']) <= 20 and '\n' not in c['separator']
    assert c['select'] == {'mode': 'count', 'count': 500, 'seconds': 7200} and c['locale'] == '' and c['position'] == 'bottom'
    items = T.sanitise_items([{'time': float('nan'), 'title': 'x' * 5000}, 'junk', {'time': True}] + [{}] * 600)
    assert len(items) == 499 and items[0]['time'] is None and len(items[0]['title']) == 1000


def test_geometry_follows_the_page(qapp):
    e = engine(qapp)
    assert e.fontPx == 32 and e.lineHeight == 46 and e.barHeight == 62
    assert e.laneTops == [8] and e.laneWidth == 1920 and e.speedPx == 80
    e2 = engine(qapp, {'clock': {'enabled': True, 'position': 'start', 'date': True, 'rows': 2}, 'rows': 2})
    assert e2.barHeight == T.bar_height({'rows': 2, 'clock': {'enabled': True, 'rows': 2, 'date': True}}, 32)
    assert e2.laneX == e2.clockWidth > 0 and e2.laneWidth == 1920 - e2.clockWidth


def test_pages_follow_each_other_without_a_gap(qapp):
    e = engine(qapp)
    pages = e.lane(0).pages
    assert len(pages) == T.PAGES_AHEAD and pages[0].start == 0
    for a, b in zip(pages, pages[1:]):
        assert b.start == pytest.approx(a.start + a.width)
    assert all(p.width <= T.MAX_PAGE_PX + 2000 and p.tiles for p in pages)
    assert all(t.width() == t.width() for p in pages for t in p.tiles)


def test_pages_are_retired_and_replaced_as_time_passes(qapp):
    e = engine(qapp)
    first = e.lane(0).pages[0]
    e.advance((first.width + 1) / e.speedPx)
    pages = e.lane(0).pages
    assert first not in pages and len(pages) == T.PAGES_AHEAD
    assert pages[0].start == pytest.approx(first.start + first.width)


def test_tiles_are_bounded_and_padded(qapp):
    e = engine(qapp, {'font_size': 15.0})
    for p in e.lane(0).pages:
        for t in p.tiles:
            assert t.width() <= T.TILE_PX + 2 and t.height() == e.lineHeight


def test_bar_takes_no_room_without_headlines_or_clock(qapp):
    e = engine(qapp)
    e.setItems([])
    e.advance(10 ** 6)
    assert e.barHeight == 0
    e.setItems(ITEMS)
    assert e.barHeight == 62


def test_disabled_bar_has_no_height(qapp):
    assert engine(qapp, {'enabled': False}).barHeight == 0


def test_clock_box_fits_its_text_after_a_font_change(qapp):
    clock = {'enabled': True, 'position': 'start', 'date': True, 'rows': 2, 'seconds': True}
    e = engine(qapp, {'clock': clock, 'font_size': 8.0})        # wide first
    wide = e.clockWidth
    e.setConfig({**CFG, 'clock': clock, 'font_size': 3.0})
    narrow = e.clockWidth
    assert narrow < wide * 0.5
    tt, dt = T.clock_text(datetime.fromtimestamp(2000), clock, 'en-GB')
    natural = T.clock_layout(tt, dt, {'clock': clock}, 32)[0]
    assert abs(narrow - natural) < 1      # text plus 0.7 em on each side and the border, nothing more


# ── fonts: bold is the variable font's wght 700, glyphs sit on Skia's quarter-pixel grid ──

def test_bold_asks_the_variable_axis(qapp):
    from PySide6.QtGui import QFont
    if T.family() == T.FALLBACK_FAMILY:
        pytest.skip('the page font file is not available')
    f = T.style_font(QFont(T.family()), True)
    assert f.variableAxisValue(QFont.Tag('wght')) == 700 and not f.bold()
    assert not T.style_font(QFont(T.family()), False).isVariableAxisSet(QFont.Tag('wght'))


def test_bold_advances_match_chrome(qapp):
    """Advances (em/1000) Chrome gives for `font-weight: 700` on the page's font; needs the image's font set (no system
    Noto Sans next to the page's file), e.g. FONTCONFIG_FILE with only the DejaVu directory."""
    from PySide6.QtGui import QFontDatabase
    if QFontDatabase.styles(T.family()) != ['Regular']:
        pytest.skip('a system Noto Sans is installed: bold would come from it, not from the variable font')
    chrome = {'M': 943.4, 'o': 625.5, 'n': 650.4, 'e': 597.2, 'i': 299.3, 'p': 632.3, ':': 281.2, ',': 285.2, 'P': 621.1}
    for ch, want in chrome.items():
        assert T.Shaped(True, ch).advance * 1000 == pytest.approx(want, abs=1.0), ch


def test_glyphs_are_on_the_quarter_pixel_grid(qapp):
    runs = T.Shaped(False, 'Hello world').hinted(32.0, 10.3)
    for gr in runs:
        for pos in gr.positions():
            assert (pos.x() + 10.3) * 4 == pytest.approx(round((pos.x() + 10.3) * 4), abs=1e-6)


def test_decoration_and_background_are_pixel_aligned(qapp):
    runs, width = T.layout_headline(T.parse_template('[u on red]ab[/]'), item(), '', 24.0, 'en-GB')[0], 0
    assert runs[0].pad == pytest.approx(6.0)


# ── keyboard button slot: a fixed span at one end of the bar ─────────────────

def _spans(e):
    """Pixel spans [x0, x1) of the slot, the clock (when on) and the lanes: they tile the bar."""
    spans = [(e.slotX, e.slotX + e.slotWidth)]
    if e.clockOn:
        spans.append((e.clockX, e.clockX + e.clockWidth))
    spans.append((e.laneX, e.laneX + int(round(e.laneWidth))))
    return sorted(s for s in spans if s[1] > s[0])


@pytest.mark.parametrize('width', [1080.0, 1366.0, 1920.0, 2559.0])
@pytest.mark.parametrize('clock_on', [False, True])
@pytest.mark.parametrize('clock_pos', ['start', 'end'])
@pytest.mark.parametrize('side', ['start', 'end'])
@pytest.mark.parametrize('slot', [0, 56])
def test_slot_clock_and_lanes_tile_the_bar(qapp, width, clock_on, clock_pos, side, slot):
    clock = {'enabled': clock_on, 'position': clock_pos, 'date': True, 'rows': 2, 'seconds': False}
    e = engine(qapp, {'clock': clock}, width)
    e.setSlot(slot, side)
    spans = _spans(e)
    assert spans[0][0] == 0 and spans[-1][1] == int(width)
    for a, b in zip(spans, spans[1:]):
        assert a[1] == b[0]
    assert e.slotWidth == slot
    assert e.slotX == (0 if side == 'start' else int(width) - slot)
    if slot:
        edge = spans[0] if side == 'start' else spans[-1]
        assert edge == (e.slotX, e.slotX + slot)


def test_slot_zero_leaves_the_layout_unchanged(qapp):
    for pos in ('start', 'end'):
        clock = {'enabled': True, 'position': pos, 'date': False, 'rows': 1, 'seconds': True}
        a = engine(qapp, {'clock': clock})
        b = engine(qapp, {'clock': clock})
        b.setSlot(56, 'end')
        b.setSlot(0, 'end')
        assert (a.laneX, a.laneWidth, a.clockX, a.clockWidth) == (b.laneX, b.laneWidth, b.clockX, b.clockWidth)
        assert a.slotWidth == 0


def test_slot_shrinks_the_lanes_by_its_width_and_rebuilds_them(qapp):
    e = engine(qapp, {'clock': {'enabled': False}})
    resets = []
    e.lanesReset.connect(lambda: resets.append(1))
    full = e.laneWidth
    e.setSlot(56, 'start')
    assert e.laneX == 56 and e.laneWidth == full - 56 and resets
    n = len(resets)
    e.setSlot(56, 'start')
    assert len(resets) == n                                 # same slot: nothing to do
    e.setSlot(56, 'end')
    assert e.laneX == 0 and e.laneWidth == full - 56


def test_slot_is_sanitised_and_clamped(qapp):
    e = engine(qapp, {'clock': {'enabled': False}}, 100.0)
    e.setSlot(float('nan'), 'end')
    assert e.slotWidth == 0
    e.setSlot(-5, 'start')
    assert e.slotWidth == 0
    e.setSlot(1e9, 'end')
    assert e.slotWidth == 100 and e.laneWidth == 0
    e.setSlot(56, 'bogus')
    assert e.slotX == 0                                      # an unknown side is the start


def test_slot_before_config_applies_at_setup(qapp):
    e = T.TickerEngine()
    e.sync = True
    e.nowMs = 2000 * 1000.0
    e.setSlot(56, 'end')
    e.setItems(ITEMS)
    e.setSize(1920.0, 1920.0, 1080.0)
    e.setConfig({**CFG, 'clock': {'enabled': False}})
    assert e.slotX == 1864 and e.laneWidth == 1864
