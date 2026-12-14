"""The web half against a stand-in for the ROS half: what a browser is sent, what it may ask, and that
AUTONOMOUS refuses every write. Needs FastAPI (skipped without it)."""
import concurrent.futures
import io
import json
import logging
import os
import tempfile
import time
import zipfile

import pytest

from rover_dashboard import cameras, command_gate, protocol, ros_side, streams

try:
    from starlette.testclient import TestClient

    from rover_dashboard import server
except ImportError:
    TestClient = server = None

pytestmark = pytest.mark.skipif(server is None, reason='FastAPI is not installed')


class StandIn:
    """What the web half uses of the ROS half, without ROS."""

    def __init__(self, gate, **changed):
        self.gate = gate
        self.settings = {name: entry[0] for name, entry in ros_side.TABLE.items()}
        self.settings.update(changed)
        self.sources = {'health': streams.Source(), 'numbers': streams.Source()}
        self.sources['health'].put({'components': {}, 'topics': []}, 0.0, time.monotonic())
        self.wanted, self.own, self.remote, self.link_report = [], [], [], None
        self.remote_answer = ''
        self.driven, self.released, self.science = [], [], []
        self.drive_answer, self.release_answer, self.science_answer = '', False, ('', {})
        self.archive = None
        self.camera_asked, self.camera_answer = [], ('', {'file': 'photo_cam3_20261209_101530_123Z.jpg'})

    def feeds(self):
        def build():
            _, item, stamp, _ = self.sources['numbers'].latest
            return None if item is None else (stamp, None, item)
        feeds = {name: ((streams.Source(),), lambda: None) for name in protocol.SWITCHABLE if name != 'photo'}
        feeds['cloud'] = ((streams.Source(),), lambda: None)
        feeds['diagnostics'] = ((self.sources['numbers'],), build)
        return feeds

    def call(self, function, *arguments):
        future = concurrent.futures.Future()
        future.set_result(function(*arguments))
        return future

    def set_own(self, name, value):
        self.own.append((name, value))
        self.settings[name] = value
        return ''

    def set_mode(self, mode, source):
        self.gate.set(mode, source)
        return ''

    def set_remote(self, node, parameter, value, done):
        self.remote.append((node, parameter, value))
        done(self.remote_answer)

    def want(self, stream):
        self.wanted.append(stream)

    def drive_request(self, who, kind, wanted):
        self.driven.append((who, kind, wanted))
        return self.drive_answer

    def release_browser(self, who, why):
        self.released.append((who, why))
        return self.release_answer

    def manipulator_request(self, who, wanted):
        self.arm_asked = getattr(self, 'arm_asked', []) + [(who, wanted)]
        return getattr(self, 'arm_answer', '')

    def release_manipulator(self, who, why):
        return getattr(self, 'arm_release_answer', False)

    def science_request(self, wanted):
        self.science.append(wanted)
        return self.science_answer

    def science_archive(self):
        if self.archive is None:
            raise LookupError('nothing recorded yet')
        out = tempfile.TemporaryFile()
        with zipfile.ZipFile(out, 'w') as bundle:
            bundle.writestr('abex_x/sites.csv', self.archive)
        size = out.tell()
        out.seek(0)
        return out, size, 'abex_x'

    def science_picture(self, name):
        if name != 'site_01/photo_01.jpg':
            raise LookupError('there is no %s' % name)
        out = tempfile.TemporaryFile()
        out.write(b'\xff\xd8 picture \xff\xd9')
        size = out.tell()
        out.seek(0)
        return out, size

    def camera_request(self, wanted):
        self.camera_asked.append(wanted)
        return self.camera_answer

    def camera_file(self, name):
        if name != 'photo_cam3_20261209_101530_123Z.jpg':
            raise LookupError('no such recording or photo')
        out = tempfile.TemporaryFile()
        out.write(b'\xff\xd8 photo \xff\xd9')
        size = out.tell()
        out.seek(0)
        return out, size, 'image/jpeg'

    def photographs(self):
        return '', {}

    def get_logger(self):
        return logging.getLogger('test')


