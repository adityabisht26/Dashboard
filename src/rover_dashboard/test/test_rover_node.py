"""The rover's half (rover_node.py) as it runs: the real node, on a ROS domain of its own so that no rover hears
it and nothing of a rover is heard, and this test in the place of the base station on the link.

Every topic of the node is moved under /test_rover, its files go to a temporary folder, and its only camera is
GStreamer's test picture. Messages on its topics are made here, for these tests only."""
import array
import os
import select
import socket
import threading
import time
import urllib.error
import urllib.request

import cv2
import numpy as np
import pytest
import rclpy
import yaml
from diagnostic_msgs.msg import DiagnosticArray
from geometry_msgs.msg import Twist
from nav_msgs.msg import OccupancyGrid, Odometry
from rclpy.executors import SingleThreadedExecutor
from rclpy.parameter import Parameter
from sensor_msgs.msg import NavSatFix
from std_msgs.msg import Header

from rover_dashboard import config, drive, gst, protocol, rover_node, rover_video
from rover_dashboard.values import KEPT

DOMAIN = 93
LIVE = bool(gst.GST_LAUNCH) and gst.has('x264enc') and gst.has('avdec_h264') and gst.has('multipartmux')


def two_free_ports():
    """A TCP port that is free together with the one after it: the link port and the file port."""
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


class Station:
    """This test in the place of the base station: connects to the link, says requests, collects frames."""

    def __init__(self, port):
        self.sock = socket.create_connection(('127.0.0.1', port), timeout=3.0)
        self.reader, self.frames, self.closed_by_rover = protocol.FrameReader(), [], False

    def say(self, **request):
        self.sock.sendall(protocol.request_line(request))

    def listen(self, seconds, again=None):
        """Collect what arrives for this long; `again` is a request said once a second meanwhile (a want)."""
        end, said = time.monotonic() + seconds, 0.0
        while time.monotonic() < end and not self.closed_by_rover:
            if again is not None and time.monotonic() - said >= 1.0:
                self.say(**again)
                said = time.monotonic()
            if select.select([self.sock], [], [], 0.05)[0]:
                data = self.sock.recv(1 << 16)
                if not data:
                    self.closed_by_rover = True
                    return
                self.frames += [protocol.unpack(frame) for frame in self.reader.feed(data)]

    def of(self, stream):
        return [frame for frame in self.frames if frame['stream'] == stream]

    def wait_for(self, stream, where=lambda frame: True, seconds=6.0, again=None):
        """The first frame of a stream, among those that arrive from now on, for which `where` holds."""
        seen, end = len(self.frames), time.monotonic() + seconds
        while time.monotonic() < end:
            for frame in self.frames[seen:]:
                if frame['stream'] == stream and where(frame):
                    return frame
            seen = len(self.frames)
            self.listen(0.1, again)
        raise AssertionError('no such "%s" frame in %.0f s; streams that came: %s'
                             % (stream, seconds, sorted({frame['stream'] for frame in self.frames})))

    def answer(self, number, seconds=6.0):
        """The rover's answer to the request with that id, whenever it came."""
        end = time.monotonic() + seconds
        while True:
            for frame in self.of('reply'):
                if frame['payload']['id'] == number:
                    return frame['payload']
            assert time.monotonic() < end, 'no answer to request %d in %.0f s' % (number, seconds)
            self.listen(0.1)

    def close(self):
        self.sock.close()


@pytest.fixture
def start_rover(tmp_path):
    """start_rover(**settings) -> (node, a second node to publish with, link port). Everything is stopped after."""
    made = {}

    def start(**changed):
        port = two_free_ports()
        own = {name: '/test_rover' + value for name, value in config.load().items()
               if name.endswith('_topic') and isinstance(value, str) and value}
        own.update({name: 'off' for name in ('camera.d455_video', 'camera.cam3', 'camera.cam4', 'camera.cam5',
                                             'camera.cam6')})
        own.update({'link.host': '127.0.0.1', 'link.port': port, 'camera.drive_video': 'test',
                    'camera.size': '640x360', 'drive.enabled': False, 'science.channels': [],
                    'cameras.folder': str(tmp_path / 'recordings'), 'science.folder': str(tmp_path / 'abex'),
                    'audit.folder': str(tmp_path / 'audit'), 'recon.root': str(tmp_path / 'recon'),
                    'mapping.max_cells': 100})
        own.update(changed)
        (tmp_path / 'rover.yaml').write_text(yaml.safe_dump(own))
        rclpy.init(domain_id=DOMAIN)
        node = rover_node.RoverNode(config.load(str(tmp_path / 'rover.yaml')))
        source = rclpy.create_node('test_rover_source')
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        executor.add_node(source)
        thread = threading.Thread(target=executor.spin, name='test ros', daemon=True)
        thread.start()
        made.update(node=node, source=source, executor=executor, thread=thread)
        return node, source, port
    try:
        yield start
    finally:
        if made:
            made['executor'].shutdown()
            made['thread'].join(3.0)
            made['node'].close()
            made['node'].destroy_node()
            made['source'].destroy_node()
            rclpy.shutdown()


