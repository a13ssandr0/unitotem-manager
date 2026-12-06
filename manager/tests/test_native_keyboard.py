"""Native viewer on-screen keyboard logic: layouts from webui/src/keyboard, taps, shift and caps lock, pages, digit pad,
long-press entries and hints, and the QML object. Runs on the real layout data of the web keyboard."""
import glob
import json
import os

import pytest

pytest.importorskip('PySide6')

from unitotem_viewer.native import keyboard as kb  # noqa: E402

DATA = kb.keyboard_dir()
pytestmark = pytest.mark.skipif(DATA is None, reason='layout data (webui/src/keyboard) not found')


def labels(logic, row=None):
    rows = logic.rows()
    return [k['label'] for k in (rows[row] if row is not None else [k for r in rows for k in r])]


def fn_id(logic, fn):
    """The id of the first key with this function (shift, sym1...), on the page on show."""
    return next(k['id'] for r in logic.rows() for k in r if k['fn'] == fn)


def key_id(logic, label, *, row=None):
    """The id of the first key with this label (on the given row index, if any)."""
    rows = logic.rows() if row is None else [logic.rows()[row]]
    return next(k['id'] for r in rows for k in r if k['label'] == label)


@pytest.fixture
def logic():
    return kb.KeyboardLogic(DATA)


def test_keyboard_dir_env_wins(monkeypatch, tmp_path):
    monkeypatch.setenv('UNITOTEM_KEYBOARD_DIR', str(tmp_path))
    assert kb.keyboard_dir() == tmp_path


def test_keyboard_dir_source_tree(monkeypatch):
    monkeypatch.delenv('UNITOTEM_KEYBOARD_DIR', raising=False)
    found = kb.keyboard_dir()
    assert found is not None and found.name == 'keyboard' and found.parent.name == 'src'
    assert (found / 'index.json').is_file()


def test_letters_page_en_us(logic):
    logic.set_layout('en-US')
    assert logic.loaded_id == 'en-US'
    row = labels(logic, 1)
    assert row[:10] == ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p']


def test_italian_letters_and_widths(logic):
    logic.set_layout('it')
    assert logic.loaded_id == 'it'
    rows = logic.rows()
    assert len(rows) == 5                               # number row, three letter rows, bottom row
    for row in rows:
        assert abs(sum(k['weight'] for k in row) - 786) < 0.1
    assert [k['label'] for k in rows[1][:10]] == ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p']
    space = next(k for r in rows for k in r if k['fn'] == 'space')
    assert space['label'] == ' ' and space['weight'] > 300
    assert [k['fn'] for k in rows[4][-2:]] == ['left', 'right']


def test_every_layout_row_is_786_wide(logic):
    ids = [entry['id'] for entry in json.load(open(os.path.join(DATA, 'index.json'), encoding='utf-8'))]
    assert len(ids) == 76
    for layout in ids:
        logic.set_layout(layout)
        assert logic.loaded_id == layout, layout
        for mode in ('', 'caps', 'shift', 'sym1', 'sym2'):
            logic.page, logic.shift, logic.caps = 'letters', mode == 'shift', mode == 'caps'
            if mode in ('sym1', 'sym2'):
                logic.page = mode
            for row in logic.rows():
                assert abs(sum(k['weight'] for k in row) - 786) < 0.1, (layout, mode)


def test_shift_and_double_tap_caps_lock(logic):
    logic.set_layout('it')
    e = key_id(logic, 'e')
    shift = fn_id(logic, 'shift')
    assert logic.tap(shift, now=10.0) == []
    assert logic.shift and not logic.caps
    assert next(k for r in logic.rows() for k in r if k['fn'] == 'shift')['on'] is True
    assert logic.tap(e, now=11.0) == [('text', 'E')]
    assert not logic.shift                              # one character: shift off
    logic.tap(shift, now=20.0)
    logic.tap(shift, now=20.3)                          # within 400 ms: caps lock
    assert logic.caps and not logic.shift
    assert logic.tap(e, now=21.0) == [('text', 'E')]
    assert logic.caps                                   # caps stays on
    logic.tap(shift, now=22.0)                          # a tap turns caps off
    assert not logic.caps and not logic.shift
    assert logic.tap(e, now=23.0) == [('text', 'e')]


def test_shift_pairs_far_apart_do_not_lock(logic):
    logic.set_layout('en-US')
    shift = fn_id(logic, 'shift')
    logic.tap(shift, now=1.0)
    logic.tap(shift, now=1.5)                           # 500 ms: a new single shift, toggled off
    assert not logic.shift and not logic.caps


def test_backspace_and_space_reset_shift(logic):
    logic.set_layout('en-US')
    shift = fn_id(logic, 'shift')
    bksp = fn_id(logic, 'bksp')
    logic.tap(shift, now=1.0)
    assert logic.tap(bksp) == [('key', 'Backspace')]
    assert not logic.shift


