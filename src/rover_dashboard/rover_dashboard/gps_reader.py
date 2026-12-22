"""The rover's GNSS receiver as sensor_msgs/NavSatFix on /gps/fix (the setting gps_topic), for the dashboard's map
and for any other node that needs the position. It runs on the rover:

    ros2 run rover_dashboard gps_reader
    ros2 run rover_dashboard gps_reader --listen /dev/ttyACM0       # only print what the receiver sends
    ros2 run rover_dashboard gps_reader --listen airos://192.168.50.185     # ... or the rover's radio

It opens the receiver's serial port READ ONLY (nothing is ever written to the receiver), reads the NMEA text
it sends (nmea.py) and publishes one fix for each GGA sentence. Nearly every receiver sends NMEA as it comes out
of its box: u-blox (NEO, ZED), Quectel, the USB "GPS mice".

Which receiver (the setting gps.port):

    auto            the serial device that names itself a GNSS receiver (a name under /dev/serial/by-id with
                    u-blox, GPS or GNSS in it). No other serial device is opened: opening the port of a
                    microcontroller board can restart it
    /dev/...        that port: for a receiver on a USB-serial adapter, which has the adapter's name and not a
                    receiver's, or on the Jetson's own UART (/dev/ttyTHS1)
    airos://<address>   the GPS inside a Ubiquiti airOS radio (the rover's Rocket Prism), asked once a second
                    over the radio's web interface with a read-only login (airos.py)

The speed of a serial port (gps.baud): 0 tries the usual ones until text with correct checksums arrives.

What it is doing is said in its log whenever that changes, and once a second on /diagnostics (the dashboard's
DIAGNOSTICS page, NODES): no receiver, no data, no fix, or the fix with its satellites and HDOP.
"""
import argparse
import glob
import os
import select
import sys
import termios
import threading
import time

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import NavSatFix, NavSatStatus

from rover_dashboard import airos, config, nmea

GNSS_NAMES = ('u-blox', 'ublox', 'gps', 'gnss', 'septentrio', 'emlid')
BAUDS = {4800: termios.B4800, 9600: termios.B9600, 19200: termios.B19200, 38400: termios.B38400,
         57600: termios.B57600, 115200: termios.B115200, 230400: termios.B230400, 460800: termios.B460800}
TRY_BAUDS = (9600, 38400, 115200, 57600, 4800, 230400, 460800, 19200)       # the usual ones first
TRY_S = 2.5                     # no good sentence this long after opening: the wrong speed, or not a receiver
SILENT_S = 5.0                  # no good sentence for this long after there were some: it fell silent
RETRY_S = 2.0                   # the receiver is looked for again this often
REFUSED_S = 30.0                # a radio that refused the login is asked again only after this long


# ---- the serial port, without ROS --------------------------------------------------------------------------

def find_port(wanted, folder='/dev/serial/by-id'):
    """(port to open or '', what to say when there is none). `wanted` is the setting gps.port."""
    if wanted != 'auto':
        return (wanted, '') if os.path.exists(wanted) else ('', 'there is no %s (gps.port)' % wanted)
    devices = sorted(glob.glob(os.path.join(folder, '*')))
    for device in devices:
        if any(word in os.path.basename(device).lower() for word in GNSS_NAMES):
            return device, ''
    if devices:
        return '', ('no serial device names itself a GNSS receiver. Those here: %s. If one of them is the '
                    'receiver, put its path in gps.port' % ', '.join(os.path.basename(d) for d in devices))
    return '', ('no USB serial device is connected to this computer. Plug the receiver in; for one wired to '
                'the UART, set gps.port (e.g. /dev/ttyTHS1) and gps.baud')


