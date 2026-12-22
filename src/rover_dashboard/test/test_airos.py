"""The GPS inside the rover's airOS radio (airos.py, and gps_reader.py with gps.port airos://...), against a
stand-in for the radio's web interface: a small web server of this test that wants a login and then gives a
status with a "gps" part, as airOS 8 does. Not the radio itself: the positions are made up here."""
import http.server
import json
import math
import threading
import time
import urllib.parse

import pytest
import rclpy
from diagnostic_msgs.msg import DiagnosticArray
from rclpy.executors import SingleThreadedExecutor
from sensor_msgs.msg import NavSatFix

from rover_dashboard import airos, config, gps_reader

DOMAIN = 93
# the names and kinds of value are those the rover's Rocket Prism gave on 2026-12-22; the place is made up
FIX = {'lat': 28.6139, 'lon': 77.209, 'fix': 1, 'sats': 9, 'dim': 3, 'dop': 1.2, 'alt': 216.0,
       'last_sync': '2026-12-22 10:43:49', 'time_sync_enabled': 1}
NO_FIX = {'lat': 28.5, 'lon': 77.1, 'fix': 0, 'sats': 2}       # the place typed into the radio's settings: not a fix


class StandInRadio:
    """What the reader uses of an airOS radio: /api/auth gives a session to the right login, /status.cgi the
    status to that session."""

    def __init__(self):
        self.gps, self.sessions, self.logins, self.next = dict(FIX), set(), 0, 0
        radio = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self, code, body=b'', cookie=''):
                self.send_response(code)
                if cookie:
                    self.send_header('Set-Cookie', cookie)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):                  # noqa: N802
                form = urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                if self.path == '/api/auth' and form == {'username': ['viewer'], 'password': ['look-only']}:
                    radio.logins += 1
                    radio.next += 1
                    radio.sessions.add('AIROS_TEST=s%d' % radio.next)
                    self.answer(200, b'{}', 'AIROS_TEST=s%d; Path=/' % radio.next)
                else:
                    self.answer(403, b'{"error": "Invalid credentials."}')      # as the radio's page expects it

            def do_GET(self):                   # noqa: N802
                if self.path == '/status.cgi' and self.headers.get('Cookie') in radio.sessions:
                    status = {'host': {'devmodel': 'Rocket Prism 5AC Gen2'}}
                    if radio.gps is not None:
                        status['gps'] = radio.gps
                    self.answer(200, json.dumps(status).encode())
                else:
                    self.answer(403)

            def log_message(self, *arguments):
                pass
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.host = '127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def radio(monkeypatch):
    monkeypatch.setattr(airos, 'SCHEME', 'http')        # the stand-in speaks plain HTTP; a radio HTTPS
    made = StandInRadio()
    yield made
    made.close()


def test_the_setting_names_the_radio_and_the_login_comes_from_a_file_of_the_rover(tmp_path):
    assert airos.host_of('airos://192.168.50.185') == '192.168.50.185'
    assert airos.host_of('/dev/ttyACM0') == '' and airos.host_of('auto') == ''
    login = tmp_path / 'login'
    with pytest.raises(airos.RadioError, match='put one line, "username password"'):
        airos.read_login(str(login))
    login.write_text('viewer look-only\n')
    assert airos.read_login(str(login)) == ('viewer', 'look-only')
    login.write_text('only-one-word\n')
    with pytest.raises(airos.RadioError, match='does not hold one line'):
        airos.read_login(str(login))
    login.write_text('NAME PASSWORD\n')                 # the example of the manual, copied as it stood
    with pytest.raises(airos.RadioError, match='still holds the words of the example'):
        airos.read_login(str(login))                    # said, and the radio is not asked with it


def test_the_radio_is_logged_in_to_once_and_again_when_the_session_has_ended(radio):
    session = airos.Radio(radio.host, 'viewer', 'look-only')
    assert session.gps() == FIX and session.gps() == FIX and radio.logins == 1
    radio.sessions.clear()                              # the radio restarted, or the session timed out
    with pytest.raises(airos.RadioError, match='the session has ended'):
        session.gps()
    assert session.gps() == FIX and radio.logins == 2   # the next reading logs in again
    with pytest.raises(airos.RadioError, match=r'refuses the login \(HTTP 403, the radio says: Invalid credentials.\)'):
        airos.Radio(radio.host, 'viewer', 'wrong').gps()
    radio.gps = None
    with pytest.raises(airos.RadioError, match='has no GPS part'):
        session.gps()
    with pytest.raises(airos.RadioError, match='does not answer'):
        airos.Radio('127.0.0.1:9', 'viewer', 'look-only', timeout_s=0.5).gps()