def test_special_keys_and_space(logic):
    logic.set_layout('it')
    assert logic.tap(fn_id(logic, 'enter')) == [('key', 'Enter')]
    assert logic.tap(fn_id(logic, 'left')) == [('key', 'ArrowLeft')]
    assert logic.tap(fn_id(logic, 'right')) == [('key', 'ArrowRight')]
    assert logic.tap(fn_id(logic, 'space')) == [('text', ' ')]
    assert logic.tap(fn_id(logic, 'bksp')) == [('key', 'Backspace')]
    # the Tab key is in one of the en-US variants (not in the default QWERTY page)
    variants = [v for e in json.load(open(os.path.join(DATA, 'index.json'), encoding='utf-8')) if e['id'] == 'en-US'
                for v in e['variants']]
    tab_variant = next(v for v in variants if any(k['fn'] == 'tab' for r in
                       (logic.set_layout(f'en-US/{v}') or logic.rows()) for k in r))
    assert logic.tap(fn_id(logic, 'tab')) == [('key', 'Tab')], tab_variant


def test_symbol_pages_and_return(logic):
    logic.set_layout('it')
    sym1 = fn_id(logic, 'sym1')
    assert logic.tap(sym1) == []
    assert logic.page == 'sym1' and logic.layout_name == 'sym1'
    assert '€' in labels(logic) and logic.layout_name == 'sym1'
    sym2 = fn_id(logic, 'sym2')
    assert logic.tap(sym2) == []
    assert logic.page == 'sym2'
    abc = fn_id(logic, 'abc')
    assert logic.tap(abc) == []
    assert logic.page == 'letters'


def test_symbol_page_bottom_row_has_digit_pad_key_and_arrows(logic):
    logic.set_layout('it')
    logic.page = 'sym1'
    bottom = logic.rows()[3]
    fns = [k['fn'] for k in bottom]
    assert fns[fns.index('abc') + 1] == 'numpad'
    assert fns[-2:] == ['left', 'right']


def test_numeric_pad_and_manual_numeric(logic):
    logic.set_layout('it')
    logic.page = 'sym1'
    logic.page = 'sym1'
    numpad = fn_id(logic, 'numpad')
    assert logic.tap(numpad) == []
    assert logic.numeric and logic.manual_numeric and logic.page == 'sym1'
    rows = logic.rows()
    assert [[k['label'] for k in r] for r in rows] == [['1', '2', '3'], ['4', '5', '6'], ['7', '8', '9'], ['ABC', '0', '⌫', '⏎']]
    assert all(k['weight'] == 1.0 for r in rows for k in r)
    assert all(k['alts'] == [] and k['hint'] == '' for r in rows for k in r)
    assert logic.tap(rows[3][0]['id']) == []
    assert not logic.numeric and not logic.manual_numeric and logic.page == 'letters'


def test_number_and_tel_fields(logic):
    logic.set_layout('en-US')
    logic.focus_kind('number')
    assert logic.numeric and not logic.manual_numeric
    rows = logic.rows()
    assert [[k['label'] for k in r] for r in rows][0] == ['1', '2', '3']
    assert [k['label'] for k in rows[3]] == ['⌫', '0', '⏎']
    assert logic.tap(rows[0][0]['id']) == [('text', '1')]
    logic.focus_kind('tel')
    assert logic.numeric
    logic.focus_kind('text')
    assert not logic.numeric
    logic.focus_kind('tel')
    logic.reset()
    assert logic.numeric and logic.page == 'letters'
    logic.focus_kind('password')
    logic.reset()
    assert not logic.numeric


def test_manual_digit_pad_survives_number_focus(logic):
    logic.set_layout('it')
    logic.page = 'sym1'
    logic.tap(fn_id(logic, 'numpad'))
    logic.focus_kind('number')
    assert logic.numeric and logic.manual_numeric
    logic.focus_kind('text')
    assert not logic.numeric and not logic.manual_numeric


def test_alts_and_hints_of_e_in_italian(logic):
    logic.set_layout('it')
    e = next(k for k in logic.rows()[1] if k['label'] == 'e')
    assert [a['label'] for a in e['alts']] == ['3', 'è', 'é', 'ê', 'ë', 'ę', 'ė', 'ē']
    assert e['hint'] == '3'
    assert logic.tap_alt(e['id'], 1) == [('text', 'è')]
    assert logic.tap_alt(e['id'], 99) == []
    assert logic.tap_alt(e['id'], -1) == []
    q = next(k for k in logic.rows()[1] if k['label'] == 'q')
    assert q['hint'] == '1'                             # a letter with a symbol gets the hint
    assert next(k for k in logic.rows()[2] if k['label'] == 'a')['hint'] == ''  # no symbol on the first alternative