def test_a_base_station_is_greeted_and_gets_the_status_without_asking(start_rover):
    node, _, port = start_rover()
    station = Station(port)
    hello = station.wait_for('hello')['payload']
    assert hello['title'] == 'VYOMI' and hello['modes'] == ['TELEOP', 'RECON', 'AUTONOMOUS']
    assert hello['settings']['drive_video.kbps'] == [100, 20000]
    assert [camera['stream'] for camera in hello['cameras']] == list(protocol.VIDEO)
    status = station.wait_for('status', lambda frame: frame['payload']['health'] is not None)['payload']
    assert status['mode'] == 'TELEOP' and status['read_only'] is False
    assert status['settings']['drive_video.kbps'] == 1500
    assert status['video']['drive_video']['state'] == 'off'             # nobody looks at it yet
    assert status['video']['cam3']['state'] == 'no camera'
    assert status['rover']['bases'] == [node.links[0].peer]
    topics = status['health']['topics']
    assert len(topics) == len(rover_node.WATCHED)
    assert all(row['state'] == 'disconnected' and row['topic'].startswith('/test_rover/') for row in topics)
    station.close()


def test_only_the_streams_that_are_wanted_are_sent_each_at_its_rate(start_rover):
    _, _, port = start_rover()
    station = Station(port)
    station.listen(2.4, again={'t': 'want', 'streams': ['poses', 'drive']})
    counts = {stream: len(station.of(stream)) for stream in ('status', 'poses', 'drive', 'gps', 'diagnostics')}
    assert 3 <= counts['status'] <= 6                                   # 2 a second, wanted or not
    assert 8 <= counts['poses'] <= 13 and 16 <= counts['drive'] <= 25   # 5 and 10 a second
    assert counts['gps'] == 0 and counts['diagnostics'] == 0            # not asked for: not sent
    assert station.of('drive')[-1]['payload'] == {'available': False, 'reason': 'driving is switched off here '
                                                  '(setting drive.enabled)'}
    station.close()


def test_requests_are_answered_accepted_or_refused_with_the_reason_and_written_down(start_rover, tmp_path):
    node, _, port = start_rover()
    station = Station(port)
    station.say(t='ping', id=5)
    assert station.wait_for('pong')['payload']['id'] == 5
    station.say(t='setting', id=6, name='drive_video.kbps', value=3000, **{'from': 'browser-1'})
    answer = station.answer(6)
    assert answer['ok'] and answer['to'] == 'browser-1'                 # the base station passes it to that browser
    assert station.wait_for('status')['payload']['settings']['drive_video.kbps'] == 3000
    station.say(t='setting', id=7, name='drive_video.kbps', value=5)
    assert not station.answer(7)['ok'] and 'outside 100 .. 20000' in station.answer(7)['reason']
    station.say(t='setting', id=8, name='link.port', value=80)
    assert 'cannot be set from the browser' in station.answer(8)['reason']
    station.say(t='streams', id=9, set={'rgb': True})
    assert 'switched on the base station' in station.answer(9)['reason']
    station.sock.sendall(b'this is not a request\n')
    refused = station.wait_for('reply', lambda frame: frame['payload']['t'] == 'unreadable')['payload']
    assert not refused['ok'] and refused['reason'] == 'not JSON'
    assert node.cfg['drive_video.kbps'] == 3000 and node.accepted == 1 and node.rejected == 4
    node.audit.close()                                                  # the audit trail, written by its thread
    written = ''.join(path.read_text() for path in (tmp_path / 'audit').glob('audit_*.jsonl'))
    assert '"from":"browser-1","type":"setting","decision":"accepted"' in written
    assert '"decision":"rejected","reason":"drive_video.kbps: 5 is outside 100 .. 20000"' in written
    assert '"type":"ping"' not in written                               # pings only measure the link
    station.close()


