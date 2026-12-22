"""The base station's half (base_server.py): what a browser is sent and may ask, with a stand-in for the rover on
the link. No ROS is needed: the base station has none. Needs FastAPI (skipped without it)."""
import http.server
import json
import select
import socket
import threading
import time

import pytest

from rover_dashboard import gst, protocol

try:
    from starlette.testclient import TestClient

    from rover_dashboard import base_server
except ImportError:
    TestClient = base_server = None

pytestmark = pytest.mark.skipif(base_server is None, reason='FastAPI is not installed')
LIVE = bool(gst.GST_LAUNCH) and gst.has('x264enc') and gst.has('avdec_h264') and gst.has('multipartmux')


def two_free_ports():
    for _ in range(50):
        with socket.socket() as first:
            first.bind(('127.0.0.1', 0))
            port = first.getsockname()[1]
            with socket.socket() as second:
                try:
                    second.bind(('127.0.0.1', port + 1))
                except OSError:
                    continue
        return port
    raise RuntimeError('no two free ports side by side')


def free_udp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class Rover:
    """A stand-in for the rover on the link: greets, sends its status five times a second, answers what it is
    asked the way rover_node.py does, and remembers what it heard."""

    def __init__(self, port):
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(('127.0.0.1', port))
        self.server.listen(1)
        self.heard, self.connection, self.running = [], None, True
        self.status = {'mode': 'RECON', 'mode_source': 'test', 'mode_since': 0.0, 'read_only': False,
                       'health': {'components': {}, 'topics': [], 'transforms': [], 'remote': {}},
                       'settings': {'rate.gps': 1.0}, 'audit': {'written': 0, 'lost': 0, 'problem': ''},
                       'video': {'drive_video': {'state': 'on', 'text': 'x264', 'to': '127.0.0.1:1'}}}
        threading.Thread(target=self.run, daemon=True).start()

    def send(self, frame):
        protocol.send_frame(self.connection, frame)

    def run(self):
        while self.running:
            try:
                self.connection, _ = self.server.accept()
            except OSError:
                return
            self.send(protocol.pack_json('hello', 1, 0.0, {
                'title': 'TEST ROVER', 'version': 'test', 'modes': ['TELEOP', 'RECON', 'AUTONOMOUS'],
                'settings': {'drive_video.kbps': [100, 20000]}, 'remote': {}, 'cameras': []}))
            pending, said = b'', 0.0
            try:
                while self.running:
                    if time.monotonic() - said > 0.2:
                        said = time.monotonic()
                        self.send(protocol.pack_json('status', 1, time.time(), self.status))
                    if not select.select([self.connection], [], [], 0.05)[0]:
                        continue
                    data = self.connection.recv(65536)
                    if not data:
                        break
                    pending += data
                    while b'\n' in pending:
                        line, pending = pending.split(b'\n', 1)
                        request = json.loads(line)
                        self.heard.append(request)
                        if request['t'] == 'ping':
                            self.send(protocol.pack_json('pong', 1, 0.0, {
                                't': 'ping', 'id': request['id'], 'ok': True, 'reason': '', 'to': request.get('from')}))
                        elif request['t'] not in ('want', 'gone'):
                            self.send(protocol.pack_json('reply', 1, 0.0, {
                                't': request['t'], 'id': request['id'], 'ok': True, 'reason': '',
                                'to': request.get('from'), 'did': request.get('name')}))
            except OSError:
                pass

    def last(self, kind):
        found = [request for request in self.heard if request['t'] == kind]
        return found[-1] if found else None

    def stop(self):
        self.running = False
        for sock in (self.connection, self.server):
            try:
                if sock:
                    sock.close()
            except OSError:
                pass