def open_port(path, baud):
    """The serial port opened for reading only, raw, at that speed. Nothing can be written through it."""
    fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attributes = termios.tcgetattr(fd)
        attributes[0] = attributes[1] = attributes[3] = 0           # bytes as they come: no editing, no echo
        attributes[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attributes[4] = attributes[5] = BAUDS[baud]
        termios.tcsetattr(fd, termios.TCSANOW, attributes)
        termios.tcflush(fd, termios.TCIFLUSH)
    except (termios.error, KeyError) as exc:
        os.close(fd)
        raise OSError('%s is not a serial port that can be set to %s baud: %s' % (path, baud, exc))
    return fd


def read_lines(fd, on_line, stop=lambda: False, at_most_s=None):
    """Read the port and hand every text line to on_line(line), which says whether it was a good sentence.

    Returns the number of good sentences, once none has come for TRY_S (there never was one: the wrong speed,
    or not a receiver) or for SILENT_S (there were: the receiver fell silent), after at_most_s, or when stop()
    says so. OSError when the port is gone (unplugged)."""
    pending, good, began = b'', 0, time.monotonic()
    last_good = began
    while not stop():
        now = time.monotonic()
        if now - last_good > (SILENT_S if good else TRY_S) or (at_most_s is not None and now - began > at_most_s):
            break
        if not select.select([fd], [], [], 0.25)[0]:
            continue
        data = os.read(fd, 4096)
        if not data:
            raise OSError('the port closed')
        lines, pending = nmea.lines_of(pending + data)
        for line in lines:
            if on_line(line):
                good, last_good = good + 1, time.monotonic()
    return good


class Receiver:
    """What the receiver has sent: the newest of each kind of sentence, and counts. No ROS here."""

    def __init__(self, on_fix=None):
        self.gga = self.gst = self.gsa = self.rmc = None
        self.sentences = self.fixes = 0
        self.on_fix = on_fix                        # called with nmea.navsat()'s values for each GGA sentence

    def on_line(self, line):
        """One line of the receiver. True when it was a sentence with a correct checksum."""
        if nmea.sentence(line) is None:
            return False
        self.sentences += 1
        parsed = nmea.parse(line)
        if parsed is None:
            return True                             # a good sentence of a kind that is not read here
        if parsed['kind'] == 'GGA':
            self.gga = parsed
            values = nmea.navsat(parsed, self.gst)
            if values['status'] >= 0:
                self.fixes += 1
            if self.on_fix:
                self.on_fix(values)
        elif parsed['kind'] == 'GST':
            self.gst = parsed
        elif parsed['kind'] == 'GSA':
            self.gsa = parsed
        elif parsed['kind'] == 'RMC':
            self.rmc = parsed
        return True

    def words(self):
        """The newest fix in words: for the log and for /diagnostics."""
        gga = self.gga
        if gga is None:
            return 'no position sentence (GGA) yet'
        text = '%s, %d satellites' % (nmea.QUALITY_TEXT.get(gga['quality'], 'quality %d' % gga['quality']),
                                      gga['satellites'])
        if gga['hdop'] is not None:
            text += ', HDOP %.1f' % gga['hdop']
        if gga['quality'] and gga['lat'] is not None and gga['lon'] is not None:
            text += ', %.6f %.6f' % (gga['lat'], gga['lon'])
        return text


def listen_radio(host, login_file):
    """--listen airos://<address>: print the GPS part of the radio's status as the radio gives it."""
    try:
        radio = airos.Radio(host, *airos.read_login(login_file))
        for _ in range(5):
            part = radio.gps()
            print('   %s' % part)
            print('   -> %s' % airos.words(part))
            time.sleep(1.0)
    except airos.RadioError as exc:
        print(str(exc))
        return 1
    return 0


def listen(port, baud):
    """--listen: print what a port sends, at the speed given or at each of the usual ones in turn."""
    for speed in ([baud] if baud else TRY_BAUDS):
        receiver, shown = Receiver(), []

        def on_line(line):
            good = receiver.on_line(line)
            if good and len(shown) < 12:
                shown.append(line)
                print('   ' + line.strip())
            return good
        try:
            fd = open_port(port, speed)
            try:
                good = read_lines(fd, on_line, at_most_s=10.0)
            finally:
                os.close(fd)
        except OSError as exc:
            print('%s: %s' % (port, exc))
            return 1
        print('%s at %d baud: %d good NMEA sentences%s'
              % (port, speed, good, ': ' + receiver.words() if good else ''))
        if good:
            return 0
    print('nothing that reads as NMEA came from %s: is it the receiver, is it powered, does it send NMEA?' % port)
    return 1


# ---- the node ----------------------------------------------------------------------------------------------

class GpsReader(Node):
    def __init__(self, cfg):
        super().__init__('gps_reader')
        self.cfg = cfg
        self.log = self.get_logger()
        self.running = True
        self.receiver = Receiver(self.publish_fix)
        self.port, self.baud = '', 0                # the port that is read now, and the speed that works
        self.radio, self.radio_gps = None, None     # gps.port airos://...: the session, and what it said last
        self.state, self.problem = 'no receiver', 'not looked for yet'      # no receiver | no data | no fix | fix
        self.said = ''
        self.publisher = self.create_publisher(NavSatFix, cfg['gps_topic'], 10)
        self.diagnostics = self.create_publisher(DiagnosticArray, '/diagnostics', 10)
        self.create_timer(1.0, self.report)
        threading.Thread(target=self.read_port, name='gps port', daemon=True).start()
        self.log.info('GNSS reader: looking for the receiver (gps.port: %s), publishing on %s'
                      % (cfg['gps.port'], cfg['gps_topic']))

    def read_port(self):
        """Thread: find the receiver and read it; whenever it is not there or falls silent, look again."""
        host = airos.host_of(self.cfg['gps.port'])
        while self.running and host:                # the GPS inside the rover's radio: asked once a second
            began = time.monotonic()
            wait = self.read_radio(host)
            time.sleep(max(0.05, wait - (time.monotonic() - began)))    # the period counts from the asking
        while self.running:
            port, why = find_port(str(self.cfg['gps.port']))
            if not port:
                self.port, self.state, self.problem = '', 'no receiver', why
            else:
                try:
                    self.read_receiver(port)
                except OSError as exc:              # cannot be opened, or unplugged while it was read
                    self.port, self.state, self.problem = '', 'no receiver', '%s: %s' % (port, exc)
            time.sleep(RETRY_S)

    def read_receiver(self, port):
        """Read one receiver until it falls silent. Its speed is found by trying: the one that worked last
        first, then the usual ones, each until good sentences come."""
        speeds = [int(self.cfg['gps.baud'])] if self.cfg['gps.baud'] else list(TRY_BAUDS)
        if self.baud in speeds:
            speeds.remove(self.baud)
            speeds.insert(0, self.baud)
        for speed in speeds:
            def on_line(line, speed=speed):
                good = self.receiver.on_line(line)
                if good:
                    self.baud = speed               # good sentences at this speed: it is the receiver's
                return good
            fd = open_port(port, speed)
            self.port = port
            try:
                if read_lines(fd, on_line, lambda: not self.running):       # returns when it has fallen silent
                    self.state, self.problem = 'no data', 'the receiver on %s fell silent' % port
                    return
            finally:
                os.close(fd)
            self.state, self.problem = 'no data', 'nothing readable from %s at %d baud' % (port, speed)

    def read_radio(self, host):
        """One reading of the GPS inside an airOS radio. Returns how long to wait before the next."""
        try:
            if self.radio is None:
                self.radio = airos.Radio(host, *airos.read_login(str(self.cfg['gps.airos_login'])))
            self.radio_gps = self.radio.gps()
        except airos.RadioError as exc:
            self.radio = None                       # the login file is read again next time: it may be put right
            self.port, self.state, self.problem = '', 'no receiver', str(exc)
            return REFUSED_S if 'refuses the login' in str(exc) else RETRY_S
        self.port = 'the radio ' + host
        self.publish_fix(airos.navsat(self.radio_gps))
        return float(self.cfg['gps.airos_period_s'])

    def publish_fix(self, values):
        """One GGA sentence of the receiver: published as it is, with or without a position."""
        message = NavSatFix()
        message.header.stamp = self.get_clock().now().to_msg()
        message.header.frame_id = str(self.cfg['gps.frame'])
        message.status.status = values['status']
        message.status.service = NavSatStatus.SERVICE_GPS
        message.latitude, message.longitude, message.altitude = (
            values['latitude'], values['longitude'], values['altitude'])
        message.position_covariance = values['covariance']
        message.position_covariance_type = values['covariance_type']
        self.publisher.publish(message)
        self.state, self.problem = ('fix' if values['status'] >= 0 else 'no fix'), ''

    def report(self):
        """Once a second: this node's line on /diagnostics, and in the log when what it says has changed."""
        reading = self.state in ('fix', 'no fix')
        if reading and self.radio_gps is not None:
            words, where = airos.words(self.radio_gps), ' (%s)' % self.port
        elif reading:
            words, where = self.receiver.words(), ' (%s at %d baud)' % (self.port, self.baud)
        else:
            words, where = self.problem, ''
        text = '%s: %s%s' % (self.state.upper(), words, where)
        if (self.state, self.problem, where) != self.said:      # said when it changes, not every second
            self.said = (self.state, self.problem, where)
            if self.state == 'fix':
                self.log.info('GNSS ' + text)
            else:
                self.log.warning('GNSS ' + text)
        level = {'fix': DiagnosticStatus.OK, 'no fix': DiagnosticStatus.WARN,
                 'no data': DiagnosticStatus.WARN}.get(self.state, DiagnosticStatus.ERROR)
        values = [('port', self.port or 'none'), ('baud', str(self.baud or '')),
                  ('NMEA sentences read', str(self.receiver.sentences)),
                  ('fixes published', str(self.receiver.fixes)), ('topic', str(self.cfg['gps_topic']))]
        status = DiagnosticStatus(level=level, name='gps_reader: GNSS receiver', message=text,
                                  hardware_id='gnss', values=[KeyValue(key=k, value=v) for k, v in values])
        message = DiagnosticArray(status=[status])
        message.header.stamp = self.get_clock().now().to_msg()
        self.diagnostics.publish(message)


def main(arguments=None):
    arguments = sys.argv if arguments is None else arguments
    parser = argparse.ArgumentParser(description='The GNSS receiver as sensor_msgs/NavSatFix.')
    parser.add_argument('--config', default='', help='a settings file of your own, laid over config/rover.yaml')
    parser.add_argument('--listen', default='', metavar='PORT',
                        help='only print what this serial port (or airos://<address>) sends, and end')
    parser.add_argument('--baud', type=int, default=0, help='with --listen: the speed; 0 tries the usual ones')
    options, _ = parser.parse_known_args(arguments[1:])     # what is left over is for ROS
    try:
        cfg = config.load(options.config)
    except (OSError, ValueError) as exc:
        sys.exit('gps_reader cannot start: %s' % exc)
    if airos.host_of(options.listen):
        return listen_radio(airos.host_of(options.listen), str(cfg['gps.airos_login']))
    if options.listen:
        return listen(options.listen, options.baud)
    rclpy.init(args=arguments)
    node = GpsReader(cfg)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.running = False
        node.destroy_node()
        rclpy.try_shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
