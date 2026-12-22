"""THE ROVER'S HALF of the dashboard. It runs on the rover's computer (the Jetson):

    ros2 launch rover_dashboard rover.launch.py
    ros2 run rover_dashboard rover_node --show-config          # the settings in force, and the cameras found

What it does, and nothing else:

  1. reads the ROS topics of the rover, here, on the rover's own computer. No ROS traffic crosses the radio;
  2. waits for the base station to connect to one TCP port (link.port, 5500) and sends it the telemetry as
     frames (protocol.py): the newest of each stream, each at its own rate. When the radio is slower than what
     is sent, the sending waits and the streams simply come less often; nothing queues up and grows old;
  3. takes the base station's requests on the same connection (drive keys, settings, records) and answers each;
  4. runs one GStreamer program per camera the base station looks at: H.264 over UDP, straight to the base
     station (gst.py). The command of each is in the log.

Threads: the ROS thread (subscriptions and timers; a subscription only puts the newest message aside), and for
each base station connected one thread that reads its requests and one that builds and sends frames.

Every ten seconds one log line says what is going on: who is connected, what is sent, what each camera does.
"""
import argparse
import fcntl
import os
import queue
import select
import signal
import socket
import struct
import sys
import termios
import threading
import time

import numpy as np
import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from geometry_msgs.msg import Twist
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rcl_interfaces.msg import Parameter as ParameterMsg
from rcl_interfaces.msg import ParameterType, ParameterValue, SetParametersResult
from rcl_interfaces.srv import GetParameters, SetParameters
from rclpy.clock import Clock, ClockType
from rclpy.duration import Duration
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from rclpy.utilities import remove_ros_args
from sensor_msgs.msg import CameraInfo, CompressedImage, FluidPressure, Illuminance, Image, JointState
from sensor_msgs.msg import NavSatFix, PointCloud2, Range, RelativeHumidity, Temperature
from std_msgs.msg import Bool, Float32, Float64, String
from tf2_ros import Buffer, TransformException, TransformListener
from vision_msgs.msg import Detection2DArray, Detection3DArray

from rover_dashboard import cameras, command_gate, config, depth_picture, drive, gps, gst, health
from rover_dashboard import manipulator, protocol, recon_files, rover_files, rover_streams, rover_video, science
from rover_dashboard import system_stats, values
from rover_dashboard.values import KEPT, NEWEST
from rover_interfaces.msg import MissionMode, MissionObjectArray, ObstacleArray

VERSION = rover_streams.VERSION
SENSOR = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)

WANT_S = 3.0                    # the base station repeats what it wants every second: forgotten after this long
SILENT_S = 5.0                  # a base station that says nothing for this long is taken for gone
SEND_BUFFER = 64 << 10          # bytes the system may hold for the link at most
WAITING_BYTES = 8 << 10         # the next frame is built only when fewer bytes than this still wait to leave
CLOUD_WAIT_S = 5.0              # a point cloud that was asked for is given up after this long
UNHEARD_S = 10.0                # other nodes report every second: nothing from any of them for this long is a fault
OWN_REPORT = 'rover_dashboard: the dashboard\'s half on the rover'
MODE_OF = {MissionMode.TELEOP: 'TELEOP', MissionMode.RECON: 'RECON', MissionMode.AUTONOMOUS: 'AUTONOMOUS'}

# Topics that are always read. key: (setting with the topic's name, type, QoS, component of the overview)
WATCHED = {
    'colour_info': ('colour_info_topic', CameraInfo, NEWEST, 'd455'),
    'depth_info': ('depth_info_topic', CameraInfo, NEWEST, 'd455'),
    'terrain_obstacles': ('terrain_obstacles_topic', ObstacleArray, NEWEST, 'terrain'),
    'detections_2d': ('detections_topic', Detection2DArray, NEWEST, 'detection'),
    'objects_3d': ('objects_3d_topic', Detection3DArray, NEWEST, 'detection'),
    'markers': ('markers_topic', Detection3DArray, NEWEST, 'detection'),
    'no_go_points': ('no_go_topic', PointCloud2, NEWEST, 'detection'),
    'odometry': ('odometry_topic', Odometry, NEWEST, 'mapping'),
    'map_path': ('map_path_topic', Path, NEWEST, 'mapping'),
    'local_costmap': ('local_costmap_topic', OccupancyGrid, NEWEST, 'costmaps'),
    'object_map': ('object_map_topic', MissionObjectArray, KEPT, 'objects'),
}
# Large topics, read only while the base station wants a stream that is made from them.
# key: (setting with the topic's name, type, the streams made from it)
ON_DEMAND = {
    'terrain_grid': ('terrain_grid_topic', OccupancyGrid, ('terrain_grid',)),
    'map_grid': ('map_topic', OccupancyGrid, ('map_grid',)),
    'global_costmap': ('global_costmap_topic', OccupancyGrid, ('global_costmap',)),
    'map_cloud': ('map_cloud_topic', PointCloud2, ('map_cloud',)),
    'detections_image': ('detections_image_topic', CompressedImage, ('detections',)),
    'colour_image': ('colour_topic', Image, ('rgb',)),
    'depth_image': ('depth_topic', Image, ('depth', 'cloud')),
}
# component of the overview: the nodes whose /diagnostics count for it (start of the status name)
COMPONENT_NODES = {
    'd455': (), 'terrain': ('rover_depth_camera',),
    'detection': ('rover_object_detection', 'rover_colour_markers'), 'mapping': ('rtabmap', 'rgbd_odometry'),
    'costmaps': ('local_costmap', 'global_costmap'), 'objects': ('rover_object_map',),
}
# topics read on demand that count for a component all the same: by whether anything publishes them
PRESENT_FOR = {'map_grid': 'mapping', 'global_costmap': 'costmaps'}
PERCEPTION = ('terrain', 'detection', 'objects', 'mapping', 'costmaps')
# what a browser may change on other nodes: name: (setting with the node's name, parameter, low, high, text)
REMOTE = {
    'detector.confidence': ('detector_node', 'confidence', 0.05, 0.95, 'Detections with a lower score are dropped.'),
    'detector.annotated_rate_hz': ('detector_node', 'annotated.rate_hz', 0.5, 10.0,
                                   'Pictures with the detections drawn in, per second.'),
}
# science channel type: (message, field that carries the number)
SCIENCE_MESSAGES = {'temperature': (Temperature, 'temperature'), 'humidity': (RelativeHumidity, 'relative_humidity'),
                    'pressure': (FluidPressure, 'fluid_pressure'), 'illuminance': (Illuminance, 'illuminance'),
                    'range': (Range, 'range'), 'float32': (Float32, 'data'), 'float64': (Float64, 'data')}