@pytest.fixture
def rig(tmp_path):
    """(the base station's web application under a test client, the Base, the stand-in rover, its link port)."""
    port, made = two_free_ports(), {}

    def start(rover=True):
        made['rover'] = Rover(port) if rover else None
        options = base_server.parse(['--rover', '127.0.0.1', '--rover-port', str(port),
                                     '--video-port', str(free_udp_port())])
        made['base'] = base_server.Base(options)
        made['client'] = TestClient(base_server.application(made['base'], str(tmp_path)))
        made['client'].__enter__()
        return made['client'], made['base'], made['rover'], port
    try:
        yield start
    finally:
        if 'client' in made:
            made['client'].__exit__(None, None, None)
        if made.get('rover'):
            made['rover'].stop()


def read_until(ws, where, most=60):
    """Frames of a browser's WebSocket, read until one fits. The status comes twice a second, so this ends."""
    seen = []
    for _ in range(most):
        frame = protocol.unpack(ws.receive_bytes())
        seen.append(frame)
        if where(frame):
            return frame, seen
    raise AssertionError('no such frame among %d: %s' % (most, sorted({frame['stream'] for frame in seen})))


def status_where(ws, where):
    return read_until(ws, lambda frame: frame['stream'] == 'status' and where(frame['payload']))[0]['payload']


def ask(ws, number, **request):
    """Ask as a browser does and wait for the answer with that id."""
    ws.send_text(json.dumps(dict(request, id=number)))
    return read_until(ws, lambda frame: frame['stream'] in ('reply', 'pong')
                      and frame['payload']['id'] == number)[0]['payload']


def test_a_browser_is_greeted_and_told_how_the_link_to_the_rover_stands(rig):
    client, base, rover, port = rig()
    with client.websocket_connect('/ws') as ws:
        hello = read_until(ws, lambda frame: frame['stream'] == 'hello'
                           and frame['payload']['title'] == 'TEST ROVER')[0]['payload']
        assert hello['streams']['status'] == [3, 0] and hello['streams']['drive_video'] == [18, 1]
        assert hello['rover'] == '127.0.0.1:%d' % port and hello['you'].endswith('#1')
        assert hello['settings'] == {'drive_video.kbps': [100, 20000]}          # as the rover offers them
        status = status_where(ws, lambda status: status['link']['rover']['connected']
                              and status['link']['rover']['rtt_ms'] is not None)
        assert status['mode'] == 'RECON' and status['health'] is not None       # the rover's own status
        link = status['link']
        assert link['rover']['text'] == 'connected' and link['clients'] == 1
        assert link['streams']['status']['on'] and link['streams']['mapping']['on']
        assert not link['streams']['drive_video']['on'] and link['streams']['gps']['cap'] == 1.0
        video = status['video']['drive_video']
        assert video['state'] == 'on' and video['receiving'] is False and video['port'] == base.options.video_port
        assert status['video']['cam6']['port'] == base.options.video_port + 5
    assert client.get('/').status_code == 503                                   # no built page in this test


def test_without_the_rover_the_page_still_gets_a_status_that_says_what_to_look_at(rig):
    client, _, _, port = rig(rover=False)
    with client.websocket_connect('/ws') as ws:
        status = status_where(ws, lambda status: status['link']['rover']['attempts'] > 0)
        rover = status['link']['rover']
        assert not rover['connected'] and 'nothing listens on port %d' % port in rover['text']
        assert status['health'] is None and status['read_only'] is False
        answer = ask(ws, 1, t='setting', name='drive_video.kbps', value=3000)
        assert not answer['ok'] and answer['reason'].startswith('no link to the rover:')
        assert ask(ws, 2, t='ping')['ok']                                       # the base station itself answers