def test_shift_alts_are_capitals(logic):
    logic.set_layout('it')
    shift = fn_id(logic, 'shift')
    logic.tap(shift, now=1.0)
    e = next(k for k in logic.rows()[1] if k['label'] == 'E')
    assert [a['label'] for a in e['alts']][1:3] == ['È', 'É']
    assert logic.tap_alt(e['id'], 1) == [('text', 'È')]
    assert not logic.shift                              # shift reset after the alternative


def test_symbol_page_hints_show_first_variant(logic):
    logic.set_layout('it')
    logic.page = 'sym1'
    hinted = [k for r in logic.rows() for k in r if k['hint']]
    assert hinted and all(k['hint'] == k['alts'][0]['label'] for k in hinted)


def test_unknown_language_falls_back_to_en_us(logic):
    logic.set_layout('xx-YY')
    assert logic.loaded_id == 'en-US'
    logic.set_layout('../../etc/passwd')
    assert logic.loaded_id == 'en-US'
    logic.set_layout(None)
    assert logic.loaded_id == 'en-US'


@pytest.mark.parametrize('layout_id, expected', [
    ('it', ('it', None)),
    ('pt-BR', ('pt-BR', None)),
    ('de/de_neo2', ('de', 'de_neo2')),
    ('bg/bulgarian_bds', ('bg', 'bulgarian_bds')),
    ('english', ('en-US', None)),
    ('brazilian', ('pt-BR', None)),
    ('italian', ('it', None)),
    ('', None),
    (None, None),
    ('a b', None),
])
def test_parse_layout_id(layout_id, expected):
    assert kb.parse_layout_id(layout_id) == expected


def test_legacy_name_and_variant_loading(logic):
    logic.set_layout('brazilian')
    assert logic.loaded_id == 'pt-BR'
    logic.set_layout('de/de_neo2')                      # no such variant: the language's first one (qwertz)
    assert logic.loaded_id == 'de'
    assert labels(logic, 1)[:3] == ['q', 'w', 'e'] and 'z' in labels(logic, 1)  # the German QWERTZ row


def test_unknown_ids_do_nothing(logic):
    logic.set_layout('it')
    before = (logic.page, logic.shift, logic.caps, logic.numeric, logic.rows())
    for bad in ('', 'nope', 'r99c99', None, 42, 'r1c1 ', 'R1C1'):
        assert logic.tap(bad) == []
        assert logic.tap_alt(bad, 0) == []
    assert (logic.page, logic.shift, logic.caps, logic.numeric, logic.rows()) == before


def test_numbers_as_text_keys_only_type_once(logic):
    logic.set_layout('en-US')
    assert logic.tap(key_id(logic, 'q', row=1)) == [('text', 'q')]


def test_missing_directory_gives_no_rows(tmp_path):
    empty = kb.KeyboardLogic(tmp_path)
    assert empty.loaded_id is None and empty.rows() == []
    assert empty.tap('r1c1') == []


def test_every_layout_file_is_indexed():
    index = {entry['id'] for entry in json.load(open(os.path.join(DATA, 'index.json'), encoding='utf-8'))}
    files = {os.path.basename(p)[:-5] for p in glob.glob(os.path.join(DATA, 'layouts', '*.json'))}
    assert index == files


def test_model_state_signals_and_slots(qtbot_free=None):
    from PySide6.QtCore import QCoreApplication
    QCoreApplication.instance() or QCoreApplication([])
    model = kb.KeyboardModel(directory=DATA)
    seen = {'rows': 0, 'text': [], 'key': [], 'numeric': 0, 'page': 0}
    model.rowsChanged.connect(lambda: seen.__setitem__('rows', seen['rows'] + 1))
    model.text.connect(seen['text'].append)
    model.key.connect(seen['key'].append)
    model.numericChanged.connect(lambda: seen.__setitem__('numeric', seen['numeric'] + 1))
    model.pageChanged.connect(lambda: seen.__setitem__('page', seen['page'] + 1))
    model.layoutId = 'it'
    assert model.layoutId == 'it'
    assert seen['rows'] >= 1
    rows = model.rows
    assert rows and rows[1][2]['label'] == 'e'
    e = rows[1][2]['id']
    model.tap(e)
    assert seen['text'] == ['e']
    model.focusKind('number')
    assert model.numeric and seen['numeric'] == 1
    model.reset()                                       # the field is still a number field: digits stay
    assert model.numeric and seen['numeric'] == 1
    model.focusKind('text')
    assert not model.numeric and seen['numeric'] == 2
    model.tapAlt(e, 0)
    assert seen['text'][-1] == '3'
    model.tap(next(k['id'] for r in model.rows for k in r if k['fn'] == 'bksp'))
    assert seen['key'] == ['Backspace']
    sym = next(k['id'] for r in model.rows for k in r if k['fn'] == 'sym1')
    model.tap(sym)
    assert model.page == 'sym1' and seen['page'] == 1
    model.tap('missing')
    assert seen['text'][-1] == '3' and len(seen['text']) == 2
