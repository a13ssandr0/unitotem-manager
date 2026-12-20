"""A node starts its local viewer whenever the hook exists and the node has a screen, paired or not."""
from utils.ready import viewer_will_start


def test_viewer_starts_with_hook_and_screen():
    assert viewer_will_start(lambda stop: True, False) is True


def test_no_hook_no_viewer():
    assert viewer_will_start(None, False) is False


def test_no_gui_option_disables_the_viewer():
    assert viewer_will_start(lambda stop: True, True) is False