def test_the_rover_is_told_which_streams_the_browsers_want_and_where_the_video_goes(rig):
    client, base, rover, _ = rig()
    with client.websocket_connect('/ws') as ws:
        status_where(ws, lambda status: status['link']['rover']['connected'])
        assert ask(ws, 1, t='streams', set={'gps': True, 'drive_video': True, 'detections': False})['ok']
        status = status_where(ws, lambda status: status['link']['streams']['gps']['on'])
        assert not status['link']['streams']['detections']['on']
        want = rover.last('want')
        assert 'gps' in want['streams'] and 'drive_video' in want['streams'] and 'detections' not in want['streams']
        assert want['video'] == {'drive_video': base.options.video_port}
        for bad in ({'no_such_stream': True}, {'gps': 'yes'}, {}):
            assert not ask(ws, 2, t='streams', set=bad)['ok']
        rover.status = dict(rover.status, read_only=True, mode='AUTONOMOUS')    # AUTONOMOUS takes no switches
        status_where(ws, lambda status: status['read_only'])
        answer = ask(ws, 3, t='streams', set={'rgb': True})
        assert not answer['ok'] and answer['reason'] == 'read-only: the rover is in AUTONOMOUS mode'
    time.sleep(0.3)
    assert rover.last('gone')['from'].endswith('#1')                            # what it drove is stopped there


def test_a_request_goes_to_the_rover_with_the_browsers_name_and_the_answer_only_to_that_browser(rig):
    client, _, rover, _ = rig()
    with client.websocket_connect('/ws') as first, client.websocket_connect('/ws') as second:
        mine = read_until(first, lambda frame: frame['stream'] == 'hello')[0]['payload']['you']
        other = read_until(second, lambda frame: frame['stream'] == 'hello')[0]['payload']['you']
        assert mine != other
        status_where(first, lambda status: status['link']['rover']['connected'])
        answer = ask(first, 7, t='setting', name='drive_video.kbps', value=3000)
        assert answer['ok'] and answer['did'] == 'drive_video.kbps' and answer['to'] == mine
        assert rover.last('setting') == {'t': 'setting', 'name': 'drive_video.kbps', 'value': 3000, 'id': 7,
                                         'from': mine}
        _, seen = read_until(second, lambda frame: frame['stream'] == 'status', most=5)
        assert not [frame for frame in seen if frame['stream'] == 'reply']      # not the other browser's business
        refused = ask(first, 8, t='reboot')                                     # unknown: refused here, with its id
        assert not refused['ok'] and 'unknown request type' in refused['reason']


def test_frames_of_the_rover_reach_the_browsers_that_have_their_stream_on(rig):
    client, _, rover, _ = rig()
    with client.websocket_connect('/ws') as ws:
        status_where(ws, lambda status: status['link']['rover']['connected'])
        # a map is sent once by the rover: kept here for a browser that looks at it later
        rover.send(protocol.pack('map_grid', 1, 5.0, {'w': 2, 'h': 1}, b'\x89PNG map'))
        rover.send(protocol.pack_json('gps', 1, 5.0, {'fix': None, 'note': 'first'}))    # gps is off: not passed on
        rover.send(protocol.pack_json('poses', 1, 5.0, {'base': 'base_link'}))           # poses is on from the start
        poses, seen = read_until(ws, lambda frame: frame['stream'] == 'poses')
        assert poses['payload'] == {'base': 'base_link'}
        assert not [frame for frame in seen if frame['stream'] in ('gps', 'map_grid')]
        assert ask(ws, 1, t='streams', set={'gps': True, 'map_grid': True})['ok']
        kept = read_until(ws, lambda frame: frame['stream'] == 'map_grid')[0]
        assert kept['payload'] == b'\x89PNG map' and kept['description'] == {'w': 2, 'h': 1}
        rover.send(protocol.pack_json('gps', 2, 6.0, {'fix': None, 'note': 'second'}))
        assert read_until(ws, lambda frame: frame['stream'] == 'gps')[0]['payload']['note'] == 'second'