@pytest.fixture
def rig(tmp_path):
    made = {}

    def make(mode='RECON', **changed):
        gate = command_gate.Gate(mode)
        ros = StandIn(gate, **dict({'recon.root': str(tmp_path / 'recon'), 'rate.status': 20.0,
                                    'rate.diagnostics': 30.0, 'link.backlog_s': 60.0}, **changed))
        audit = command_gate.Audit(str(tmp_path / 'audit'))
        hub = server.Hub(ros, gate, audit)
        made.update(gate=gate, ros=ros, audit=audit, hub=hub, folder=str(tmp_path / 'audit'))
        return TestClient(server.application(hub, str(tmp_path / 'no_frontend'))), made
    return make


def frames(socket, stream, most=200):
    """Frames from the socket until one of that stream comes."""
    for _ in range(most):
        frame = protocol.unpack(socket.receive_bytes())
        if frame['stream'] == stream:
            return frame
    raise AssertionError('no "%s" frame among %d' % (stream, most))


def ask(socket, **request):
    socket.send_text(json.dumps(request))
    return frames(socket, 'pong' if request['t'] == 'ping' else 'reply')['payload']


def trail(made):
    made['audit'].close()
    lines = []
    for name in sorted(os.listdir(made['folder'])):
        lines += [json.loads(line) for line in open(os.path.join(made['folder'], name))]
    return lines


def test_a_browser_is_greeted_and_then_sent_the_overview(rig):
    client, made = rig()
    with client.websocket_connect('/ws') as socket:
        first = protocol.unpack(socket.receive_bytes())
        assert first['stream'] == 'hello' and first['payload']['title'] == 'VYOMI'
        assert first['payload']['streams']['map_grid'] == [protocol.NUMBER['map_grid'], protocol.KIND_PNG]
        assert 'scan' not in first['payload']['streams'] and 'laser_frame' not in first['payload']['frames']
        assert 'jpeg.quality' in first['payload']['settings'] and 'port' not in first['payload']['settings']
        tiles = first['payload']['cameras']
        assert [tile['stream'] for tile in tiles] == list(cameras.STREAMS)
        assert tiles[0]['topic'] == '/webcam/image_raw/compressed'
        assert tiles[1]['topic'] == '/camera/camera/color/image_raw'
        assert tiles[2]['topic'] == '/cameras/cam3/image_raw/compressed'
        status = frames(socket, 'status')['payload']
        assert status['mode'] == 'RECON' and status['read_only'] is False
        assert status['link']['budget_bps'] == 2000000.0 and status['link']['clients'] == 1
        assert status['link']['streams']['rgb']['on'] is False
        assert status['link']['streams']['costmap']['on'] is True


def test_a_ping_is_answered_and_reports_what_arrived(rig):
    client, made = rig()
    with client.websocket_connect('/ws') as socket:
        answer = ask(socket, t='ping', id=41, rx=10)
        assert answer['id'] == 41 and answer['ok'] is True and abs(answer['time'] - time.time()) < 5.0
        connection = next(iter(made['hub'].connections))
        assert connection.link.arrived == 10


def test_only_the_newest_item_of_a_stream_is_sent(rig):
    client, made = rig(**{'rate.diagnostics': 2.0})
    source = made['ros'].sources['numbers']
    with client.websocket_connect('/ws') as socket:
        source.put({'n': 1}, 1.0, 0.0)
        assert frames(socket, 'diagnostics')['payload'] == {'n': 1}
        for number in range(2, 30):                     # 28 more arrive within the stream's half second
            source.put({'n': number}, float(number), 0.0)
        later = frames(socket, 'diagnostics')
        assert later['payload'] == {'n': 29} and later['sequence'] == 29 and later['stamp'] == 29.0
        connection = next(iter(made['hub'].connections))
        assert connection.outlets['diagnostics'].skipped == 27 and connection.outlets['diagnostics'].frames == 2


