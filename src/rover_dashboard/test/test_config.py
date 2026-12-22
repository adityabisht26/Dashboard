"""The rover's settings (config.py): the package's rover.yaml, a file of one's own over it, and what a browser
may change while the rover runs."""
import pytest

from rover_dashboard import config, protocol


def test_the_packaged_file_holds_every_setting_and_is_usable_as_it_is():
    cfg = config.load()
    assert cfg['link.port'] == 5500 and cfg['mode'] == 'TELEOP'
    assert all(name in cfg for name in config.SETTINGS)                 # what a browser may set has a value
    assert all('rate.' + stream in cfg for stream in config.TELEMETRY)  # every telemetry stream has its rate
    assert all('camera.' + stream in cfg for stream in protocol.VIDEO)  # every tile has its source
    assert set(config.TELEMETRY) | set(protocol.VIDEO) | {'cloud'} >= set(protocol.SWITCHABLE)
    assert config.check(cfg) == []


def test_a_file_of_ones_own_changes_only_the_lines_it_holds(tmp_path):
    own = tmp_path / 'mine.yaml'
    own.write_text("drive_video.kbps: 3000\ncamera.drive_video: '/dev/video6'\ncamera.cam3.size: '640x480'\n")
    cfg = config.load(str(own))
    assert cfg['drive_video.kbps'] == 3000 and cfg['camera.drive_video'] == '/dev/video6'
    assert cfg['cameras.kbps'] == config.load()['cameras.kbps']         # the rest as packaged
    assert config.camera_mode(cfg, 'cam3') == (640, 480, 30)            # one camera's own size
    assert config.camera_mode(cfg, 'drive_video') == (1280, 720, 30)


def test_a_misspelt_or_impossible_setting_stops_the_start_with_its_name(tmp_path):
    own = tmp_path / 'mine.yaml'
    for text, reason in (('drive_video.kpbs: 3000\n', 'unknown setting.*drive_video.kpbs'),
                         ('mode: DRIVING\n', 'mode: "DRIVING"'),
                         ('drive_video.kbps: 5\n', 'drive_video.kbps: 5 is not a number from 100'),
                         ("camera.cam4: 'usb1'\n", 'camera.cam4: "usb1"'),
                         ("camera.size: 'big'\n", 'not a picture size'),
                         ('- a list\n', 'not a list of "name: value"'),
                         ("depth.colour_map: 'rainbow'\n", 'depth.colour_map')):
        own.write_text(text)
        with pytest.raises(ValueError, match=reason):
            config.load(str(own))
    with pytest.raises(OSError):
        config.load(str(tmp_path / 'not_there.yaml'))


def test_a_browser_changes_only_what_it_may_and_only_inside_the_limits():
    cfg = config.load()
    assert config.set_value(cfg, 'drive_video.kbps', 3000.0) == '' and cfg['drive_video.kbps'] == 3000
    assert isinstance(cfg['drive_video.kbps'], int)                     # a whole number stays one
    assert config.set_value(cfg, 'rate.poses', 2) == '' and cfg['rate.poses'] == 2.0
    assert 'from 100 to 20000' in config.set_value(cfg, 'drive_video.kbps', 50)
    assert 'cannot be set from the browser' in config.set_value(cfg, 'link.port', 80)
    assert 'not a number' in config.set_value(cfg, 'jpeg.quality', True)
    assert cfg['drive_video.kbps'] == 3000 and cfg['link.port'] == 5500
    assert all(name in config.SETTINGS for name in config.VIDEO_SETTINGS)