# ---- one base station on the link ---------------------------------------------------------------------------

class Link:
    """One base station that connected to the link port."""

    def __init__(self, sock, address):
        self.sock = sock
        self.host = address[0]
        self.peer = '%s:%d' % (address[0], address[1])
        self.open = True
        self.write_lock = threading.Lock()      # frames come from two threads: one at a time on the socket
        self.wanted = {}                        # stream: when the base station last asked for it
        self.video_ports = {}                   # video stream: the UDP port the base station listens on
        self.sent_version = {}                  # stream: which message of its topic went out last
        self.photos_sent = {}                   # (run, object id): version of its photograph that went out
        self.cloud = None                       # (give up at, request): a point cloud that was asked for
        self.browsers = set()                   # the browsers of this base station that asked for something
        self.rate = gst.Rate()                  # frames and bits per second sent
        self.connected_at = time.monotonic()

    def wants(self, stream, now):
        return now - self.wanted.get(stream, -1e9) < WANT_S

    def waiting_bytes(self):
        """Bytes handed to the system for this link that the base station has not received yet."""
        return struct.unpack('i', fcntl.ioctl(self.sock, termios.TIOCOUTQ, b'\0\0\0\0'))[0]

    def wait_until_sent(self):
        """Wait until what was sent so far has (all but) left for the base station. This is what keeps the data
        fresh on a slow link: the next frame is built from the newest data only when it can leave at once,
        instead of a queue of frames growing old inside the system. False when the link is gone."""
        try:
            while self.open:
                if self.waiting_bytes() <= WAITING_BYTES:
                    return True
                time.sleep(0.005)
        except (OSError, ValueError):
            pass
        return False

    def send(self, frame):
        """Send one frame. Waits while the link is slow. False when the link is gone."""
        try:
            with self.write_lock:
                protocol.send_frame(self.sock, frame)
        except OSError:
            self.close()
            return False
        self.rate.add(len(frame))
        return True

    def close(self):
        if self.open:
            self.open = False
            try:
                self.sock.shutdown(socket.SHUT_RDWR)        # wakes a send or a wait that is under way
            except OSError:
                pass
            self.sock.close()