def test_autonomous_refuses_every_request_but_the_ping_and_is_left_on_the_rover_only(start_rover):
    node, _, port = start_rover()
    station = Station(port)
    station.say(t='mode', id=1, mode='AUTONOMOUS')
    assert station.answer(1)['ok']
    status = station.wait_for('status', lambda frame: frame['payload']['read_only'])['payload']
    assert status['mode'] == 'AUTONOMOUS' and status['mode_source'].startswith('browser')
    for number, request in enumerate(({'t': 'setting', 'name': 'jpeg.quality', 'value': 60},
                                      {'t': 'mode', 'mode': 'TELEOP'}, {'t': 'cloud'},
                                      {'t': 'camera', 'action': 'record', 'stream': 'drive_video', 'on': True},
                                      {'t': 'drive', 'keys': ['forward']}, {'t': 'arm', 'on': True}), start=10):
        station.say(id=number, **request)
        answer = station.answer(number)
        assert not answer['ok'] and answer['reason'] == 'read-only: the rover is in AUTONOMOUS mode'
    station.say(t='ping', id=30)
    assert station.wait_for('pong')['payload']['ok']                    # the link is still measured
    assert node.cfg['jpeg.quality'] == 50
    # the way out is on the rover:  ros2 param set /rover_dashboard mode TELEOP
    assert not node.set_parameters([Parameter('mode', value='FLYING')])[0].successful
    assert node.set_parameters([Parameter('mode', value='TELEOP')])[0].successful
    status = station.wait_for('status', lambda frame: not frame['payload']['read_only'])['payload']
    assert status['mode'] == 'TELEOP' and status['mode_source'] == 'ros2 param set'
    station.close()


def test_what_the_rovers_topics_carry_becomes_frames_and_a_map_is_sent_once(start_rover):
    node, source, port = start_rover()
    cfg = node.cfg
    odometry_pub = source.create_publisher(Odometry, cfg['odometry_topic'], 10)
    costmap_pub = source.create_publisher(OccupancyGrid, cfg['local_costmap_topic'], KEPT)
    map_pub = source.create_publisher(OccupancyGrid, cfg['map_topic'], KEPT)

    def grid(width, height):
        message = OccupancyGrid(header=Header(frame_id='map'))
        message.info.width, message.info.height, message.info.resolution = width, height, 0.05
        message.info.origin.orientation.w = 1.0
        cells = np.zeros((height, width), dtype=np.int8)
        cells[10, 20] = 100                                             # one obstacle
        message.data = array.array('b', cells.tobytes())
        return message
    # the map is published once, before anybody wants it: kept by its publisher, it must arrive all the same
    map_pub.publish(grid(250, 120))
    costmap_pub.publish(grid(40, 40))
    odometry = Odometry(header=Header(frame_id='odom'), child_frame_id='base_link')
    odometry.pose.pose.position.x, odometry.pose.pose.orientation.w = 1.5, 1.0
    odometry.twist.twist.linear.x = 0.3
    running = True

    def publish_odometry():
        while running:
            odometry.header.stamp = source.get_clock().now().to_msg()
            odometry_pub.publish(odometry)
            time.sleep(0.1)
    threading.Thread(target=publish_odometry, daemon=True).start()
    try:
        station = Station(port)
        want = {'t': 'want', 'streams': ['mapping', 'costmap', 'map_grid']}
        mapping = station.wait_for('mapping', lambda frame: frame['payload']['odometry'] is not None, again=want)
        assert mapping['payload']['odometry']['x'] == 1.5 and mapping['payload']['odometry']['speed'] == 0.3
        assert not mapping['payload']['odometry']['lost']
        costmap = station.wait_for('costmap', lambda frame: frame['payload']['grid'] is not None, again=want)
        assert (costmap['payload']['grid']['w'], costmap['payload']['grid']['lethal']) == (40, 1)
        picture = station.wait_for('map_grid', again=want) if not station.of('map_grid') else station.of('map_grid')[0]
        about = picture['description']
        assert (about['w'], about['h'], about['factor'], about['of']) == (84, 40, 3, [250, 120])    # at most 100 a side
        cells = cv2.imdecode(np.frombuffer(picture['payload'], np.uint8), cv2.IMREAD_UNCHANGED)
        assert cells.shape == (40, 84) and int(cells.max()) == 100      # coarser, and the obstacle is still there
        station.listen(2.5, again=want)
        assert len(station.of('map_grid')) == 1                         # the same map is not sent again
        rows = {row['key']: row for row in station.of('status')[-1]['payload']['health']['topics']}
        assert rows['odometry']['state'] in ('connected', 'warning') and rows['odometry']['hz'] > 5.0
        assert rows['terrain_obstacles']['state'] == 'disconnected'
        station.close()
    finally:
        running = False