def test_requests_are_acted_on_outside_autonomous(rig):
    client, made = rig('RECON')
    with client.websocket_connect('/ws') as socket:
        assert ask(socket, t='setting', id=1, name='jpeg.quality', value=70) == {
            't': 'setting', 'id': 1, 'ok': True, 'reason': ''}
        assert made['ros'].own == [('jpeg.quality', 70)]
        assert ask(socket, t='streams', id=2, set={'rgb': True, 'costmap': False})['ok'] is True
        streams_now = frames(socket, 'status')['payload']['link']['streams']
        assert streams_now['rgb']['on'] is True and streams_now['costmap']['on'] is False
        frames(socket, 'status')
        assert 'rgb' in made['ros'].wanted               # the picture is asked of the ROS half only now
        assert ask(socket, t='parameter', id=3, name='detector.confidence', value=0.6)['ok'] is True
        assert made['ros'].remote == [('rover_object_detection', 'confidence', 0.6)]
        assert ask(socket, t='mode', id=4, mode='TELEOP')['ok'] is True and made['gate'].mode == 'TELEOP'
    kinds = [(line['type'], line['decision']) for line in trail(made)]
    assert kinds == [('connect', 'noted'), ('setting', 'accepted'), ('streams', 'accepted'),
                     ('parameter', 'accepted'), ('mode', 'accepted'), ('disconnect', 'noted')]


def test_the_traversal_page_sets_its_video_size_and_rate_and_the_camera_page_sets_no_rate(rig):
    client, made = rig('TELEOP')
    with client.websocket_connect('/ws') as socket:
        assert ask(socket, t='setting', id=1, name='rate.drive_video', value=15)['ok'] is True       # RATE 15
        assert ask(socket, t='setting', id=2, name='drive_video.height', value=720)['ok'] is True    # VIDEO 720
        assert ask(socket, t='setting', id=3, name='rate.cam3', value=5)['ok'] is False
    assert made['ros'].own == [('rate.drive_video', 15), ('drive_video.height', 720)]


def test_requests_outside_their_limits_are_refused_and_change_nothing(rig):
    client, made = rig('RECON')
    with client.websocket_connect('/ws') as socket:
        answer = ask(socket, t='setting', id=1, name='jpeg.quality', value=500)
        assert answer['ok'] is False and 'outside 10 .. 95' in answer['reason']
        assert ask(socket, t='setting', id=2, name='port', value=80)['ok'] is False
        assert ask(socket, t='parameter', id=3, name='detector.model_path', value=1)['ok'] is False
        socket.send_text('this is not JSON')
        assert frames(socket, 'reply')['payload']['reason'] == 'not JSON'
        socket.send_bytes(b'\x00\x01')
        assert 'text frames' in frames(socket, 'reply')['payload']['reason']
        made['ros'].remote_answer = 'confidence: 0.9 is outside what the model was tested with'
        answer = ask(socket, t='parameter', id=4, name='detector.confidence', value=0.9)
        assert answer['ok'] is False and 'tested with' in answer['reason']     # the node itself said no
    assert made['ros'].own == [] and made['hub'].rejected == 5
    assert [line['decision'] for line in trail(made)].count('rejected') == 5


