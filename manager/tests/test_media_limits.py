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


def test_pi_boards_recommend_h264_and_refuse_no_codec():
    for board in ('pi3', 'pi4', 'pi5'):
        rules = ml.limits(board)
        assert rules['fail'] == []
        assert rules['recommended']['codec'] == 'h264'


def test_measured_limits_of_the_native_viewer():
    steps = lambda board, codec: {(s['pixels'], s['fps']) for s in ml.limits(board)['ok'][codec]}
    assert (ml.PX_1080P, 50) in steps('pi3', 'h264') and (ml.PX_1080P, 60) not in steps('pi3', 'h264')
    assert steps('pi3', 'hevc') == {(ml.PX_720P, 30)}
    assert steps('pi4', 'hevc') == {(ml.PX_2160P, 30), (ml.PX_1080P, 60)}
    assert steps('pi4', 'h264') == {(ml.PX_1080P, 60)}
    assert (ml.PX_2160P, 30) in steps('pi5', 'h264') and (ml.PX_1080P, 60) in steps('pi5', 'h264')
    assert steps('pi5', 'hevc') == {(ml.PX_1080P, 60)}


def test_a_big_output_tightens_pi4_and_pi5_only():
    assert ml.limits('pi4', 3840 * 2160)['ok']['h264'] == []
    assert ml.limits('pi5', 3840 * 2160)['ok']['h264'] == [{'pixels': ml.PX_1080P, 'fps': 30}]
    assert {'pixels': ml.PX_1080P, 'fps': 60} in ml.limits('pi5', 1920 * 1080)['ok']['h264']
    assert ml.limits('pi3', 3840 * 2160) == ml.limits('pi3')