class RoverNode(Node):
    def __init__(self, cfg):
        super().__init__('rover_dashboard')
        self.cfg = cfg
        self.log = self.get_logger()
        self.started = time.monotonic()
        self.running = True
        self.gate = command_gate.Gate(cfg['mode'], 'the settings file')
        self.audit = command_gate.Audit(cfg['audit.folder'])
        self.accepted = self.rejected = 0
        self.links = []                             # the base stations connected
        self.jobs = queue.Queue()                   # work the link threads hand to the ROS thread
        self.sequence = {}                          # stream: number of its newest frame
        self.problems = {}                          # stream: the fault last logged for it
        # the newest message of each topic: key: (message, its stamp, when it arrived)
        self.newest = {}
        self.watches = {key: health.Watch(cfg['expected_hz.' + key]) for key in WATCHED}
        self.watches.update({key: health.Watch() for key in ON_DEMAND})
        self.demand_subscriptions = {}              # key: the subscription, while it is wanted
        self.documents = {}                         # stream: (document, stamp) made by the timers below
        self.node_reports = {}                      # /diagnostics: status name: (level, message, values, when)
        self.remote_values, self.remote_asked = {}, 0.0
        self.heard_at, self.others_since, self.unheard = -1e9, None, ''
        self.twin = ''                              # not empty: a second node like this one is on the ROS network
        self.sighting_places = {}                   # frame of the sightings: (frame, rotation, translation)
        self.summaries = {}                         # key: (arrival of the message it was made from, summary)
        self.odometry_lost_since = None
        self.keys_said = {}                         # browser: its last key report and the answer, and repeats
        self.keep_on = {}                           # video stream: kept switched on until this time
        self.photo_run, self.photo_index, self.photos_checked = '', {}, 0.0

        self.stats = system_stats.SystemStats()
        self.depth_picture = depth_picture.DepthPicture()
        self.thumbnails = recon_files.Thumbnails(cfg['photo.side'])
        self.drive = drive.Drive(hold_s=cfg['drive.hold_s'], speed=cfg['drive.speed'], curve=cfg['drive.curve'],
                                 accel=cfg['drive.accel'], coast=cfg['drive.coast'], brake=cfg['drive.brake'],
                                 drive_file=cfg['drive.file'], title=cfg['title'])
        if not cfg['drive.enabled']:
            self.drive.available, self.drive.reason = False, 'driving is switched off here (setting drive.enabled)'
        elif not self.drive.available:
            self.log.warning('no driving from the dashboard: %s' % self.drive.reason)
        self.arm = manipulator.Arm(manipulator.parse_joints(cfg['arm.joints']), enabled=cfg['arm.enabled'],
                                   hold_s=cfg['arm.hold_s'], ramp_s=cfg['arm.ramp_s'], level=cfg['arm.level'],
                                   command_topic=cfg['arm.command_topic'], state_topic=cfg['arm.state_topic'])
        self.track = gps.Track(cfg['gps.spacing_m'], cfg['gps.track_points'])
        self.targets = gps.parse_targets(cfg['map.targets'])
        self.science = science.Science(science.parse_channels(cfg['science.channels']), cfg['science.folder'],
                                       cfg['science.panorama_interval_s'], cfg['science.panorama_frames'],
                                       cfg['science.stitch_width'])
        self.recorder = cameras.Cameras(cfg['cameras.folder'], cfg['cameras.min_free_gb'])

        # the cameras: which device each tile gets is decided once, here
        sources = {stream: str(cfg['camera.' + stream]) for stream in protocol.VIDEO}
        found = gst.usb_cameras()
        given = gst.assign_cameras({s: ('' if v == 'off' else v) for s, v in sources.items()}, found)
        self.cameras = {stream: rover_video.Camera(stream, given[stream][0], given[stream][1] or (
            'ROS topic' if given[stream][0].startswith('topic:') else '')) for stream in protocol.VIDEO}
        self.encoders = gst.encoders_here(cfg['video.encoder'])
        for camera in self.cameras.values():
            self.log.info('camera %-11s %s' % (camera.stream, '%s %s' % (camera.source, camera.name)
                                               if camera.source else 'none (camera.%s: %s; cameras here: %s)' % (
                                                   camera.stream, sources[camera.stream],
                                                   ', '.join('%s %s' % c for c in found) or 'none')))
            if camera.source.startswith('topic:'):
                threading.Thread(target=rover_video.feed_topic, args=(self, camera), name='feed ' + camera.stream,
                                 daemon=True).start()
        if not self.encoders:
            self.log.error('NO VIDEO: GStreamer has no H.264 encoder here. ' + gst.INSTALL)

        # ROS: what is always read
        self.tf_buffer = Buffer(cache_time=Duration(seconds=5.0))
        self.tf_listener = TransformListener(self.tf_buffer, self)
        for key, (setting, kind, qos, _) in WATCHED.items():
            self.create_subscription(kind, cfg[setting], lambda m, key=key: self.on_message(key, m), qos)
        self.create_subscription(DiagnosticArray, '/diagnostics', self.on_diagnostics, 50)
        self.create_subscription(String, cfg['drive.status_topic'], lambda m: self.drive.on_status(m.data), 20)
        self.create_subscription(NavSatFix, cfg['gps_topic'], self.on_gps, SENSOR)
        for channel in self.science.channels:
            kind, field = SCIENCE_MESSAGES[channel.type]
            self.create_subscription(kind, channel.topic, lambda m, key=channel.key, field=field: self.on_science(
                key, m, field), SENSOR)
        if cfg['mode_topic']:
            self.create_subscription(MissionMode, cfg['mode_topic'], self.on_mode, KEPT)
        self.cmd_pub = self.create_publisher(Twist, cfg['drive.cmd_vel_topic'], 10)
        self.arm_pub = self.create_publisher(Bool, cfg['drive.arm_topic'], 10)
        # the robot arm gets a publisher only when its joints are named: an arm that is not set up shows on no topic
        self.jog_pub = self.create_publisher(JointState, cfg['arm.command_topic'], 10) if self.arm.available else None
        if self.arm.available and cfg['arm.state_topic']:
            self.create_subscription(JointState, cfg['arm.state_topic'],
                                     lambda m: self.arm.on_state(m.name, m.position), SENSOR)
        self.set_client = self.create_client(SetParameters, '/%s/set_parameters' % cfg['detector_node'])
        self.get_client = self.create_client(GetParameters, '/%s/get_parameters' % cfg['detector_node'])
        self.diagnostics_pub = self.create_publisher(DiagnosticArray, '/diagnostics', 10)
        # the mode as a ROS parameter, so that AUTONOMOUS can be left on the rover: ros2 param set ... mode TELEOP
        given_mode = self.declare_parameter('mode', cfg['mode']).value
        if given_mode in command_gate.MODES:
            self.gate.set(given_mode, 'parameter')
        self.add_on_set_parameters_callback(self.on_parameters)

        steady = Clock(clock_type=ClockType.STEADY_TIME)        # timers that run while simulated time stands still
        self.drive_last = self.arm_last = time.monotonic()
        self.drive_ticks = self.arm_ticks = 0
        self.create_timer(1.0 / cfg['drive.rate_hz'], self.drive_tick, clock=steady)
        self.create_timer(1.0 / cfg['arm.rate_hz'], self.arm_tick, clock=steady)
        self.create_timer(0.05, self.do_jobs, clock=steady)
        self.create_timer(0.2, self.every_fifth, clock=steady)
        self.create_timer(0.5, self.every_half, clock=steady)
        self.create_timer(1.0, self.every_second, clock=steady)
        self.create_timer(10.0, self.log_summary, clock=steady)

        # the link: one thread waits for base stations
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind((cfg['link.host'], int(cfg['link.port'])))
        self.server.listen(4)
        self.link_port = self.server.getsockname()[1]
        threading.Thread(target=self.accept_links, name='link accept', daemon=True).start()
        self.files = rover_files.serve(self, cfg['link.host'], self.link_port + 1)      # the downloads
        self.log.info('the rover\'s half of the dashboard, version %s: mode %s. Waiting for the base station on TCP '
                      'port %d. On the base station:  ros2 launch rover_dashboard base.launch.py rover:=<this '
                      'computer\'s address>' % (VERSION, self.gate.mode, self.link_port))

    # =================================================================================================
    # ROS input: a callback only puts the newest message aside
    # =================================================================================================

    def on_message(self, key, message):
        now = time.monotonic()
        stamp = values.seconds(message.header.stamp) if hasattr(message, 'header') else 0.0
        latency = self.get_clock().now().nanoseconds * 1e-9 - stamp if stamp > 0.0 else None
        self.newest[key] = (message, stamp, now)
        self.watches[key].on_message(now, latency)
        self.heard_at = now

    def on_diagnostics(self, message):
        now = time.monotonic()
        for status in message.status:
            level = status.level[0] if isinstance(status.level, (bytes, bytearray)) else int(status.level)
            self.node_reports[status.name] = (level, status.message, [[v.key, v.value] for v in status.values], now)
            if status.name != OWN_REPORT:
                self.heard_at = now

    def on_mode(self, message):
        mode = MODE_OF.get(message.mode)
        if mode is None:
            self.log.error('mode %d on %s is not a mission mode' % (message.mode, self.cfg['mode_topic']))
            return
        self.set_mode(mode, 'topic: %s' % (message.source or 'unnamed'))

    def on_gps(self, message):
        status = message.status
        self.track.add(message.latitude, message.longitude, message.altitude, status.status, status.service,
                       list(message.position_covariance), message.position_covariance_type,
                       values.seconds(message.header.stamp), time.monotonic())

    def on_science(self, key, message, field):
        stamp = values.seconds(message.header.stamp) if hasattr(message, 'header') else 0.0
        self.science.on_value(key, getattr(message, field), stamp)

    def on_parameters(self, parameters):
        """`ros2 param set /rover_dashboard mode TELEOP`: the way out of AUTONOMOUS, on the rover."""
        for parameter in parameters:
            if parameter.name == 'mode':
                if parameter.value not in command_gate.MODES:
                    return SetParametersResult(successful=False,
                                               reason='mode: one of %s' % ', '.join(command_gate.MODES))
                self.jobs.put(lambda mode=parameter.value: self.apply_mode(mode, 'ros2 param set'))
        return SetParametersResult(successful=True)

    # =================================================================================================
    # the mission mode
    # =================================================================================================

    def apply_mode(self, mode, source):
        if self.gate.set(mode, source):
            self.log.info('mission mode %s (%s)' % (mode, source))
            if self.gate.read_only:
                self.drive.halt('AUTONOMOUS: driving from the dashboard ended')
                self.arm.halt('AUTONOMOUS: moving the arm from the dashboard ended')

    def set_mode(self, mode, source):
        """Set the mode and keep the ROS parameter `mode` the same. ROS thread."""
        self.apply_mode(mode, source)
        if self.get_parameter('mode').value != mode:
            self.set_parameters([Parameter('mode', value=mode)])

    # =================================================================================================
    # the drive and the robot arm: published from the ROS thread at their own rates
    # =================================================================================================

    def drive_tick(self):
        """drive.rate_hz times a second: the vehicle model one step on, and what it asks for published."""
        now = time.monotonic()
        dt, self.drive_last = min(0.2, max(0.0, now - self.drive_last)), now
        twist, arms = self.drive.step(dt)
        for on in arms:
            self.arm_pub.publish(Bool(data=on))
        if twist is not None:
            message = Twist()
            message.linear.x, message.angular.z = float(twist[0]), float(twist[1])
            self.cmd_pub.publish(message)
        self.drive_ticks += 1
        if self.drive_ticks % max(1, int(round(self.cfg['drive.rate_hz'] / 10.0))) == 0:
            self.documents['drive'] = (self.drive.telemetry(), time.time())

    def arm_tick(self):
        """arm.rate_hz times a second: what the robot arm is asked to do published."""
        now = time.monotonic()
        dt, self.arm_last = min(0.2, max(0.0, now - self.arm_last)), now
        shares = self.arm.step(dt)
        if shares is not None and self.jog_pub is not None:
            message = JointState()
            message.header.stamp = self.get_clock().now().to_msg()
            message.name, message.velocity = list(self.arm.joints), [float(share) for share in shares]
            self.jog_pub.publish(message)
        self.arm_ticks += 1
        if self.arm_ticks % max(1, int(round(self.cfg['arm.rate_hz'] / 10.0))) == 0:
            self.documents['manipulator'] = (self.arm.telemetry(), time.time())

    # =================================================================================================
    # the timers of the ROS thread
    # =================================================================================================

    def do_jobs(self):
        """Work the link threads handed over because it has to be done in the ROS thread."""
        while True:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                return
            try:
                job()
            except Exception as exc:        # noqa: B902 one failed job must not stop the timer
                self.log.error('a job for the ROS thread failed: %r' % exc)

    def wanted_streams(self, now):
        """The streams any base station wants now."""
        return {stream for link in list(self.links) for stream in list(link.wanted) if link.wants(stream, now)}

    def every_fifth(self):
        now = time.monotonic()
        wanted = self.wanted_streams(now)
        # the large topics: subscribed while a stream made from them is wanted, let go of when it is not
        for key, (setting, kind, streams) in ON_DEMAND.items():
            needed = any(stream in wanted for stream in streams)
            if needed and key not in self.demand_subscriptions:
                topic = self.cfg[setting]
                self.demand_subscriptions[key] = self.create_subscription(
                    kind, topic, lambda m, key=key: self.on_message(key, m),
                    values.matching_qos(self.get_publishers_info_by_topic(topic)))
                self.log.info('reading %s (a browser looks at %s)' % (topic, ', '.join(streams)))
            elif not needed and key in self.demand_subscriptions:
                self.destroy_subscription(self.demand_subscriptions.pop(key))
        self.make_poses()
        self.make_mapping(now)
        if self.science.taking_now():               # a panorama: one picture of the drive camera a second
            self.keep_on['drive_video'] = now + rover_video.KEEP_ON_S
            newest = self.cameras['drive_video'].jpeg
            if newest is not None:
                self.science.take(newest[0], newest[1], newest[2])
        self.documents['science'] = (self.science.document(), time.time())
        for key in ('objects_3d', 'markers'):
            entry = self.newest.get(key)
            if entry is not None and entry[0].header.frame_id:
                self.sighting_places[entry[0].header.frame_id] = self.place_of(entry[0].header.frame_id)

    def every_half(self):
        self.make_health()
        rover_video.tick(self)

    def every_second(self):
        now = time.monotonic()
        if now - self.remote_asked > 5.0:
            self.remote_asked = now
            self.ask_remote()
        for name in [n for n, report in self.node_reports.items() if now - report[3] > 60.0]:
            del self.node_reports[name]
        nodes = [{'name': name, 'level': level, 'message': message, 'age': protocol.clean(now - arrived, 1),
                  'values': values}
                 for name, (level, message, values, arrived) in sorted(self.node_reports.items())]
        inputs = [{'stream': ', '.join(streams), 'subscribed': key in self.demand_subscriptions,
                   'hz': protocol.clean(self.watches[key].rate(now), 1)}
                  for key, (_, _, streams) in ON_DEMAND.items()]
        self.documents['diagnostics'] = ({'nodes': nodes, 'system': self.stats.read(), 'inputs': inputs}, time.time())
        place = self.track.document(now, self.targets, self.cfg['gps_topic'])
        place['sites'] = [[site['number'], site['name'], site['lat'], site['lon']]
                          for site in self.science.document()['sites'] if site['lat'] is not None]
        self.documents['gps'] = (place, time.time())
        self.documents['cameras'] = (self.recorder.document(rover_video.sources(self), now), time.time())
        self.listen_check(now)
        self.twin_check()
        self.publish_diagnostics()

    def log_summary(self):
        """Every ten seconds: one line that says what this program is doing."""
        now = time.monotonic()
        if self.links:
            link_text = ', '.join('%s (telemetry %.0f kbit/s)' % (link.peer, link.rate.read(now)[1] / 1e3)
                                  for link in self.links)
        else:
            link_text = 'NO BASE STATION CONNECTED (waiting on TCP port %d)' % self.link_port
        video = ['%s %s%s' % (c.stream, c.state, ' (%s)' % c.text if c.text else '')
                 for c in self.cameras.values() if c.state not in ('off', 'no camera')]
        heard = sum(1 for key in WATCHED if self.watches[key].age(now) is not None
                    and self.watches[key].age(now) < self.cfg['health.lost_s'])
        self.log.info('base station: %s | video: %s | topics with messages: %d of %d | mode %s'
                      % (link_text, '; '.join(video) or 'none asked for', heard, len(WATCHED), self.gate.mode))

    # =================================================================================================
    # documents the ROS thread prepares (they need TF or the ROS graph)
    # =================================================================================================

    def pose(self, target, source, planar=True):
        """[x, y, yaw] (or [x, y, z, yaw]) of `source` in `target` from TF, newest; None if TF has none."""
        if not target or not source:
            return None
        if target == source:
            return [0.0, 0.0, 0.0] if planar else [0.0, 0.0, 0.0, 0.0]
        try:
            t = self.tf_buffer.lookup_transform(target, source, Time()).transform
        except TransformException:
            return None
        yaw = round(values.yaw_of(t.rotation), 4)
        if planar:
            return [round(t.translation.x, 3), round(t.translation.y, 3), yaw]
        return [round(t.translation.x, 3), round(t.translation.y, 3), round(t.translation.z, 3), yaw]

    def place_of(self, frame):
        """(frame, rotation, translation) that takes points of `frame` into the rover's frame, or into the
        camera's body frame while the rover's is not in TF (sensors on a bench); None if TF has neither."""
        for target in (self.cfg['base_frame'], self.cfg['camera_frame']):
            if target == frame:
                return target, np.eye(3), np.zeros(3)
            try:
                t = self.tf_buffer.lookup_transform(target, frame, Time()).transform
            except TransformException:
                continue
            return target, values.turning(t.rotation), np.array([t.translation.x, t.translation.y, t.translation.z])
        return None

    def make_poses(self):
        cfg = self.cfg
        base = cfg['base_frame']
        self.documents['poses'] = ({
            'base': base,
            'base_in': {cfg['odom_frame']: self.pose(cfg['odom_frame'], base),
                        cfg['map_frame']: self.pose(cfg['map_frame'], base)},
            'in_base': {cfg['camera_frame']: self.pose(base, cfg['camera_frame'], planar=False)}}, time.time())

    def summary(self, key, make):
        """make(message) of the newest message of a topic, made again only when a new one has come."""
        entry = self.newest.get(key)
        if entry is None:
            return None
        kept = self.summaries.get(key)
        if kept is None or kept[0] != entry[2]:
            kept = self.summaries[key] = (entry[2], make(entry[0]))
        return kept[1]

    def make_mapping(self, now):
        """What the MAPPING page shows besides the maps: the odometry, the map's path, and for each map
        whether it is there, how large and how old. The maps themselves are streams of their own."""
        cfg, document = self.cfg, {}
        message, _ = rover_streams.fresh(self, 'odometry')
        odometry = None if message is None else values.odometry_row(message)
        if odometry is not None:
            odometry['age'] = protocol.clean(now - self.newest['odometry'][2], 2)
            if not odometry['lost']:
                self.odometry_lost_since = None
            elif self.odometry_lost_since is None:
                self.odometry_lost_since = now
            if odometry['lost']:
                odometry['lost_s'] = protocol.clean(now - self.odometry_lost_since, 1)
        document['odometry'] = odometry
        document['path'] = self.summary('map_path', lambda m: values.path_row(m, cfg['mapping.path_points']))
        parts = {}
        for name, key, setting in (('map', 'map_grid', 'map_topic'),
                                   ('global', 'global_costmap', 'global_costmap_topic'),
                                   ('local', 'local_costmap', 'local_costmap_topic'),
                                   ('cloud', 'map_cloud', 'map_cloud_topic')):
            entry = self.newest.get(key)
            part = {'topic': cfg[setting], 'publishers': self.count_publishers(cfg[setting]),
                    'subscribed': key in WATCHED or key in self.demand_subscriptions,
                    'age': protocol.clean(now - entry[2], 1) if entry is not None else None}
            if name == 'cloud':
                part['points'] = self.summary(key, lambda m: m.width * m.height)
            else:
                part['grid'] = self.summary(key, values.grid_summary)
            parts[name] = part
        document['maps'] = parts
        document['topics'] = {'odometry': cfg['odometry_topic'], 'path': cfg['map_path_topic']}
        document['frames'] = {'odom': cfg['odom_frame'], 'map': cfg['map_frame']}
        self.documents['mapping'] = (document, time.time())

    def transform_rows(self):
        """The transforms the system needs: is each one there, and how old."""
        cfg = self.cfg
        now = self.get_clock().now().nanoseconds * 1e-9
        rows = []
        for parent, child, needed_by in ((cfg['base_frame'], cfg['camera_frame'], 'camera, terrain, mapping'),
                                         (cfg['odom_frame'], cfg['base_frame'], 'odometry, local costmap'),
                                         (cfg['map_frame'], cfg['odom_frame'],
                                          'map, global costmap, object map, GPS tags')):
            if parent == child:         # one frame under two names (a setup without "map"): no transform
                continue
            row = {'parent': parent, 'child': child, 'needed_by': needed_by, 'ok': False, 'age': None}
            try:
                found = self.tf_buffer.lookup_transform(parent, child, Time())
                stamp = values.seconds(found.header.stamp)
                row['ok'] = True
                row['age'] = protocol.clean(max(0.0, now - stamp), 2) if stamp > 0.0 else None
            except TransformException:
                pass
            rows.append(row)
        return rows

    def make_health(self):
        """The overview: the state of every watched topic, of every component, of the transforms."""
        cfg, now = self.cfg, time.monotonic()
        limits = {'warn_share': cfg['health.warn_share'], 'stale_s': cfg['health.stale_s'],
                  'lost_s': cfg['health.lost_s']}
        rows, parts = [], {name: [] for name in COMPONENT_NODES}
        for key, (setting, _, _, component) in WATCHED.items():
            watch, expected = self.watches[key], cfg['expected_hz.' + key]
            age, rate = watch.age(now), watch.rate(now)
            publishers = self.count_publishers(cfg[setting])
            state, text = health.topic_state(watch.total, age, rate, expected, publishers, limits)
            rows.append({'key': key, 'topic': cfg[setting], 'state': state, 'text': text,
                         'hz': protocol.clean(rate, 1), 'expected': expected,
                         'age': protocol.clean(age, 2) if age is not None else None, 'publishers': publishers,
                         'latency_ms': protocol.clean(watch.latency_s * 1000.0, 0)
                         if watch.latency_s is not None else None, 'count': watch.total})
            parts[component].append((key, state, text))
        for key, component in PRESENT_FOR.items():
            there = self.count_publishers(cfg[ON_DEMAND[key][0]]) > 0
            parts[component].append((key, health.CONNECTED if there else health.DISCONNECTED,
                                     'publisher present' if there else 'no publisher'))
        for component, prefixes in COMPONENT_NODES.items():
            for name, (level, message, _, arrived) in self.node_reports.items():
                if prefixes and name.startswith(prefixes):
                    state, text = health.node_state(level, now - arrived, message, limits)
                    parts[component].append((name.split(':')[0], state, text))
        components = {}
        for component, entries in parts.items():
            state, text = health.worst(entries)
            components[component] = {'state': state, 'text': text}
        transforms = self.transform_rows()
        located = [t for t in transforms if t['parent'] in (cfg['map_frame'], cfg['odom_frame'])]
        missing = ['%s -> %s' % (t['parent'], t['child']) for t in located if not t['ok']]
        components['localisation'] = {
            'state': health.DISCONNECTED if len(missing) == len(located) else
            health.ERROR if missing else health.CONNECTED,
            'text': ('no transform ' + ', '.join(missing)) if missing or not located else
            ' -> '.join([located[-1]['parent']] + [t['child'] for t in reversed(located)]) + ' in TF'}
        components['ros2'] = {'state': health.ERROR if self.unheard or self.twin else health.CONNECTED,
                              'text': self.twin or self.unheard or '%d nodes, domain %s'
                              % (len(self.get_node_names()), os.environ.get('ROS_DOMAIN_ID', '0'))}
        state, text = health.worst([(name, components[name]['state'], components[name]['text'])
                                    for name in PERCEPTION])
        components['perception'] = {'state': state, 'text': text}
        self.documents['health'] = ({'components': components, 'topics': rows, 'transforms': transforms,
                                     'remote': self.remote_values, 'unheard': self.unheard}, time.time())

    def twin_check(self):
        """Notice a second rover_node on the same ROS network. It happens when the rover's half is also started
        on the base station: ROS finds the two over the radio, each hears the other's topics, and both would
        publish drive commands. Only one may run, on the rover."""
        mine = self.get_name()
        count = sum(1 for info in self.get_publishers_info_by_topic('/diagnostics') if info.node_name == mine)
        was = self.twin
        self.twin = '' if count <= 1 else (
            'a second "%s" node is on this ROS network (%d in all). The rover\'s half must run on the rover only: '
            'stop the one on the base station (there, only base.launch.py runs)' % (mine, count))
        if self.twin and not was:
            self.log.error(self.twin)
        elif was and not self.twin:
            self.log.info('the second "%s" node is gone' % mine)

    def listen_check(self, now):
        """Notice when nodes are there for ROS and yet nothing of theirs arrives (seen once, after this
        program had been killed with -9 and started again; a stop with Ctrl-C and a new start ended it)."""
        mine = self.get_name()
        others = len({(i.node_namespace, i.node_name) for i in self.get_publishers_info_by_topic('/diagnostics')
                      if i.node_name != mine})
        if not others:
            self.others_since = None
        elif self.others_since is None:
            self.others_since = now
        was = self.unheard
        if health.unheard(self.others_since, self.heard_at, now, UNHEARD_S):
            there = '1 other node is' if others == 1 else '%d other nodes are' % others
            self.unheard = ('%s there, but nothing has arrived from any for %.0f s: stop the dashboard on the '
                            'rover with Ctrl-C and start it again' % (there, now - max(self.others_since,
                                                                                       self.heard_at)))
            if not was:
                self.log.error(self.unheard)
        else:
            self.unheard = ''
            if was:
                self.log.info('messages of the other nodes arrive again')

    def publish_diagnostics(self):
        """This program's own entry on /diagnostics."""
        now = time.monotonic()
        level, summary = DiagnosticStatus.OK, '%d base station(s) connected' % len(self.links)
        if self.audit.problem:
            level, summary = DiagnosticStatus.WARN, 'audit trail is not written: ' + self.audit.problem
        if self.unheard or self.twin:
            level, summary = DiagnosticStatus.ERROR, self.twin or self.unheard
        values = [('mode', '%s (%s)' % (self.gate.mode, self.gate.source)),
                  ('base stations', ', '.join(link.peer for link in self.links) or 'none'),
                  ('telemetry sent, kbit/s', '%.0f' % (sum(link.rate.read(now)[1] for link in self.links) / 1e3)),
                  ('requests accepted / rejected', '%d / %d' % (self.accepted, self.rejected)),
                  ('audit entries written / lost', '%d / %d' % (self.audit.written, self.audit.lost)),
                  ('large topics read now', ', '.join(sorted(self.demand_subscriptions)) or 'none'),
                  ('video', '; '.join('%s %s' % (c.stream, c.state) for c in self.cameras.values()))]
        status = DiagnosticStatus(level=level, name=OWN_REPORT, message=summary, hardware_id='rover_dashboard',
                                  values=[KeyValue(key=k, value=v) for k, v in values])
        message = DiagnosticArray(status=[status])
        message.header.stamp = self.get_clock().now().to_msg()
        self.diagnostics_pub.publish(message)

    # ---- parameters of other nodes (the detector's two thresholds) ---------------------------------------

    def set_remote(self, node, parameter, value, done):
        """Ask another node to set one of its parameters; done(reason) gets '' or why not. ROS thread."""
        if not self.set_client.service_is_ready():
            done('node %s does not answer' % node)
            return
        request = SetParameters.Request(parameters=[ParameterMsg(
            name=parameter, value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE, double_value=value))])

        def finished(future):
            try:
                result = future.result().results[0]
                done('' if result.successful else (result.reason or 'refused by %s' % node))
            except Exception as exc:        # noqa: B902
                done('no answer from %s: %s' % (node, exc))
            self.remote_asked = 0.0
        self.set_client.call_async(request).add_done_callback(finished)

    def ask_remote(self):
        """Read the present values of the parameters a browser may set on other nodes."""
        if not self.get_client.service_is_ready():
            self.remote_values = {}
            return
        names = list(REMOTE)

        def finished(future):
            try:
                values = future.result().values
            except Exception:               # noqa: B902
                return
            self.remote_values = {name: protocol.clean(v.double_value if v.type == ParameterType.PARAMETER_DOUBLE
                                                       else v.integer_value)
                                  for name, v in zip(names, values) if v.type in (
                                      ParameterType.PARAMETER_DOUBLE, ParameterType.PARAMETER_INTEGER)}
        self.get_client.call_async(GetParameters.Request(names=[REMOTE[n][1] for n in names])) \
            .add_done_callback(finished)

    # =================================================================================================
    # the link: base stations connect, ask, and are sent frames
    # =================================================================================================

    def accept_links(self):
        while self.running:
            try:
                sock, address = self.server.accept()
            except OSError:
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SEND_BUFFER)
            link = Link(sock, address)
            self.links.append(link)
            self.log.info('base station %s connected' % link.peer)
            self.audit.record(link.peer, 'connect', '', 'noted')
            threading.Thread(target=self.read_requests, args=(link,), name='link read', daemon=True).start()
            threading.Thread(target=self.send_frames, args=(link,), name='link send', daemon=True).start()

    def read_requests(self, link):
        """Thread: the requests of one base station, one JSON object per line, until it is gone."""
        pending, why = b'', 'the base station closed the connection'
        try:
            while link.open and self.running:
                if not select.select([link.sock], [], [], SILENT_S)[0]:
                    why = 'nothing heard from the base station for %.0f s' % SILENT_S
                    break
                data = link.sock.recv(65536)
                if not data:
                    break
                pending += data
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    if line.strip():
                        self.on_request(link, line.decode('utf-8', 'replace'))
                if len(pending) > protocol.MAX_REQUEST:
                    why = 'a request without an end: this is not the base station'
                    break
        except (OSError, ValueError) as exc:
            why = str(exc)
        link.close()
        if link in self.links:
            self.links.remove(link)
        for who in link.browsers:           # whatever this base station's browsers drove or moved is stopped
            self.release(who, 'the link to the base station ended')
        self.audit.record(link.peer, 'disconnect', '', 'noted', why)
        if self.running:
            self.log.warning('base station %s gone: %s' % (link.peer, why))

    def release(self, who, why):
        """The browser `who` went away: what it drove or moved is stopped."""
        self.keys_said.pop(who, None)
        stopped = self.drive.release(who, why)
        disabled = self.arm.release(who, why)
        if stopped and self.running:
            self.log.warning('%s went away (%s): the rover was stopped and disarmed' % (who, why))
        if disabled and self.running:
            self.log.warning('%s went away (%s): the robot arm was stopped and disabled' % (who, why))

    def reply(self, link, kind, request, reason='', more=None):
        """The answer to a request: accepted, or rejected with the reason. `to` is the browser that asked."""
        document = dict(more or {})
        document.update(t=kind, id=request.get('id') if isinstance(request, dict) else None, ok=not reason,
                        reason=reason, to=request.get('from') if isinstance(request, dict) else None)
        stream = 'pong' if kind == 'ping' else 'reply'
        link.send(protocol.pack_json(stream, self.next_sequence(stream), time.time(), document))

    def reject(self, link, who, kind, text, request, reason):
        self.rejected += 1
        self.audit.record(who, kind, text, 'rejected', reason)
        self.reply(link, kind, request, reason)

    def on_request(self, link, text):
        """One request: the mode's lock, the limits, the audit trail, and only then the deed."""
        try:
            kind, request = protocol.parse_request(text, protocol.REQUESTS + protocol.LINK_REQUESTS)
        except protocol.BadRequest as exc:
            self.reject(link, link.peer, 'unreadable', text, protocol.readable_part(text), str(exc))
            return
        who = str(request.get('from') or link.peer)     # the browser that asks, as the base station names it
        link.browsers.add(who)
        now = time.monotonic()
        if kind == 'ping':                              # measures the link; not written to the audit trail
            self.reply(link, kind, request, more={'time': round(time.time(), 3)})
            return
        if kind == 'want':                              # what the base station wants to be sent, every second
            for stream in request.get('streams') or []:
                if stream in protocol.STREAMS:
                    link.wanted[stream] = now
            ports = request.get('video') or {}
            link.video_ports = {stream: int(port) for stream, port in ports.items() if stream in protocol.VIDEO}
            return
        if kind == 'gone':                              # a browser of the base station closed
            self.release(who, 'the browser closed')
            self.audit.record(who, 'disconnect', '', 'noted')
            return
        refusal = self.gate.refusal(kind)
        if refusal:
            self.reject(link, who, kind, text, request, refusal)
            return
        try:
            remote = {name: (self.cfg[entry[0]], entry[1], entry[2], entry[3]) for name, entry in REMOTE.items()}
            wanted = command_gate.checked(kind, request, config.SETTINGS, remote)
        except protocol.BadRequest as exc:
            self.reject(link, who, kind, text, request, str(exc))
            return

        if kind in ('drive', 'manipulator') and (kind == 'drive' or wanted['action'] == 'jog'):
            # what a browser holds comes 10 times a second: answered and written down once per change
            if kind == 'drive':
                reason, held = self.drive.keys(who, wanted['keys']), tuple(wanted['keys'])
            else:
                reason, held = self.arm.jog(who, wanted['held']), tuple(wanted['held'])
            self.accepted, self.rejected = self.accepted + (not reason), self.rejected + bool(reason)
            said, repeats = self.keys_said.get(who, (None, 0))
            if said == (kind, held, reason):
                self.keys_said[who] = (said, repeats + 1)
                return
            self.keys_said[who] = ((kind, held, reason), 0)
            more = {'repeats': repeats} if repeats else {}
            self.audit.record(who, kind, text, 'rejected' if reason else 'accepted', reason, **more)
            self.reply(link, kind, request, reason)
            return

        reason, more = '', {}
        if kind == 'arm':
            reason = self.drive.arm(who, wanted['on'])
        elif kind == 'speed':
            reason = self.drive.speed(who, wanted['level'])
        elif kind == 'manipulator':
            reason = self.arm.enable(who, wanted['on']) if wanted['action'] == 'enable' \
                else self.arm.speed(who, wanted['level'])
        elif kind == 'setting':
            reason = config.set_value(self.cfg, wanted['name'], wanted['value'])
            if not reason:
                self.log.info('setting %s = %s (from %s)' % (wanted['name'], self.cfg[wanted['name']], who))
        elif kind == 'mode':
            self.jobs.put(lambda: self.set_mode(wanted['mode'], 'browser %s' % who))
        elif kind == 'parameter':                       # answered when the other node has answered
            self.accepted += 1
            self.audit.record(who, kind, text, 'accepted')
            self.jobs.put(lambda: self.set_remote(wanted['node'], wanted['parameter'], wanted['value'],
                                                  lambda why: self.reply(link, kind, request, why)))
            return
        elif kind == 'cloud':
            link.cloud = (now + CLOUD_WAIT_S, request)
            link.wanted['cloud'] = now + CLOUD_WAIT_S   # keeps the depth image subscribed until it is sent
            self.audit.record(who, kind, text, 'accepted')
            return                                      # answered with the cloud, or after CLOUD_WAIT_S
        elif kind == 'science':
            reason, more = self.science_request(wanted)
        elif kind == 'camera':
            reason, more = self.camera_request(wanted)
        elif kind == 'streams':
            reason = 'streams are switched on the base station, not on the rover'
        if reason:
            self.reject(link, who, kind, text, request, reason)
        else:
            self.accepted += 1
            self.audit.record(who, kind, text, 'accepted')
            self.reply(link, kind, request, '', more)

    def science_request(self, wanted):
        """An ABEx request: ('' or why not, more for the answer). It writes to the rover's disk."""
        action, records = wanted['action'], self.science
        fix, why = self.track.current(time.monotonic())
        try:
            if action == 'site':
                return '', {'site': records.new_site(wanted['name'], fix, why), 'position': why or 'GNSS fix'}
            if action == 'locate':
                records.locate(wanted['site'], fix, why)
            elif action == 'reading':
                return '', {'values': records.log_readings(wanted['site'])}
            elif action == 'photo':
                data, age = rover_video.newest_jpeg(self, 'drive_video')
                if data is None or age > science.FRAME_FRESH_S:
                    raise LookupError('no picture from the drive camera in the last second: the camera is being '
                                      'switched on, try again (%s)' % self.cameras['drive_video'].text)
                name, size = records.photo(wanted['site'], data, fix, why)
                return '', {'file': name, 'size': size}
            elif action == 'panorama' and wanted['run']:
                number = records.start_panorama(wanted['site'], wanted['heading'], fix, why)
                self.keep_on['drive_video'] = time.monotonic() + rover_video.KEEP_ON_S
                return '', {'panorama': number}
            elif action == 'panorama':
                records.stop_panorama()
            elif action == 'cancel':
                records.cancel_panorama()
            elif action == 'note':
                records.note(wanted['site'], wanted['text'])
            else:
                records.new_expedition()
            return '', {}
        except (LookupError, OSError) as exc:
            return str(exc), {}

    def camera_request(self, wanted):
        """PHOTO or RECORD of the CAMERA page: ('' or why not, more for the answer). It writes to the disk."""
        stream = wanted['stream']
        try:
            if wanted['action'] == 'photo':
                data, age = rover_video.newest_jpeg(self, stream)
                name, size, width, height = self.recorder.photo(stream, data, age)
                return '', {'file': name, 'size': size, 'w': width, 'h': height}
            if wanted['on']:
                return '', {'file': self.recorder.start(stream)}
            return '', {'recording': self.recorder.stop(stream)}
        except (LookupError, OSError) as exc:
            return str(exc), {}

    # ---- sending ---------------------------------------------------------------------------------------

    def next_sequence(self, stream):
        self.sequence[stream] = self.sequence.get(stream, 0) + 1
        return self.sequence[stream]

    def send_frames(self, link):
        """Thread: sends one base station its frames. Each round, every stream that is wanted and whose turn has
        come gets its newest item built and sent. Before a frame is built, what was sent before must have left
        (Link.wait_until_sent): on a slow link the rounds take longer and every stream comes less often, each
        time with its newest data."""
        cfg = self.cfg
        link.send(protocol.pack_json('hello', self.next_sequence('hello'), time.time(), self.hello()))
        sent_at = {}
        while link.open and self.running:
            for stream in config.TELEMETRY:
                now = time.monotonic()
                if stream != 'status' and not link.wants(stream, now):
                    continue
                if now - sent_at.get(stream, -1e9) < 1.0 / cfg['rate.' + stream]:
                    continue
                if not link.wait_until_sent():          # a slow link: wait here, then build from the newest data
                    return
                frame = rover_streams.build(self, stream, link)
                if frame is not None:
                    sent_at[stream] = time.monotonic()
                    if not link.send(frame):
                        return
            if link.cloud is not None:
                self.send_cloud(link)
            time.sleep(0.01)

    def send_cloud(self, link):
        """The point cloud a browser asked for: sent once, as soon as a depth image is there."""
        give_up_at, request = link.cloud
        frame = rover_streams.build(self, 'cloud', link)
        if frame is not None:
            link.cloud = None
            link.send(frame)
            self.accepted += 1
            self.reply(link, 'cloud', request)
        elif time.monotonic() > give_up_at:
            link.cloud = None
            self.rejected += 1
            self.reply(link, 'cloud', request, 'no depth image arrived in %.0f s' % CLOUD_WAIT_S)

    def hello(self):
        """Sent once to a base station that connected: what this rover is and offers."""
        cfg = self.cfg
        return {
            'title': cfg['title'], 'version': VERSION, 'modes': list(command_gate.MODES),
            'settings': {name: list(limits) for name, limits in config.SETTINGS.items()},
            'remote': {name: [entry[2], entry[3], entry[4]] for name, entry in REMOTE.items()},
            'frames': {key: cfg[key] for key in ('base_frame', 'odom_frame', 'map_frame', 'camera_frame')},
            'topics': {'drive_video': self.cameras['drive_video'].source, 'gps': cfg['gps_topic'],
                       'cmd_vel': cfg['drive.cmd_vel_topic']},
            'cameras': [{'stream': stream, 'label': cameras.LABEL[stream], 'topic': self.cameras[stream].source}
                        for stream in protocol.VIDEO],
        }

    # =================================================================================================

    def close(self):
        self.running = False
        for camera in self.cameras.values():
            rover_video.stop(self, camera, 'off', '')
        for link in list(self.links):
            link.close()
        try:
            self.server.close()
        except OSError:
            pass
        self.files.shutdown()
        self.files.server_close()
        self.stats.close()
        self.science.close()
        self.recorder.close()
        self.audit.close()


