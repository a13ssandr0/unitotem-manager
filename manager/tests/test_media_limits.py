from utils.system import media_limits as ml


def _model(tmp_path, text):
    p = tmp_path / 'model'
    p.write_bytes(text.encode() + b'\0')
    return p


def test_board_class_from_the_device_tree(tmp_path):
    assert ml.board_class(_model(tmp_path, 'Raspberry Pi 3 Model B Rev 1.2')) == 'pi3'
    assert ml.board_class(_model(tmp_path, 'Raspberry Pi 4 Model B Rev 1.4')) == 'pi4'
    assert ml.board_class(_model(tmp_path, 'Raspberry Pi 5 Model B Rev 1.0')) == 'pi5'
    assert ml.board_class(_model(tmp_path, 'Raspberry Pi Compute Module 4 Rev 1.1')) == 'pi4'
    assert ml.board_class(_model(tmp_path, 'Some Other Board')) == 'unknown'


def test_board_class_without_a_device_tree_follows_the_architecture(tmp_path):
    assert ml.board_class(tmp_path / 'missing', machine='x86_64') == 'pc'
    assert ml.board_class(tmp_path / 'missing', machine='aarch64') == 'unknown'


def test_pc_and_unknown_have_no_rules():
    for board in ('pc', 'unknown'):
        rules = ml.limits(board)
        assert rules['fail'] == [] and rules['ok'] == {} and rules['recommended'] is None


def test_pi_boards_refuse_hevc_and_recommend_h264():
    for board in ('pi3', 'pi4', 'pi5'):
        rules = ml.limits(board)
        assert rules['fail'] == ['hevc']
        assert rules['recommended']['codec'] == 'h264'


def test_a_big_output_tightens_pi4_and_pi5_only():
    assert ml.limits('pi4', 3840 * 2160)['ok']['h264'] == []
    assert ml.limits('pi5', 3840 * 2160)['ok']['h264'] == [{'pixels': ml.PX_1080P, 'fps': 30}]
    assert ml.limits('pi5', 1920 * 1080)['ok']['h264'][0] == {'pixels': ml.PX_1080P, 'fps': 60}
    assert ml.limits('pi3', 3840 * 2160) == ml.limits('pi3')
