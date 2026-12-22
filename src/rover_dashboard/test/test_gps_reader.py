"""The GNSS reader (gps_reader.py) against a stand-in for the receiver: a pseudo-terminal this test writes NMEA
sentences into, as a receiver would into its serial port. The positions are made up here, for these tests only,
and the node runs on a ROS domain of its own with its topic under /test_gps, so no rover hears them."""
import math
import os
import pty
import re
import threading
import time

import pytest
import rclpy
from diagnostic_msgs.msg import DiagnosticArray
from rclpy.executors import SingleThreadedExecutor
from sensor_msgs.msg import NavSatFix

from rover_dashboard import config, gps_reader, nmea

DOMAIN = 93


def made(body):
    return ('$%s*%s\r\n' % (body, nmea.checksum(body))).encode()


FIX = made('GNGGA,101112.00,2836.8340,N,07712.5400,E,1,12,0.8,216.0,M,-36.0,M,,')
NO_FIX = made('GNGGA,101113.00,,,,,0,00,99.99,,,,,,')
GSA = made('GNGSA,A,3,04,05,,09,12,,,24,,,,,1.6,0.8,1.4')


class Port:
    """A pseudo-terminal in the place of the receiver's serial port. say() writes what a receiver would send."""

    def __init__(self):
        self.master, self.slave = pty.openpty()         # the slave stays open here: the port stays there
        self.path = os.ttyname(self.slave)
        self.sending, self.running = [], True
        threading.Thread(target=self.run, daemon=True).start()

    def say(self, *sentences):
        self.sending = list(sentences)                  # repeated five times a second until changed

    def run(self):
        while self.running:
            for sentence in list(self.sending):
                os.write(self.master, sentence)
            time.sleep(0.2)

    def close(self):
        self.running = False
        time.sleep(0.25)
        os.close(self.master)
        os.close(self.slave)


@pytest.fixture
def port():
    made_port = Port()
    yield made_port
    made_port.close()


def test_the_receiver_is_found_by_the_name_it_gives_itself_and_no_other_device_is_opened(tmp_path):
    folder = tmp_path / 'by-id'
    folder.mkdir()
    assert 'no USB serial device is connected' in gps_reader.find_port('auto', str(folder))[1]
    (folder / 'usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0').write_text('')
    port, why = gps_reader.find_port('auto', str(folder))
    assert port == '' and 'usb-Silicon_Labs_CP2102' in why and 'gps.port' in why     # perhaps a board: not opened
    receiver = folder / 'usb-u-blox_AG_-_www.u-blox.com_u-blox_GNSS_receiver-if00'
    receiver.write_text('')
    assert gps_reader.find_port('auto', str(folder)) == (str(receiver), '')
    assert gps_reader.find_port(str(receiver)) == (str(receiver), '')                # a port named in the settings
    assert gps_reader.find_port('/dev/not_there') == ('', 'there is no /dev/not_there (gps.port)')


def test_a_port_is_read_until_it_falls_silent_and_what_is_not_a_sentence_is_passed_over(port, monkeypatch):
    monkeypatch.setattr(gps_reader, 'TRY_S', 0.6)
    monkeypatch.setattr(gps_reader, 'SILENT_S', 0.6)
    fixes = []
    receiver = gps_reader.Receiver(fixes.append)
    fd = gps_reader.open_port(port.path, 9600)
    try:
        assert gps_reader.read_lines(fd, receiver.on_line) == 0             # nothing comes: given up after TRY_S
        port.say(FIX, GSA, b'\xb5\x62 binary of the receiver \r\n', b'$GNGGA,broken*00\r\n')
        threading.Timer(1.5, port.say).start()                              # ... and after a while it falls silent
        good = gps_reader.read_lines(fd, receiver.on_line)
    finally:
        os.close(fd)
    assert good >= 6 and good == receiver.sentences                         # GGA and GSA; the rest passed over
    assert receiver.fixes == len(fixes) >= 3 and receiver.gsa['fix'] == 3
    assert abs(fixes[0]['latitude'] - (28 + 36.834 / 60)) < 1e-9
    assert receiver.words() == 'fix, 12 satellites, HDOP 0.8, 28.613900 77.209000'
    with pytest.raises(OSError):
        gps_reader.open_port(port.path, 12345)                              # not a serial speed
    with pytest.raises(OSError):
        gps_reader.open_port('/dev/not_there', 9600)


def test_the_node_publishes_each_fix_and_says_what_it_is_doing(port, tmp_path, monkeypatch):
    monkeypatch.setattr(gps_reader, 'TRY_S', 0.6)
    monkeypatch.setattr(gps_reader, 'SILENT_S', 1.0)
    monkeypatch.setattr(gps_reader, 'RETRY_S', 0.2)
    own = tmp_path / 'rover.yaml'
    own.write_text("gps.port: '%s'\ngps_topic: '/test_gps/fix'\naudit.folder: ''\n" % port.path)
    rclpy.init(domain_id=DOMAIN)
    node = gps_reader.GpsReader(config.load(str(own)))
    listener = rclpy.create_node('test_gps_listener')
    fixes, reports = [], []
    listener.create_subscription(NavSatFix, '/test_gps/fix', fixes.append, 10)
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
        # the port is there and silent: no fix is published, and the node says so
        assert spin_until(lambda: any(text.startswith('NO DATA: nothing readable') for text in reports))
        assert fixes == []
        port.say(FIX, GSA)
        assert spin_until(lambda: len(fixes) >= 3), reports[-3:]
        fix = fixes[-1]
        assert fix.status.status == 0 and fix.header.frame_id == 'gps'
        assert abs(fix.latitude - 28.6139) < 1e-6 and abs(fix.longitude - 77.209) < 1e-6
        assert abs(fix.altitude - 180.0) < 1e-6                             # 216.0 above sea level, geoid -36.0
        assert fix.position_covariance_type == 1 and abs(fix.position_covariance[0] - 3.2 ** 2) < 1e-6
        assert spin_until(lambda: reports[-1].startswith('FIX: fix, 12 satellites, HDOP 0.8'))
        # (a pseudo-terminal has no speed: whichever of the usual ones was being tried when the text came)
        assert re.search(r' \(%s at \d+ baud\)$' % re.escape(port.path), reports[-1])
        assert node.baud in gps_reader.TRY_BAUDS
        # the receiver loses its fix: published as it is, without a position
        port.say(NO_FIX)
        assert spin_until(lambda: fixes[-1].status.status == -1)
        assert math.isnan(fixes[-1].latitude) and fixes[-1].position_covariance_type == 0
        assert spin_until(lambda: reports[-1].startswith('NO FIX: no fix, 0 satellites'))
        # it falls silent (unplugged, switched off): said, and looked for again; then it is back
        port.say()
        assert spin_until(lambda: reports[-1].startswith('NO DATA:'))
        count = len(fixes)
        port.say(FIX)
        assert spin_until(lambda: len(fixes) > count and reports[-1].startswith('FIX:'))
    finally:
        node.running = False
        executor.shutdown()
        node.destroy_node()
        listener.destroy_node()
        rclpy.shutdown()