def test_a_link_that_breaks_is_noticed_and_taken_up_again(rig, monkeypatch):
    monkeypatch.setattr(base_server, 'RETRY_S', 0.2)
    client, base, rover, port = rig()
    with client.websocket_connect('/ws') as ws:
        status_where(ws, lambda status: status['link']['rover']['connected'])
        rover.stop()                                                            # the rover's half ends
        status = status_where(ws, lambda status: not status['link']['rover']['connected']
                              and status['link']['rover']['attempts'] > 0)
        assert 'nothing listens on port' in status['link']['rover']['text'] or 'link broke' in \
            status['link']['rover']['text']
        assert status['health'] is None and status['mode'] == 'RECON'           # the mode as last heard
        assert status['video']['drive_video']['port'] and 'state' not in status['video']['drive_video']
        again = Rover(port)                                                     # and is started again
        try:
            status = status_where(ws, lambda status: status['link']['rover']['connected'])
            assert status['health'] is not None
            end = time.monotonic() + 3.0
            while again.last('want') is None and time.monotonic() < end:
                time.sleep(0.05)
            assert 'mapping' in again.last('want')['streams']                   # it is told again what is wanted
        finally:
            again.stop()


def test_downloads_are_fetched_from_the_rovers_file_port(rig):
    client, _, rover, port = rig()

    class Files(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                   # noqa: N802
            found = self.path == '/api/cameras/file?name=photo_cam3_20261209_101530_123Z.jpg'
            body = b'\xff\xd8 photo \xff\xd9' if found else b'no such recording or photo\n'
            self.send_response(200 if found else 404)
            self.send_header('Content-Type', 'image/jpeg' if found else 'text/plain')
            self.send_header('Content-Length', str(len(body)))
            if found:
                self.send_header('Content-Disposition', 'attachment; filename="photo.jpg"')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *arguments):
            pass
    files = http.server.ThreadingHTTPServer(('127.0.0.1', port + 1), Files)
    threading.Thread(target=files.serve_forever, daemon=True).start()
    try:
        answer = client.get('/api/cameras/file?name=photo_cam3_20261209_101530_123Z.jpg')
        assert answer.status_code == 200 and answer.content == b'\xff\xd8 photo \xff\xd9'
        assert answer.headers['content-disposition'] == 'attachment; filename="photo.jpg"'
        missing = client.get('/api/cameras/file?name=../secret')
        assert missing.status_code == 404 and 'no such recording' in missing.text  # the rover's own words
    finally:
        files.shutdown()
        files.server_close()
    unreachable = client.get('/api/abex/export.zip')
    assert unreachable.status_code == 502 and 'cannot be reached' in unreachable.text


@pytest.mark.skipif(not LIVE, reason='GStreamer with x264enc and avdec_h264 is not installed here')
def test_the_video_of_a_camera_is_decoded_here_and_handed_to_the_browsers_that_look_at_it(rig):
    client, base, rover, _ = rig()
    port = base.options.video_port
    with client.websocket_connect('/ws') as ws:
        status_where(ws, lambda status: status['link']['rover']['connected'])
        assert ask(ws, 1, t='streams', set={'drive_video': True})['ok']
        status_where(ws, lambda status: status['video']['drive_video']['receiving'])
        # the rover's half of the video, in the place of the rover: a test picture as H.264 to this port
        sender = gst.GstProgram('sender', gst.camera_pipeline('test', 640, 360, 30, 'x264', 360, 30, 800, 1.0,
                                                              '127.0.0.1', port))
        try:
            picture = read_until(ws, lambda frame: frame['stream'] == 'drive_video', most=200)[0]
            assert picture['kind'] == protocol.KIND_JPEG and picture['description'] == {'w': 640, 'h': 360}
            assert picture['payload'][:2] == b'\xff\xd8'
            status = status_where(ws, lambda status: status['video']['drive_video']['rx_fps'] > 5.0)
            video = status['video']['drive_video']
            assert video['rx_text'] == '' and video['rx_command'].startswith('gst-launch-1.0 udpsrc port=%d' % port)
            assert status['link']['streams']['drive_video']['fps'] > 5.0
        finally:
            sender.stop()
        # the stream is switched off: nobody looks, the receiving program is stopped
        assert ask(ws, 2, t='streams', set={'drive_video': False})['ok']
        status_where(ws, lambda status: not status['video']['drive_video']['receiving'])
    assert base.receivers['drive_video'].program is None