def test_autonomous_rejects_every_write_and_still_answers_the_ping(rig):
    client, made = rig('AUTONOMOUS')
    writes = [dict(t='setting', name='jpeg.quality', value=70), dict(t='setting', name='budget_bps', value=1e6),
              dict(t='streams', set={'rgb': True}), dict(t='parameter', name='detector.confidence', value=0.6),
              dict(t='mode', mode='TELEOP'), dict(t='cloud'),
              dict(t='camera', action='record', stream='cam3', on=True),
              dict(t='camera', action='photo', stream='cam4')]
    with client.websocket_connect('/ws') as socket:
        status = frames(socket, 'status')['payload']
        assert status['mode'] == 'AUTONOMOUS' and status['read_only'] is True
        before = dict(made['ros'].settings)
        for number, write in enumerate(writes):
            answer = ask(socket, id=number, **write)
            assert answer['ok'] is False and 'AUTONOMOUS' in answer['reason'], write
            assert answer['id'] == number and answer['t'] == write['t']
        assert ask(socket, t='ping', id=99, rx=0)['ok'] is True
        status = frames(socket, 'status')['payload']
        assert status['link']['streams']['rgb']['on'] is False
    assert made['ros'].settings == before and made['ros'].own == [] and made['ros'].remote == []
    assert made['gate'].mode == 'AUTONOMOUS' and 'rgb' not in made['ros'].wanted and made['ros'].camera_asked == []
    lines = trail(made)
    rejected = [line for line in lines if line['decision'] == 'rejected']
    assert len(rejected) == len(writes) and all('AUTONOMOUS' in line['reason'] for line in rejected)
    assert [json.loads(line['message']) for line in rejected] == [dict(write, id=n) for n, write in enumerate(writes)]
    assert [line['type'] for line in lines if line['decision'] == 'accepted'] == ['ping']


def test_a_browser_can_enter_autonomous_but_not_leave_it(rig):
    client, made = rig('RECON')
    with client.websocket_connect('/ws') as socket:
        assert ask(socket, t='mode', id=1, mode='AUTONOMOUS')['ok'] is True
        assert ask(socket, t='mode', id=2, mode='RECON')['ok'] is False
        assert made['gate'].mode == 'AUTONOMOUS'
        made['gate'].set('TELEOP', 'parameter')         # on the rover
        assert ask(socket, t='mode', id=3, mode='RECON')['ok'] is True


def test_the_recon_table_and_zip_can_be_fetched_and_are_noted(rig, tmp_path):
    run = tmp_path / 'recon' / 'run_a'
    run.mkdir(parents=True)
    (run / 'objects.csv').write_text('id,class\n1,hammer\n')
    (run / 'objects.json').write_text('{}')
    client, made = rig('AUTONOMOUS')                    # reading is allowed in every mode
    answer = client.get('/api/recon/objects.csv')
    assert answer.status_code == 200 and answer.text == 'id,class\n1,hammer\n'
    assert 'run_a_objects.csv' in answer.headers['content-disposition']
    answer = client.get('/api/recon/export.zip', params={'run': 'run_a'})
    assert answer.status_code == 200 and answer.content[:2] == b'PK'
    assert int(answer.headers['content-length']) == len(answer.content)
    assert client.get('/api/recon/objects.csv', params={'run': '../audit'}).status_code == 404
    assert client.get('/api/recon/runs').json()['runs'][0]['run'] == 'run_a'
    lines = [line for line in trail(made) if line['type'] == 'download']
    assert [line['decision'] for line in lines] == ['accepted', 'accepted', 'rejected']


def test_the_abex_records_can_be_fetched_and_are_noted(rig):
    client, made = rig('AUTONOMOUS')                    # reading is allowed in every mode
    answer = client.get('/api/abex/export.zip')
    assert answer.status_code == 404 and 'nothing recorded yet' in answer.text
    made['ros'].archive = 'site,name\n1,dry lake\n'
    answer = client.get('/api/abex/export.zip')
    assert answer.status_code == 200 and 'abex_x.zip' in answer.headers['content-disposition']
    assert int(answer.headers['content-length']) == len(answer.content)
    with zipfile.ZipFile(io.BytesIO(answer.content)) as bundle:
        assert bundle.read('abex_x/sites.csv') == b'site,name\n1,dry lake\n'
    lines = [line for line in trail(made) if line['type'] == 'download']
    assert [line['decision'] for line in lines] == ['rejected', 'accepted']
    assert lines[1]['expedition'] == 'abex_x'


def test_a_picture_of_the_abex_records_can_be_fetched(rig):
    client, made = rig()
    answer = client.get('/api/abex/picture', params={'name': 'site_01/photo_01.jpg'})
    assert answer.status_code == 200 and answer.content == b'\xff\xd8 picture \xff\xd9'
    assert answer.headers['content-type'] == 'image/jpeg'
    assert client.get('/api/abex/picture', params={'name': 'sites.csv'}).status_code == 404
    lines = [line for line in trail(made) if line['type'] == 'download']
    assert [line['decision'] for line in lines] == ['accepted', 'rejected']