def test_a_fix_of_the_gnss_receiver_reaches_the_map_of_the_page(start_rover):
    node, source, port = start_rover()
    publisher = source.create_publisher(NavSatFix, node.cfg['gps_topic'], 10)
    fix = NavSatFix(latitude=28.6139, longitude=77.209, altitude=180.0, position_covariance_type=1)
    fix.position_covariance[0] = fix.position_covariance[4] = 3.2 ** 2
    station = Station(port)
    want = {'t': 'want', 'streams': ['gps']}
    empty = station.wait_for('gps', again=want)['payload']
    assert empty['fix'] is None and empty['count'] == 0 and empty['topic'] == node.cfg['gps_topic']
    running = True

    def publish():
        while running:
            fix.header.stamp = source.get_clock().now().to_msg()
            publisher.publish(fix)
            time.sleep(0.2)
    threading.Thread(target=publish, daemon=True).start()
    try:
        document = station.wait_for('gps', lambda frame: frame['payload']['fix'] is not None, again=want)['payload']
    finally:
        running = False
    found = document['fix']
    assert found['located'] and (found['lat'], found['lon'], found['alt']) == (28.6139, 77.209, 180.0)
    assert found['status_text'] == 'FIX' and found['accuracy_m'] == 3.2 and found['covariance'] == 'approximated'
    assert document['origin'] == [28.6139, 77.209] and document['track'] == [[0, 0]]
    station.close()


@pytest.mark.skipif(not LIVE, reason='GStreamer with x264enc and avdec_h264 is not installed here')
def test_a_camera_runs_while_it_is_looked_at_and_its_own_pictures_are_kept(start_rover, tmp_path, monkeypatch):
    monkeypatch.setattr(rover_video, 'KEEP_ON_S', 1.0)      # a camera asked for a photo stays on this long
    node, _, port = start_rover()
    video_port = free_udp_port()
    received = []
    receiver = gst.GstProgram('receiver', gst.receiver_pipeline(video_port), received.append)
    station = Station(port)
    want = {'t': 'want', 'streams': ['drive_video', 'cameras'], 'video': {'drive_video': video_port}}
    try:
        end = time.monotonic() + 15.0
        while len(received) < 20 and time.monotonic() < end:
            station.listen(0.2, again=want)
        assert len(received) >= 20, 'pictures decoded: %d; the rover says: %s' % (
            len(received), node.cameras['drive_video'].report())
        assert gst.jpeg_size(received[-1]) == (640, 360)
        video = station.wait_for('status', lambda f: f['payload']['video']['drive_video']['state'] == 'on',
                                 again=want)['payload']['video']['drive_video']
        assert video['encoder'] == 'x264' and video['to'] == '127.0.0.1:%d' % video_port
        assert video['camera_size'] == [640, 360] and video['kbps'] == 1500
        assert video['command'].startswith('gst-launch-1.0 videotestsrc')       # to paste into a terminal
        # PHOTO: the camera's own picture, kept on the rover, fetched through the file port
        station.say(t='camera', id=1, action='photo', stream='drive_video')
        photo = station.answer(1)
        assert photo['ok'] and (photo['w'], photo['h']) == (640, 360)
        with open(os.path.join(str(tmp_path / 'recordings'), photo['file']), 'rb') as kept:
            on_disk = kept.read()
        url = 'http://127.0.0.1:%d/api/cameras/file?name=' % (port + 1)
        assert urllib.request.urlopen(url + photo['file'], timeout=5.0).read() == on_disk
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(url + '../../etc/passwd', timeout=5.0)
        assert refused.value.code == 404
        # RECORD: every picture of the camera into an AVI file on the rover
        station.say(t='camera', id=2, action='record', stream='drive_video', on=True)
        assert station.answer(2)['ok']
        station.listen(1.2, again=want)
        station.say(t='camera', id=3, action='record', stream='drive_video', on=False)
        recording = station.answer(3)['recording']
        assert recording['frames'] >= 15 and recording['dropped'] == 0
        capture = cv2.VideoCapture(os.path.join(str(tmp_path / 'recordings'), recording['file']))
        assert capture.read()[0]
        capture.release()
        tiles = station.wait_for('cameras', again=want)['payload']['tiles']
        assert tiles[0]['source']['name'] == 'test picture' and tiles[0]['source']['text'].startswith('ON: x264')
        # nobody looks any more (the base station still pings): the camera's program is stopped
        station.wait_for('status', lambda f: f['payload']['video']['drive_video']['state'] == 'off', seconds=8.0,
                         again={'t': 'ping', 'id': 99})
        assert node.cameras['drive_video'].program is None
    finally:
        receiver.stop()
        station.close()