def test_only_a_fix_of_the_radio_becomes_a_position():
    said = airos.navsat(FIX)
    assert said['status'] == 0 and (said['latitude'], said['longitude'], said['altitude']) == (28.6139, 77.209, 216.0)
    assert said['covariance_type'] == 1 and abs(said['covariance'][0] - 4.8 ** 2) < 1e-9     # DOP 1.2 times 4 m
    assert airos.words(FIX) == '3D fix, 9 satellites, DOP 1.2, 28.613900 77.209000'
    flat = airos.navsat(dict(FIX, dim=2))               # a 2D fix: a place, and no height
    assert flat['status'] == 0 and math.isnan(flat['altitude']) and airos.words(dict(FIX, dim=2)).startswith('2D fix')
    none = airos.navsat(NO_FIX)                         # fix 0: the numbers beside it are not a measurement
    assert none['status'] == -1 and math.isnan(none['latitude']) and none['covariance_type'] == 0
    assert airos.words(NO_FIX) == 'no fix, 2 satellites'
    assert airos.navsat({'lat': '28.6139', 'lon': '77.209', 'fix': '1'})['latitude'] == 28.6139   # numbers as text
    assert airos.navsat({'lat': 0, 'lon': 0, 'fix': 1})['status'] == -1                          # no place at all
    assert airos.navsat({'fix': 1})['status'] == -1 and airos.navsat({})['status'] == -1
    assert airos.navsat(dict(FIX, dop=None, alt=None))['covariance_type'] == 0


def test_the_node_publishes_the_radios_fix_and_says_what_is_missing(radio, tmp_path, monkeypatch):
    monkeypatch.setattr(gps_reader, 'RETRY_S', 0.2)
    login = tmp_path / 'radio_login'
    own = tmp_path / 'rover.yaml'
    own.write_text("gps.port: 'airos://%s'\ngps.airos_login: '%s'\ngps.airos_period_s: 0.2\n"
                   "gps_topic: '/test_gps/radio_fix'\n" % (radio.host, login))
    rclpy.init(domain_id=DOMAIN)
    node = gps_reader.GpsReader(config.load(str(own)))
    listener = rclpy.create_node('test_radio_listener')
    fixes, reports = [], []
    listener.create_subscription(NavSatFix, '/test_gps/radio_fix', fixes.append, 10)
    listener.create_subscription(DiagnosticArray, '/diagnostics', lambda m: reports.extend(
        status.message for status in m.status if status.name.startswith('gps_reader')), 10)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    executor.add_node(listener)

    def spin_until(condition, seconds=8.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not condition():
            executor.spin_once(timeout_sec=0.05)
        return condition()
    try:
        # no login file yet: nothing is asked of the radio, and the node says what to do
        assert spin_until(lambda: any('put one line, "username password"' in text for text in reports))
        assert reports[-1].startswith('NO RECEIVER: the radio\'s login is not there') and radio.logins == 0
        login.write_text('viewer look-only\n')          # the login is put there: found without a restart
        assert spin_until(lambda: len(fixes) >= 3), reports[-2:]
        assert fixes[-1].status.status == 0 and abs(fixes[-1].latitude - 28.6139) < 1e-9
        assert fixes[-1].altitude == 216.0 and fixes[-1].position_covariance_type == 1
        assert spin_until(lambda: reports[-1] == 'FIX: 3D fix, 9 satellites, DOP 1.2, 28.613900 77.209000 '
                          '(the radio %s)' % radio.host)
        assert radio.logins == 1                        # one session for all the readings
        radio.gps = dict(NO_FIX)                        # the radio's receiver loses its fix
        assert spin_until(lambda: fixes[-1].status.status == -1 and math.isnan(fixes[-1].latitude))
        assert spin_until(lambda: reports[-1].startswith('NO FIX: no fix, 2 satellites'))
    finally:
        node.running = False
        executor.shutdown()
        node.destroy_node()
        listener.destroy_node()
        rclpy.shutdown()