def test_photos_and_recordings_are_asked_of_the_ros_half_and_noted(rig):
    client, made = rig('TELEOP')
    with client.websocket_connect('/ws') as socket:
        answer = ask(socket, t='camera', id=1, action='photo', stream='cam3')
        assert answer['ok'] is True and answer['file'] == 'photo_cam3_20261209_101530_123Z.jpg'
        made['ros'].camera_answer = ('the D455 COLOUR is being recorded already', {})
        answer = ask(socket, t='camera', id=2, action='record', stream='d455_video', on=True)
        assert answer['ok'] is False and 'already' in answer['reason']
        assert ask(socket, t='camera', id=3, action='record', stream='rgb', on=True)['ok'] is False
        stopped = {'stream': 'cam4', 'file': 'cam4_20261209_101530_123Z.avi', 'frames': 0,
                   'reason': 'no picture arrived while recording: no file was written'}
        made['ros'].camera_answer = ('', {'recording': stopped, 'reason': 'not the answer\'s', 'ok': False})
        answer = ask(socket, t='camera', id=4, action='record', stream='cam4', on=False)
        assert answer['ok'] is True and answer['reason'] == '' and answer['id'] == 4      # its own keys stay
        assert answer['recording'] == stopped
        assert ask(socket, t='ping', id=5)['ok'] is True                                 # the link goes on
    assert made['ros'].camera_asked == [{'action': 'photo', 'stream': 'cam3'},
                                        {'action': 'record', 'stream': 'd455_video', 'on': True},
                                        {'action': 'record', 'stream': 'cam4', 'on': False}]
    lines = [(line['type'], line['decision']) for line in trail(made) if line['type'] == 'camera']
    assert lines == [('camera', 'accepted'), ('camera', 'accepted'), ('camera', 'noted'), ('camera', 'rejected'),
                     ('camera', 'accepted')]


def test_a_photo_or_recording_can_be_fetched(rig):
    client, made = rig('AUTONOMOUS')                    # reading is allowed in every mode
    answer = client.get('/api/cameras/file', params={'name': 'photo_cam3_20261209_101530_123Z.jpg'})
    assert answer.status_code == 200 and answer.content == b'\xff\xd8 photo \xff\xd9'
    assert 'attachment' in answer.headers['content-disposition'] and answer.headers['content-type'] == 'image/jpeg'
    assert client.get('/api/cameras/file', params={'name': '../audit/x.jsonl'}).status_code == 404
    lines = [line for line in trail(made) if line['type'] == 'download']
    assert [line['decision'] for line in lines] == ['accepted', 'rejected']


def test_without_a_built_frontend_the_backend_says_so(rig):
    client, made = rig()
    answer = client.get('/')
    assert answer.status_code == 503 and 'not built' in answer.text


def test_a_frontend_installed_as_links_is_served(tmp_path):
    """After `colcon build --symlink-install` the installed frontend is links into the source tree."""
    from rover_dashboard import dashboard_node
    real, installed = tmp_path / 'src' / 'web', tmp_path / 'install' / 'web'
    (real / 'assets').mkdir(parents=True)
    (installed / 'assets').mkdir(parents=True)
    for name, text in (('index.html', '<html>the page</html>'), ('assets/app.js', 'the program')):
        (real / name).write_text(text)
        os.symlink(str(real / name), str(installed / name))
    gate = command_gate.Gate('RECON')
    audit = command_gate.Audit('')
    hub = server.Hub(StandIn(gate), gate, audit)
    client = TestClient(server.application(hub, dashboard_node.behind_links(str(installed))))
    page = client.get('/')
    assert page.status_code == 200 and 'the page' in page.text and page.headers['cache-control'] == 'no-cache'
    assert client.get('/assets/app.js').text == 'the program'
    assert client.get('/assets/none.js').status_code == 404
    audit.close()