def main(arguments=None):
    parser = argparse.ArgumentParser(description='The rover\'s half of the dashboard.')
    parser.add_argument('--config', default='', help='a settings file of your own, laid over config/rover.yaml')
    parser.add_argument('--show-config', action='store_true',
                        help='print the settings in force and the cameras found, and end')
    options = parser.parse_args(remove_ros_args(sys.argv if arguments is None else arguments)[1:])
    try:
        cfg = config.load(options.config)
    except (OSError, ValueError) as exc:
        sys.exit('rover_node cannot start: %s' % exc)
    if options.show_config:
        for name in sorted(cfg):
            print('%-32s %r' % (name, cfg[name]))
        print('\ncameras of this computer:')
        for device, name in gst.usb_cameras():
            print('    %-14s %s' % (device, name))
        print('H.264 encoders of this computer, best first: %s' % (', '.join(gst.encoders_here()) or 'NONE'))
        return
    rclpy.init(args=sys.argv if arguments is None else arguments)
    node = None
    try:
        node = RoverNode(cfg)
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except OSError as exc:
        sys.exit('rover_node cannot start: %s (is another rover_node running? It needs the TCP ports %s and %s)'
                 % (exc, cfg['link.port'], cfg['link.port'] + 1))
    finally:
        # a second Ctrl-C (a launch without a terminal sends two) must not cut the clean-up short: the cameras'
        # programs are stopped and the recordings closed first
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if node is not None:
            node.close()
            node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