@pytest.mark.skipif(not LIVE, reason='GStreamer with x264enc and avdec_h264 is not installed here')
def test_an_encoder_that_does_not_work_here_is_given_up_for_the_next_one(start_rover, monkeypatch):
    # as on a Jetson without the hardware encoder: the first pipeline ends at once, the software one works
    monkeypatch.setitem(gst.ENCODERS, 'broken', ('x264enc', 'jpegdec ! an_element_that_is_not_there'))
    monkeypatch.setattr(gst, 'encoders_here', lambda wanted='auto': ['broken', 'x264'])
    node, _, port = start_rover()
    assert node.encoders == ['broken', 'x264']
    station = Station(port)
    want = {'t': 'want', 'streams': ['drive_video'], 'video': {'drive_video': free_udp_port()}}
    video = station.wait_for('status', lambda f: f['payload']['video']['drive_video']['state'] == 'on',
                             seconds=15.0, again=want)['payload']['video']['drive_video']
    assert video['encoder'] == 'x264'
    assert list(video['tried']) == ['broken'] and 'an_element_that_is_not_there' in video['tried']['broken']
    station.close()


def test_a_second_rover_node_on_the_same_ros_network_is_noticed_and_said(start_rover):
    node, _, port = start_rover()
    station = Station(port)
    alone = station.wait_for('status', lambda f: f['payload']['health'] is not None)['payload']['health']
    assert alone['components']['ros2']['state'] == 'connected'
    # as when the rover's half is started on the base station as well: a node of the same name, found by ROS
    twin = rclpy.create_node('rover_dashboard')
    twin.create_publisher(DiagnosticArray, '/diagnostics', 10)
    try:
        ros2 = station.wait_for('status', lambda f: f['payload']['health']['components']['ros2']['state']
                                == 'error', seconds=8.0)['payload']['health']['components']['ros2']
        assert 'a second "rover_dashboard" node' in ros2['text'] and 'on the rover only' in ros2['text']
        assert node.twin
    finally:
        twin.destroy_node()
    station.wait_for('status', lambda f: f['payload']['health']['components']['ros2']['state'] == 'connected',
                     seconds=8.0)
    station.close()


def test_a_base_station_that_falls_silent_is_let_go(start_rover, monkeypatch):
    monkeypatch.setattr(rover_node, 'SILENT_S', 0.6)
    node, _, port = start_rover()
    station = Station(port)
    station.wait_for('hello')
    assert len(node.links) == 1
    station.listen(2.0)                                                 # says nothing
    assert station.closed_by_rover and node.links == []
    station.close()


@pytest.mark.skipif(not drive.rover_control()[0], reason='rover_control is not installed: source its workspace')
def test_the_rover_drives_while_keys_come_and_is_stopped_and_disarmed_when_the_link_breaks(start_rover):
    node, source, port = start_rover(**{'drive.enabled': True})
    twists = []
    source.create_subscription(Twist, node.cfg['drive.cmd_vel_topic'], twists.append, 10)
    station = Station(port)
    station.say(t='arm', id=1, on=True, **{'from': 'browser-1'})
    assert station.answer(1)['ok']
    end = time.monotonic() + 1.5
    while time.monotonic() < end:                                       # a browser repeats its keys 10 times a second
        station.say(t='drive', keys=['forward'], **{'from': 'browser-1'})
        station.listen(0.1)
    assert max(twist.linear.x for twist in twists) > 0.05
    assert node.drive.armed() and node.drive.driving(time.monotonic()) == 'browser-1'
    station.close()                                                     # the link breaks while the key is down
    end = time.monotonic() + 3.0
    while (node.drive.armed() or node.links) and time.monotonic() < end:
        time.sleep(0.05)
    assert not node.drive.armed() and node.drive.owner == ''
    time.sleep(0.5)
    assert twists[-1].linear.x == 0.0 and twists[-1].angular.z == 0.0   # the last word on cmd_vel is "stand still"
